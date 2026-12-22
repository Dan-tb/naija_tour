"""Exchange rates, so that dollar and pound prices can be compared in naira."""

from __future__ import annotations

import httpx

CREDIT = "[Rates by Exchange Rate API](https://www.exchangerate-api.com)"  # required by its terms


def naira_rates() -> dict[str, float]:
    """Naira per unit of each currency. Empty if the service can't be reached."""
    try:
        response = httpx.get("https://open.er-api.com/v6/latest/USD", timeout=15)
        response.raise_for_status()
        rates = response.json()["rates"]
        return {c: rates["NGN"] / rates[c] for c in ("USD", "GBP", "EUR")}
    except (httpx.HTTPError, KeyError, ValueError, ZeroDivisionError):
        return {}
