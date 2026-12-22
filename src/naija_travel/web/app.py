"""The Streamlit page: trip form, live progress, results. Start it with `naija-travel-web`."""

from __future__ import annotations

import os
from datetime import date, timedelta
from pathlib import Path

import streamlit as st
from dotenv import find_dotenv, load_dotenv
from pydantic import ValidationError

# Before the imports below, because CrewAI reads the environment on import.
load_dotenv(find_dotenv(usecwd=True))
os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")

from naija_travel import budget, report  # noqa: E402
from naija_travel.cli import missing_setup  # noqa: E402
from naija_travel.config import Settings, build_llm  # noqa: E402
from naija_travel.flow import TripResult, run  # noqa: E402
from naija_travel.models import TripRequest  # noqa: E402
from naija_travel.nigeria import CITIES, STATES, airport, needs_travel, resolve  # noqa: E402
from naija_travel.report import naira  # noqa: E402
from naija_travel.verify import Checked  # noqa: E402
from naija_travel.web.jobs import Desk, Job  # noqa: E402

PLACES = sorted(c.title() for c in CITIES) + [f"{s} State" for s in STATES if s != "FCT"]
INTERESTS = ["beach", "nature", "culture", "nightlife", "afrobeats", "art", "food", "family"]
TRAVEL = {"cheapest": "Cheapest", "flight": "Flight", "bus": "Bus"}


@st.cache_resource
def desk() -> Desk:
    return Desk()


def show(markdown: str) -> None:
    """Text from web pages, already escaped by `report`. Streamlit also reads $...$ as maths."""
    st.markdown(markdown.replace("$", r"\$"))


# ------------------------------------------------------------------------ Form


def trip_form() -> TripRequest | None:
    """The form in the sidebar. Returns the trip, or None while something is wrong with it."""
    today = date.today()
    destination = st.selectbox("Where to?", PLACES, index=PLACES.index("Lagos"), key="destination")
    origin = st.selectbox(
        "Travelling from", PLACES, index=None, key="origin", accept_new_options=True,
        placeholder="Leave empty to skip fares",
        help="A place in Nigeria, or type an airport code such as LHR.",
    )
    if origin:
        travel_mode = st.segmented_control(
            "Travel by", list(TRAVEL), format_func=TRAVEL.get, default="cheapest", key="travel_mode"
        )
        round_trip = st.toggle("Round trip", value=True, key="round_trip")
    else:
        travel_mode, round_trip = "cheapest", True

    left, right = st.columns(2)
    check_in = left.date_input("Check-in", today + timedelta(days=14), min_value=today, key="check_in")
    check_out = right.date_input("Check-out", today + timedelta(days=17), min_value=today, key="check_out")
    budget_ngn = st.number_input(
        "Total budget (₦)", min_value=10_000, value=900_000, step=50_000, key="budget",
        help="For everyone and the whole trip, including fares.",
    )
    left, right = st.columns(2)
    adults = left.number_input("Adults", 1, 20, 2, key="adults")
    rooms = right.number_input("Rooms", 1, 10, 1, key="rooms")
    interests = st.multiselect("Interests", INTERESTS, accept_new_options=True, key="interests")
    area = st.text_input("Preferred area", placeholder="e.g. Victoria Island", key="area")
    with st.expander("Exchange rate"):
        usd_rate = st.number_input(
            "Naira per US dollar", min_value=1.0, value=None, key="usd_rate",
            placeholder="Today's published rate",
        )

    try:
        if origin:
            airport(origin)  # rejects an unknown place before any work is done
        return TripRequest(
            destination=destination, origin=origin or None, round_trip=round_trip,
            travel_mode=travel_mode or "cheapest", check_in=check_in, check_out=check_out,
            budget_ngn=budget_ngn, adults=adults, rooms=rooms, area=area.strip() or None,
            interests=interests, usd_rate=usd_rate,
        )
    except ValidationError as exc:
        for error in exc.errors():
            message = error["msg"].removeprefix("Value error, ")
            st.error(message[:1].upper() + message[1:])
    except ValueError as exc:
        st.error(str(exc))
    return None


def start(trip: TripRequest) -> None:
    def work(say) -> TripResult:
        settings = Settings()
        result = run(trip, settings, build_llm(settings), say=say)
        if not result.empty:
            try:
                path = report.save(result, Path("trips"))
                say(f"Saved {path}")
            except OSError as exc:  # the result is still worth showing
                say(f"Could not save the plan: {exc}")
        return result

    if not desk().start(trip, work):
        st.toast("A trip is already being researched.")


def sidebar() -> None:
    with st.sidebar:
        st.header("Your trip")
        trip = trip_form()
        problems = missing_setup()
        for problem in problems:
            st.error(problem)
        if trip:
            limits = (
                f"Up to **{naira(budget.nightly_cap(trip))}** per room per night and about "
                f"**{naira(budget.meal_cap(trip))}** per person per meal"
            )
            st.caption(limits + (", before fares." if needs_travel(trip) else "."))
        job = desk().job
        busy = bool(job and job.running)
        if st.button(
            "Researching..." if busy else "Plan my trip", type="primary", width="stretch",
            disabled=busy or trip is None or bool(problems), key="go",
        ):
            start(trip)
            st.rerun()


# -------------------------------------------------------------------- Progress


def log(job: Job) -> None:
    st.code("\n".join(list(job.lines)) or "Starting...", language=None)


@st.fragment(run_every=1)
def progress(job: Job) -> None:
    if not job.running:
        st.rerun()  # the whole page, to show the results
    place, _ = resolve(job.trip.destination)
    minutes, seconds = divmod(job.seconds, 60)
    with st.status(f"Researching {place} · {minutes}:{seconds:02}", expanded=True):
        log(job)
    st.caption("The agents are reading live websites, so this takes a while. You can reload this page.")


# --------------------------------------------------------------------- Results


def cards(options: list[Checked], result: TripResult, none: str) -> None:
    if not options:
        st.info(none)
    for option in options:
        with st.container(border=True):
            # The report's own wording, without its list bullet.
            show(report.entry(option, result).removeprefix("- ").replace("\n  ", "\n\n"))


def overview(result: TripResult) -> None:
    if result.plan.summary:
        show(report.escape(result.plan.summary))
    costs = result.costs
    if not costs:
        st.info("The trip could not be costed.")
        return
    total, limit, left = st.columns(3)
    total.metric("Estimated total", naira(costs.total))
    limit.metric("Your budget", naira(costs.budget))
    left.metric("Left over" if costs.left >= 0 else "Over budget", naira(abs(costs.left)))
    if costs.left < 0:
        st.warning("This plan costs more than your budget.")
    st.dataframe(
        [{"Item": l.label, "Amount": naira(l.amount), "Based on": l.basis} for l in costs.lines],
        hide_index=True, width="stretch",
    )
    if not any(line.label == "Getting there" for line in costs.lines):
        st.caption("Travel to and from your destination is not included.")
    elif not result.trip.round_trip:
        st.caption("The fare is one way only.")


def day_by_day(result: TripResult) -> None:
    lines = report.day_by_day(result)
    if lines:
        show("\n".join(lines))
    else:
        st.info("There is no day-by-day plan for this trip.")


def hotels(result: TripResult) -> None:
    st.caption(f"The limit was {naira(budget.nightly_cap(result.trip))} per room per night.")
    cards(result.hotels, result, "None of the hotels with a confirmed price fit the limit.")
    if result.hotels_over:
        st.subheader("Over budget")
        cards(result.hotels_over, result, "")
    if result.hotels_unpriced:
        st.subheader("Hotels to ask about")
        cards(result.hotels_unpriced, result, "")


def sights_and_events(result: TripResult) -> None:
    st.subheader("Sights and chill spots")
    cards(result.sights, result, "Nothing confirmed.")
    st.subheader("Events during your stay")
    cards(result.events, result, "None confirmed for these dates.")


def results(job: Job, result: TripResult) -> None:
    trip = result.trip
    place, _ = resolve(trip.destination)
    st.header(f"{place}: {trip.check_in:%d %b} to {trip.check_out:%d %b %Y}")
    st.caption(f"{trip.adults} adults, {trip.rooms} room(s), {trip.nights} nights")
    if result.problems:
        st.warning("Some research failed, so this plan is incomplete. See the Notes tab.")

    tabs = {"Overview": overview, "Day by day": day_by_day}
    if needs_travel(trip):
        tabs["Getting there"] = lambda r: show("\n".join(report.travel(r)))
    tabs |= {
        "Hotels": hotels,
        "Restaurants": lambda r: cards(r.restaurants, r, "Nothing confirmed."),
        "Sights and events": sights_and_events,
        "Notes": lambda r: notes(job, r),
    }
    for tab, draw in zip(st.tabs(list(tabs)), tabs.values()):
        with tab:
            draw(result)

    stem = report.stem(result)
    left, right, _ = st.columns([1, 1, 2])
    left.download_button(
        "Download plan", report.render(result), f"{stem}.md", "text/markdown", width="stretch",
        on_click="ignore",
    )
    right.download_button(
        "Download data", result.model_dump_json(indent=2), f"{stem}.json", "application/json",
        width="stretch", on_click="ignore",
    )


def notes(job: Job, result: TripResult) -> None:
    show("\n".join(report.before_you_book(result)))
    if result.dropped:
        with st.expander(f"Removed because the source page did not support them ({len(result.dropped)})"):
            show("\n".join(f"- {report.escape(d)}" for d in result.dropped))
    with st.expander("Research log"):
        log(job)


def failure(job: Job) -> None:
    st.error("Nothing could be confirmed, so there is no plan." if job.result else "The research stopped.")
    details = [job.error] if job.error else job.result.problems + job.result.dropped
    if details:
        show("\n".join(f"- {report.escape(d)}" for d in details))
    log(job)


# ------------------------------------------------------------------------ Page

st.set_page_config(page_title="Naija Travel", page_icon=":material/travel_explore:", layout="wide")
st.title("Naija Travel")
sidebar()
current = desk().job
if current is None:
    st.write(
        "Fill in your trip and press **Plan my trip**. Agents check fares, hotels, restaurants, sights "
        "and events on live websites, and you get a costed plan with a link for every item."
    )
    st.caption("It only reads pages. It cannot sign in, book or pay.")
elif current.running:
    progress(current)
elif current.result and not current.result.empty:
    results(current, current.result)
else:
    failure(current)
