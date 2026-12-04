"""
api/report_md.py — the research report as Markdown ("Download .md").

Why a second format: the PDF is made for reading; turned back into text it
loses its tables, breaks long URLs across lines and repeats page headers, so
a model reviewing it can misread a number. Markdown keeps the structure as
text.

Same content as api/report.py's HTML, section for section, and from the same
bundle (one report "run": analysis payload + discussions + decisions +
generated time), so the two files cannot disagree. Nothing here computes a
figure: every value is a report_view field's `display`, a Rules check row's
text, or a number passed through the same `num` / `money` helpers the HTML
uses.

Layout rules: YAML front matter first; real tables, one row per line (a "|"
in a cell is escaped, a line break becomes a space); URLs written whole;
the chart replaced by one line of text.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any

from analysis import news_relevance, research_quality
from api.report import FUND_ROWS, FUNDAMENTAL_ROWS, _RULE_STATE_WORD, money, num

_FENCE = re.compile(r"^\s*(```|~~~)")
_HEADING = re.compile(r"^(#{1,6})(\s+\S.*)$")
NOTE_HEADING_SHIFT = 3        # a note sits under "### <summary>": its "#" becomes "####"


# ─── small text helpers ────────────────────────────────────────────────────────

def text(v: Any) -> str:
    """A value as one line of prose: "—" for None (as the HTML's `esc`),
    line breaks and runs of spaces folded into one space."""
    if v is None:
        return "—"
    return re.sub(r"\s+", " ", str(v)).strip()


def cell(v: Any) -> str:
    """A value as one table cell: one line, "|" escaped."""
    return text(v).replace("|", "\\|")


def table(headers: list[str], rows: list[list[Any]]) -> str:
    """A Markdown table, each row on one line. "" when there are no rows."""
    if not rows:
        return ""
    out = ["| " + " | ".join(cell(h) for h in headers) + " |",
           "|" + "|".join(" --- " for _ in headers) + "|"]
    out += ["| " + " | ".join(cell(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def _warn(ws: list[str] | None) -> str:
    """The HTML's warning chips as text: each one prefixed "⚠"."""
    return " ".join(f"⚠ {text(w)}" for w in ws or [])


def _yaml(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    return '"' + text(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def front_matter(pairs: list[tuple[str, Any]]) -> str:
    return "---\n" + "\n".join(f"{k}: {_yaml(v)}" for k, v in pairs) + "\n---"


# ─── a research note's own Markdown ────────────────────────────────────────────

def _url_continues(row: str, nxt: str) -> bool:
    """Was a URL cut at the end of `row`, with `nxt` carrying on? Yes when
    the row ends inside a URL and either stops on a joining character or the
    next piece starts like a path. A guess — a note should keep a row on one
    line; this only repairs the common break."""
    m = re.search(r"https?://\S*$", row)
    if not m:
        return False
    first = nxt.split()[0] if nxt.split() else ""
    return (m.group(0)[-1] in "/-_.=&?%"
            or "/" in first
            or bool(re.search(r"\.(htm|html|pdf|xml|txt|json)$", first)))


def note_markdown(src: str | None) -> str:
    """A note's Markdown as written, made safe to sit inside the report:
    its headings are moved down so they nest under the note's own heading,
    and a table row that was wrapped over several lines is joined back into
    one. Code fences are left alone. No line is wrapped and no URL touched."""
    out: list[str] = []
    in_fence = False
    lines = (src or "").replace("\r\n", "\n").split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        if _FENCE.match(line):
            in_fence = not in_fence
            out.append(line)
            i += 1
            continue
        if in_fence:
            out.append(line)
            i += 1
            continue
        m = _HEADING.match(line)
        if m:
            out.append("#" * min(6, len(m.group(1)) + NOTE_HEADING_SHIFT) + m.group(2))
            i += 1
            continue
        st = line.strip()
        if st.startswith("|") and not st.endswith("|") and out and \
                out[-1].lstrip().startswith("|"):
            # inside a table whose rows end with "|": this row was cut short —
            # take the following lines until the row closes
            j, parts = i + 1, [line.rstrip()]
            while j < len(lines):
                nxt = lines[j].strip()
                if not nxt or nxt.startswith("|") or _FENCE.match(nxt) or _HEADING.match(nxt):
                    break
                parts.append(nxt)
                j += 1
                if nxt.endswith("|"):
                    break
            if len(parts) > 1 and parts[-1].endswith("|"):
                # a URL cut at a line end is put back together without a
                # space; other text gets one
                row = parts[0]
                for p in parts[1:]:
                    row += ("" if _url_continues(row, p) else " ") + p
                out.append(row)
                i = j
                continue
        out.append(line)
        i += 1
    return "\n".join(out).strip("\n")


# ─── sections ──────────────────────────────────────────────────────────────────

def _field_table(F: dict, keys: list[str]) -> str:
    """The HTML's field card as a table: label, value, basis note, warnings.
    Keys absent from the report view are skipped, as there."""
    rows = [[f.get("label"), f.get("display"), f.get("basis") or "",
             _warn(f.get("warnings"))]
            for f in (F.get(k) for k in keys) if f]
    return table(["Field", "Value", "Basis", "Notes"], rows)


def _section(title: str, body: str, extra: str = "") -> str:
    if not body and not extra:
        return ""
    return "\n\n".join(x for x in (f"## {title}", body, extra) if x)


def _my_rules_md(rc: dict | None) -> str:
    """The Rules check (docs/RULES_SPEC.md §3): the rows the HTML shows, in
    its order — blocked first."""
    if not rc:
        return ""
    status = rc.get("status")
    if status == "no_rules":
        return _section("My rules", text(rc.get("message")
                                          or "No rules set — add them on the Rules page"))
    if status == "error":
        return _section("My rules", f"⚠ {text(rc.get('error') or 'rules check failed')}")
    order = {"blocked": 0, "attention": 1, "unknown": 2, "ok": 3}
    rows = sorted(enumerate(rc.get("rows") or []),
                  key=lambda ir: (order.get(ir[1].get("state"), 9), ir[0]))
    body = []
    for _, r in rows:
        st = r.get("state") or "unknown"
        detail = [text(r["detail"])] if r.get("detail") else []
        if r.get("key") == "falsifier_watch":
            detail += [f"{text(i.get('id'))}: {text(i.get('text'))} — {text(i.get('display'))}"
                       for i in (r.get("inputs") or {}).get("items") or []]
        if r.get("warnings"):
            detail.append(_warn(r["warnings"]))
        if r.get("rule"):          # the HTML prints the rule under the check's name
            detail.append(f"Rule: {text(r['rule'])}")
        body.append([r.get("label"), _RULE_STATE_WORD.get(st, st), r.get("result"),
                     " · ".join(detail)])
    tbl = table(["Check", "State", "Result", "Detail"], body)
    notes = "\n\n".join(text(w) for w in rc.get("warnings") or [])
    foot = ("Your own rules, applied as written. The app is a referee, not an adviser: "
            "nothing here predicts direction or changes the verdict or the Setup Score.")
    return _section("My rules", tbl, "\n\n".join(x for x in (notes, foot) if x))


def _score_md(score: dict | None) -> str:
    if not score:
        return ""
    rows = [[c["component"].replace("_", " ")
             + (f" (n={c['sample_n']})" if c.get("sample_n") is not None else ""),
             num(c["value"]) if c["available"] else (c.get("status") or "no data"),
             num(c["weight_used_pct"], "%", 1) if c["available"] else "—",
             ("+" if c["points"] > 0 else "") + num(c["points"], "", 1)]
            for c in score["components"]]
    head = (f"**{num(score['score'], '', 1)}** · {text(score['lean'])} · conviction "
            f"×{num(score['vol_factor'])} · {score['components_available']}/"
            f"{score['components_total']} signals")
    return _section("Setup Score",
                    head + "\n\n" + table(["Signal", "Value", "Weight", "Points"], rows),
                    text(score["disclaimer"]))


def _stance_md(stance_f: dict) -> list[str]:
    """The verdict / stance strip item, as the HTML writes it."""
    chips = _warn(stance_f.get("warnings"))
    if not stance_f.get("value"):
        if stance_f.get("warnings"):
            return [f"- **Research stance:** none shown {chips}"]
        return []
    cond = []
    if stance_f.get("upgrade_if"):
        cond.append("Upgrade if: " + "; ".join(text(x) for x in stance_f["upgrade_if"]))
    if stance_f.get("downgrade_if"):
        cond.append("Downgrade if: " + "; ".join(text(x) for x in stance_f["downgrade_if"]))
    meta = [f"review by {stance_f['review_by']}" if stance_f.get("review_by") else "",
            f"confidence {stance_f['confidence']}" if stance_f.get("confidence") else ""]
    if any(meta):
        line = " · ".join(m for m in meta if m)
        cond.append(line[0].upper() + line[1:])
    when = str(stance_f.get("as_of") or "")[:10]
    trust_lbl = research_quality.TRUST_LABEL.get(stance_f.get("trust") or "")
    trust = f" · {trust_lbl}" if trust_lbl else ""
    sub: list[str] = []
    if stance_f.get("format") == "v6":
        owner_txt = " — ".join(text(x) for x in (stance_f.get("owner_line"),
                                                  stance_f.get("owner_note")) if x)
        if owner_txt:
            sub.append(owner_txt)
        if stance_f.get("value_basis"):
            sub.append(f"Value basis: {text(stance_f['value_basis'])}")
        for key, title in (("hard_flags", "Hard flags"), ("soft_signals", "Soft signals"),
                           ("watch_items", "Watch items")):
            xs = stance_f.get(key) or []
            if xs:
                sub.append(f"{title}: " + "; ".join(text(x) for x in xs))
        head = f"- **Research verdict ({when}){trust}:** {text(stance_f.get('display'))}"
    else:
        earlier = " · earlier format" if stance_f.get("format") == "earlier" else ""
        head = (f"- **Research stance ({when}){earlier}{trust}:** "
                f"{text(stance_f.get('display'))}")
    if chips:
        head += f" {chips}"
    return [head] + [f"  - {s}" for s in sub + cond]


def _chart_line(chart: list[dict], band: dict | None) -> str:
    """One line standing in for the 30-day chart: where the closes ran, and
    the band edges the chart draws as dashed lines."""
    if not chart or len(chart) < 2:
        return ""
    closes = [p["close"] for p in chart]
    first, last = chart[0], chart[-1]
    line = (f"Chart omitted: {len(chart)} daily closes from {money(first['close'])} "
            f"({text(first.get('date'))}) to {money(last['close'])} ({text(last.get('date'))}), "
            f"lowest {money(min(closes))}, highest {money(max(closes))}")
    if band:
        line += f"; 80% band drawn at {money(band['low'])} (low) and {money(band['high'])} (high)"
    return line + "."


def _discussions_md(a: dict, discussions: list[dict], basis: dict) -> str:
    if not discussions:
        return ""
    statuses = research_quality.prior_note_status(
        discussions, a.get("move"), basis, a.get("big_move_sessions"))
    parts = [f"## Claude research discussions ({len(discussions)})"]
    for d, st in zip(discussions, statuses):
        when = (d.get("created_ts") or "")[:10]
        stamp = (d.get("created_ts") or "")[:16].replace("T", " ")
        tags = " ".join(f"`{text(t)}`" for t in d.get("tags") or [])
        head = f"### {text(d.get('summary') or 'Discussion')} · {stamp}" + (f" {tags}" if tags else "")
        lines = [f"Written {when} — figures and facts in this note are as of that date, "
                 "not the report date."]
        t_lbl = research_quality.TRUST_LABEL.get(research_quality.trust(st["status"]) or "")
        if t_lbl:
            lines.append(f"Trust: {t_lbl}")
        if st["status"] == research_quality.INVALID:
            lines.append(f"⚠ INVALID — {text(st['reason'])}; do not build on this note")
        elif st["status"] == research_quality.SUPERSEDED:
            lines.append(f"⚠ SUPERSEDED — {text(st['reason'])}; do not build on this note")
        elif st["status"] == research_quality.STALE:
            lines.append(f"⚠ STALE — {text(st['reason'])}; it cannot reflect that move")
        parts += [head, "\n\n".join(lines), note_markdown(d.get("response_markdown"))]
    return "\n\n".join(p for p in parts if p)


# ─── the report ────────────────────────────────────────────────────────────────

def file_stem(symbol: str, generated: dt.datetime) -> str:
    """`TickerBands_ZZAA_2026-10-06_1430` — the name both formats share."""
    return f"TickerBands_{symbol}_{generated.strftime('%Y-%m-%d_%H%M')}"


def _account_total(a: dict, pos: dict) -> tuple[str | None, str | None]:
    """(display, basis) of the account total for the front matter — the one
    the Rules check's Position size row states, so the two cannot differ."""
    for r in (a.get("rules_check") or {}).get("rows") or []:
        tot = (r.get("inputs") or {}).get("account_total") if r.get("key") == "position_size" else None
        if tot is not None:
            return money(tot), "revalued at the report price (as in the Rules check)"
    if pos.get("account_total") is not None:
        return money(pos["account_total"]), "the broker's marks"
    return None, None


def build_report_md(a: dict, discussions: list[dict], decisions: list[dict],
                    generated: dt.datetime | None = None,
                    run_id: str | None = None) -> str:
    """The report as Markdown, from the same bundle `build_report_html`
    renders. Pure function. Section order is the HTML's."""
    sym = a["symbol"]
    q = a.get("quote") or {}
    rv = a.get("report_view") or {"fields": {}, "checks": [], "data_as_of": {}}
    F = rv.get("fields") or {}
    asof = rv.get("data_as_of") or {}
    basis = a.get("price_basis") or {}
    cov = a.get("band_coverage") or {}
    pos = a.get("position") or {}
    generated = generated or dt.datetime.now().astimezone()
    stance_f = F.get("claude_stance") or {}
    ah = F.get("after_hours") or {}
    failed = [c for c in (rv.get("checks") or []) if not c["ok"]]

    def disp(k: str) -> str:
        return text((F.get(k) or {}).get("display", "—"))

    has_stance = bool(stance_f.get("value"))
    owned = bool(pos.get("owned")) or (pos.get("qty") or 0) > 0
    qty = pos.get("qty") if owned else None
    if isinstance(qty, float) and qty.is_integer():
        qty = int(qty)
    front = front_matter([
        ("ticker", sym),
        ("name", q.get("name")),
        ("generated", generated.isoformat(timespec="seconds")),
        ("run", run_id),
        ("price_basis", basis.get("price_kind")),
        ("price_label", basis.get("price_label")),
        ("price", (F.get("price") or {}).get("display")),
        ("after_hours", ah.get("display") if ah.get("value") else None),
        ("statements_period", asof.get("statements")),
        ("news_window", asof.get("news")),
        ("verdict", (stance_f.get("verdict_label") or stance_f.get("display"))
         if has_stance else None),
        ("confidence", stance_f.get("confidence") if has_stance else None),
        ("verdict_as_of", (str(stance_f.get("as_of") or "")[:10] or None)
         if has_stance else None),
        ("verdict_trust", research_quality.TRUST_LABEL.get(stance_f.get("trust") or "")
         if has_stance else None),
        ("position_shares", qty),
        ("position_value", (F.get("position_value") or {}).get("display")),
        # the total the report's own figures use (Portfolio weight, the Rules
        # check): the account with this position revalued at the report
        # price; the broker's own total only when that is not available
        ("account_total", _account_total(a, pos)[0]),
        ("account_total_basis", _account_total(a, pos)[1]),
        ("snapshot", a.get("context_hash")),
    ])

    # ── header ───────────────────────────────────────────────────────────────
    head = [f"# TickerBands research snapshot — {sym}"
            + (f" ({text(q['name'])})" if q.get("name") else ""),
            f"Generated {generated.strftime('%B %d, %Y at %H:%M')} "
            f"({generated.isoformat(timespec='seconds')})"
            + (f" · run {run_id}" if run_id else "")
            + f" · snapshot {text(a.get('context_hash'))}",
            "\n".join([f"- **Price:** {disp('price')}",
                       f"- **Day move:** {disp('day_move')}"]
                      + ([f"- **Extended hours:** {text(ah['display'])}"]
                         if ah.get("value") else []))]

    # ── data as of + price-basis warnings + failed checks ────────────────────
    asof_md = "\n".join([
        "## Data as of",
        "",
        f"- Price: {text(asof.get('price'))} ({text(asof.get('as_of'))})",
        f"- Statements: {text(asof.get('statements'))}",
        f"- News: {text(asof.get('news'))}"])
    basis_warn = "\n".join(f"⚠ {text(w)}" for w in basis.get("warnings") or [])
    checks_md = ""
    if failed:
        checks_md = (f"**⚠ {len(failed)} consistency check(s) failed — the affected fields "
                     "are withheld (—)**\n\n"
                     + "\n".join(f"- {text(c['detail'])}" for c in failed))

    # ── the strip: range, move, earnings, verdict ────────────────────────────
    band_f, sig_f, earn_f = (F.get("band_next") or {}, F.get("day_move_sigma") or {},
                             F.get("earnings_next") or {})

    def strip_item(label: str, f: dict) -> str:
        chips = _warn(f.get("warnings"))
        return f"- **{label}:** {text(f.get('display', '—'))}" + (f" {chips}" if chips else "")

    strip = "\n".join(["## Range, move, earnings and verdict", "",
                       strip_item(text(band_f.get("label") or "80% expected range"), band_f),
                       strip_item("Move in σ", sig_f),
                       strip_item("Next earnings", earn_f)]
                      + _stance_md(stance_f))
    cov_line = (f"This exact band construction held {cov.get('covered_pct')}% of "
                f"{cov.get('days'):,} backtested days"
                + (" (basket-wide figure)" if cov.get("scope") == "basket_overall" else "")
                if cov else "")

    # ── the cards, in the HTML's order ───────────────────────────────────────
    kind = a.get("security_kind") or rv.get("security_kind") or "stock"
    if kind == "fund" or any(f.get("group") == "fund" for f in F.values()):
        fund_md = _section("Fund (at the report price)", _field_table(F, FUND_ROWS))
    else:
        fund_md = _section("Fundamentals (at the report price)",
                           _field_table(F, FUNDAMENTAL_ROWS))
    val_md = _section("Valuation vs its own history",
                      _field_table(F, ["valuation_now", "valuation_points", "valuation_range"]))
    opt_md = _section("Options positioning",
                      _field_table(F, ["put_call", "atm_iv", "implied_move", "implied_vs_band"]))

    hf = F.get("headlines") or {}
    items = hf.get("items") or []
    if items:
        head_md = "\n".join(
            f"- {text(h['headline'])} ({text(h.get('source'))}"
            + (f", {news_relevance.ny_date(h['ts']).strftime('%b %d')}" if h.get("ts") else "")
            + ")" for h in items[:6])
    else:
        head_md = (f"No headlines about {sym} in the feed window ({text(hf.get('basis') or '')}); "
                   f"{text(hf.get('display') or '')}.")
    news_md = _section(
        "News", _field_table(F, ["move_cause", "regulatory", "news_sentiment", "claude_news"]),
        f"{hf.get('display', '')} · {hf.get('basis', '')}\n\n{head_md}")
    ctx_md = _section("Context", _field_table(F, [
        "beta", "correlation", "week52", "rv20", "social", "analyst_mix", "analyst_actions",
        "earnings_next", "position_value", "position_pl", "position_day_pl",
        "position_weight"]))

    dec_md = ""
    if decisions:
        dec_md = _section("Recorded decisions", table(
            ["When", "Call", "Price then", "At report price", "Since"],
            [[d["created_ts"][:10], str(d["decision"]).upper(), money(d["decision_price"]),
              money(d["current_price"]), num(d["pct_since"], "%")] for d in decisions]))

    footer = (
        "---\n\nTickerBands research & education report — not investment advice. This tool "
        "does not predict price direction: across ~9,600 backtested predictions, 1-day "
        "direction from these signals performed at ~coin-flip. The expected range is the "
        "only calibrated quantity shown" + (f" ({cov_line})" if cov_line else "") + ". "
        f"Every figure above is computed at one report price ({text(asof.get('price'))}) and "
        "cross-checked; \"—\" with a ⚠ note means a figure was withheld rather than shown "
        "wrong. Field definitions: docs/REPORT_FIELDS.md · Generated by TickerBands. "
        "This file and the PDF of the same run are two renderings of the same data.")

    parts = [front, *head, asof_md, basis_warn, checks_md, strip, cov_line,
             _chart_line(a.get("chart") or [], a.get("band")),
             _my_rules_md(a.get("rules_check")), _score_md(a.get("setup_score")),
             fund_md, val_md, opt_md, news_md, ctx_md, dec_md,
             _discussions_md(a, discussions, basis), footer]
    return "\n\n".join(p for p in parts if p) + "\n"
