"""Checks each finding against the text of the page it cites. No model involved."""

from __future__ import annotations

import re
import unicodedata
from datetime import date

from pydantic import BaseModel, Field

from .browser import canonical
from .models import Event, Fare, Finding, Hotel, PriceBasis, Restaurant, Sight, TripRequest
from .search import is_social

_NUMBER = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)\s*([kKmM]\b)?")
# How far from an item's name its price may be, in characters.
_BEFORE, _AFTER = 300, 1500


class Checked(BaseModel):
    id: str
    item: Hotel | Restaurant | Sight | Event | Fare
    price_ngn: float | None = None
    flags: list[str] = Field(default_factory=list)

    @property
    def url(self) -> str:
        return self.item.link or self.item.source_url

    @property
    def social(self) -> bool:
        return is_social(self.item.source_url)

    @property
    def site(self) -> str:
        host = canonical(self.item.source_url).split("/")[0]
        return "Google Maps" if host == "google.com" else host


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _numbers(text: str) -> set[float]:
    scale = {"k": 1_000, "m": 1_000_000}
    # Currency signs touching a number (NGN95,000) must not hide it.
    text = re.sub(r"(?i)(ngn|usd|gbp|eur|us\$|[₦$£€#n])(?=\d)", " ", text)
    return {
        float(m[1].replace(",", "")) * scale.get((m[2] or "").lower(), 1)
        for m in _NUMBER.finditer(text)
    }


def _pattern(name: str) -> re.Pattern[str] | None:
    words = [re.escape(w) for w in re.findall(r"\w+", name)]
    return re.compile(r"\b" + r"\W+".join(words) + r"\b", re.I) if words else None


def _windows(name: str, page: str, others: list[str]) -> list[str]:
    """The text around each mention of the name, cut off where another item's text begins."""
    pattern = _pattern(name)
    if pattern is None:
        return []
    mentions = list(pattern.finditer(page))
    own = [(m.start(), m.end()) for m in mentions]
    borders = [
        m.span()
        for other in others
        if _plain(other) != _plain(name) and (p := _pattern(other))
        for m in p.finditer(page)
        # "Eko Hotel" inside "Eko Hotel Annex" is not a border, and the reverse.
        if not any(m.start() < end and start < m.end() for start, end in own)
    ]
    windows = []
    for start, end in own:
        low = max([start - _BEFORE, 0, *(e for _, e in borders if e <= start)])
        high = min([end + _AFTER, *(b for b, _ in borders if b >= end)])
        windows.append(page[end:high])
        # Text before the name counts only when no other item could own it.
        if not any(e <= start for _, e in borders):
            windows.append(page[low:start])
    return windows


def _shows_date(day: date, page: str) -> bool:
    text = _plain(page)
    month, short, n = day.strftime("%B").lower(), day.strftime("%b").lower(), day.day
    ordinal = r"(?:st|nd|rd|th)?"
    return bool(
        re.search(rf"\b(?:{month}|{short}) 0?{n}{ordinal}\b", text)
        or re.search(rf"\b0?{n}{ordinal} (?:of )?(?:{month}|{short})\b", text)
        or day.isoformat() in page
    )


def to_ngn(item: Finding, rates: dict[str, float]) -> float | None:
    if item.price_basis == PriceBasis.FREE:
        return 0.0
    if not item.price or item.price < 0:
        return None
    if item.currency == "NGN":
        return item.price
    if item.currency in rates:
        return item.price * rates[item.currency]
    return None


def check(
    kind: str,
    items: list[Finding],
    pages: dict[str, str],
    links: set[str],
    trip: TripRequest,
    leads: dict[str, str] | None = None,
    rates: dict[str, float] | None = None,
) -> tuple[list[Checked], list[str]]:
    """Return the findings that hold up, and why the others were dropped."""
    leads = leads or {}
    rates = dict(rates or {})
    if trip.usd_rate:
        rates["USD"] = trip.usd_rate
    kept: list[Checked] = []
    dropped: list[str] = []
    seen: set[str] = set()
    names = [i.name for i in items]

    for original in items:
        item = original.model_copy()
        label = f"{kind}: {item.name}"
        page = pages.get(canonical(item.source_url)) or leads.get(canonical(item.source_url))
        key = _plain(item.name)
        # The same hotel on two sites, or an airline's fares each way, are separate finds.
        identity = key
        if isinstance(item, Hotel):
            identity += canonical(item.source_url).split("/")[0]
        elif isinstance(item, Fare):
            identity += f"{item.direction}{item.fare_date}{canonical(item.source_url)}"
        if identity in seen:
            continue
        if page is None:
            dropped.append(f"{label} (its source page was never read)")
            continue
        if not key or key not in _plain(page):
            dropped.append(f"{label} (the name is not on its source page)")
            continue

        flags: list[str] = []
        if isinstance(item, Event):
            last = item.end_date or item.start_date
            if last < trip.check_in or item.start_date > trip.check_out:
                dropped.append(f"{label} (outside your dates)")
                continue
            if not _shows_date(item.start_date, page):
                dropped.append(f"{label} (its date is not on its source page)")
                continue
            # Listings put the date just before or just after the name.
            pattern = _pattern(item.name)
            near_name = [
                page[max(0, m.start() - _BEFORE) : m.end() + _BEFORE]
                for m in (pattern.finditer(page) if pattern else [])
            ]
            if not any(_shows_date(item.start_date, text) for text in near_name):
                flags.append("double-check the date")

        if isinstance(item, Fare) and item.fare_date and not _shows_date(item.fare_date, page):
            item.fare_date = None

        if item.price:
            near = any(item.price in _numbers(w) for w in _windows(item.name, page, names))
            # On a hotel listing, a price far from the name is probably another hotel's.
            if not near and (isinstance(item, (Hotel, Fare)) or item.price not in _numbers(page)):
                flags.append("price not confirmed")
                item.price = None
            elif not near:
                flags.append("double-check the price")
        price = to_ngn(item, rates)
        if price and item.currency != "NGN":
            flags.append(f"converted from {item.currency} {item.price:,.0f}")
        if is_social(item.source_url):
            flags.append("from a social post, so confirm with them")
        if item.price and price is None:
            flags.append(f"listed at {item.currency or '?'} {item.price:,.0f}; not converted")

        if item.link and canonical(item.link) not in links | set(pages) | set(leads):
            item.link = None

        seen.add(identity)
        kept.append(
            Checked(id=f"{kind[0].upper()}{len(kept) + 1}", item=item, price_ngn=price, flags=flags)
        )
    return kept, dropped
