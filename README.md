# Naija Travel Agent

Give it a Nigerian city or state, where you travel from, your dates and a budget in naira. It checks flight and
GIGM bus fares, one way or round trip, and takes them out of the budget. Then four CrewAI agents browse the web
in real browsers through Playwright MCP for hotels, restaurants, sights and chill spots, and events on your dates.
You get a costed day-by-day plan with a link for every item.

It only reads pages. It cannot sign in, book or pay.

## Set up

You need Node.js 20+, Google Chrome, [uv](https://docs.astral.sh/uv/) and an API key for one model provider.

```bash
cd naija-travel-agent
uv sync                 # plain pip can take very long to resolve CrewAI
cp .env.example .env    # then add your API key
uv run naija-travel Lagos --from 2027-01-15 --to 2027-01-18 --budget 900000 --origin Abuja --dry-run
```

`--dry-run` shows the spending limits and start pages without calling a model. Remove it for a real run:

```bash
uv run naija-travel Lagos --from 2027-01-15 --to 2027-01-18 --budget 900000 \
    --origin Abuja --adults 2 --area "Victoria Island" --interests beach,afrobeats,art
```

| Option | Effect |
|---|---|
| `--origin Abuja` | Where you travel from. Leave it out to skip fares. An airport code such as `LHR` works for trips from abroad |
| `--one-way` | Prices the journey there only. The default is a round trip |
| `--travel bus` | Uses `bus` or `flight` in the budget. The default is the cheapest |
| `--usd-rate 1400` | Your own rate, instead of today's published one |

The plan is saved in `trips/` as Markdown and JSON. Leave out the options and it asks for them. Set
`HEADLESS=false` in `.env` to watch the agents browse.

### In the browser

```bash
uv run naija-travel-web
```

This opens a page at http://localhost:8501 with the trip form, live progress and the results in tabs. It runs one
trip at a time and saves to `trips/` too. Reloading the page is safe; stopping the command stops the research.
Only this computer can open it. There is no login, so don't put it on the internet as it is: every trip spends
your API credit, and everyone would see the same trip.

### Tracing

To see every step, prompt, model reply and tool call of a run, log in to CrewAI AMP once and turn tracing on:

```bash
uv run crewai login     # opens your browser
```

Then set `CREWAI_TRACING_ENABLED=true` in `.env`. A link to the trace is printed in the terminal when a run ends,
also for runs started from the web page. Traces are uploaded to CrewAI and include your trip details and the page
text the agents read. CrewAI also prints its own progress panels while tracing is on.

## How it works

```
                          +-- hotels ------+
trip --> fares -----------+-- restaurants -+--> verify --> plan --> cost --> report
         flights: agent   +-- sights ------+    Python     agent    Python   Python
         GIGM: script     +-- events ------+
                           agent + own browser each
```

Fares run first, so the hotel limit is based on the money that is really left.

## Where it looks

| Source | Used for | Without signing in |
|---|---|---|
| Booking.com, hotels.ng, Google Maps | Hotels. The same hotel on two sites is compared | Works; sites sometimes refuse a visit |
| Booking.com Flights, FlightPadi, Air Peace | Flights | Works. FlightPadi and Air Peace may show 'from' prices |
| gigm.com | Bus fares for each way | Works. See the note below |
| Google Maps | Restaurants, lounges, attractions, ratings | Works |
| X | Posts by businesses | Public profiles open. Finding posts goes through web search |
| Instagram | Posts by businesses | Login wall, so only the search preview is used |

**GIGM and your travel date.** GIGM covers its page with a cookie notice whose only choice is Accept, and its
calendar needs that notice gone. By default the agent does not accept it, reads the fare for GIGM's next
departure and labels it with that date. Set `ACCEPT_GIGM_COOKIES=true` in `.env` to get the fare for your date.

**Social posts are clues, not quotes.** Prices from Instagram or X are marked "confirm with them", and a hotel
priced only by a post goes under "Hotels to ask about" and never becomes the pick.

| File | Job |
|---|---|
| `crew.py` | The six agents and their instructions. Start here to change behaviour |
| `gigm.py` | Reads GIGM's fare page. If GIGM redesigns it, fix this file |
| `money.py` | Exchange rates |
| `flow.py` | The CrewAI Flow that connects the steps |
| `browser.py` | A lasting Playwright MCP session, page clean-up, and the browser tools |
| `search.py` | Web search: Serper if you have a key, otherwise DDGS. Also the Instagram and X search |
| `verify.py` | Checks names, prices and dates against the page they came from |
| `budget.py` | All the arithmetic, and the split (50% stay, 25% food, 15% fun, 10% transport) |
| `web/` | The Streamlit page (`app.py`) and the background job behind it (`jobs.py`) |
| `nigeria.py` | Cities, states and start pages. Add new sources here |

Design choices worth knowing before you change something:

- **The browser session is our own code, not CrewAI's `mcps=[...]`.** CrewAI 1.15 starts a new MCP server for
  every tool call, so a page would be gone before the next click.
- **Agents propose, Python decides.** A finding is dropped if its name or date is not on the page it cites. An
  unsupported price is removed. The planner can only pick from ids that passed.
- **Pages are cleaned before the model sees them.** A raw Booking.com results page is about 228,000 characters.
- **Stay totals and nightly rates are separate types.** Booking.com shows both, and mixing them up breaks a budget.
- **Agents get four read-only browser tools.** Web pages can contain text written to trick an agent, so there
  is no typing, uploading or script tool to abuse, and private network addresses are refused.

## Limits

- Sites can block automated browsers. The agents are told to move on, not to get around it. Results depend on
  what loads that day.
- Many Nigerian restaurants publish no prices, so the food line is often an estimate or an allowance.
- Fares are per adult, before extra luggage. Children's fares are not worked out.
- Some towns use the nearest airport, for example Lagos for Abeokuta. The road trip from there is not priced.
- Read each site's terms before you run this at scale or commercially. Booking sites often restrict automated
  access; for a real product, use an official partner API.

## Tests

```bash
uv run pytest                    # everything; needs Node.js and Chrome
uv run pytest -m "not browser"   # logic only
```

The end-to-end test uses a real browser and Playwright MCP against a local site, with a stand-in for the model.

In Docker, Chrome may need `BROWSER_NO_SANDBOX=true`.

## CI/CD

`.github/workflows/ci.yaml` runs on GitHub Actions for every pull request and every push to `main`: logic tests on
the oldest and newest supported Python, the browser tests, and a package build. It needs no API keys.

To release, set the new `version` in `pyproject.toml`, run `uv lock`, commit, then push a matching tag:

```bash
git tag v0.2.0 && git push origin v0.2.0
```

If everything passes, the package is attached to a new GitHub release. A tag that doesn't match the version fails.
