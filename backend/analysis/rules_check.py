"""
analysis/rules_check.py — the user's own rules applied to one ticker
(docs/RULES_SPEC.md §3) and to the whole account (§5).

Pure functions: everything comes in as arguments (the rules store, the
account, the report price, the ≥2σ sessions, filings and regulatory
headlines, account transactions, the research note's falsifier watch, the
clock). The app is a referee, not an adviser: each row says which rule
applies and the number behind it; nothing is estimated, and a row whose
input is missing, stale or withheld is "—" (`state: "unknown"`) with what
is missing. Nothing here feeds the Setup Score, the verdict or any signal.

Row: {key, label, result, detail, state, value, inputs, rule, warnings}
with state ∈ ok · blocked · attention · unknown.
"""
from __future__ import annotations

import datetime as dt
import math
from typing import Any

from analysis import market_clock as mc
from analysis.rules_store import STATUSES, norm_symbol

BIG_MOVE_SIGMA = 2.0
NO_RULES_MESSAGE = "No rules set — add them on the Rules page"
OTHER_ACCOUNTS = "purchases in other accounts are not visible"
NEWS_LIMIT = "the news part relies on the headline feed and filings (not a full news search)"
COOLING_ANY_TRADE = ("the wait applies to any news-driven trade — a sale as well as an add "
                     "(room to add shows the add side)")

LABELS = {
    "written_reason": "Written reason", "status": "Status", "review": "Review",
    "position_size": "Position size", "group_size": "Group size",
    "room_to_add": "Room to add", "cooling_off": "Cooling-off",
    "purchase_this_month": "Purchase this month", "tax": "Tax",
    "falsifier_watch": "Falsifier watch",
}
ROW_ORDER = tuple(LABELS)

STATUS_LINES = {
    "intact": ("Intact — hold; adds allowed within the other rules", "ok"),
    "weakened": ("Weakened — hold, no adds", "blocked"),
    "broken": ("Broken — your rule says sell, or record why you are overriding it", "blocked"),
    "unproven": ("Unproven — hold; adds only in planned steps", "attention"),
    "no_thesis": ("No thesis — write a reason or plan the exit (no adds)", "blocked"),
}
NO_ADD_STATUSES = {"weakened", "broken", "no_thesis"}


# ─── small helpers ─────────────────────────────────────────────────────────────

def _money0(v: float) -> str:
    return f"${v:,.0f}"


def _money(v: float | None) -> str:
    return "—" if v is None else f"${v:,.2f}"


def _f(x: Any) -> float | None:
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def _date(v: Any) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(v)[:10])
    except (TypeError, ValueError):
        return None


def _row(key: str, result: str, state: str, detail: str = "", value: Any = None,
         inputs: dict | None = None, rule: str = "", warnings: list[str] | None = None,
         **extra) -> dict[str, Any]:
    return {"key": key, "label": LABELS.get(key, key), "result": result, "detail": detail,
            "state": state, "value": value, "inputs": inputs or {}, "rule": rule,
            "warnings": list(warnings or []), **extra}


def _unknown(key: str, missing: str, rule: str = "", **inputs) -> dict[str, Any]:
    return _row(key, "—", "unknown", missing, None, inputs, rule)


def limit_state(pct: float, cap: float, tol: float) -> str:
    """"at" when |value − cap| ≤ tolerance (blocks adding), "over" above,
    else "under" (spec §3, "At the limit")."""
    if abs(pct - cap) <= tol + 1e-9:
        return "at"
    return "over" if pct > cap else "under"


def fmt_wait(t: dt.datetime) -> str:
    """'Tue Mar 11, 4:00 PM ET' (New York)."""
    t = mc.to_ny(t)
    return f"{t:%a %b} {t.day}, {t.strftime('%I:%M %p').lstrip('0')} ET"


def _add_hours(t: dt.datetime, hours: float) -> dt.datetime:
    """Clock hours — real elapsed time, nothing skipped (weekends count; a
    daylight-saving change does not stretch or shrink the wait)."""
    return (t.astimezone(dt.timezone.utc) + dt.timedelta(hours=hours)).astimezone(mc.NY)


def _close_dt(d: dt.date) -> dt.datetime:
    return mc.to_ny(dt.datetime.combine(d, mc.close_time(d)))


def _end_of_day(d: dt.date) -> dt.datetime:
    return mc.to_ny(dt.datetime.combine(d + dt.timedelta(days=1), dt.time(0, 0)))


# ─── lots (FIFO) ───────────────────────────────────────────────────────────────

_LOT_TYPES = ("buy", "sell", "transfer_in", "transfer_out", "restated")
_LOT_IN = ("buy", "transfer_in", "restated")


def rebuild_lots(symbol: str, transactions: list[dict] | None,
                 held_qty: float | None) -> dict[str, Any]:
    """Lots for `symbol`, rebuilt FIFO from the account transactions.
    Shares held that the recorded buys and transfers do not explain (bought
    before the transaction window, vested, moved in without a record) are
    one "unknown lot" placed first, with no date and no cost.
    → {"lots": [{date, qty, cost, source}], "unexplained_qty", "warnings"}"""
    sym = norm_symbol(symbol)
    rel = sorted((t for t in transactions or []
                  if norm_symbol(t.get("symbol")) == sym and t.get("type") in _LOT_TYPES
                  and _f(t.get("qty"))),
                 key=lambda t: (str(t.get("date") or ""), t["type"] not in _LOT_IN))
    # a "restated" row states the whole position again with its cost:
    # anything recorded before the latest one is already inside it
    last = max((str(t.get("date") or "") for t in rel if t["type"] == "restated"),
               default=None)
    if last:
        rel = [t for t in rel if str(t.get("date") or "") > last
               or (str(t.get("date") or "") == last and t["type"] == "restated")]
    net = 0.0
    for t in rel:
        q = abs(_f(t["qty"]) or 0.0)
        net += q if t["type"] in _LOT_IN else -q
    held = _f(held_qty) or 0.0
    opening = held - net
    warnings: list[str] = []
    lots: list[dict[str, Any]] = []
    if opening > 1e-6:
        lots.append({"date": None, "qty": round(opening, 6), "cost": None,
                     "source": "unknown lot — no purchase record in the transactions"})
    elif opening < -1e-6:
        warnings.append(f"the transactions record {abs(opening):g} more share(s) than are "
                        "held — lots may be incomplete")
    for t in rel:
        q = abs(_f(t["qty"]) or 0.0)
        if t["type"] in _LOT_IN:
            lots.append({"date": str(t.get("date"))[:10], "qty": q,
                         "cost": _f(t.get("price")) if t["type"] == "buy" or t.get("price")
                         else None,
                         "source": {"buy": "buy", "restated": "re-recorded by the broker"}
                         .get(t["type"], "transferred in")})
        else:
            while q > 1e-9 and lots:
                take = min(q, lots[0]["qty"])
                lots[0]["qty"] -= take
                q -= take
                if lots[0]["qty"] <= 1e-9:
                    lots.pop(0)
    for lt in lots:
        lt["qty"] = round(lt["qty"], 6)
    return {"lots": lots, "unexplained_qty": round(max(opening, 0.0), 6),
            "warnings": warnings}


SPLIT_NOTE = "a stock split is on record — per-lot figures not rebuilt"


def split_dates(symbol: str, transactions: list[dict] | None) -> list[str]:
    """Dates of stock splits on record for `symbol` in the transactions (a
    transaction typed "split", or one whose description names a split)."""
    sym = norm_symbol(symbol)
    return sorted({str(t.get("date") or "")[:10] for t in transactions or []
                   if norm_symbol(t.get("symbol")) == sym
                   and (t.get("type") == "split"
                        or "split" in str(t.get("description") or "").lower())})


def _dividends_by_day(transactions: list[dict] | None) -> dict[tuple[str, str], list[float]]:
    out: dict[tuple[str, str], list[float]] = {}
    for t in transactions or []:
        if t.get("type") == "dividend" and _f(t.get("amount")) is not None:
            out.setdefault((str(t.get("date") or "")[:10], norm_symbol(t.get("symbol"))),
                           []).append(abs(_f(t["amount"])))
    return out


def is_reinvestment(t: dict, divs: dict[tuple[str, str], list[float]]) -> bool:
    """A buy that reinvests a dividend: described as a reinvestment, or on
    the date of a dividend of the same symbol for the same amount."""
    if t.get("type") != "buy":
        return False
    if "reinvest" in str(t.get("description") or "").lower():
        return True
    amounts = divs.get((str(t.get("date") or "")[:10], norm_symbol(t.get("symbol"))))
    if not amounts:
        return False
    q, px = _f(t.get("qty")), _f(t.get("price"))
    cands = [abs(a) for a in (_f(t.get("amount")), q * px if q and px else None) if a]
    return any(abs(c - a) <= max(0.01, 0.005 * a) for c in cands for a in amounts)


# ─── the pieces ────────────────────────────────────────────────────────────────

def merge_positions(positions: list[dict] | None) -> dict[str, dict]:
    """symbol → one position, summed across linked accounts: quantity,
    market value and cost basis (cost basis None when any account holding
    the symbol has none)."""
    out: dict[str, dict] = {}
    for p in positions or []:
        s = norm_symbol(p.get("symbol"))
        if not s:
            continue
        if s not in out:
            out[s] = {**p, "symbol": s, "qty": _f(p.get("qty")) or 0.0,
                      "market_value": _f(p.get("market_value")) or 0.0,
                      "cost_basis": _f(p.get("cost_basis")), "accounts": 1}
            continue
        m = out[s]
        m["qty"] += _f(p.get("qty")) or 0.0
        m["market_value"] += _f(p.get("market_value")) or 0.0
        cb = _f(p.get("cost_basis"))
        m["cost_basis"] = None if cb is None or m["cost_basis"] is None else m["cost_basis"] + cb
        m["accounts"] += 1
    return out


def _holding(doc: dict, sym: str) -> dict | None:
    return next((h for h in doc.get("holdings") or [] if h.get("symbol") == sym), None)


def _sizes(sym: str, doc: dict, ctx: dict) -> dict[str, Any]:
    """Position value at the report price ÷ account total revalued the way
    the report's own Portfolio weight is (account total − broker mark +
    revalued position), plus every group containing the symbol."""
    lim = doc["limits"]
    acct = ctx.get("account")
    if not acct:
        return {"missing": ctx.get("account_missing") or "no account connected"}
    if ctx.get("account_stale"):
        return {"missing": ctx["account_stale"]}
    price = _f(ctx.get("price"))
    if price is None:
        why = ctx.get("price_missing") or "no price"
        return {"missing": f"report price withheld — {why}"}
    positions = merge_positions(acct.get("positions"))
    p = positions.get(sym) or {}
    qty = _f(p.get("qty")) or 0.0
    bmv = _f(p.get("market_value")) or 0.0
    val = qty * price
    tot_b = _f(acct.get("total_value"))
    if not tot_b:
        return {"missing": "account total not available"}
    total = tot_b - bmv + val
    if total <= 0:
        return {"missing": "account total is zero"}
    pct = val / total * 100
    cap, tol = float(lim["single_stock_cap_pct"]), float(lim["at_limit_tolerance_pct"])
    gcap = float(lim["related_group_cap_pct"])
    groups = []
    for name, members in (doc.get("groups") or {}).items():
        mem = [norm_symbol(m) for m in members or []]
        if sym not in mem:
            continue
        gsum = val + sum(_f((positions.get(m) or {}).get("market_value")) or 0.0
                         for m in mem if m != sym)
        gpct = gsum / total * 100
        groups.append({"name": name, "members": mem, "value": round(gsum, 2),
                       "pct": gpct, "state": limit_state(gpct, gcap, tol),
                       "room": max(0.0, gcap / 100 * total - gsum)})
    return {"missing": None, "held": qty > 0, "qty": qty, "price": price, "value": val,
            "broker_value": bmv, "total": total, "pct": pct, "cap": cap, "tol": tol,
            "gcap": gcap, "state": limit_state(pct, cap, tol),
            "room": max(0.0, cap / 100 * total - val),
            "cash": _f(acct.get("cash")), "cost_basis": _f(p.get("cost_basis")),
            "groups": groups}


def _cooling(doc: dict, ctx: dict, now: dt.datetime) -> dict[str, Any]:
    hours = float(doc["limits"]["cooling_off_hours_after_news"])
    sessions = ctx.get("sessions")
    if sessions == "not_checked":
        return {"checked": False, "missing": None, "active": None, "waits": [], "notes": []}
    if sessions is None:
        return {"checked": True, "missing": ctx.get("sessions_missing")
                or "daily bars not available — ≥2σ sessions unknown"}
    waits, notes = [], []
    for s in sessions:
        d, z = _date(s.get("session_date")), _f(s.get("z"))
        if d is None or z is None or abs(z) < BIG_MOVE_SIGMA:
            continue
        if s.get("market_net_pct") is not None:
            notes.append(f"the {d.isoformat()} session ({z:+.1f}σ) was a market-wide move "
                         f"(net of the market {float(s['market_net_pct']):+.1f}%) — no wait")
            continue
        waits.append({"cause": f"≥2σ session {d.isoformat()} ({z:+.1f}σ)",
                      "until": _add_hours(_close_dt(d), hours)})
    for f in ctx.get("filings") or []:
        d = _date(f.get("date"))
        if d is None:
            continue
        form = str(f.get("form") or "")
        if form.startswith("8-K") and "2.02" in str(f.get("items") or ""):
            cause = f"results release (8-K item 2.02) dated {d.isoformat()}"
        elif f.get("red_flag"):
            cause = (f"red-flag filing ({form}{': ' + str(f['desc']) if f.get('desc') else ''})"
                     f" dated {d.isoformat()}")
        else:
            continue
        waits.append({"cause": cause, "until": _add_hours(_end_of_day(d), hours)})
    for h in ctx.get("regulatory_hits") or []:
        d = _date(h.get("date"))
        if d is None or h.get("commentary"):
            continue
        # a headline is a prompt, not a block: a widely covered company has
        # one most days, and the app cannot know what a trade reacts to
        waits.append({"cause": f"regulatory headline dated {d.isoformat()}: "
                               f"\"{str(h.get('headline') or '')[:90]}\"",
                      "until": _add_hours(_end_of_day(d), hours), "soft": True})
    uniq: dict[str, dict] = {}
    for w in waits:                       # the same headline twice in the feed is one cause
        uniq.setdefault(w["cause"], w)
    live = [w for w in uniq.values() if w["until"] > now]
    active = [w for w in live if not w.get("soft")]
    soft = [w for w in live if w.get("soft")]
    latest = max(active, key=lambda w: w["until"]) if active else None
    return {"checked": True, "missing": None, "active": latest, "waits": active,
            "soft": soft, "notes": notes, "hours": hours}


SINGLE_STOCK_KINDS = ("conviction", "undecided", "exit")
FUND_KINDS = ("core_fund", "fund", "cash", "cash_fund")
# broker instrument types that are a single company's shares / that are not
_STOCK_TYPES = ("EQUITY",)
_FUND_TYPES = ("COLLECTIVE_INVESTMENT", "ETF", "MUTUAL_FUND", "FIXED_INCOME",
               "CASH_EQUIVALENT", "INDEX")


def purchase_class(sym: str, doc: dict, tx_type: str | None,
                   pos_type: str | None) -> tuple[bool, str]:
    """Does a buy of `sym` use the month's purchase → (counts, why).
    The exempt list first; then the scope ("all" counts everything else);
    for single stocks the user's own entry decides (kind), then the broker's
    instrument type on the transaction, then on the position; a type nobody
    states counts — the rule is not loosened by a gap in the data."""
    lim = doc["limits"]
    if sym in (lim.get("purchase_limit_exempt") or []):
        return False, "on your exempt list"
    if (lim.get("purchase_limit_scope") or "single_stocks") == "all":
        return True, ""
    kind = str((_holding(doc, sym) or {}).get("kind") or "").strip().lower()
    if kind in FUND_KINDS:
        return False, "a core fund in your rules" if kind == "core_fund" else "a fund in your rules"
    if kind in SINGLE_STOCK_KINDS:
        return True, ""
    typ = str(tx_type or pos_type or "").upper()
    if typ in _FUND_TYPES:
        return False, "a fund"
    if typ in _STOCK_TYPES:
        return True, ""
    return True, "type not known — counted"


def _purchases(doc: dict, ctx: dict, now: dt.datetime) -> dict[str, Any]:
    tx = ctx.get("transactions")
    if tx is None:
        return {"missing": ctx.get("transactions_missing") or "transactions not available"}
    month = now.strftime("%Y-%m")
    divs = _dividends_by_day(tx)
    pos_types = {s: p.get("asset_type") for s, p in merge_positions(
        (ctx.get("account") or {}).get("positions")).items()}
    seen, buys, reinvested, skipped = set(), [], [], []
    for t in sorted(tx, key=lambda t: str(t.get("date") or "")):
        if t.get("type") != "buy" or str(t.get("date") or "")[:7] != month:
            continue
        k = (str(t["date"])[:10], norm_symbol(t.get("symbol")))
        if is_reinvestment(t, divs):        # a dividend reinvestment is not a purchase decision
            reinvested.append({"date": k[0], "symbol": k[1]})
            continue
        if k in seen:
            continue
        seen.add(k)
        counts, why = purchase_class(k[1], doc, t.get("asset_type"), pos_types.get(k[1]))
        entry = {"date": k[0], "symbol": k[1], "asset_type": t.get("asset_type")
                 or pos_types.get(k[1]), **({"note": why} if why else {})}
        (buys if counts else skipped).append(entry)
    mx = int(doc["limits"]["max_new_purchases_per_month"])
    scope = doc["limits"].get("purchase_limit_scope")
    return {"missing": None, "buys": buys, "max": mx, "used": len(buys) >= mx,
            "month": month, "from": ctx.get("transactions_from"), "reinvested": reinvested,
            "skipped": skipped, "scope": scope or "single_stocks", "scope_assumed": scope is None,
            "exempt": list(doc["limits"].get("purchase_limit_exempt") or [])}


# ─── rows ──────────────────────────────────────────────────────────────────────

def _written_reason_row(h: dict | None) -> dict:
    rule = "A written reason and at least two business falsifiers before buying"
    if not h or not str(h.get("reason") or "").strip():
        return _row("written_reason", "No written reason", "attention",
                    "Write a reason and two business falsifiers (price is not a falsifier) "
                    "on the Rules page.", rule=rule, inputs={"has_entry": bool(h)})
    n = len(h.get("falsifiers") or [])
    suffix = []
    if not h.get("confirmed_by_user"):
        suffix.append("draft, not yet confirmed")
    if h.get("falsifiers_required", True) and n < 2:
        suffix.append("fewer than two falsifiers")
    result = "Reason on file" + (" — " + "; ".join(suffix) if suffix else "")
    detail = str(h["reason"]).strip() + (f" ({n} falsifier{'s' if n != 1 else ''}"
                                         + ("" if h.get("falsifiers_required", True)
                                            else ", not required for this holding") + ")")
    return _row("written_reason", result, "attention" if suffix else "ok", detail,
                value=n, rule=rule,
                inputs={"reason": h.get("reason"), "falsifiers": n,
                        "falsifiers_required": h.get("falsifiers_required", True),
                        "confirmed_by_user": bool(h.get("confirmed_by_user"))})


def _status_row(h: dict | None) -> dict:
    rule = "Status labels: intact · weakened (no adds) · broken (sell) · unproven · no_thesis"
    if not h:
        return _row("status", "No rules entry — treated as no thesis (no adds)", "attention",
                    "Add this ticker on the Rules page to give it a status.", rule=rule)
    st = h.get("status")
    line, state = STATUS_LINES.get(st, (f"Unknown status '{st}'", "unknown"))
    return _row("status", line, state, str(h.get("status_note") or ""), value=st,
                rule=rule, inputs={"status": st, "status_note": h.get("status_note")})


def _review_row(h: dict | None, lim: dict, today: dt.date) -> dict:
    mx = int(lim["review_max_days"])
    rule = f"Review each holding by its review date and at least every {mx} days"
    if not h:
        return _unknown("review", "no rules entry for this ticker", rule)
    nxt, last = _date(h.get("next_review")), _date(h.get("last_reviewed"))
    overdue = []
    if nxt and nxt < today:
        overdue.append(nxt)
    if last and last + dt.timedelta(days=mx) < today:
        overdue.append(last + dt.timedelta(days=mx))
    inputs = {"next_review": h.get("next_review"), "last_reviewed": h.get("last_reviewed"),
              "review_max_days": mx}
    if overdue:
        since = min(overdue)
        why = (f"last reviewed {last.isoformat()}, more than {mx} days ago"
               if last and since == last + dt.timedelta(days=mx) else
               f"next review was due {nxt.isoformat()}" if nxt else "")
        return _row("review", f"Review overdue since {since.isoformat()}", "attention", why,
                    value=(today - since).days, inputs=inputs, rule=rule)
    if nxt:
        days = (nxt - today).days
        return _row("review", f"Next review {nxt.isoformat()} ({days} days)", "ok",
                    f"last reviewed {last.isoformat()}" if last else "", value=days,
                    inputs=inputs, rule=rule)
    return _row("review", "No review date set", "attention",
                "Set a next review date on the Rules page.", inputs=inputs, rule=rule)


def _position_row(sz: dict, lim: dict) -> dict:
    cap = float(lim["single_stock_cap_pct"])
    rule = f"Single stock ≤ {cap:g}% of the account"
    if sz.get("missing"):
        return _unknown("position_size", sz["missing"], rule)
    pct, st = sz["pct"], sz["state"]
    if st == "at":
        result, state = f"{pct:.1f}% of account, at the {cap:g}% limit", "blocked"
    elif st == "over":
        result, state = f"{pct:.1f}% of account, over the {cap:g}% limit", "blocked"
    else:
        result, state = f"{pct:.1f}% of account (limit {cap:g}%)", "ok"
    detail = (f"{sz['qty']:,.4g} sh × {_money(sz['price'])} = {_money(sz['value'])} of "
              f"{_money(sz['total'])} (the report's position value and account total, "
              "revalued at the report price)" if sz["held"]
              else f"not held — account total {_money(sz['total'])}")
    return _row("position_size", result, state, detail, value=pct, rule=rule,
                inputs={"position_value": sz["value"], "account_total": sz["total"],
                        "qty": sz["qty"], "price": sz["price"], "cap_pct": cap,
                        "tolerance_pct": sz["tol"], "limit_state": st})


def _group_row(sz: dict, lim: dict) -> dict:
    gcap = float(lim["related_group_cap_pct"])
    rule = f"Related group ≤ {gcap:g}% of the account"
    if sz.get("missing"):
        return _unknown("group_size", sz["missing"], rule)
    gs = sz["groups"]
    if not gs:
        return _row("group_size", "Not in any group", "ok", "", rule=rule,
                    inputs={"groups": []})
    parts = []
    for g in gs:
        if g["state"] == "at":
            parts.append(f"{g['name']} group {g['pct']:.1f}%, at the {gcap:g}% limit")
        elif g["state"] == "over":
            parts.append(f"{g['name']} group {g['pct']:.1f}%, over the {gcap:g}% limit")
        else:
            parts.append(f"{g['name']} group {g['pct']:.1f}% (limit {gcap:g}%)")
    blocked = any(g["state"] in ("at", "over") for g in gs)
    detail = "; ".join(f"{g['name']}: {', '.join(g['members'])} = {_money(g['value'])}"
                       for g in gs) + (" (this ticker at the report price, the others at "
                                       "the broker's marks)")
    return _row("group_size", " · ".join(parts), "blocked" if blocked else "ok", detail,
                value=max(g["pct"] for g in gs), rule=rule,
                inputs={"groups": [{k: g[k] for k in ("name", "members", "value", "pct",
                                                      "state")} for g in gs],
                        "cap_pct": gcap, "account_total": sz["total"]})


def room_to_add(h: dict | None, doc: dict, sz: dict, cooling: dict | None,
                purchases: dict | None) -> dict[str, Any]:
    """The smallest of: dollars to the position cap, dollars to each group
    cap, max_new_purchase_pct of the account, cash above the floor — zero
    when the status blocks adds, rule 1 is not met (no written reason, or
    fewer than two falsifiers where they are required), a cooling-off wait
    is running or the month's purchase is used. Blocking order (spec §3):
    status → written reason → cooling-off → purchase used → position cap →
    group cap → cash floor.
    Shares are rounded down at the report price."""
    lim, en = doc["limits"], doc["enabled"]
    out: dict[str, Any] = {"amount_usd": None, "shares": None, "price": sz.get("price"),
                           "binding": None, "reason": None, "reason_key": None,
                           "candidates": [], "missing": None, "notes": []}

    def zero(key: str, reason: str, long: str) -> dict:
        out.update({"amount_usd": 0.0, "shares": 0, "reason": reason, "reason_key": key,
                    "reason_long": long})
        return out

    status = (h or {}).get("status")
    if not h or not str(h.get("reason") or "").strip() and status in (None, "no_thesis"):
        return zero("status", "no written reason — no adds",
                    "no written reason (treated as no thesis)")
    if status in NO_ADD_STATUSES:
        word = "no thesis" if status == "no_thesis" else status
        return zero("status", f"status {word} — no adds", f"status {word} (no adds)")
    if en.get("written_reason", True):     # rule 1: a reason and two falsifiers before buying
        if not str(h.get("reason") or "").strip():
            return zero("written_reason", "no written reason — no adds", "no written reason")
        if h.get("falsifiers_required", True) and len(h.get("falsifiers") or []) < 2:
            return zero("written_reason", "fewer than two falsifiers — no adds",
                        "fewer than two falsifiers")
    if en.get("cooling_off", True) and cooling and cooling.get("active"):
        w = fmt_wait(cooling["active"]["until"])
        return zero("cooling_off", f"cooling-off wait until {w}",
                    f"cooling-off wait until {w}")
    if en.get("purchase_this_month", True) and purchases and purchases.get("used") is True:
        return zero("purchase_used", "this month's purchase is used",
                    "this month's purchase is used")
    missing = []
    if sz.get("missing"):
        missing.append(sz["missing"])
    if en.get("purchase_this_month", True) and (purchases or {}).get("missing"):
        missing.append(purchases["missing"] + " — whether this month's purchase is used "
                       "is not known")
    if en.get("cooling_off", True) and cooling and cooling.get("missing"):
        missing.append(cooling["missing"])
    if missing:
        out["missing"] = "; ".join(missing)
        return out
    if status == "unproven":
        out["notes"].append("status unproven — adds only in planned steps")
    if cooling and cooling.get("checked") is False:
        out["notes"].append("cooling-off not checked here — open the ticker's page")
    cap = float(lim["single_stock_cap_pct"])
    if sz["state"] in ("at", "over"):
        return zero("position_cap", f"position {sz['state']} its limit",
                    f"position {sz['state']} its {cap:g}% limit")
    for g in sz["groups"]:
        if g["state"] in ("at", "over"):
            return zero("group_cap", f"{g['name']} group {g['state']} its limit",
                        f"{g['name']} group {g['state']} its "
                        f"{float(lim['related_group_cap_pct']):g}% limit")
    floor = float(lim["cash_floor_usd"])
    cash = sz.get("cash")
    if cash is None:
        out["missing"] = "cash balance not available"
        return out
    cands = [("position_cap", f"{cap:g}% position cap", sz["room"])]
    cands += [("group_cap", f"{g['name']} group cap", g["room"]) for g in sz["groups"]]
    cands.append(("max_new_purchase", f"{float(lim['max_new_purchase_pct']):g}% "
                  "new-purchase limit", float(lim["max_new_purchase_pct"]) / 100 * sz["total"]))
    cands.append(("cash_floor", f"cash above the {_money0(floor)} floor",
                  max(0.0, cash - floor)))
    out["candidates"] = [{"key": k, "label": lbl, "amount_usd": round(a, 2)}
                         for k, lbl, a in cands]
    key, label, amt = min(cands, key=lambda c: c[2])
    amt = round(max(0.0, amt), 2)
    if amt <= 0:
        reasons = {"cash_floor": ("cash at or below the floor",
                                  f"cash {_money0(cash)} at or below the {_money0(floor)} floor"),
                   "max_new_purchase": ("new-purchase limit is 0%", "new-purchase limit is 0%"),
                   "position_cap": ("position at its limit", f"position at its {cap:g}% limit"),
                   "group_cap": ("group at its limit", "group at its limit")}
        r, long = reasons[key]
        return zero(key, r, long)
    price = sz["price"]
    out.update({"amount_usd": amt, "binding": key, "binding_label": label,
                "shares": int(math.floor(amt / price + 1e-9)) if price else None,
                "price": price or None})
    return out


def _room_row(ra: dict) -> dict:
    rule = "Adds stay inside every cap, the new-purchase limit and the cash floor"
    if ra.get("missing"):
        return _unknown("room_to_add", ra["missing"], rule)
    notes = "; ".join(ra.get("notes") or [])
    if ra["amount_usd"] == 0:
        return _row("room_to_add", f"No room — {ra['reason_long']}", "blocked", notes,
                    value=0.0, rule=rule, inputs={"reason_key": ra["reason_key"]})
    cands = " · ".join(f"{c['label']} {_money0(c['amount_usd'])}" for c in ra["candidates"])
    detail = f"smallest of: {cands}" + (f"; {notes}" if notes else "")
    # no price (an entry not held, on the overview) → dollars only, no share count
    result = (f"{_money0(ra['amount_usd'])} ({ra['shares']} share{'' if ra['shares'] == 1 else 's'} at {_money(ra['price'])})"
              if ra.get("shares") is not None and ra.get("price") else
              _money0(ra["amount_usd"]))
    return _row("room_to_add", result,
                "attention" if ra.get("notes") else "ok", detail, value=ra["amount_usd"],
                rule=rule, inputs={"binding": ra["binding"], "candidates": ra["candidates"],
                                   "shares": ra["shares"], "price": ra["price"]})


def _cooling_row(c: dict, lim: dict) -> dict:
    hours = float(lim["cooling_off_hours_after_news"])
    rule = f"Wait {hours:g} hours after news before a news-driven trade"
    if c.get("missing"):
        return _unknown("cooling_off", c["missing"], rule)
    if c.get("checked") is False:
        return _unknown("cooling_off", "not checked on this page — open the ticker", rule)
    notes = list(c.get("notes") or [])
    if c.get("active"):
        a = c["active"]
        causes = "; ".join(f"{w['cause']} → until {fmt_wait(w['until'])}" for w in c["waits"])
        return _row("cooling_off", f"Wait until {fmt_wait(a['until'])}", "blocked",
                    "; ".join([causes, COOLING_ANY_TRADE] + notes + [NEWS_LIMIT]),
                    value=a["until"].isoformat(timespec="minutes"), rule=rule,
                    inputs={"until": a["until"].isoformat(timespec="minutes"),
                            "causes": [w["cause"] for w in c["waits"]], "hours": hours})
    if c.get("soft"):
        soft = c["soft"]
        until = max(w["until"] for w in soft)
        n = len(soft)
        causes = "; ".join(w["cause"] for w in soft[:4]) + (f"; and {n - 4} more" if n > 4 else "")
        return _row("cooling_off",
                    f"{n} regulatory headline{'s' if n != 1 else ''} in the last {hours:g} "
                    f"hours — a trade reacting to them waits until {fmt_wait(until)}",
                    "attention",
                    "; ".join([causes, "a headline does not block room to add: the app "
                               "cannot tell what a trade reacts to", COOLING_ANY_TRADE]
                              + notes + [NEWS_LIMIT]),
                    value=until.isoformat(timespec="minutes"), rule=rule,
                    inputs={"until": until.isoformat(timespec="minutes"),
                            "causes": [w["cause"] for w in soft], "hours": hours,
                            "headline_only": True})
    detail = (f"no ≥2σ session, results release, red-flag filing or regulatory headline "
              f"within the last {hours:g} hours")
    return _row("cooling_off", "Clear", "ok", "; ".join([detail] + notes + [NEWS_LIMIT]),
                rule=rule, inputs={"hours": hours})


def _purchase_row(p: dict, lim: dict) -> dict:
    mx = int(lim["max_new_purchases_per_month"])
    all_scope = (lim.get("purchase_limit_scope") or "single_stocks") == "all"
    what = "new purchase" if all_scope else "new single-stock purchase"
    rule = f"At most {mx} {what}{'s' if mx != 1 else ''} a month"
    if p.get("missing"):
        return _unknown("purchase_this_month", f"{p['missing']} ({OTHER_ACCOUNTS})", rule)
    if p["scope"] == "all":
        scope_txt = "scope: every purchase counts, funds included"
    elif p["scope_assumed"]:
        scope_txt = ("assumed: single stocks only (funds and cash funds do not count) — "
                     "no scope is set on the Rules page")
    else:
        scope_txt = "scope: single stocks only (funds and cash funds do not count)"
    extra = [scope_txt]
    if p.get("skipped"):
        extra.append("not counted: " + ", ".join(
            f"{b['date']} ({b['symbol']}, {b.get('note') or 'not a single stock'})"
            for b in p["skipped"]))
    unknown = [b["symbol"] for b in p["buys"] if "not known" in (b.get("note") or "")]
    if unknown:
        extra.append(f"{', '.join(dict.fromkeys(unknown))}: type not known — counted")
    extra += [OTHER_ACCOUNTS, "a buy that opened or added to a position counts "
              "(New York calendar month)"]
    if p.get("from") and str(p["from"])[:7] >= p["month"]:
        extra.append(f"transactions available from {p['from']}")
    rein = p.get("reinvested") or []
    if rein:
        extra.append("dividend reinvestments do not count: "
                     + ", ".join(f"{b['date']} ({b['symbol']})" for b in rein))
    inputs = {"buys": p["buys"], "max": mx, "month": p["month"], "reinvested": rein,
              "skipped": p.get("skipped") or [], "scope": p["scope"],
              "scope_assumed": p["scope_assumed"], "exempt": p.get("exempt") or []}
    if p["used"]:
        txt = ", ".join(f"{b['date']} ({b['symbol']})" for b in p["buys"]) or "—"
        return _row("purchase_this_month", f"Used on {txt}", "blocked", "; ".join(extra),
                    value=len(p["buys"]), inputs=inputs, rule=rule)
    return _row("purchase_this_month", "Available",  "ok",
                "; ".join([f"{len(p['buys'])} of {mx} used this month"] + extra),
                value=len(p["buys"]), inputs=inputs, rule=rule)


def _tax(sym: str, doc: dict, sz: dict, ctx: dict, today: dt.date) -> dict[str, Any]:
    lim = doc["limits"]
    if sz.get("missing"):
        return {"missing": sz["missing"]}
    if not sz["held"]:
        return {"missing": None, "held": False}
    tx = ctx.get("transactions")
    if tx is None:
        return {"missing": ctx.get("transactions_missing") or "transactions not available"}
    price = sz["price"]
    lots = rebuild_lots(sym, tx, sz["qty"])
    splits = split_dates(sym, tx)
    for lt in lots["lots"]:
        # after a split the recorded quantities and prices are pre-split:
        # per-lot gains are not rebuilt ("—"); the total uses the broker's basis
        lt["gain"] = (round((price - lt["cost"]) * lt["qty"], 2)
                      if lt.get("cost") is not None and not splits else None)
    cb = sz.get("cost_basis")
    if cb is not None:
        gain = sz["value"] - cb
    elif not splits and all(lt["gain"] is not None for lt in lots["lots"]):
        gain = sum(lt["gain"] for lt in lots["lots"])
        cb = sum(lt["cost"] * lt["qty"] for lt in lots["lots"])
    else:
        gain = None
    gain_pct = round(gain / cb * 100, 4) if gain is not None and cb else None
    gain = round(gain, 2) if gain is not None else None
    min_usd, min_pct = float(lim["harvest_loss_min_usd"]), float(lim["harvest_loss_min_pct"])
    qualifies = bool(gain is not None and gain < 0
                     and (-gain > min_usd or (gain_pct is not None and -gain_pct > min_pct)))
    days = int(lim["wash_sale_days_each_side"])
    # shares received (a vest, a transfer in) are an acquisition for the
    # wash-sale rule just as a buy is
    recent = sorted(str(t.get("date"))[:10] for t in tx
                    if t.get("type") in ("buy", "transfer_in")
                    and norm_symbol(t.get("symbol")) == sym
                    and _date(t.get("date")) and _date(t.get("date"))
                    >= today - dt.timedelta(days=days))
    last_buy = recent[-1] if recent else None
    clears = ((_date(last_buy) + dt.timedelta(days=days + 1)).isoformat()
              if last_buy else None)
    return {"missing": None, "held": True, "lots": lots, "gain": gain, "gain_pct": gain_pct,
            "cost_basis": cb, "qualifies": qualifies, "recent_purchase": last_buy,
            "clears": clears, "min_usd": min_usd, "min_pct": min_pct, "days": days,
            "splits": splits}


def _tax_row(t: dict, lim: dict) -> dict:
    rule = (f"Losses over {_money0(float(lim['harvest_loss_min_usd']))} or "
            f"{float(lim['harvest_loss_min_pct']):g}% are harvest candidates; no repurchase "
            f"{int(lim['wash_sale_days_each_side'])} days either side in any account")
    if t.get("missing"):
        return _unknown("tax", t["missing"], rule)
    if not t.get("held"):
        return _row("tax", "Not held", "ok", "", rule=rule)
    parts = []
    g, gp = t["gain"], t["gain_pct"]
    if t["qualifies"]:
        parts.append(f"Loss of {_money0(-g)}"
                     + (f" (−{abs(gp):.1f}%)" if gp is not None else "")
                     + " qualifies for a tax-loss sale")
    if t["recent_purchase"]:
        parts.append(f"Shares acquired on {t['recent_purchase']} — a loss sale before "
                     f"{t['clears']} would lose its tax benefit")
    if parts:
        result, state = " · ".join(parts), "attention"
    elif g is None:
        result, state = "—", "unknown"
    elif g >= 0:
        result, state = f"No tax-loss candidate (gain of {_money0(g)})", "ok"
    else:
        result, state = (f"No tax-loss candidate (loss of {_money0(-g)}"
                         + (f", −{abs(gp):.1f}%" if gp is not None else "")
                         + ", under both thresholds)"), "ok"
    lots = t["lots"]["lots"]
    splits = t.get("splits") or []
    lot_txt = "; ".join(
        (f"{lt['date']}: {lt['qty']:g} sh at {_money(lt['cost'])}" if lt["date"] else
         f"{lt['qty']:g} sh with no purchase record: —")
        + (f" ({'+' if lt['gain'] >= 0 else '−'}{_money0(abs(lt['gain']))})"
           if lt.get("gain") is not None else " (—)" if splits and lt["date"] else "")
        for lt in lots)
    notes = [f"lots (FIFO): {lot_txt}" if lots else "no lots"]
    if splits:
        notes.insert(0, f"{SPLIT_NOTE} (split on {', '.join(splits)}); the total and the "
                        "tax-loss test use the broker's cost basis")
    if any(lt["date"] is None for lt in lots):
        notes.append("shares bought before the transaction window, transferred in or vested "
                     "have no purchase record — that lot shows —")
    if any(lt.get("source") == "re-recorded by the broker" for lt in lots):
        notes.append("a lot re-recorded by the broker carries its cost but shows the "
                     "re-recording date, not the original purchase date — check the "
                     "holding period at the broker")
    if any(lt.get("source") == "transferred in" and lt.get("cost") is None for lt in lots):
        notes.append("a transferred-in lot has no cost — that lot shows —")
    notes.append(f"total vs the broker's cost basis; {OTHER_ACCOUNTS}; after a loss sale, a "
                 f"purchase within {t['days']} days in any account also loses the benefit")
    if state == "unknown":
        notes.insert(0, "no cost basis for the whole position")
    return _row("tax", result, state, "; ".join(notes), value=g, rule=rule,
                warnings=t["lots"]["warnings"],
                inputs={"lots": lots, "gain": g, "gain_pct": gp, "cost_basis": t["cost_basis"],
                        "qualifies": t["qualifies"], "recent_purchase": t["recent_purchase"],
                        "loss_sale_clears": t["clears"],
                        "split_dates": splits, "lots_rebuilt": not splits,
                        "thresholds": {"usd": t["min_usd"], "pct": t["min_pct"]}})


_STATE_WORD = {"not_triggered": "not triggered", "triggered": "triggered", "unknown": "unknown"}


def falsifier_items(h: dict | None, watch: dict | None,
                    today: dt.date) -> tuple[list[dict], list[str], list[str]]:
    """Each falsifier with the latest fact from the standing research note.
    → (items, unknown ids in the note, warnings)."""
    fs = (h or {}).get("falsifiers") or []
    entries = {str(e.get("id")): e for e in (watch or {}).get("entries") or []
               if isinstance(e, dict) and e.get("id")}
    items, warnings = [], []
    for f in fs:
        e = entries.get(str(f.get("id")))
        flags = []
        if watch is None:
            state, disp = "unknown", "unknown — not checked by a research note yet"
            fact = source = date = None
        elif e is None:
            state, disp = "unknown", "unknown — not in the latest research note"
            fact = source = date = None
        else:
            state = e.get("state") if e.get("state") in _STATE_WORD else "unknown"
            fact, source, date = e.get("fact") or None, e.get("source") or None, e.get("date")
            disp = _STATE_WORD[state] + (f" — {fact}" if fact else "")
            if source or date:
                disp += " (" + ", ".join(str(x) for x in (source, date) if x) + ")"
            if state == "triggered" and not source:
                flags.append(f"{f.get('id')}: marked triggered without a source — check it "
                             "before acting")
        cb = _date(f.get("check_by"))
        if cb and cb < today and state != "triggered":
            flags.append(f"{f.get('id')}: check-by date {cb.isoformat()} has passed")
        warnings.extend(flags)
        items.append({"id": f.get("id"), "text": f.get("text"), "check_by": f.get("check_by"),
                      "state": state, "fact": fact, "source": source, "date": date,
                      "display": disp, "flags": flags})
    known = {str(f.get("id")) for f in fs}
    unknown_ids = [i for i in entries if i not in known]
    if unknown_ids:
        warnings.append("the research note lists falsifier id(s) not in your rules: "
                        + ", ".join(unknown_ids))
    if (watch or {}).get("unreadable"):
        warnings.append(f"unreadable falsifier_watch entries: {watch['unreadable']}")
    return items, unknown_ids, warnings


def _falsifier_row(h: dict | None, watch: dict | None, today: dt.date) -> dict:
    rule = "A falsifier that happens → sell, or record why you are overriding it"
    if not h:
        return _unknown("falsifier_watch", "no rules entry for this ticker", rule)
    if not h.get("falsifiers"):
        req = h.get("falsifiers_required", True)
        return _row("falsifier_watch", "No falsifiers on file", "attention" if req else "ok",
                    "" if req else "not required for this holding", rule=rule,
                    inputs={"items": [], "unknown_ids": []})
    items, unknown_ids, warnings = falsifier_items(h, watch, today)
    inputs = {"items": items, "unknown_ids": unknown_ids,
              "note": ({k: watch.get(k) for k in ("note_id", "created_ts", "status")}
                       if watch else None)}
    src = (f"from the research note of {str(watch.get('created_ts') or '')[:16]}"
           + (f" ({watch['status']})" if watch.get("status") else "")) if watch else \
        "no research note with a falsifier watch yet"
    trig = [i["id"] for i in items if i["state"] == "triggered"]
    if trig:
        return _row("falsifier_watch",
                    f"Triggered: {', '.join(trig)} — your rule says sell, or record why you "
                    "are overriding it", "blocked", src, value=len(trig), inputs=inputs,
                    rule=rule, warnings=warnings)
    if watch is None:
        return _row("falsifier_watch", "Not checked by a research note yet — every falsifier unknown",
                    "unknown", src, inputs=inputs, rule=rule, warnings=warnings)
    nt = sum(1 for i in items if i["state"] == "not_triggered")
    un = len(items) - nt
    if un == 0:
        return _row("falsifier_watch", f"None triggered ({nt} of {len(items)} checked)",
                    "attention" if warnings else "ok", src, value=0, inputs=inputs,
                    rule=rule, warnings=warnings)
    return _row("falsifier_watch", f"{nt} not triggered · {un} unknown", "attention", src,
                value=0, inputs=inputs, rule=rule, warnings=warnings)


# ─── entry points ──────────────────────────────────────────────────────────────

def _envelope(status: str, now: dt.datetime, **kw) -> dict[str, Any]:
    return {"status": status, "rows": [], "room_to_add": None,
            "as_of": mc.to_ny(now).isoformat(timespec="minutes"), "warnings": [], **kw}


def build_rules_check(symbol: str, rules_state: dict, ctx: dict,
                      now: dt.datetime | None = None) -> dict[str, Any]:
    """The analysis payload's `rules_check` (spec §3).

    ctx: price, price_missing · account {total_value, cash, positions[{symbol,
    qty, market_value, cost_basis}], as_of}, account_missing, account_stale ·
    sessions (big_sessions: session_date, z, market_net_pct; None = bars
    unknown), sessions_missing · filings · regulatory_hits · transactions
    (normalized list; None = not available), transactions_missing,
    transactions_from · falsifier_watch (research_quality.standing_falsifier_watch)."""
    now = mc.to_ny(now or mc.now_ny())
    if rules_state.get("error"):
        return _envelope("error", now, error=rules_state["error"],
                         message=rules_state["error"])
    if not rules_state.get("exists"):
        return _envelope("no_rules", now, message=NO_RULES_MESSAGE)
    doc = rules_state["doc"]
    lim, en = doc["limits"], doc["enabled"]
    sym = norm_symbol(symbol)
    today = now.date()
    h = _holding(doc, sym)
    sz = _sizes(sym, doc, ctx)
    cooling = _cooling(doc, ctx, now)
    purchases = _purchases(doc, ctx, now)
    ra = room_to_add(h, doc, sz, cooling, purchases)
    builders = {
        "written_reason": lambda: _written_reason_row(h),
        "status": lambda: _status_row(h),
        "review": lambda: _review_row(h, lim, today),
        "position_size": lambda: _position_row(sz, lim),
        "group_size": lambda: _group_row(sz, lim),
        "room_to_add": lambda: _room_row(ra),
        "cooling_off": lambda: _cooling_row(cooling, lim),
        "purchase_this_month": lambda: _purchase_row(purchases, lim),
        "tax": lambda: _tax_row(_tax(sym, doc, sz, ctx, today), lim),
        "falsifier_watch": lambda: _falsifier_row(h, ctx.get("falsifier_watch"), today),
    }
    rows = [builders[k]() for k in ROW_ORDER if en.get(k, True)]
    out = _envelope("ok", now, rows=rows,
                    room_to_add=({k: v for k, v in ra.items() if k != "reason_long"}
                                 if en.get("room_to_add", True) else None),
                    has_entry=h is not None,
                    held=bool(sz.get("held")) if not sz.get("missing") else None)
    out["warnings"] = [f"the app sees only the connected account — {OTHER_ACCOUNTS}"]
    return out


def build_overview(rules_state: dict, ctx: dict, now: dt.datetime | None = None
                   ) -> dict[str, Any]:
    """GET /api/rules/overview, portfolio part (spec §5): one row per holding
    (rules entries and account positions), cash vs the floor, each group vs
    its cap, this month's purchase, positions with no rules entry and
    entries not held. Values are at the broker's marks (the analysis page
    revalues one ticker at the report price); cooling-off is per ticker and
    not checked here."""
    now = mc.to_ny(now or mc.now_ny())
    if rules_state.get("error"):
        return _envelope("error", now, error=rules_state["error"])
    if not rules_state.get("exists"):
        return _envelope("no_rules", now, message=NO_RULES_MESSAGE)
    doc = rules_state["doc"]
    lim = doc["limits"]
    today = now.date()
    acct = ctx.get("account")
    positions = merge_positions((acct or {}).get("positions"))
    entries = {h["symbol"]: h for h in doc.get("holdings") or []}
    symbols = list(dict.fromkeys(list(entries) + sorted(positions,
                                                        key=lambda s: -(_f(positions[s].get(
                                                            "market_value")) or 0))))
    purchases = _purchases(doc, ctx, now)
    rows = []
    for s in symbols:
        p = positions.get(s)
        qty, mv = (_f((p or {}).get("qty")) or 0.0), (_f((p or {}).get("market_value")) or 0.0)
        c = {**ctx, "price": (mv / qty) if qty else None, "sessions": "not_checked"}
        if acct and not qty:
            c["price"] = 0.0          # not held: size 0, room still computed
            c["price_missing"] = None
        h = entries.get(s)
        sz = _sizes(s, doc, c)
        ra = room_to_add(h, doc, sz, {"checked": False}, purchases)
        tax = _tax(s, doc, sz, c, today) if (sz.get("held") and not sz.get("missing")) else None
        wr = _written_reason_row(h)
        rv = _review_row(h, lim, today)
        tr = _tax_row(tax, lim) if tax is not None else None
        rows.append({
            "symbol": s, "held": bool(qty), "has_entry": h is not None,
            "status": (h or {}).get("status"), "kind": (h or {}).get("kind"),
            "weight_pct": None if sz.get("missing") else round(sz["pct"], 2),
            "weight_state": None if sz.get("missing") else sz["state"],
            "cap_pct": float(lim["single_stock_cap_pct"]),
            "groups": [g["name"] for g in sz.get("groups") or []],
            "room_to_add": {k: v for k, v in ra.items() if k not in ("reason_long",)},
            "room_display": _room_row(ra)["result"] if qty or not sz.get("missing") else "—",
            "review": {"result": rv["result"], "state": rv["state"]},
            "tax": (None if tax is None else
                    {"missing": tax.get("missing"), "qualifies": tax.get("qualifies"),
                     "gain": tax.get("gain"), "gain_pct": tax.get("gain_pct"),
                     "recent_purchase": tax.get("recent_purchase"),
                     "loss_sale_clears": tax.get("clears"),
                     "split_dates": tax.get("splits") or [],
                     # the display text, built as the ticker page's Tax row is
                     "result": tr["result"], "state": tr["state"], "detail": tr["detail"]}),
            "written_reason": {"result": wr["result"], "state": wr["state"]},
            "market_value": mv if p else None,
            "missing": sz.get("missing"),
        })
    total = _f((acct or {}).get("total_value"))
    cash = _f((acct or {}).get("cash"))
    floor = float(lim["cash_floor_usd"])
    gcap, tol = float(lim["related_group_cap_pct"]), float(lim["at_limit_tolerance_pct"])
    groups = []
    for name, members in (doc.get("groups") or {}).items():
        mem = [norm_symbol(m) for m in members or []]
        if not acct or not total:
            groups.append({"name": name, "members": mem, "value": None, "pct": None,
                           "cap_pct": gcap, "state": "unknown",
                           "missing": ctx.get("account_missing") or "no account connected"})
            continue
        v = sum(_f((positions.get(m) or {}).get("market_value")) or 0.0 for m in mem)
        pct = v / total * 100
        groups.append({"name": name, "members": mem, "value": round(v, 2),
                       "pct": round(pct, 2), "cap_pct": gcap,
                       "state": limit_state(pct, gcap, tol), "missing": None})
    pr = _purchase_row(purchases, lim)
    return _envelope(
        "ok", now, holdings=rows,
        cash={"value": cash, "floor": floor,
              "state": ("unknown" if cash is None else "ok" if cash > floor else "blocked"),
              "above_floor": None if cash is None else round(cash - floor, 2),
              "missing": None if acct else (ctx.get("account_missing")
                                            or "no account connected")},
        account_total=total, groups=groups,
        purchase_this_month={"result": pr["result"], "state": pr["state"],
                             "detail": pr["detail"], "buys": pr["inputs"].get("buys")},
        no_rules_entry=[s for s in positions if s not in entries],
        not_held=[s for s in entries if not (_f((positions.get(s) or {}).get("qty")) or 0)]
        if acct else [],
        warnings=[f"values at the broker's marks; cooling-off is checked per ticker on its "
                  f"page; {OTHER_ACCOUNTS}"],
        account_missing=None if acct else (ctx.get("account_missing") or "no account connected"))


__all__ = ["build_rules_check", "build_overview", "rebuild_lots", "room_to_add",
           "limit_state", "falsifier_items", "STATUSES", "NO_RULES_MESSAGE"]
