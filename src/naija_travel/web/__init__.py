"""The web page. `naija-travel-web` starts it."""

from __future__ import annotations

import sys
from pathlib import Path


def main() -> None:
    from streamlit.web import cli

    # This computer only: anyone who can open the page can spend your API credit.
    # Later arguments win, so `naija-travel-web --server.port 9000` works.
    sys.argv = [
        "streamlit", "run", str(Path(__file__).with_name("app.py")),
        "--server.address=localhost", "--server.showEmailPrompt=false",
        "--browser.gatherUsageStats=false", *sys.argv[1:],
    ]
    sys.exit(cli.main())
