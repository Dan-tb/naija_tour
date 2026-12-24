"""The pipeline as a CrewAI Flow: fares -> research (parallel) -> verify -> plan -> cost."""

from __future__ import annotations

import asyncio
from datetime import date
from collections.abc import Callable

from crewai.flow.flow import Flow, listen, start
from pydantic import BaseModel, Field

from . import budget, gigm
from .browser import BrowserSession
from .config import Settings
from .crew import BRIEFS, fares_crew, planner_crew, research_crew
from .models import Event, Fare, Finding, Itinerary, Sight, TripRequest
from .money import naira_rates
from .nigeria import airport, main_city, needs_travel
from .verify import Checked, check


class TripResult(BaseModel):
    trip: TripRequest
    hotels: list[Checked] = Field(default_factory=list)  # within budget, best first
    hotels_over: list[Checked] = Field(default_factory=list)
    hotels_unpriced: list[Checked] = Field(default_factory=list)
    restaurants: list[Checked] = Field(default_factory=list)
    sights: list[Checked] = Field(default_factory=list)
    events: list[Checked] = Field(default_factory=list)
    fares: list[Checked] = Field(default_factory=list)
    travel: list[budget.TravelOption] = Field(default_factory=list)  # best per mode, cheapest first
    rates: dict[str, float] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)
    plan: Itinerary = Field(default_factory=Itinerary)
    costs: budget.Budget | None = None
    dropped: list[str] = Field(default_factory=list)
    problems: list[str] = Field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not any(
            [self.hotels, self.hotels_over, self.hotels_unpriced, self.restaurants, self.sights, self.events,
             self.fares]
        )


def _bus(fare: Fare, wanted: date, number: int) -> Checked:
    """GIGM fares are read by our own code, so there is no agent claim to check."""
    flags = []
    if fare.fare_date != wanted:
        shown = f"{fare.fare_date:%d %b}" if fare.fare_date else "an unknown date"
        flags.append(f"fare shown for {shown}, not {wanted:%d %b}")
    return Checked(id=f"B{number}", item=fare, price_ngn=fare.price, flags=flags)


def clean_plan(plan: Itinerary, options: list[Checked], trip: TripRequest) -> Itinerary:
    """Remove stops the planner made up, misdated or repeated."""
    by_id = {o.id: o for o in options}
    used: set[str] = set()
    days = []
    for day in sorted(plan.days, key=lambda d: d.day):
        if not trip.check_in <= day.day <= trip.check_out:
            continue
        stops = []
        for stop in day.stops:
            option = by_id.get(stop.item_id)
            if option is None:
                continue
            if isinstance(option.item, Event):
                last = option.item.end_date or option.item.start_date
                if not option.item.start_date <= day.day <= last:
                    continue
            if isinstance(option.item, (Event, Sight)):
                if stop.item_id in used:
                    continue
                used.add(stop.item_id)
            stops.append(stop)
        if stops:
            days.append(day.model_copy(update={"stops": stops}))
    return plan.model_copy(update={"days": days})


def build_flow(
    trip: TripRequest, settings: Settings, llm, say: Callable[[str], None] = lambda _: None,
    rates: Callable[[], dict[str, float]] = naira_rates,
) -> Flow:
    result = TripResult(trip=trip)
    found: dict[str, tuple[list[Finding], BrowserSession]] = {}

    def failed(what: str, exc: Exception) -> None:
        message = " ".join(str(exc).split())[:300]
        result.problems.append(f"{what}: {type(exc).__name__}: {message}")
        say(f"  {what}: failed")

    def bus_fares(browser: BrowserSession) -> list[Checked]:
        here, there = main_city(trip.origin or ""), main_city(trip.destination)
        legs = [(here, there, trip.check_in, "outbound")]
        if trip.round_trip:
            legs.append((there, here, trip.check_out, "return"))
        fares: list[Checked] = []
        for start_, end, day, direction in legs:
            for fare in gigm.lookup(browser, start_, end, day, direction):
                fares.append(_bus(fare, day, len(fares) + 1))
        return fares

    def find_fares() -> None:
        say("Checking fares...")
        abroad = airport(trip.origin or "")[1] == airport(trip.origin or "")[0]
        try:
            with BrowserSession(settings) as browser:
                if trip.travel_mode != "flight" and not abroad:
                    try:
                        result.fares += bus_fares(browser)
                        say(f"  GIGM: {len(result.fares)} fares")
                    except LookupError as exc:
                        result.notes.append(f"{exc}.")
                    except Exception as exc:  # flights are still worth checking
                        failed("GIGM", exc)
                if trip.travel_mode != "bus":
                    output = fares_crew(trip, browser, settings, llm).kickoff()
                    if output.pydantic is None:
                        raise ValueError("the agent did not return a usable list")
                    checked, dropped = check(
                        "flights", output.pydantic.items, browser.pages, browser.links, trip,
                        browser.leads, result.rates,
                    )
                    result.fares += checked
                    result.dropped += dropped
                    say(f"  flights: {len(checked)} fares")
        except Exception as exc:
            failed("flights", exc)
        result.travel = budget.travel_options(result.fares, trip)

    def research_one(kind: str) -> None:
        say(f"Researching {kind}...")
        try:
            with BrowserSession(settings) as browser:
                output = research_crew(kind, trip, browser, settings, llm).kickoff()
                if output.pydantic is None:
                    raise ValueError("the agent did not return a usable list")
                found[kind] = (output.pydantic.items, browser)
                say(f"  {kind}: {len(output.pydantic.items)} found on {len(browser.pages)} pages")
        except Exception as exc:  # one failed researcher must not lose the other three
            failed(kind, exc)

    class TripFlow(Flow):
        @start()
        async def fares(self) -> None:
            """First, because what travel costs decides what is left for the hotel."""
            result.rates = await asyncio.to_thread(rates)
            if trip.usd_rate:
                result.rates["USD"] = trip.usd_rate
            if not needs_travel(trip):
                return
            await asyncio.to_thread(find_fares)
            chosen = budget.pick_travel(result.travel, trip)
            if chosen:
                trip.travel_cost = chosen.per_person * trip.adults
                say(f"  about ₦{budget.nightly_cap(trip):,.0f} per room per night after fares")
            else:
                result.notes.append("No fare could be confirmed, so travel is not in the budget.")

        @listen(fares)
        async def research(self) -> None:
            gate = asyncio.Semaphore(settings.max_parallel)

            async def limited(kind: str) -> None:
                async with gate:
                    await asyncio.to_thread(research_one, kind)

            await asyncio.gather(*(limited(kind) for kind in BRIEFS))

        @listen(research)
        def verify(self) -> None:
            checked: dict[str, list[Checked]] = {}
            for kind in BRIEFS:
                checked[kind] = []
                if kind in found:
                    items, seen = found[kind]
                    checked[kind], dropped = check(
                        kind, items, seen.pages, seen.links, trip, seen.leads, result.rates
                    )
                    result.dropped += dropped
            result.hotels, result.hotels_over, result.hotels_unpriced = budget.rank_hotels(
                budget.merge_hotels(checked["hotels"], trip), trip
            )
            result.restaurants = checked["restaurants"]
            result.sights = checked["sights"]
            result.events = sorted(checked["events"], key=lambda e: e.item.start_date)
            say(f"Checked against source pages: {len(result.dropped)} dropped")

        @listen(verify)
        async def plan(self) -> None:
            options = result.restaurants + result.sights + result.events
            best = (result.hotels or result.hotels_over or [None])[0]
            if options:
                say("Planning your days...")
                try:
                    crew = planner_crew(trip, best, options, llm)
                    output = await asyncio.to_thread(crew.kickoff)
                    if output.pydantic is None:
                        raise ValueError("the planner did not return a usable plan")
                    result.plan = clean_plan(output.pydantic, options, trip)
                except Exception as exc:
                    result.problems.append(f"planner: {type(exc).__name__}: {str(exc)[:300]}")
            result.costs = budget.summarise(
                trip, result.hotels or result.hotels_over, result.restaurants,
                result.sights + result.events, result.plan, budget.pick_travel(result.travel, trip),
            )

    # A trace needs these events to show the steps and nest each crew under its own. They also
    # make CrewAI print panels, so they stay off otherwise.
    flow = TripFlow(suppress_flow_events=not settings.tracing)
    flow.__dict__["trip_result"] = result
    return flow


def run(
    trip: TripRequest, settings: Settings, llm, say=lambda _: None, rates=naira_rates
) -> TripResult:
    trip = trip.model_copy()  # the fares step fills in travel_cost
    flow = build_flow(trip, settings, llm, say, rates)
    flow.kickoff()
    return flow.__dict__["trip_result"]
