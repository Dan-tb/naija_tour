"""Reads GIGM (God Is Good Motors) fares from its public 'Check Route Price' page.

The page is a form, so this is a fixed script instead of a job for an agent. It picks two terminals
and a date and presses Search. It enters no personal details and cannot book.

The page dims itself behind a cookie notice that only offers 'Accept'. The keyboard still works,
which is enough to choose terminals, but the calendar needs clicks. So unless the user has agreed
to accept that notice, the fare is for GIGM's next departure date, and is labelled that way.
"""

from __future__ import annotations

import re
import time
from datetime import date

from .browser import BrowserError, BrowserSession
from .models import Fare

# Main terminals. Elsewhere the first one listed is used.
MAIN_TERMINALS = ("Jibowu", "Utako")
_OPTION = re.compile(r'option "([^"]+)"')
_REF = r"\[ref=([^\]]+)\]"


def _snapshot(browser: BrowserSession) -> str:
    return browser.call("browser_snapshot")


def _wait_until(browser: BrowserSession, ready, what: str, tries: int = 8) -> str:
    for _ in range(tries):
        page = _snapshot(browser)
        if ready(page):
            return page
        time.sleep(1.5)
    raise BrowserError(f"GIGM's page did not show {what}.")


def _boxes(page: str) -> list[str]:
    return re.findall(rf"combobox(?: \[[^\]]*\])*? {_REF}", page)


def _choose_terminal(browser: BrowserSession, box: int, city: str, state: str) -> str:
    """Pick a terminal by city, or by state: some are listed as 'Edo=>Uselu'."""
    for term in dict.fromkeys((city, state)):
        ref = _boxes(_snapshot(browser))[box]
        browser.call("browser_type", target=ref, text=term, slowly=True)
        time.sleep(1)
        options = _OPTION.findall(_snapshot(browser))
        if options:
            label = next((o for t in MAIN_TERMINALS for o in options if t in o), options[0])
            browser.call("browser_type", target=ref, text=label)
            browser.call("browser_press_key", key="Enter")
            time.sleep(1)
            return label
        browser.call("browser_type", target=ref, text="")
    raise LookupError(f"GIGM lists no terminal in {city}")


def _set_date(browser: BrowserSession, day: date) -> None:
    page = _snapshot(browser)
    accept = re.search(rf'button "Accept".*?{_REF}', page)
    if accept:
        browser.call("browser_click", target=accept[1])
    box = re.search(rf"textbox(?: \[[^\]]*\])*? {_REF}[^\n]*: \"?\d{{4}}-\d\d-\d\d", page)
    if not box:
        raise BrowserError("GIGM's date box was not found.")
    browser.call("browser_click", target=box[1])
    wanted = (day.strftime("%b"), str(day.year))
    for _ in range(13):
        dialog = _wait_until(browser, lambda p: "dialog" in p, "a calendar").split("dialog", 1)[1]
        head, _, grid = dialog.partition("table")
        if all(f'"{part}"' in head for part in wanted):
            break
        # Unnamed buttons are the arrows. The one just used is also marked [active].
        arrows = re.findall(rf"button(?: \[active\])? {_REF}", head)
        browser.call("browser_click", target=arrows[-1])
        time.sleep(0.5)
    days = re.findall(rf'button "{day.day}" {_REF}', grid)
    if not days:
        raise BrowserError("GIGM does not sell that date yet.")
    # The grid also shows the ends of the neighbouring months.
    browser.call("browser_click", target=days[0] if day.day <= 15 else days[-1])


def _shown_date(page: str) -> date | None:
    found = re.search(r"textbox[^\n]*?(\d{4}-\d\d-\d\d)", page)
    return date.fromisoformat(found[1]) if found else None


def parse_fares(page: str) -> list[tuple[str, float]]:
    """(vehicle, price) for each card under 'Available Routes'."""
    cards = re.split(r'heading "', page.split("Available Routes", 1)[-1])[1:]
    fares = []
    for card in cards:
        price = re.search(r"₦\s?([\d,]+(?:\.\d+)?)", card)
        if price and "Departure:" in card:
            fares.append((card.split('"', 1)[0], float(price[1].replace(",", ""))))
    return fares


def lookup(
    browser: BrowserSession,
    origin: tuple[str, str],
    destination: tuple[str, str],
    day: date,
    direction: str,
) -> list[Fare]:
    """Fares for one direction. Raises LookupError when GIGM does not serve the route."""
    settings = browser.settings
    browser.call("browser_navigate", url=settings.gigm_url)
    _wait_until(
        browser, lambda p: len(_boxes(p)) >= 2 and "Loading..." not in p, "its terminal list"
    )
    start = _choose_terminal(browser, 0, *origin)
    end = _choose_terminal(browser, 1, *destination)
    if settings.accept_gigm_cookies:
        try:
            _set_date(browser, day)
        except (BrowserError, IndexError):
            pass  # the date is read back below, so a miss is reported and never hidden
    for _ in range(80):  # the cookie notice blocks clicks, so reach the button with Tab
        if re.search(r'button "Search Routes"[^\n]*\[active\]', _snapshot(browser)):
            break
        browser.call("browser_press_key", key="Tab")
    browser.call("browser_press_key", key="Enter")
    page = _wait_until(
        browser,
        lambda p: "Available Routes" in p or re.search(r"no (?:available )?routes?", p, re.I),
        "any results",
    )
    fares = parse_fares(page) if "Available Routes" in page else []
    if not fares:
        raise LookupError(f"GIGM shows no fare from {origin[0]} to {destination[0]}")
    shown = _shown_date(page)
    tidy = re.compile(r"\s*=+>\s*")
    route = f"{tidy.sub(' (', start)}) to {tidy.sub(' (', end)})"
    return [
        Fare(
            name=f"GIGM {vehicle}", mode="bus", direction=direction, fare_date=shown,
            description=route, source_url=settings.gigm_url, price=price, currency="NGN",
            price_basis="per_person",
        )
        for vehicle, price in fares
    ]
