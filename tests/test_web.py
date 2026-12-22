import threading
import time
from datetime import date, timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import naija_travel.cli
import naija_travel.flow
from naija_travel import budget
from naija_travel.config import Settings
from naija_travel.flow import TripResult
from naija_travel.models import Hotel, Itinerary, PlanDay, PlanStop, PriceBasis, Restaurant, TripRequest
from naija_travel.verify import Checked
from naija_travel.web.jobs import Desk

APP = str(Path(__file__).parents[1] / "src/naija_travel/web/app.py")


def sample(trip: TripRequest) -> TripResult:
    hotel = Checked(id="H1", price_ngn=95_000, item=Hotel(
        name="Eko [Test] Hotel", source_url="https://hotels.example/lagos", price=95_000,
        currency="NGN", price_basis=PriceBasis.PER_ROOM_NIGHT, description="From $50 to $60"))
    food = Checked(id="R1", item=Restaurant(name="Test Buka", source_url="https://food.example/buka"))
    plan = Itinerary(summary="Easy days", days=[
        PlanDay(day=trip.check_in, stops=[PlanStop(time_of_day="evening", item_id="R1")])])
    return TripResult(trip=trip, hotels=[hotel], restaurants=[food], plan=plan,
                      costs=budget.summarise(trip, [hotel], [food], [], plan))


def finish(desk: Desk) -> None:
    deadline = time.monotonic() + 10
    while desk.job.running:
        assert time.monotonic() < deadline, "the job did not finish"
        time.sleep(0.01)


@pytest.fixture
def page(monkeypatch, tmp_path):
    import streamlit as st

    monkeypatch.chdir(tmp_path)  # plans are saved here, not in the real trips folder
    monkeypatch.setenv("MODEL", "ollama/none")
    monkeypatch.setattr(naija_travel.cli, "missing_setup", lambda: [])
    st.cache_resource.clear()
    yield AppTest.from_file(APP, default_timeout=30)
    st.cache_resource.clear()


def fake_run(monkeypatch, work):
    monkeypatch.setattr(naija_travel.flow, "run", work)


def body(app) -> str:
    return "\n".join(m.value for m in app.markdown)


def test_progress_then_results(page, monkeypatch, tmp_path):
    said, release = threading.Event(), threading.Event()

    def run(trip, settings, llm, say):
        say("Researching hotels...")
        said.set()
        assert release.wait(10)
        return sample(trip)

    fake_run(monkeypatch, run)
    page.run()
    assert not page.exception
    page.button(key="go").click().run()
    try:
        assert said.wait(10)
        page.run()
        assert not page.exception
        assert page.button(key="go").disabled
        assert "Researching hotels..." in page.code[0].value
    finally:
        release.set()
    for _ in range(200):
        page.run()
        if page.tabs:
            break
        time.sleep(0.02)
    assert not page.exception
    assert [t.label for t in page.tabs] == [
        "Overview", "Day by day", "Hotels", "Restaurants", "Sights and events", "Notes"]
    text = body(page)
    assert r"Eko \[Test\] Hotel" in text and r"From \$50 to \$60" in text and "Test Buka" in text
    assert not page.button(key="go").disabled
    saved = list((tmp_path / "trips").iterdir())
    assert {p.suffix for p in saved} == {".md", ".json"}


def test_failure_is_shown(page, monkeypatch):
    def run(trip, settings, llm, say):
        raise RuntimeError("no model")

    fake_run(monkeypatch, run)
    page.run()
    page.button(key="go").click().run()
    for _ in range(200):
        if page.error:
            break
        time.sleep(0.02)
        page.run()
    assert "stopped" in page.error[0].value and "RuntimeError: no model" in body(page)


def test_form_rejects_a_bad_trip(page):
    page.run()
    page.date_input(key="check_out").set_value(date.today() + timedelta(days=14)).run()
    assert "Check-out must be after check-in" in page.error[0].value
    assert page.button(key="go").disabled


def test_only_one_trip_at_a_time():
    trip = TripRequest(destination="Lagos", check_in=date(2027, 1, 15), check_out=date(2027, 1, 18),
                       budget_ngn=900_000)
    desk, release = Desk(), threading.Event()

    def work(say):
        assert release.wait(10)
        return sample(trip)

    assert desk.start(trip, work)
    assert not desk.start(trip, work)
    release.set()
    finish(desk)
    assert desk.job.error is None and desk.job.result
    assert desk.start(trip, work)
    finish(desk)


def test_fares_get_their_own_tab(page, monkeypatch):
    fake_run(monkeypatch, lambda trip, settings, llm, say: sample(trip))
    page.run()
    page.selectbox(key="origin").set_value("Abuja").run()
    page.button(key="go").click().run()
    for _ in range(200):
        if page.tabs:
            break
        time.sleep(0.02)
        page.run()
    assert not page.exception
    assert "Getting there" in [t.label for t in page.tabs]
    assert "Getting there: Abuja to Lagos, round trip" in body(page)


def test_the_real_flow_runs_in_the_background(monkeypatch):
    """CrewAI starts its own event loop, which has to work outside the main thread."""
    def no_browser(settings):
        raise RuntimeError("no browser here")

    monkeypatch.setattr(naija_travel.flow, "BrowserSession", no_browser)
    trip = TripRequest(destination="Lagos", check_in=date(2027, 1, 15), check_out=date(2027, 1, 18),
                       budget_ngn=900_000)
    desk = Desk()
    desk.start(trip, lambda say: naija_travel.flow.run(trip, Settings(), None, say, rates=dict))
    finish(desk)
    assert desk.job.error is None
    assert len(desk.job.result.problems) == 4 and "  hotels: failed" in desk.job.lines
