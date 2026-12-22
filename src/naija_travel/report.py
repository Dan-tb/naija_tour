"""Writes the trip as Markdown, from checked data only."""

from __future__ import annotations

from pathlib import Path

from . import budget
from .money import CREDIT
from .flow import TripResult
from .models import Event, Hotel, PriceBasis, Restaurant, Sight
from .nigeria import airport, needs_travel, resolve
from .verify import Checked


def naira(amount: float) -> str:
    return f"₦{amount:,.0f}"


def escape(text: str) -> str:
    """Web text goes into Markdown: keep it on one line and defuse its markup."""
    text = " ".join(str(text).split())
    for char in "\\`*_[]<>|":
        text = text.replace(char, f"\\{char}")
    return text


def _link(option: Checked) -> str:
    url = option.url.replace("(", "%28").replace(")", "%29").replace(" ", "%20")
    return f"[{escape(option.item.name)}]({url})"


def _price(option: Checked, result: TripResult) -> str:
    item = option.item
    if item.price_basis == PriceBasis.FREE:
        return "free"
    if option.price_ngn is None:
        return "price not listed"
    if isinstance(item, Hotel):
        cost = budget.stay_cost(option, result.trip)
        if cost is None:
            return "price unclear"
        nightly = cost / (result.trip.nights * result.trip.rooms)
        return f"{naira(nightly)} per room per night, {naira(cost)} for the stay"
    return f"{naira(option.price_ngn)} per person"


def entry(option: Checked, result: TripResult) -> str:
    item = option.item
    bits = [f"**{_link(option)}**"]
    if isinstance(item, Event):
        when = f"{item.start_date:%a %d %b}"
        if item.end_date and item.end_date != item.start_date:
            when += f" to {item.end_date:%a %d %b}"
        bits.append(when)
        if item.venue:
            bits.append(escape(item.venue))
    elif item.area:
        bits.append(escape(item.area))
    if isinstance(item, Hotel) and item.rating:
        bits.append(f"rated {item.rating:g}/10")
    if isinstance(item, Restaurant) and item.cuisine:
        bits.append(escape(item.cuisine))
    if isinstance(item, Sight) and item.category != "other":
        bits.append(item.category)
    bits.append(_price(option, result))
    bits.append(f"via {escape(option.site)}")
    bits += [escape(flag) for flag in option.flags]
    line = "- " + " · ".join(bits)
    return f"{line}\n  {escape(item.description)}" if item.description else line


def _section(title: str, options: list[Checked], result: TripResult, none: str) -> list[str]:
    body = [entry(o, result) for o in options] or [none]
    return [f"## {title}", "", *body, ""]


def _everything(result: TripResult) -> list[Checked]:
    return [
        *result.fares, *result.hotels, *result.hotels_over, *result.hotels_unpriced,
        *result.restaurants, *result.sights, *result.events,
    ]


def travel(result: TripResult) -> list[str]:
    trip = result.trip
    if not needs_travel(trip):
        return []
    ways = "round trip" if trip.round_trip else "one way"
    (_, start), (_, end) = airport(trip.origin or ""), airport(trip.destination)
    out = [f"## Getting there: {start} to {end}, {ways}", ""]
    chosen = budget.pick_travel(result.travel, trip)
    labels = {"outbound": "going", "return": "coming back", "round_trip": "both ways"}
    for option in result.travel:
        mark = " (used in the budget)" if option is chosen else ""
        out.append(
            f"**{option.mode.title()}: {naira(option.per_person)} per person, "
            f"{naira(option.per_person * trip.adults)} for {trip.adults}**{mark}"
        )
        out.append("")
        for fare in option.fares:
            bits = [_link(fare), labels[fare.item.direction]]
            bits.append(naira(budget.fare_each(fare, trip) or 0))
            if fare.item.fare_date:
                bits.append(f"{fare.item.fare_date:%a %d %b}")
            elif fare.item.mode == "flight":
                bits.append("'from' price, not for your date")
            if fare.item.times:
                bits.append(escape(fare.item.times))
            bits += [f"via {escape(fare.site)}", *(escape(f) for f in fare.flags)]
            out.append("- " + " · ".join(bits))
            if fare.item.description:
                out.append(f"  {escape(fare.item.description)}")
        out.append("")
    used = {f.id for o in result.travel for f in o.fares}
    others = [f for f in result.fares if f.id not in used and budget.fare_each(f, trip)]
    if others:
        out.append("Other fares seen, per person:")
        out.append("")
        for fare in sorted(others, key=lambda f: budget.fare_each(f, trip) or 0)[:8]:
            when = f"{fare.item.fare_date:%d %b}" if fare.item.fare_date else "undated"
            out.append(
                f"- {_link(fare)} · {labels[fare.item.direction]} · "
                f"{naira(budget.fare_each(fare, trip) or 0)} · {when} · via {escape(fare.site)}"
            )
        out.append("")
    if not result.travel:
        out += ["No complete fare could be confirmed.", ""]
    return out


def day_by_day(result: TripResult) -> list[str]:
    options = {o.id: o for o in result.restaurants + result.sights + result.events}
    out = []
    for day in result.plan.days:
        out += [f"### {day.day:%A %d %B}", ""]
        for stop in day.stops:
            note = f": {escape(stop.note)}" if stop.note else ""
            out.append(f"- {stop.time_of_day.title()}, {_link(options[stop.item_id])}{note}")
        out.append("")
    return out


def before_you_book(result: TripResult) -> list[str]:
    out = [
        "- Prices were read from the linked pages and can change. Confirm availability with the hotel or organiser.",
        "- Check current travel and security advice for the area and for any road trip.",
    ]
    out += [f"- {escape(note)}" for note in result.notes]
    if any("converted from" in f for c in _everything(result) for f in c.flags):
        used = ", ".join(f"1 {c} = {naira(r)}" for c, r in result.rates.items())
        out.append(f"- Foreign prices were converted at {used}. {CREDIT}.")
    if result.problems:
        out.append(f"- Incomplete research: {escape('; '.join(result.problems))}")
    return out


def render(result: TripResult) -> str:
    trip = result.trip
    place, _ = resolve(trip.destination)
    out = [
        f"# {place}: {trip.check_in:%d %b} to {trip.check_out:%d %b %Y}",
        "",
        f"{trip.adults} adults, {trip.rooms} room(s), {trip.nights} nights. Budget {naira(trip.budget_ngn)}.",
        "",
    ]
    if result.plan.summary:
        out += [escape(result.plan.summary), ""]

    if result.costs:
        costs = result.costs
        out += ["## Budget", "", "| | Amount | Based on |", "|---|---:|---|"]
        out += [f"| {l.label} | {naira(l.amount)} | {escape(l.basis)} |" for l in costs.lines]
        out += [f"| **Total** | **{naira(costs.total)}** | |", ""]
        verdict = (
            f"That leaves {naira(costs.left)}."
            if costs.left >= 0
            else f"**That is {naira(-costs.left)} over budget.**"
        )
        if not any(line.label == "Getting there" for line in costs.lines):
            verdict += f" Travel to and from {place} is not included."
        elif not trip.round_trip:
            verdict += " The fare is one way only."
        out += [verdict, ""]

    out += travel(result)

    cap = naira(budget.nightly_cap(trip))
    out += _section(
        f"Hotels within budget (up to {cap} per room per night)", result.hotels, result,
        "None of the hotels with a confirmed price fit the limit.",
    )
    if result.hotels_over:
        out += _section("Hotels over budget", result.hotels_over[:3], result, "")
    if result.hotels_unpriced:
        out += _section("Hotels to ask about", result.hotels_unpriced[:4], result, "")

    if days := day_by_day(result):
        out += ["## Day by day", "", *days]

    out += _section("Restaurants", result.restaurants, result, "Nothing confirmed.")
    out += _section("Sights and chill spots", result.sights, result, "Nothing confirmed.")
    out += _section("Events during your stay", result.events, result, "None confirmed for these dates.")

    out += ["## Before you book", "", *before_you_book(result)]
    if result.dropped:
        out += ["", "<details><summary>Removed because the source page did not support them</summary>", ""]
        out += [f"- {escape(d)}" for d in result.dropped]
        out += ["", "</details>"]
    return "\n".join(out) + "\n"


def stem(result: TripResult) -> str:
    """File name for a trip, without the extension."""
    place, _ = resolve(result.trip.destination)
    return f"{place.lower().replace(' ', '-')}-{result.trip.check_in}"


def save(result: TripResult, folder: Path) -> Path:
    """Write the plan as Markdown and JSON. Returns the Markdown file."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{stem(result)}.md"
    path.write_text(render(result), encoding="utf-8")
    path.with_suffix(".json").write_text(result.model_dump_json(indent=2), encoding="utf-8")
    return path
