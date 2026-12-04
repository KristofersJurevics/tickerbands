"""
The Markdown export of the report (api/report_md.py) and the report "run"
that both formats render from (api/routes.py).

One run = one bundle (analysis payload, discussions, decisions, generated
time). The HTML/PDF and the .md are two renderings of the same bundle, so a
figure cannot differ between them. Fictional ZZ ticker, mock data only.
"""
import copy
import datetime as dt
import html
import re

import frontmatter
import pytest

import config
from analysis import composer
from providers import mock

SYM = "ZZQX"
LONG_URL = ("https://www.sec.gov/Archives/edgar/data/0009999999/000999999926000123/"
            "exhibit_99-1_a_very_long_file_name_that_a_pdf_would_break_across_lines.htm")
NOTE = f"""Short answer first.

## Evidence

| Claim | Figure | Source | Status |
|---|---|---|---|
| Gross margin | 44% in Q3 | {LONG_URL} | verified |
| Lawsuit | filed in March | law-firm notices only | not verified |
| Next report | 2027-03-10 | vendor calendar | estimated |

```
## not a heading, inside a fence
| not | a | table |
```

Closing line with a link: {LONG_URL}
"""
EVIDENCE_ROWS = [
    ["Gross margin", "44% in Q3", LONG_URL, "verified"],
    ["Lawsuit", "filed in March", "law-firm notices only", "not verified"],
    ["Next report", "2027-03-10", "vendor calendar", "estimated"],
]
GENERATED = dt.datetime(2026, 10, 6, 14, 30, 15,
                        tzinfo=dt.timezone(dt.timedelta(hours=-5)))
RUN = "ZZQX-20261006-143015-abc123"
FRONT_KEYS = ("ticker", "name", "generated", "run", "price_basis", "price_label", "price",
              "after_hours", "statements_period", "news_window", "verdict", "confidence",
              "verdict_as_of", "verdict_trust", "position_shares", "position_value",
              "account_total", "account_total_basis", "snapshot")


@pytest.fixture()
def rules_path(tmp_path, monkeypatch):
    p = tmp_path / "rules.json"
    monkeypatch.setattr(config, "RULES_PATH", str(p))
    return p


@pytest.fixture()
def zz_account(monkeypatch):
    """The mock account plus a fictional ZZQX holding."""
    real = mock.fetch_account_positions

    def with_zz():
        acct = real()
        q = mock.fetch_quote(SYM)
        mv = round(40 * q["last"], 2)
        acct["positions"].append({
            "symbol": SYM, "description": q["name"], "asset_type": q["asset_type"],
            "qty": 40.0, "avg_cost": round(q["last"] * 1.2, 2), "market_value": mv,
            "cost_basis": round(40 * q["last"] * 1.2, 2),
            "gain": round(mv - 40 * q["last"] * 1.2, 2), "gain_pct": -16.67,
            "day_pl": 0.0, "day_pl_pct": q["net_change_pct"]})
        acct["total_value"] = round(acct["total_value"] + mv, 2)
        for p in acct["positions"]:
            p["weight_pct"] = round(p["market_value"] / acct["total_value"] * 100, 2)
        return acct

    monkeypatch.setattr(mock, "fetch_account_positions", with_zz)


def _write_rules(path):
    import json
    path.write_text(json.dumps({"schema_version": 2, "groups": {}, "holdings": [{
        "symbol": SYM, "reason": "Fictional thesis",
        "falsifiers": ["Gross margin below 40%", "Customer count falls two quarters running"],
        "status": "weakened", "next_review": "2099-01-01", "confirmed_by_user": True}]}))


def _discussions():
    return [{"id": 1, "summary": "Fictional research note",
             "created_ts": "2026-10-06T13:10:00", "tags": ["earnings"],
             "response_markdown": NOTE, "research_meta": {}}]


@pytest.fixture()
def bundle(tmp_db, mock_mode, rules_path, zz_account):
    _write_rules(rules_path)
    return composer.analyze(SYM), _discussions(), []


def _both(bundle):
    from api.report import build_report_html
    from api.report_md import build_report_md
    a, disc, dec = bundle
    page = build_report_html(a, disc, dec, generated=GENERATED, run_id=RUN)
    md = build_report_md(a, disc, dec, generated=GENERATED, run_id=RUN)
    return a, page, md


def _text(page: str) -> str:
    """The HTML as a reader sees it: no tags, entities decoded, spaces folded."""
    body = re.sub(r"<(script|style)\b.*?</\1>", " ", page, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", body)))


def _flat(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("\\|", "|"))


# ─── parity: the two files never disagree ──────────────────────────────────────

def test_md_and_html_carry_the_same_figures(bundle):
    from api.report import money
    a, page, md = _both(bundle)
    htxt, mtxt = _text(page), _flat(md)
    F = a["report_view"]["fields"]
    price = F["price"]["display"]
    position = F["position_value"]["display"]
    total = money(a["position"]["account_total"])
    assert price != "—" and position != "—" and "40 sh" in position
    for what in (price, position, total):
        assert what in htxt, what
        assert what in mtxt, what
    rows = a["rules_check"]["rows"]
    assert a["rules_check"]["status"] == "ok" and len(rows) >= 8
    for r in rows:
        assert _flat(r["result"]) in htxt, r["key"]
        assert _flat(r["result"]) in mtxt, r["key"]
    for cells in EVIDENCE_ROWS:
        for c in cells:
            assert c in htxt, c
        assert "| " + " | ".join(cells) + " |" in md       # the note's row, as written


def test_every_field_the_html_prints_is_in_the_md(bundle):
    from api.report import FUNDAMENTAL_ROWS
    a, page, md = _both(bundle)
    htxt, mtxt = _text(page), _flat(md)
    F = a["report_view"]["fields"]
    keys = FUNDAMENTAL_ROWS + [
        "put_call", "atm_iv", "implied_move", "implied_vs_band", "valuation_now",
        "valuation_points", "valuation_range", "move_cause", "regulatory", "news_sentiment",
        "claude_news", "beta", "correlation", "week52", "rv20", "social", "analyst_mix",
        "analyst_actions", "earnings_next", "position_value", "position_pl",
        "position_day_pl", "position_weight", "price", "day_move", "day_move_sigma",
        "band_next"]
    seen = 0
    for k in keys:
        f = F.get(k)
        if not f:
            continue
        seen += 1
        d = _flat(str(f["display"]))
        assert d in htxt, k
        assert d in mtxt, k
        for w in f.get("warnings") or []:
            assert _flat(w) in htxt, (k, w)
            assert _flat(w) in mtxt, (k, w)
    assert seen >= 15
    asof = a["report_view"]["data_as_of"]
    for k in ("price", "as_of", "statements", "news"):
        assert _flat(asof[k]) in mtxt and _flat(asof[k]) in htxt
    assert a["context_hash"] in md and a["context_hash"] in page


# ─── front matter ──────────────────────────────────────────────────────────────

def test_front_matter_is_yaml_with_the_facts_a_reader_needs_first(bundle):
    from api.report import money
    a, _, md = _both(bundle)
    assert md.startswith("---\n")
    meta = frontmatter.loads(md).metadata
    for k in FRONT_KEYS:
        assert k in meta, k
    F = a["report_view"]["fields"]
    assert meta["ticker"] == SYM
    assert meta["generated"] == "2026-10-06T14:30:15-05:00"
    assert meta["run"] == RUN
    assert meta["price"] == F["price"]["display"]
    assert meta["price_basis"] == a["price_basis"]["price_kind"]
    assert meta["price_label"] == a["price_basis"]["price_label"]
    assert meta["statements_period"] == a["report_view"]["data_as_of"]["statements"]
    assert meta["news_window"] == a["report_view"]["data_as_of"]["news"]
    assert meta["position_shares"] == 40
    assert meta["position_value"] == F["position_value"]["display"]
    size = next(r for r in a["rules_check"]["rows"] if r["key"] == "position_size")
    assert meta["account_total"] == money(size["inputs"]["account_total"])
    assert meta["account_total"] in size["detail"]          # one total in the whole file
    assert meta["account_total_basis"].startswith("revalued at the report price")
    assert meta["snapshot"] == a["context_hash"]
    assert meta["verdict"] is None and meta["confidence"] is None      # no note with a verdict


def test_front_matter_carries_the_verdict_and_the_labelled_after_hours_quote(bundle):
    from api.report_md import build_report_md
    a, disc, dec = bundle
    a = copy.deepcopy(a)
    F = a["report_view"]["fields"]
    F["claude_stance"].update({
        "value": "buy", "status": "ok", "display": "Fair (Fair · Watch) — fictional",
        "format": "v6", "verdict_label": "Fair (Fair · Watch)", "confidence": "low",
        "as_of": "2026-10-06T13:10:00", "trust": "current", "review_by": "2027-03-11",
        "owner_line": "You own it: hold", "owner_note": "status weakened",
        "value_basis": "P/FCF 20.0x vs a 22.0x median",
        "upgrade_if": ["gross margin at or above 45%"],
        "downgrade_if": ["gross margin below 38% | a second line"],
        "watch_items": ["lawsuit — not verified"], "hard_flags": [], "soft_signals": []})
    F["after_hours"] = {**F.get("after_hours", {}), "key": "after_hours",
                        "label": "Extended hours", "value": 52.0, "status": "ok",
                        "display": "$52.00 (+1.10%) · after hours, 6:30 PM ET Tue",
                        "warnings": []}
    md = build_report_md(a, disc, dec, generated=GENERATED, run_id=RUN)
    meta = frontmatter.loads(md).metadata
    assert meta["verdict"] == "Fair (Fair · Watch)"
    assert meta["confidence"] == "low"
    assert meta["verdict_as_of"] == "2026-10-06" and meta["verdict_trust"] == "Current"
    assert meta["after_hours"] == "$52.00 (+1.10%) · after hours, 6:30 PM ET Tue"
    for line in ("You own it: hold — status weakened",
                 "Value basis: P/FCF 20.0x vs a 22.0x median",
                 "Upgrade if: gross margin at or above 45%",
                 "Downgrade if: gross margin below 38% | a second line",
                 "Watch items: lawsuit — not verified",
                 "Review by 2027-03-11 · confidence low"):
        assert line in md, line


# ─── tables, cells, links ──────────────────────────────────────────────────────

def _tables(md: str) -> list[list[str]]:
    """Contiguous runs of table lines, outside code fences."""
    out, cur, fence = [], [], False
    for line in md.split("\n"):
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        if not fence and line.startswith("|"):
            cur.append(line)
        elif cur:
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def _cols(row: str) -> int:
    return len(re.findall(r"(?<!\\)\|", row)) - 1


def test_every_table_row_is_one_line_with_the_header_s_columns(bundle):
    _, _, md = _both(bundle)
    tables = _tables(md)
    assert len(tables) >= 6
    for t in tables:
        assert re.fullmatch(r"\|( ?:?-+:? ?\|)+", t[1].replace(" ", "")), t[:2]
        for row in t:
            assert row.rstrip().endswith("|"), row
            assert _cols(row) == _cols(t[0]), row


def test_a_cell_with_a_pipe_or_a_newline_stays_one_row(bundle):
    from api.report_md import build_report_md, cell
    assert cell("a | b\nc\r\n  d") == "a \\| b c d"
    assert cell(None) == "—"
    a, disc, dec = bundle
    a = copy.deepcopy(a)
    a["rules_check"]["rows"][0]["detail"] = "first | second\nthird"
    md = build_report_md(a, disc, dec, generated=GENERATED, run_id=RUN)
    row = next(line for line in md.split("\n") if "first \\| second third" in line)
    head = next(line for line in md.split("\n") if line.startswith("| Check |"))
    assert row.startswith("|") and _cols(row) == _cols(head) == 4


def test_my_rules_table_lists_blocked_rows_first_with_the_falsifiers(bundle):
    a, _, md = _both(bundle)
    sec = md.split("## My rules")[1].split("\n## ")[0]
    rows = [line for line in sec.split("\n") if line.startswith("|")][2:]
    states = [r.split(" | ")[1] for r in rows]
    order = {"Blocked": 0, "Check": 1, "—": 2, "OK": 3}
    assert states == sorted(states, key=lambda s: order[s])
    assert "Blocked" in states
    assert "Weakened — hold, no adds" in sec
    fw = next(r for r in rows if r.startswith("| Falsifier watch"))
    assert "zzqx-1: Gross margin below 40%" in fw
    assert "zzqx-2: Customer count falls two quarters running" in fw


def test_links_are_whole_and_nothing_is_wrapped(bundle):
    _, _, md = _both(bundle)
    assert md.count(LONG_URL) == 2
    assert "<svg" not in md and "<div" not in md
    assert re.search(r"^Chart omitted: .*80% band", md, flags=re.M)


def test_no_rules_and_no_notes_still_export(tmp_db, mock_mode, rules_path):
    from api.report import build_report_html
    from api.report_md import build_report_md
    a = composer.analyze(SYM)
    md = build_report_md(a, [], [], generated=GENERATED, run_id=RUN)
    page = build_report_html(a, [], [], generated=GENERATED, run_id=RUN)
    assert "No rules set — add them on the Rules page" in md
    assert "No rules set — add them on the Rules page" in page
    meta = frontmatter.loads(md).metadata
    assert meta["position_shares"] is None and meta["position_value"] == "not held"
    assert "## Claude research discussions" not in md


# ─── the note's own Markdown ───────────────────────────────────────────────────

def test_note_headings_nest_under_the_note_and_fences_are_left_alone():
    from api.report_md import note_markdown
    out = note_markdown("# Top\n\n## Evidence\ntext\n\n```\n## inside\n```\n###### deep\n")
    assert out.split("\n")[0] == "#### Top"
    assert "##### Evidence" in out and "\n## inside\n" in out
    assert "###### deep" in out and "####### " not in out


def test_a_table_row_wrapped_over_lines_is_joined():
    from api.report_md import note_markdown
    src = ("| Claim | Source |\n|---|---|\n| Margin 44% | https://example.com/a/very/\n"
           "long/path.htm |\n| Next | row |\n\nAfter the table\nstays as written.\n")
    out = note_markdown(src)
    assert "| Margin 44% | https://example.com/a/very/long/path.htm |" in out
    assert "| Next | row |" in out
    assert "After the table\nstays as written." in out


def test_note_header_carries_the_same_labels_as_the_html(bundle):
    _, page, md = _both(bundle)
    htxt = _text(page)
    for label in ("Fictional research note", "2026-10-06 13:10", "earnings",
                  "Written 2026-10-06 — figures and facts in this note are as of that "
                  "date, not the report date."):
        assert label in htxt and label in md, label
    sec = md.split("## Claude research discussions (1)")[1]
    assert "### Fictional research note" in sec and "##### Evidence" in sec


# ─── section order ─────────────────────────────────────────────────────────────

def test_sections_come_in_the_html_s_order(bundle):
    a, disc, _ = bundle
    from api.report import build_report_html
    from api.report_md import build_report_md
    dec = [{"created_ts": "2026-11-20T10:00:00", "decision": "hold", "decision_price": 100.0,
            "current_price": 110.0, "pct_since": 10.0, "ticker": SYM}]
    page = build_report_html(a, disc, dec, generated=GENERATED, run_id=RUN)
    md = build_report_md(a, disc, dec, generated=GENERATED, run_id=RUN)
    cards = [html.unescape(h) for h in re.findall(
        r"class=['\"]card[^'\"]*['\"]>\s*<h2>(.*?)</h2>", page)]
    assert cards[0] == "My rules" and cards[-1] == "Claude research discussions (1)"
    assert "Recorded decisions" in cards and len(cards) >= 8
    heads = [h for h in re.findall(r"^## (.+)$", md, flags=re.M) if h in cards]
    assert heads == cards
    assert md.index("## Data as of") < md.index("## My rules")


# ─── the run: both formats from one stored bundle ──────────────────────────────

@pytest.fixture()
def api(tmp_db, mock_mode, rules_path, zz_account):
    from fastapi.testclient import TestClient
    from app import app
    _write_rules(rules_path)
    with TestClient(app) as c:
        yield c


def test_one_run_serves_both_formats(api):
    made = api.post(f"/api/analysis/{SYM}/report-run").json()
    run, name, generated = made["run"], made["name"], made["generated"]
    assert re.fullmatch(rf"TickerBands_{SYM}_\d{{4}}-\d\d-\d\d_\d{{4}}", name)
    assert dt.datetime.fromisoformat(generated).utcoffset() is not None
    page = api.get(f"/api/analysis/{SYM}/report", params={"run": run})
    md = api.get(f"/api/analysis/{SYM}/report.md", params={"run": run})
    assert page.status_code == 200 and md.status_code == 200
    assert md.headers["content-type"].startswith("text/markdown")
    assert "charset=utf-8" in md.headers["content-type"]
    assert f'filename="{name}.md"' in md.headers["content-disposition"]
    assert f"<title>{name}</title>" in page.text
    meta = frontmatter.loads(md.text).metadata
    assert meta["run"] == run and meta["generated"] == generated
    assert run in page.text and f"report.md?run={run}" in page.text
    price = re.search(r'^price: "?([^"\n]+)"?$', md.text, flags=re.M).group(1)
    assert price in _text(page.text)
    # asking again gives the same bytes: a stored run is not refetched
    assert api.get(f"/api/analysis/{SYM}/report.md", params={"run": run}).text == md.text
    # the run can be asked for again by id, and is then reused
    again = api.post(f"/api/analysis/{SYM}/report-run", params={"reuse": run}).json()
    assert again == made


def test_without_a_run_each_export_makes_its_own(api):
    md = api.get(f"/api/analysis/{SYM}/report.md")
    assert md.status_code == 200
    run = frontmatter.loads(md.text).metadata["run"]
    page = api.get(f"/api/analysis/{SYM}/report")
    assert page.status_code == 200 and "report.md?run=" in page.text
    assert run not in page.text
    # the .md's own run is stored, so its PDF twin can still be opened
    assert run in api.get(f"/api/analysis/{SYM}/report", params={"run": run}).text


def test_an_unknown_or_foreign_run_is_refused(api):
    for path in ("report", "report.md"):
        r = api.get(f"/api/analysis/{SYM}/{path}", params={"run": "nope"})
        assert r.status_code == 404 and "export again" in r.json()["detail"]
    run = api.post(f"/api/analysis/{SYM}/report-run").json()["run"]
    assert api.get("/api/analysis/ZZOT/report.md", params={"run": run}).status_code == 404
    fresh = api.post(f"/api/analysis/{SYM}/report-run", params={"reuse": "nope"}).json()
    assert fresh["run"] != "nope"


def test_only_the_last_runs_are_kept(api, monkeypatch):
    from api import routes
    monkeypatch.setattr(routes, "REPORT_RUNS_KEPT", 2)
    runs = [api.post(f"/api/analysis/{SYM}/report-run").json()["run"] for _ in range(3)]
    assert len(set(runs)) == 3
    assert api.get(f"/api/analysis/{SYM}/report.md", params={"run": runs[0]}).status_code == 404
    assert api.get(f"/api/analysis/{SYM}/report.md", params={"run": runs[2]}).status_code == 200
