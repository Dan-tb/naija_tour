from datetime import date

import pytest

from naija_travel import budget
from naija_travel import search as search_module
from naija_travel.browser import BrowserError, BrowserSession, check_url, compact
from naija_travel.config import Settings
from naija_travel.flow import clean_plan
from naija_travel.models import Event, Fare, Hotel, Itinerary, PriceBasis, Restaurant, SightList, TripRequest
from naija_travel.nigeria import CITIES, airport, flight_pages, needs_travel, resolve, start_pages
from naija_travel.search import SocialSearch
from naija_travel.verify import Checked, check

TRIP = TripRequest(
    destination="Lagos", check_in=date(2027, 1, 15), check_out=date(2027, 1, 18),
    budget_ngn=1_200_000, adults=2,
)
SRC = "https://hotels.example/lagos"
PAGE = {"hotels.example/lagos": "Eko Test Hotel\nNGN 95,000\n" + "filler " * 400 + "\nPalm Test Inn\n₦150,000"}


def hotel(**kw):
    base = dict(name="Eko Test Hotel", source_url=SRC, price=95_000, currency="NGN",
                price_basis=PriceBasis.PER_ROOM_NIGHT)
    return Hotel(**{**base, **kw})


def verify(*items, kind="hotels", pages=PAGE, links=frozenset(), trip=TRIP):
    return check(kind, list(items), pages, set(links), trip)


def test_supported_hotel_is_kept():
    kept, dropped = verify(hotel(source_url=SRC + "/?utm=1"))
    assert kept[0].price_ngn == 95_000 and not dropped


@pytest.mark.parametrize("bad", [
    {"source_url": "https://never-opened.example/"}, {"name": "Invented Palace"}])
def test_unsupported_hotel_is_dropped(bad):
    assert verify(hotel(**bad))[0] == []


@pytest.mark.parametrize("price", [80_000, 150_000])  # invented; belongs to the other hotel
def test_wrong_price_is_removed(price):
    kept, _ = verify(hotel(price=price))
    assert kept[0].price_ngn is None and "price not confirmed" in kept[0].flags


def test_neighbouring_price_is_not_borrowed():
    pages = {"hotels.example/lagos": "Eko Test Hotel sold out Palm Test Inn NGN 70,000"}
    kept, _ = verify(hotel(price=70_000), hotel(name="Palm Test Inn", price=70_000), pages=pages)
    assert [k.price_ngn for k in kept] == [None, 70_000]


def test_unseen_link_is_removed():
    assert verify(hotel(link="https://evil.example/x"))[0][0].item.link is None
    ok = verify(hotel(link="https://hotels.example/eko?a=1"), links={"hotels.example/eko"})[0][0]
    assert ok.url.endswith("eko?a=1")


def test_usd_is_converted_only_with_a_rate():
    pages = {"hotels.example/lagos": "Eko Test Hotel US$60"}
    usd = hotel(price=60, currency="USD")
    assert verify(usd, pages=pages)[0][0].price_ngn is None
    rated = TRIP.model_copy(update={"usd_rate": 1500})
    assert verify(usd, pages=pages, trip=rated)[0][0].price_ngn == 90_000


def test_event_dates():
    pages = {"e.example": "Beach Jam Sat, 16 Jan, 2027 Old Party January 9 2027"}
    jam = Event(name="Beach Jam", source_url="https://e.example", start_date=date(2027, 1, 16))
    assert len(verify(jam, kind="events", pages=pages)[0]) == 1
    moved = jam.model_copy(update={"start_date": date(2027, 1, 17)})
    old = Event(name="Old Party", source_url="https://e.example", start_date=date(2027, 1, 9))
    kept, dropped = verify(moved, old, kind="events", pages=pages)
    assert not kept and len(dropped) == 2


def test_stay_total_and_nightly_price_are_not_confused():
    pages = {"hotels.example/lagos": "Eko Test Hotel per night NGN 100,000 NGN 330,000 3 nights"}
    nightly = verify(hotel(price=100_000), pages=pages)[0][0]
    total = verify(hotel(price=330_000, price_basis="total_stay"), pages=pages)[0][0]
    assert budget.stay_cost(nightly, TRIP) == 300_000
    assert budget.stay_cost(total, TRIP) == 330_000
    two = TRIP.model_copy(update={"rooms": 2})
    assert budget.stay_cost(nightly, two) == 600_000 and budget.stay_cost(total, two) == 330_000


def test_hotels_split_at_the_cap():
    assert budget.nightly_cap(TRIP) == 200_000
    pages = {"hotels.example/lagos": "A Inn 200,000 B Inn 90,000 C Inn 200,001 D Inn"}
    kept, _ = verify(
        hotel(name="A Inn", price=200_000, rating=9), hotel(name="B Inn", price=90_000, rating=7),
        hotel(name="C Inn", price=200_001), hotel(name="D Inn", price=None), pages=pages)
    within, over, unpriced = budget.rank_hotels(kept, TRIP)
    assert [[h.item.name for h in g] for g in (within, over, unpriced)] == [
        ["A Inn", "B Inn"], ["C Inn"], ["D Inn"]]


def test_costs_add_up():
    pages = {**PAGE, "r.example": "Buka One NGN 5,000"}
    hotels, _ = verify(hotel())
    food, _ = verify(Restaurant(name="Buka One", source_url="https://r.example", price=5_000,
                                currency="NGN", price_basis="per_person"), kind="restaurants", pages=pages)
    costs = budget.summarise(TRIP, hotels, food, [], Itinerary())
    assert [l.amount for l in costs.lines] == [285_000, 5_000 * 2 * 4 * 2, 0, 120_000]
    assert costs.left == 1_200_000 - 485_000


def test_planner_cannot_invent_or_misdate_stops():
    pages = {"e.example": "Beach Jam 16 Jan 2027"}
    events, _ = verify(Event(name="Beach Jam", source_url="https://e.example",
                             start_date=date(2027, 1, 16)), kind="events", pages=pages)
    stop = {"time_of_day": "evening", "item_id": "E1"}
    plan = Itinerary.model_validate({"days": [
        {"day": "2027-01-15", "stops": [stop]},
        {"day": "2027-01-16", "stops": [stop, stop, {**stop, "item_id": "S9"}]},
        {"day": "2027-02-01", "stops": [stop]}]})
    days = clean_plan(plan, events, TRIP).days
    assert [(d.day.day, len(d.stops)) for d in days] == [(16, 1)]


@pytest.mark.parametrize("url", ["file:///etc/passwd", "http://localhost:3000", "http://127.0.0.1",
                                 "http://169.254.169.254/latest", "https://u:p@example.com"])
def test_private_urls_are_refused(url):
    with pytest.raises(BrowserError):
        check_url(url)


def test_destinations():
    assert resolve("calabar") == ("Calabar", "Cross River")
    assert resolve("Cross River State")[1] == "Cross River"
    assert resolve("FCT") == ("Abuja", "FCT")
    with pytest.raises(ValueError):
        resolve("Accra")
    assert start_pages(TRIP)["hotels"][1] == "https://hotels.ng/hotels-in-lagos"


def test_compact_keeps_content_and_drops_filters():
    raw = '''- Page URL: https://x.example/
- generic [ref=e1]:
  - checkbox "Free Wifi: 644 properties" [ref=e2]
  - heading "Eko Test Hotel" [level=3] [ref=e3]:
    - link "Eko Test Hotel" [ref=e4] [cursor=pointer]:
      - /url: /hotel/eko?sid=1
  - 'button "Prices: NGN" [ref=e5]'
  - generic [ref=e6]: "NGN 95,000"
  - text: Lekki'''
    text, links = compact(raw, "https://x.example/")
    assert text.splitlines() == [
        "# Eko Test Hotel", "[link e4] Eko Test Hotel -> https://x.example/hotel/eko?sid=1",
        "[button e5] Prices: NGN", "NGN 95,000", "Lekki"]
    assert links == ["https://x.example/hotel/eko?sid=1"]


def test_date_far_from_the_name_is_flagged():
    pages = {"e.example": "Beach Jam " + "filler " * 200 + " Other Show 16 Jan 2027"}
    jam = Event(name="Beach Jam", source_url="https://e.example", start_date=date(2027, 1, 16))
    assert verify(jam, kind="events", pages=pages)[0][0].flags == ["double-check the date"]


def test_state_starts_from_its_main_city():
    pages = start_pages(TRIP.model_copy(update={"destination": "Cross River"}))
    assert "ss=Calabar" in pages["hotels"][0]
    assert pages["hotels"][1] == "https://hotels.ng/hotels-in-crossriver"
    assert pages["events"][0].endswith("/calabar") and any(p.endswith("/calabar") for p in pages["sights"])


def test_one_malformed_item_does_not_lose_the_list():
    sights = SightList.model_validate({"items": [
        {"name": "A", "source_url": "https://a.example", "category": "Beach", "currency": "ngn",
         "price_basis": "Per Person"},
        {"name": "B", "source_url": "https://a.example", "category": "waterfall", "price_basis": "?"},
        {"category": "beach"}]}).items
    assert [(s.name, s.category, s.price_basis) for s in sights] == [
        ("A", "beach", PriceBasis.PER_PERSON), ("B", "other", None)]
    assert sights[0].currency == "NGN"


# --- fares, sources and currencies

AIR = "https://flights.example/los-abv"


def fare(**kw):
    base = dict(name="Air Peace", mode="flight", direction="round_trip", source_url=AIR, price=158,
                currency="USD", price_basis="per_person", fare_date=date(2027, 1, 15))
    return Fare(**{**base, **kw})


def fares(*items, page="", trip=None):
    trip = trip or TRIP
    pages = {"flights.example/los-abv": page or "Air Peace Jan 15 $158 $316 total"}
    return check("flights", list(items), pages, set(), trip, rates={"USD": 1_400})[0]


def bus(price, direction, day):
    return Checked(id="B1", price_ngn=price, item=Fare(
        name="GIGM Hiace", mode="bus", direction=direction, source_url="https://gigm.com/x",
        price=price, currency="NGN", price_basis="per_person", fare_date=day))


def test_party_price_and_per_person_price_agree():
    each, party = fares(fare())[0], fares(fare(price=316, price_basis="total_party"))[0]
    assert budget.fare_each(each, TRIP) == 221_200
    assert budget.fare_each(party, TRIP) == 221_200


def test_round_trip_needs_both_legs_and_one_way_needs_one():
    out = bus(50_000, "outbound", TRIP.check_in)
    assert budget.travel_options([out], TRIP) == []
    one_way = TRIP.model_copy(update={"round_trip": False})
    assert budget.travel_options([out], one_way)[0].per_person == 50_000
    back = bus(45_000, "return", TRIP.check_out)
    options = budget.travel_options([out, back, *fares(fare())], TRIP)
    assert [(o.mode, o.per_person) for o in options] == [("bus", 95_000), ("flight", 221_200)]


def test_fare_for_the_right_date_beats_a_cheaper_undated_one():
    dated, vague = fares(fare(), fare(name="Ibom Air", price=100, fare_date=None),
                         page="Air Peace Jan 15 $158 Ibom Air from $100")
    option = budget.travel_options([vague, dated], TRIP)[0]
    assert option.fares[0].item.name == "Air Peace" and option.for_your_dates


def test_fares_lower_the_hotel_limit_and_the_mode_can_be_forced():
    options = budget.travel_options(
        [bus(50_000, "outbound", TRIP.check_in), bus(50_000, "return", TRIP.check_out), *fares(fare())], TRIP)
    assert budget.pick_travel(options, TRIP).mode == "bus"
    by_air = TRIP.model_copy(update={"travel_mode": "flight"})
    assert budget.pick_travel(options, by_air).mode == "flight"
    after = TRIP.model_copy(update={"travel_cost": 600_000})
    assert budget.nightly_cap(after) == budget.nightly_cap(TRIP) / 2


def test_unread_fare_date_is_not_claimed():
    assert fares(fare(fare_date=date(2027, 1, 16)))[0].item.fare_date is None


def test_same_hotel_on_two_sites_is_compared():
    pages = {**PAGE, "other.example/list": "Eko Test Hotel NGN 80,000"}
    kept, _ = verify(hotel(), hotel(source_url="https://other.example/list", price=80_000), pages=pages)
    merged = budget.merge_hotels(kept, TRIP)
    assert len(merged) == 1 and merged[0].price_ngn == 80_000
    assert "hotels.example asks ₦95,000 a night" in merged[0].flags


def test_social_price_is_flagged_and_never_ranked_as_a_quote():
    url = "https://www.instagram.com/p/abc/"
    kept, _ = check("hotels", [hotel(source_url=url)], {}, set(), TRIP,
                    leads={"instagram.com/p/abc": "Eko Test Hotel\nRooms now ₦95,000"})
    assert "from a social post, so confirm with them" in kept[0].flags
    within, over, ask = budget.rank_hotels(kept, TRIP)
    assert not within and not over and ask == kept


def test_airports_and_flight_links():
    assert airport("Lekki") == ("LOS", "Lagos") and airport("jos") == ("JOS", "Jos")
    assert airport("lhr") == ("LHR", "LHR") and airport("Cross River")[0] == "CBQ"
    assert all(airport(city) for city in CITIES)
    trip = TRIP.model_copy(update={"origin": "Ibadan"})
    booking, padi, _ = flight_pages(trip)
    assert "type=ROUNDTRIP" in booking and "return=2027-01-18" in booking
    assert padi.endswith("/ibadan-to-lagos/")
    one_way = flight_pages(trip.model_copy(update={"round_trip": False}))[0]
    assert "type=ONEWAY" in one_way and "return=" not in one_way
    assert not needs_travel(TRIP.model_copy(update={"origin": "Ikeja"}))


def test_social_search_keeps_previews_as_evidence(monkeypatch):
    def fake(query, key):
        site = query.rsplit("site:", 1)[1]
        if site == "x.com":
            raise RuntimeError("rate limited")
        return [{"title": "Buka One", "url": "https://www.instagram.com/p/1/?hl=en", "text": "Amala ₦3,500"},
                {"title": "Spam", "url": "https://spam.example/", "text": ""}]
    monkeypatch.setattr(search_module, "search", fake)
    browser = BrowserSession(Settings())
    assert "Amala" in SocialSearch(browser).run(query="amala lagos")
    assert list(browser.leads) == ["instagram.com/p/1"]
