"""All the money arithmetic. Models are not asked to add up."""

from __future__ import annotations

from datetime import date
from statistics import median

from pydantic import BaseModel

from .models import Fare, Itinerary, PriceBasis, TripRequest
from .verify import Checked

SPLIT = {"stay": 0.50, "food": 0.25, "fun": 0.15, "transport": 0.10}


class Line(BaseModel):
    label: str
    amount: float
    basis: str


class Budget(BaseModel):
    lines: list[Line]
    budget: float

    @property
    def total(self) -> float:
        return sum(line.amount for line in self.lines)

    @property
    def left(self) -> float:
        return self.budget - self.total


def allowance(trip: TripRequest, part: str) -> float:
    return trip.local_budget * SPLIT[part]


def nightly_cap(trip: TripRequest) -> float:
    """Most to pay per room per night."""
    return allowance(trip, "stay") / (trip.nights * trip.rooms)


def meal_cap(trip: TripRequest) -> float:
    """Most to pay per person per meal, at two paid meals a day."""
    return allowance(trip, "food") / (trip.adults * trip.days * 2)


def stay_cost(hotel: Checked, trip: TripRequest) -> float | None:
    if not hotel.price_ngn:
        return None
    if hotel.item.price_basis == PriceBasis.TOTAL_STAY:
        return hotel.price_ngn
    if hotel.item.price_basis == PriceBasis.PER_ROOM_NIGHT:
        return hotel.price_ngn * trip.nights * trip.rooms
    return None  # unclear basis: do not guess


def merge_hotels(hotels: list[Checked], trip: TripRequest) -> list[Checked]:
    """One entry per hotel at its cheapest price, noting what other sites ask."""
    groups: dict[str, list[Checked]] = {}
    for hotel in hotels:
        groups.setdefault(" ".join(hotel.item.name.lower().split()), []).append(hotel)
    merged = []
    for same in groups.values():
        # A listed price beats a social post; an unpriced entry comes last.
        same.sort(key=lambda h: (h.social, stay_cost(h, trip) is None, stay_cost(h, trip) or 0))
        best, *others = same
        for other in others:
            cost = stay_cost(other, trip)
            if cost:
                nightly = cost / (trip.nights * trip.rooms)
                best.flags.append(f"{other.site} asks ₦{nightly:,.0f} a night")
            if best.item.rating is None:
                best.item.rating = other.item.rating
        merged.append(best)
    return merged


def rank_hotels(
    hotels: list[Checked], trip: TripRequest
) -> tuple[list[Checked], list[Checked], list[Checked]]:
    """Split into within budget (best rated first), over budget (cheapest first), to confirm.

    Prices seen only in social posts are often old, so those hotels go in the last group.
    """
    cap = allowance(trip, "stay")
    priced = [(h, None if h.social else stay_cost(h, trip)) for h in hotels]
    within = [(h, c) for h, c in priced if c is not None and c <= cap]
    over = [(h, c) for h, c in priced if c is not None and c > cap]
    within.sort(key=lambda pair: (-(pair[0].item.rating or 0), pair[1]))
    over.sort(key=lambda pair: pair[1])
    return [h for h, _ in within], [h for h, _ in over], [h for h, c in priced if c is None]


class TravelOption(BaseModel):
    """A complete way to make the journey: one fare, or one each way."""

    mode: str
    fares: list[Checked]
    per_person: float
    for_your_dates: bool


def fare_each(fare: Checked, trip: TripRequest) -> float | None:
    if not fare.price_ngn:
        return None
    if fare.item.price_basis == PriceBasis.TOTAL_PARTY:
        return fare.price_ngn / trip.adults
    return fare.price_ngn if fare.item.price_basis == PriceBasis.PER_PERSON else None


def _on_date(fare: Checked, day: date) -> bool:
    return isinstance(fare.item, Fare) and fare.item.fare_date == day


def travel_options(fares: list[Checked], trip: TripRequest) -> list[TravelOption]:
    """The best option for each mode, cheapest first. Fares for the travel dates beat undated ones."""
    options = []
    for mode in ("flight", "bus"):
        usable = [f for f in fares if f.item.mode == mode and fare_each(f, trip) and not f.social]

        def best(direction: str, day: date, usable=usable) -> tuple[Checked | None, bool]:
            matches = [f for f in usable if f.item.direction == direction]
            dated = [f for f in matches if _on_date(f, day)]
            pick = min(dated or matches, key=lambda f: fare_each(f, trip), default=None)
            return pick, bool(dated)

        candidates = []
        out, out_dated = best("outbound", trip.check_in)
        if not trip.round_trip:
            if out:
                candidates.append(([out], out_dated))
        else:
            back, back_dated = best("return", trip.check_out)
            if out and back:
                candidates.append(([out, back], out_dated and back_dated))
            both, both_dated = best("round_trip", trip.check_in)
            if both:
                candidates.append(([both], both_dated))
        if candidates:
            chosen, dated = min(
                candidates, key=lambda c: (not c[1], sum(fare_each(f, trip) for f in c[0]))
            )
            options.append(
                TravelOption(
                    mode=mode, fares=chosen, for_your_dates=dated,
                    per_person=sum(fare_each(f, trip) for f in chosen),
                )
            )
    return sorted(options, key=lambda o: o.per_person)


def pick_travel(options: list[TravelOption], trip: TripRequest) -> TravelOption | None:
    wanted = [o for o in options if trip.travel_mode in ("cheapest", o.mode)]
    return (wanted or options or [None])[0]


def summarise(
    trip: TripRequest, hotels: list[Checked], food: list[Checked], fun: list[Checked],
    plan: Itinerary, travel: TravelOption | None = None,
) -> Budget:
    """Cost the trip. `hotels` is in ranked order, so the first is the pick."""
    lines = []
    if travel:
        ways = "round trip" if trip.round_trip else "one way"
        names = " and ".join(dict.fromkeys(f.item.name for f in travel.fares))
        basis = f"{travel.mode}, {names}, {ways}, {trip.adults} people"
        if not travel.for_your_dates:
            basis += "; the fare is not for your exact dates"
        lines.append(Line(label="Getting there", amount=travel.per_person * trip.adults, basis=basis))
    cost = stay_cost(hotels[0], trip) if hotels else None
    if cost is not None:
        lines.append(Line(label="Stay", amount=cost, basis=f"{hotels[0].item.name}, listed price"))
    else:
        lines.append(
            Line(label="Stay", amount=allowance(trip, "stay"), basis="allowance, no priced hotel found")
        )

    meals = [
        f.price_ngn for f in food if f.price_ngn and f.item.price_basis == PriceBasis.PER_PERSON
    ]
    if meals:
        lines.append(
            Line(
                label="Food",
                amount=median(meals) * trip.adults * trip.days * 2,
                basis=f"estimate: middle price found, 2 meals a day, {trip.adults} people",
            )
        )
    else:
        lines.append(Line(label="Food", amount=allowance(trip, "food"), basis="allowance, no meal prices found"))

    chosen = {stop.item_id for day in plan.days for stop in day.stops}
    tickets = [f.price_ngn for f in fun if f.id in chosen and f.price_ngn]
    unknown = sum(1 for f in fun if f.id in chosen and f.price_ngn is None)
    basis = f"listed prices for {len(tickets)} planned stops"
    if unknown:
        basis += f"; {unknown} more have no listed price"
    lines.append(Line(label="Sights and events", amount=sum(tickets) * trip.adults, basis=basis))
    lines.append(
        Line(label="Local transport and extras", amount=allowance(trip, "transport"), basis="allowance")
    )
    return Budget(lines=lines, budget=trip.budget_ngn)
