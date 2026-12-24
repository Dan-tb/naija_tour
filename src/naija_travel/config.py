"""Settings, read once from the environment."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _flag(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    model: str = field(default_factory=lambda: os.getenv("MODEL", "anthropic/claude-sonnet-5-6"))
    serper_api_key: str = field(default_factory=lambda: os.getenv("SERPER_API_KEY", ""), repr=False)
    browser: str = field(default_factory=lambda: os.getenv("BROWSER", "chrome"))
    headless: bool = field(default_factory=lambda: _flag("HEADLESS", True))
    max_parallel: int = field(default_factory=lambda: max(1, int(os.getenv("MAX_PARALLEL", "2"))))
    max_steps: int = field(default_factory=lambda: int(os.getenv("MAX_STEPS", "18")))
    # Chrome refuses its sandbox as root in most containers. Leave this off elsewhere.
    no_sandbox: bool = field(default_factory=lambda: _flag("BROWSER_NO_SANDBOX", False))
    # CrewAI reads this variable itself. We only need to know whether to send it the flow's steps.
    tracing: bool = field(default_factory=lambda: _flag("CREWAI_TRACING_ENABLED", False))
    # GIGM's date picker cannot be used until its cookie notice is accepted.
    accept_gigm_cookies: bool = field(default_factory=lambda: _flag("ACCEPT_GIGM_COOKIES", False))
    gigm_url: str = "https://gigm.com/check-route-prices"
    # Pinned: tool names and output format change between releases.
    playwright_mcp: str = "@playwright/mcp@0.0.88"
    page_chars: int = 12_000
    # Tests only. Lets the browser open localhost.
    allow_private_hosts: bool = False


def build_llm(settings: Settings):
    from crewai import LLM

    if settings.model.startswith("anthropic/"):
        # Set both: CrewAI's output default is 128k tokens, and it warns about models it doesn't know.
        return LLM(model=settings.model, max_tokens=8_000, context_window_size=200_000)
    return LLM(model=settings.model)
