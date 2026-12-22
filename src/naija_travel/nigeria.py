"""Nigerian destinations and the pages each researcher starts from."""

from __future__ import annotations

from urllib.parse import quote_plus, urlencode

from .models import TripRequest

# city -> state. The first city listed for a state is where a state-wide search starts.
CITIES = {
    "lagos": "Lagos", "ikeja": "Lagos", "lekki": "Lagos", "badagry": "Lagos", "epe": "Lagos",
    "abuja": "FCT", "port harcourt": "Rivers", "ibadan": "Oyo", "ogbomoso": "Oyo",
    "calabar": "Cross River", "obudu": "Cross River", "uyo": "Akwa Ibom", "eket": "Akwa Ibom",
    "enugu": "Enugu", "nsukka": "Enugu", "benin city": "Edo", "auchi": "Edo", "jos": "Plateau",
    "kano": "Kano", "kaduna": "Kaduna", "zaria": "Kaduna", "abeokuta": "Ogun", "ijebu ode": "Ogun",
    "ile-ife": "Osun", "osogbo": "Osun", "akure": "Ondo", "idanre": "Ondo", "ado-ekiti": "Ekiti",
    "ikogosi": "Ekiti", "ilorin": "Kwara", "lokoja": "Kogi", "minna": "Niger", "asaba": "Delta",
    "warri": "Delta", "owerri": "Imo", "awka": "Anambra", "onitsha": "Anambra", "aba": "Abia",
    "umuahia": "Abia", "yenagoa": "Bayelsa", "makurdi": "Benue", "bauchi": "Bauchi",
    "yankari": "Bauchi", "yola": "Adamawa", "gombe": "Gombe", "abakaliki": "Ebonyi",
    "lafia": "Nasarawa", "sokoto": "Sokoto", "katsina": "Katsina", "maiduguri": "Borno",
    "jalingo": "Taraba", "damaturu": "Yobe", "dutse": "Jigawa", "birnin kebbi": "Kebbi",
    "gusau": "Zamfara",
}
STATES = sorted(set(CITIES.values()))
# hotels.ng spells these three differently from the plain state name.
HOTELS_NG = {"FCT": "abuja", "Akwa Ibom": "akwaibom", "Cross River": "crossriver"}

# City -> airport. Cities without scheduled flights use the nearest one.
AIRPORTS = {
    "lagos": "LOS", "abuja": "ABV", "port harcourt": "PHC", "kano": "KAN", "enugu": "ENU",
    "owerri": "QOW", "calabar": "CBQ", "uyo": "QUO", "benin city": "BNI", "asaba": "ABB",
    "warri": "QRW", "ibadan": "IBA", "ilorin": "ILR", "akure": "AKR", "kaduna": "KAD",
    "jos": "JOS", "yola": "YOL", "sokoto": "SKO", "maiduguri": "MIU", "gombe": "GMO",
    "bauchi": "BCU", "makurdi": "MDI", "katsina": "DKA", "minna": "MXJ", "awka": "ANA",
}
NEAREST = {
    "ikeja": "lagos", "lekki": "lagos", "badagry": "lagos", "epe": "lagos", "abeokuta": "lagos",
    "ijebu ode": "lagos", "obudu": "calabar", "eket": "uyo", "nsukka": "enugu", "auchi": "benin city",
    "onitsha": "asaba", "aba": "owerri", "umuahia": "owerri", "zaria": "kaduna", "ile-ife": "ibadan",
    "osogbo": "ibadan", "ogbomoso": "ilorin", "idanre": "akure", "ado-ekiti": "akure",
    "ikogosi": "akure", "lokoja": "abuja", "lafia": "abuja", "yenagoa": "port harcourt",
    "yankari": "bauchi", "abakaliki": "enugu", "jalingo": "yola", "dutse": "kano",
    "birnin kebbi": "sokoto", "gusau": "sokoto", "damaturu": "maiduguri",
}


def resolve(destination: str) -> tuple[str, str]:
    """Return (place, state), or raise ValueError for somewhere outside the list."""
    key = " ".join(destination.lower().replace(", nigeria", "").split())
    if key in CITIES:
        return key.title(), CITIES[key]
    bare = key.removesuffix(" state")
    if bare in {"fct", "federal capital territory"}:
        return "Abuja", "FCT"
    for state in STATES:
        if bare == state.lower():
            return f"{state} State", state
    raise ValueError(
        f"I don't know '{destination}'. Use a Nigerian state, or a city such as "
        "Lagos, Abuja, Calabar, Jos, Ibadan or Port Harcourt."
    )


def _slug(text: str) -> str:
    return text.lower().replace(" ", "-")


def main_city(place: str) -> tuple[str, str]:
    """City to search from, and its state. A state maps to its main city."""
    name, state = resolve(place)
    if name.endswith(" State"):
        name = next(c for c, s in CITIES.items() if s == state).title()
    return name, state


def airport(place: str) -> tuple[str, str]:
    """Return (airport code, city it serves). Accepts a code such as LHR for trips from abroad."""
    if len(place.strip()) == 3 and place.strip().isalpha():
        code = place.strip().upper()
        if code not in {"ABA", "JOS", "EPE", "FCT"}:  # places here that look like codes
            return code, code
    city = main_city(place)[0].lower()
    city = NEAREST.get(city, city)
    return AIRPORTS[city], city.title()


def needs_travel(trip: TripRequest) -> bool:
    return bool(trip.origin) and airport(trip.origin)[0] != airport(trip.destination)[0]


def flight_pages(trip: TripRequest) -> list[str]:
    (a, a_city), (b, b_city) = airport(trip.origin or ""), airport(trip.destination)
    query = {
        "type": "ROUNDTRIP" if trip.round_trip else "ONEWAY", "adults": trip.adults,
        "cabinClass": "ECONOMY", "from": f"{a}.AIRPORT", "to": f"{b}.AIRPORT",
        "depart": trip.check_in.isoformat(), "sort": "CHEAPEST",
    }
    if trip.round_trip:
        query["return"] = trip.check_out.isoformat()
    pages = [f"https://flights.booking.com/flights/{a}.AIRPORT-{b}.AIRPORT/?{urlencode(query)}"]
    if a_city != a:  # these sites name cities, so they cannot take a bare airport code
        route = f"{_slug(a_city)}-to-{_slug(b_city)}"
        pages += [
            f"https://flightpadi.com/cheap-flight/{route}/",
            f"https://flights.flyairpeace.com/en/flights-from-{route}",
        ]
    return pages


def maps_search(what: str, where: str) -> str:
    return f"https://www.google.com/maps/search/{quote_plus(f'{what} in {where} Nigeria')}?hl=en"


def start_pages(trip: TripRequest) -> dict[str, list[str]]:
    _, state = resolve(trip.destination)
    city = main_city(trip.destination)[0]  # listing sites are organised by city
    near = f"{trip.area} {city}" if trip.area else city
    slug = HOTELS_NG.get(state, _slug(state))
    booking = "https://www.booking.com/searchresults.html?" + urlencode(
        {
            "ss": ", ".join(filter(None, [trip.area, city, "Nigeria"])),
            "checkin": trip.check_in.isoformat(),
            "checkout": trip.check_out.isoformat(),
            "group_adults": trip.adults,
            "no_rooms": trip.rooms,
            "group_children": 0,
            "selected_currency": "NGN",
        }
    )
    return {
        "hotels": [booking, f"https://hotels.ng/hotels-in-{slug}", maps_search("hotels", near)],
        "restaurants": [maps_search("restaurants", near)],
        "sights": [
            maps_search("tourist attractions", city),
            maps_search("lounges", near),
            f"https://hotels.ng/places/{_slug(city)}",
            f"https://shows.ng/things-to-do/{_slug(city)}",
        ],
        "events": [
            f"https://shows.ng/events/{_slug(city)}",
            f"https://allevents.in/{_slug(city)}/all",
            f"https://www.eventbrite.com/d/nigeria--{_slug(city)}/events/",
        ],
    }
