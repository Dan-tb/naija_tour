"""The whole pipeline with a real browser and Playwright MCP.

Only the websites and the model's replies are local stand-ins. The stub speaks the Anthropic
Messages API, so CrewAI's real client, tool calling and output parsing are all exercised.
"""

import json
import os
import shutil
import threading
from dataclasses import replace
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from naija_travel import gigm
from naija_travel.browser import BrowserSession, FindOnPage, OpenPage
from naija_travel.config import Settings, build_llm
from naija_travel.flow import run
from naija_travel.models import TripRequest
from naija_travel.report import render

pytestmark = [
    pytest.mark.browser,
    pytest.mark.skipif(not shutil.which("npx"), reason="needs Node.js"),
]

SITE = {
    "/hotels": "<title>Hotels</title><h1>Hotels</h1><div id=l></div><button onclick=\"document.getElementById('l')"
    ".innerHTML='<h2><a href=/h/eko>Eko Test Hotel</a></h2><p>NGN 95,000</p><h2>Palm Test Inn</h2><p>₦450,000</p>'\">"
    "Show hotels</button>",
    "/food": "<h1>Eat</h1><h2>Buka One</h2><p>Mains from ₦5,000</p>",
    "/sights": "<h1>Relax</h1><h2>Test Beach</h2><p>Entry ₦2,000</p>",
    "/events": "<h1>Events</h1><h2>Beach Jam</h2><p>Sat, 16 Jan 2027. Tickets ₦10,000</p>",
}
# A working copy of the parts of GIGM's page that matter: a veil that blocks clicks until the cookie
# notice is accepted, filterable terminal lists, a read-only date and a calendar.
SITE["/gigm"] = """<title>GIGM</title><h1>Travel Routes & Prices</h1>
<label>Travelling From</label><div id=v0></div><input id=b0 role=combobox autocomplete=off><div id=l0></div>
<label>Travelling To</label><div id=v1></div><input id=b1 role=combobox autocomplete=off><div id=l1></div>
<label>Departure Date</label><input id=d readonly value="2026-12-23"><button id=clear></button><div id=cal></div>
<button id=go>Search Routes</button><div id=out></div>
<div id=veil style="position:fixed;inset:0;background:#0008"><p>Cookie Consent</p><button id=ok>Accept</button></div>
<script>
const $=i=>document.getElementById(i), T=["Lagos=>Iyana Ipaja","Lagos=>Jibowu","FCT Abuja==> Mararaba","FCT Abuja==> Utako","Edo=>Uselu"];
$('ok').onclick=()=>$('veil').remove();
const pick=[null,null];
[0,1].forEach(i=>{const b=$('b'+i),l=$('l'+i);let m=[];
 b.oninput=()=>{m=T.filter(t=>b.value&&t.toLowerCase().includes(b.value.toLowerCase()));
  l.innerHTML=m.length?'<div role=listbox>'+m.map(t=>`<div role=option>${t.replace('>','&gt;')}</div>`).join('')+'</div>':''};
 b.onkeydown=e=>{if(e.key=='Enter'&&m.length){pick[i]=m[0];$('v'+i).textContent=m[0];b.value='';l.innerHTML='';m=[]}}});
let cur=new Date(2026,11,1);const M=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
const iso=x=>x.getFullYear()+'-'+String(x.getMonth()+1).padStart(2,'0')+'-'+String(x.getDate()).padStart(2,'0');
function draw(){const s=new Date(cur);s.setDate(1-(s.getDay()+6)%7);let r='';
 for(let w=0;w<6;w++){r+='<tr>';for(let k=0;k<7;k++){const x=new Date(s);x.setDate(s.getDate()+w*7+k);
  r+=`<td><button data-d="${iso(x)}">${x.getDate()}</button></td>`}r+='</tr>'}
 $('cal').innerHTML=`<div role=dialog><button id=pv></button><button>${M[cur.getMonth()]}</button><button>${cur.getFullYear()}</button><button id=nx></button><table>${r}</table></div>`;
 $('nx').onclick=()=>{cur=new Date(cur.getFullYear(),cur.getMonth()+1,1);draw();$('nx').focus()};
 $('cal').querySelectorAll('[data-d]').forEach(b=>b.onclick=()=>{$('d').value=b.dataset.d;$('cal').innerHTML=''})}
$('d').onclick=draw;
$('go').onclick=()=>{const [a,b]=pick;const same=x=>x.includes('Edo');
 $('out').innerHTML=!a||!b||same(a)||same(b)?'<p>No available routes</p>':'<h2>Available Routes</h2>'+
 [['Toyota (Premium)',a.includes('Lagos')?60000:55000],['Toyota (Hiace X)',a.includes('Lagos')?52000:50000]]
 .map(([n,p])=>`<h3>${n}</h3><p>Departure: ${a.replace('>','&gt;')}</p><p>Arrival: ${b.replace('>','&gt;')}</p><div>₦${p.toLocaleString('en')}</div>`).join('')}
</script>"""
SITE["/flights"] = """<div id=x><h2>Searching the skies...</h2></div><script>setTimeout(()=>{document.getElementById('x').innerHTML=
'<h2>We found 2 flight options</h2><p>LOS Jan 15 to ABV</p><div>UNITED NIGERIA AIRLINES</div><b>$158</b><p>$316 total</p><div>Air Peace Limited</div><b>$164</b>'},3000)</script>"""
SITE["/accounts/login/"] = "<h1>Log into Instagram</h1>"

TRIP = TripRequest(destination="Lagos", check_in=date(2027, 1, 15), check_out=date(2027, 1, 18),
                   budget_ngn=1_200_000, adults=2)


class Stub(BaseHTTPRequestHandler):
    requests: list[dict] = []

    def log_message(self, *_):
        pass

    def _send(self, body: str, kind: str):
        data = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._send("<meta charset=utf-8>" + SITE.get(self.path, "<p>none</p>"), "text/html")

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path.split("?")[0].endswith("/count_tokens"):
            return self._send('{"input_tokens": 10}', "application/json")
        Stub.requests.append(body)
        block = self.reply(json.dumps(body, ensure_ascii=False), body)
        self._send(json.dumps({
            "id": "msg_1", "type": "message", "role": "assistant", "model": body["model"],
            "content": [block], "stop_sequence": None,
            "stop_reason": "tool_use" if block["type"] == "tool_use" else "end_turn",
            "usage": {"input_tokens": 1, "output_tokens": 1}}), "application/json")

    def reply(self, text: str, body: dict) -> dict:
        base = f"http://127.0.0.1:{self.server.server_port}"
        steps = sum(1 for m in body["messages"] if m["role"] == "assistant")

        def use(name, **args):
            return {"type": "tool_use", "id": f"toolu_{steps}", "name": name, "input": args}

        def answer(value):
            forced = body.get("tool_choice") or {}
            if forced.get("type") == "tool":
                return use(forced["name"], **value)
            return {"type": "text", "text": json.dumps(value)}

        priced = {"currency": "NGN", "price_basis": "per_person"}
        if "Trip planner" in text:
            return answer({"summary": "A calm trip.", "days": [{"day": "2027-01-16", "stops": [
                {"time_of_day": "afternoon", "item_id": "S1", "note": "Swim"},
                {"time_of_day": "evening", "item_id": "E1", "note": "Dance"},
                {"time_of_day": "evening", "item_id": "R9", "note": "Made up"}]}]})
        if "flight fare researcher" in text:
            if steps == 0:
                return use("open_page", url=base + "/flights")
            usd = {"mode": "flight", "currency": "USD", "source_url": base + "/flights"}
            return answer({"items": [
                {"name": "UNITED NIGERIA AIRLINES", "price": 316, "price_basis": "total_party",
                 "direction": "round_trip", "fare_date": "2027-01-15", **usd},
                {"name": "Air Peace Limited", "price": 99, "price_basis": "per_person",
                 "direction": "round_trip", **usd}]})
        if "hotel researcher" in text:
            if steps == 0:
                return use("open_page", url=base + "/hotels")
            if steps == 1:
                ref = text.split("[button ")[1].split("]")[0]
                return use("click", ref=ref)
            night = {"currency": "NGN", "price_basis": "per_room_night", "source_url": base + "/hotels"}
            return answer({"items": [
                {"name": "Eko Test Hotel", "price": 95000, "rating": 8.4, "link": base + "/h/eko", **night},
                {"name": "Palm Test Inn", "price": 450000, **night},
                {"name": "Invented Palace", "price": 60000, **night}]})
        page, item = {
            "food scout": ("/food", {"name": "Buka One", "price": 5000, **priced}),
            "Local guide": ("/sights", {"name": "Test Beach", "price": 2000, "category": "beach", **priced}),
            "Events scout": ("/events", {"name": "Beach Jam", "price": 10000, "start_date": "2027-01-16", **priced}),
        }[next(k for k in ("food scout", "Local guide", "Events scout") if k in text)]
        if steps == 0:
            return use("open_page", url=base + page)
        return answer({"items": [{**item, "source_url": base + page}]})


@pytest.fixture
def server(monkeypatch):
    Stub.requests = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", url)
    yield url
    srv.shutdown()


@pytest.fixture
def settings():
    root = hasattr(os, "geteuid") and os.geteuid() == 0
    return Settings(model="anthropic/claude-sonnet-5-6", allow_private_hosts=True, no_sandbox=root)


def test_browser_failures_reach_the_agent_as_text(server, settings):
    with BrowserSession(settings) as browser:
        assert OpenPage(browser=browser).run(url="http://127.0.0.1:1/").startswith("FAILED")
        assert "Buka One" in OpenPage(browser=browser).run(url=server + "/food")
        assert "5,000" in FindOnPage(browser=browser).run(text="buka one")


def test_full_trip(server, settings):
    messages = []
    result = run(TRIP, settings, build_llm(settings), say=messages.append, rates=dict)
    assert result.problems == [], messages

    # The hotels exist only after a click, so this needs one browser across tool calls.
    assert [h.item.name for h in result.hotels] == ["Eko Test Hotel"]
    assert [h.item.name for h in result.hotels_over] == ["Palm Test Inn"]
    assert any("Invented Palace" in d for d in result.dropped)
    assert [s.item_id for s in result.plan.days[0].stops] == ["S1", "E1"]
    assert [l.amount for l in result.costs.lines] == [285_000, 80_000, 24_000, 120_000]

    report = render(result)
    assert "Eko Test Hotel" in report and "Beach Jam" in report and "₦285,000" in report
    assert {t["name"] for r in Stub.requests for t in r.get("tools", [])} >= {"open_page", "web_search"}


def test_sign_in_walls_are_reported(server, settings):
    with BrowserSession(settings) as browser:
        assert "needs a sign-in" in OpenPage(browser=browser).run(url=server + "/accounts/login/")


@pytest.mark.parametrize("accept, shown", [(True, date(2027, 2, 28)), (False, date(2026, 12, 23))])
def test_gigm_script(server, settings, accept, shown):
    settings = replace(settings, gigm_url=server + "/gigm", accept_gigm_cookies=accept)
    with BrowserSession(settings) as browser:
        found = gigm.lookup(browser, ("Lagos", "Lagos"), ("Abuja", "FCT"), date(2027, 2, 28), "outbound")
        assert [(f.name, f.price, f.fare_date) for f in found] == [
            ("GIGM Toyota (Premium)", 60_000, shown), ("GIGM Toyota (Hiace X)", 52_000, shown)]
        assert found[0].description == "Lagos (Jibowu) to FCT Abuja (Utako)"
        with pytest.raises(LookupError):  # listed under its state, and no service on this route
            gigm.lookup(browser, ("Benin City", "Edo"), ("Abuja", "FCT"), date(2027, 1, 15), "outbound")
        with pytest.raises(LookupError, match="no terminal in Sokoto"):
            gigm.lookup(browser, ("Sokoto", "Sokoto"), ("Abuja", "FCT"), date(2027, 1, 15), "outbound")


def test_trip_with_fares(server, settings):
    trip = TRIP.model_copy(update={"origin": "Abuja"})
    settings = replace(settings, gigm_url=server + "/gigm", accept_gigm_cookies=True)
    result = run(trip, settings, build_llm(settings), rates=lambda: {"USD": 1_400})
    assert result.problems == []
    assert [(o.mode, o.per_person) for o in result.travel] == [("bus", 102_000), ("flight", 221_200)]
    assert result.costs.lines[0].label == "Getting there" and result.costs.lines[0].amount == 204_000
    assert result.trip.local_budget == 996_000 and trip.travel_cost == 0
    assert not any(f.item.name.startswith("Air Peace") and f.price_ngn for f in result.fares)  # invented $99
    # The hotel researcher was given the limit that is left after fares.
    assert any("NGN 166,000 per room" in json.dumps(r) for r in Stub.requests)
    report = render(result)
    assert "Getting there: Abuja to Lagos, round trip" in report and "₦204,000" in report
    assert "1 USD = ₦1,400" in report
