"""Command line entry point."""

from __future__ import annotations

import argparse
import logging
import os
import shutil
import sys
from datetime import date
from pathlib import Path

from dotenv import find_dotenv, load_dotenv
from pydantic import ValidationError

KEYS = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY"}


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="naija-travel", description="Plan a trip in Nigeria.")
    p.add_argument("destination", nargs="?", help="city or state, e.g. Lagos or 'Cross River'")
    p.add_argument("--from", dest="check_in", type=date.fromisoformat, metavar="YYYY-MM-DD")
    p.add_argument("--to", dest="check_out", type=date.fromisoformat, metavar="YYYY-MM-DD")
    p.add_argument("--budget", type=float, metavar="NAIRA", help="whole trip, everyone, in naira")
    p.add_argument("--origin", help="where you travel from: a Nigerian city, or an airport code such as LHR")
    p.add_argument("--one-way", action="store_true", help="price the journey there only")
    p.add_argument("--travel", choices=["cheapest", "flight", "bus"], default="cheapest")
    p.add_argument("--adults", type=int, default=2)
    p.add_argument("--rooms", type=int, default=1)
    p.add_argument("--area", help="preferred neighbourhood, e.g. 'Victoria Island'")
    p.add_argument("--interests", default="", help="comma separated, e.g. beach,afrobeats,art")
    p.add_argument("--usd-rate", type=float, help="naira per dollar, instead of today's published rate")
    p.add_argument("--out", type=Path, default=Path("trips"), help="folder for the results")
    p.add_argument("--dry-run", action="store_true", help="show limits and start pages, then stop")
    p.add_argument("--debug", action="store_true", help="show CrewAI's own log messages")
    return p


def _ask(label: str, convert):
    while True:
        try:
            return convert(input(f"{label}: ").strip().replace(",", ""))
        except ValueError:
            print("  I couldn't read that. Try again.")


def missing_setup() -> list[str]:
    problems = []
    if not shutil.which("npx"):
        problems.append("Node.js 20 or newer is needed for Playwright MCP: https://nodejs.org")
    key = KEYS.get(os.getenv("MODEL", "anthropic/").split("/")[0])
    if key and not os.getenv(key):
        problems.append(f"Set {key} in your .env file (copy .env.example to start).")
    return problems


def main(argv: list[str] | None = None) -> int:
    load_dotenv(find_dotenv(usecwd=True))
    os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")
    args = _parser().parse_args(argv)
    if not args.debug:  # failures are reported once, at the end, in plain words
        logging.basicConfig(level=logging.CRITICAL)
        for name in ("crewai.execution", "crewai.telemetry.tracing"):  # why a run was not traced
            logging.getLogger(name).setLevel(logging.WARNING)

    # Imported after .env is loaded, because CrewAI reads the environment on import.
    from . import budget
    from .config import Settings, build_llm
    from .models import TripRequest
    from .nigeria import airport, flight_pages, needs_travel, resolve, start_pages

    try:
        asking = not args.destination
        trip = TripRequest(
            destination=args.destination or _ask("Where in Nigeria?", str),
            origin=args.origin or (asking and _ask("Travelling from (blank to skip fares)", str)) or None,
            round_trip=not args.one_way,
            travel_mode=args.travel,
            check_in=args.check_in or _ask("Check-in (YYYY-MM-DD)", date.fromisoformat),
            check_out=args.check_out or _ask("Check-out (YYYY-MM-DD)", date.fromisoformat),
            budget_ngn=args.budget or _ask("Total budget in naira", float),
            adults=args.adults,
            rooms=args.rooms,
            area=args.area,
            interests=[i.strip() for i in args.interests.split(",") if i.strip()],
            usd_rate=args.usd_rate,
        )
        if trip.check_in < date.today():
            raise ValueError("check-in is in the past")
        place, state = resolve(trip.destination)
        if trip.origin:
            airport(trip.origin)  # rejects an unknown place before any work is done
    except ValidationError as exc:
        print("\n".join(f"Error: {e['msg']}" for e in exc.errors()), file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except (EOFError, KeyboardInterrupt):
        return 130

    print(f"{place} ({state}), {trip.nights} nights, ₦{trip.budget_ngn:,.0f}")
    if needs_travel(trip):
        print("  fares are checked first and come out of the budget; before that:")
    print(f"  up to ₦{budget.nightly_cap(trip):,.0f} per room per night")
    print(f"  about ₦{budget.meal_cap(trip):,.0f} per person per meal")
    if args.dry_run:
        everything = start_pages(trip)
        if needs_travel(trip):
            buses = [] if trip.travel_mode == "flight" else [Settings().gigm_url]
            everything = {"fares": buses + flight_pages(trip), **everything}
        for kind, pages in everything.items():
            print(f"{kind}: " + ("\n  ".join(["", *pages]) if pages else "starts from web search"))
        return 0

    if problems := missing_setup():
        print("\n".join(f"Error: {p}" for p in problems), file=sys.stderr)
        return 1

    from .flow import run
    from .report import save

    settings = Settings()
    try:
        result = run(trip, settings, build_llm(settings), say=lambda text: print(text, flush=True))
    except KeyboardInterrupt:
        return 130

    if result.empty:
        print("Nothing could be confirmed, so there is no plan.", file=sys.stderr)
        print("\n".join(f"  {p}" for p in result.problems + result.dropped), file=sys.stderr)
        return 1
    path = save(result, args.out)
    print(f"\nSaved {path} and {path.stem}.json")
    if result.problems:
        print("Some research failed: " + "; ".join(result.problems), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
