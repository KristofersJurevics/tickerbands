"""
analysis/rules_scoreboard.py — the quarterly scoreboard (docs/RULES_SPEC.md §6).

Money-weighted return of the account per period by the modified Dietz
method: R = (V1 − V0 − F) ÷ (V0 + Σ wᵢ·Fᵢ), wᵢ = share of the period left
after flow i. External flows (removed from the return): deposits,
withdrawals, transferred-in / transferred-out shares (valued at the
transaction's price, else a supplied close for that date). Dividends are
not flows — they stay in the account, so the account figure includes them.
Beside it the benchmark's price return over the same dates (dividends not
included). Periods shorter than a year are not annualized.

V0 comes from a stored portfolio snapshot (`portfolio_snapshots`, written on
every live account fetch) within SNAPSHOT_TOLERANCE_DAYS of the period
start; the period is then measured from that snapshot's date. No snapshot →
"—" with what is missing (rebuilding a past account value from transactions
and prices is not done). Pure functions; dates are New York dates.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Callable

from analysis import market_clock as mc

SNAPSHOT_TOLERANCE_DAYS = 5
METHOD = ("money-weighted (modified Dietz): (end − start − net flows) ÷ (start + "
          "time-weighted flows); deposits, withdrawals and transferred shares are "
          "external flows")
FLOW_TYPES = ("deposit", "withdrawal", "transfer_in", "transfer_out")


def _d(v: Any) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(v)[:10])
    except (TypeError, ValueError):
        return None


def modified_dietz(v0: float, v1: float, flows: list[tuple[dt.date, float]],
                   start: dt.date, end: dt.date) -> float | None:
    """Period return as a fraction (not annualized). Flows are (date, amount),
    + into the account. None when the denominator is not positive."""
    days = (end - start).days
    if days <= 0:
        return None
    net = sum(a for _, a in flows)
    weighted = sum(a * (end - d).days / days for d, a in flows)
    den = v0 + weighted
    if den <= 0:
        return None
    return (v1 - v0 - net) / den


def _close_on_or_before(bars: list[dict] | None, d: dt.date) -> tuple[str, float] | None:
    best = None
    for b in bars or []:
        bd = str(b.get("date") or "")[:10]
        if bd and bd <= d.isoformat() and b.get("close"):
            if best is None or bd > best[0]:
                best = (bd, float(b["close"]))
    return best


def benchmark_return(symbol: str, bars: list[dict] | None, start: dt.date,
                     end: dt.date) -> dict[str, Any]:
    out = {"symbol": symbol, "return_pct": None, "start_close": None, "end_close": None,
           "start_date": None, "end_date": None, "dividends_included": False,
           "basis": "price return (close to close; dividends not included)", "missing": None}
    first = min((str(b.get("date"))[:10] for b in bars or [] if b.get("date")), default=None)
    a, b = _close_on_or_before(bars, start), _close_on_or_before(bars, end)
    if not bars:
        out["missing"] = f"no {symbol} price history"
    elif a is None or (first and first > start.isoformat()):
        out["missing"] = f"{symbol} history starts {first}, after {start.isoformat()}"
    elif b is None:
        out["missing"] = f"no {symbol} close on or before {end.isoformat()}"
    else:
        out.update({"start_date": a[0], "start_close": a[1], "end_date": b[0],
                    "end_close": b[1], "return_pct": round((b[1] / a[1] - 1) * 100, 4)})
    return out


def period_return(label: str, start: dt.date, end: dt.date, *, start_value: float | None,
                  start_basis: str, end_value: float | None, end_basis: str,
                  transactions: list[dict] | None, tx_from: str | None,
                  benchmark: str, benchmark_bars: list[dict] | None,
                  price_on: Callable[[str, str], float | None] | None = None,
                  tx_missing: str | None = None) -> dict[str, Any]:
    """One scoreboard row. `start`/`end` are the dates actually measured
    (the snapshot dates)."""
    days = (end - start).days
    out: dict[str, Any] = {
        "label": label, "start": start.isoformat(), "end": end.isoformat(), "days": days,
        "start_value": start_value, "start_basis": start_basis, "end_value": end_value,
        "end_basis": end_basis, "net_flows": None, "flows": [], "return_pct": None,
        "annualized_pct": None, "annualized": False, "dividends_included": True,
        "flows_on_start_date": [],
        "method": METHOD, "status": "unknown", "result": "—", "detail": "",
        "benchmark": benchmark_return(benchmark, benchmark_bars, start, end)}
    missing = []
    if start_value is None:
        missing.append(start_basis)
    if end_value is None:
        missing.append(end_basis)
    if transactions is None:
        missing.append(tx_missing or "transactions not available — deposits and "
                       "withdrawals cannot be removed")
    elif tx_from and tx_from > start.isoformat():
        missing.append(f"transactions only cover from {tx_from} — flows before then are "
                       "not known")
    flows: list[tuple[dt.date, float]] = []
    on_start: list[dict] = []
    for t in transactions or []:
        d = _d(t.get("date"))
        if d == start and t.get("type") in FLOW_TYPES:
            # dated on the starting snapshot's own day: treated as already in
            # that snapshot, so not counted again as a flow
            on_start.append({"date": d.isoformat(), "type": t["type"],
                             "symbol": t.get("symbol"), "amount": t.get("amount")})
            continue
        if d is None or not (start < d <= end) or t.get("type") not in FLOW_TYPES:
            continue
        typ = t["type"]
        if typ in ("deposit", "withdrawal"):
            amt = float(t.get("amount") or 0.0)
            if typ == "withdrawal" and amt > 0:
                amt = -amt
        else:
            qty = abs(float(t.get("qty") or 0.0))
            px = t.get("price")
            if not px and price_on:
                px = price_on(t.get("symbol"), d.isoformat())
            if not px:
                missing.append(f"{typ.replace('_', ' ')} of {qty:g} {t.get('symbol')} on "
                               f"{d.isoformat()} has no value recorded")
                continue
            amt = qty * float(px) * (1 if typ == "transfer_in" else -1)
        flows.append((d, amt))
        out["flows"].append({"date": d.isoformat(), "type": typ, "amount": round(amt, 2),
                             "symbol": t.get("symbol")})
    out["net_flows"] = round(sum(a for _, a in flows), 2) if transactions is not None else None
    out["flows_on_start_date"] = on_start
    start_note = (f"flows dated {start.isoformat()} (the starting value's own date) are "
                  "treated as already in the starting value and not counted"
                  + (f" — {len(on_start)} such flow{'s' if len(on_start) != 1 else ''} "
                     "on record" if on_start else ""))
    if missing:
        out["detail"] = "; ".join(missing)
        return out
    r = modified_dietz(float(start_value), float(end_value), flows, start, end)
    if r is None:
        out["detail"] = "the period is empty or the starting value is not positive"
        return out
    out["return_pct"] = round(r * 100, 6)
    if days >= 365:
        out["annualized"] = True
        out["annualized_pct"] = round(((1 + r) ** (365 / days) - 1) * 100, 6)
    b = out["benchmark"]
    out["status"] = "ok"
    out["result"] = (f"{out['return_pct']:+.1f}%"
                     + (f" vs {benchmark} {b['return_pct']:+.1f}%" if b["return_pct"] is not None
                        else f" (benchmark —: {b['missing']})"))
    out["detail"] = (f"{start.isoformat()} → {end.isoformat()} ({days} days, "
                     + ("annualized beside it" if out["annualized"] else "not annualized")
                     + "); account includes dividends; benchmark is price only; "
                     + start_note)
    return out


def quarter_bounds(today: dt.date) -> tuple[tuple[dt.date, dt.date], tuple[dt.date, dt.date]]:
    """((current quarter start, today), (previous quarter start, end))."""
    qm = (today.month - 1) // 3 * 3 + 1
    cur = dt.date(today.year, qm, 1)
    prev_end = cur - dt.timedelta(days=1)
    pm = (prev_end.month - 1) // 3 * 3 + 1
    return (cur, today), (dt.date(prev_end.year, pm, 1), prev_end)


def _snap_points(snapshots: list[dict]) -> list[tuple[dt.datetime, float]]:
    pts = []
    for s in snapshots or []:
        try:
            t = dt.datetime.fromisoformat(str(s.get("ts")).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            continue
        if s.get("total_value") is None:
            continue
        cash = s.get("cash")
        pts.append((mc.local_to_ny(t), float(s["total_value"]),
                    float(cash) if cash is not None else None))
    return _drop_frozen(pts)


FROZEN_TRADING_DAYS = 3


def _drop_frozen(pts: list[tuple]) -> list[tuple[dt.datetime, float]]:
    """Stored values the account feed froze on are not account values. An
    invested account never shows the same total to the cent on three
    different trading days; when one does, every snapshot from the first to
    the last sighting of that total is dropped (the feed was not updating in
    between either). An all-cash account (total = cash) is left alone."""
    days: dict[float, set] = {}
    span: dict[float, list] = {}
    for t, v, cash in pts:
        if cash is not None and abs(cash - v) < 0.005:
            continue
        if mc.is_trading_day(t.date()):
            days.setdefault(v, set()).add(t.date())
        sp = span.setdefault(v, [t, t])
        sp[0], sp[1] = min(sp[0], t), max(sp[1], t)
    bad = [span[v] for v, ds in days.items() if len(ds) >= FROZEN_TRADING_DAYS]
    return [(t, v) for t, v, _ in pts if not any(a <= t <= b for a, b in bad)]


def nearest_snapshot(snapshots: list[dict], d: dt.date,
                     tol: int = SNAPSHOT_TOLERANCE_DAYS) -> tuple[dt.date, float, str] | None:
    """The stored snapshot nearest to `d` (New York date) within `tol` days;
    ties go to the earlier day, and within a day to its last reading. → (its date, value, its timestamp)."""
    best = None
    for t, v in _snap_points(snapshots):
        gap = abs((t.date() - d).days)
        if gap > tol:
            continue
        # nearest day; within it the last reading, so that the day's own
        # deposits are inside the starting value
        key = (gap, t.date(), -t.timestamp())
        if best is None or key < best[0]:
            best = (key, t, v)
    if not best:
        return None
    return best[1].date(), best[2], best[1].isoformat(timespec="minutes")


def _quarter_label(start: dt.date) -> str:
    return f"Q{(start.month - 1) // 3 + 1} {start.year}"


def build_scoreboard(limits: dict, snapshots: list[dict], current_value: float | None,
                     transactions: list[dict] | None, tx_from: str | None,
                     tx_missing: str | None, benchmark_bars: list[dict] | None,
                     today: dt.date,
                     price_on: Callable[[str, str], float | None] | None = None,
                     current_missing: str | None = None) -> dict[str, Any]:
    """Current quarter (to date), previous quarter, and since
    `scoreboard_start` when set."""
    bench = str(limits.get("benchmark") or "SPY").upper()
    (cs, ce), (ps, pe) = quarter_bounds(today)
    wanted = [(f"{_quarter_label(cs)} (to date)", cs, ce, True),
              (_quarter_label(ps), ps, pe, False)]
    ss = _d(limits.get("scoreboard_start"))
    if ss:
        wanted.append((f"Since {ss.isoformat()}", ss, today, True))
    periods = []
    for label, s, e, to_now in wanted:
        sn = nearest_snapshot(snapshots, s)
        if sn:
            start, v0, sbasis = sn[0], sn[1], f"stored snapshot {sn[2]}"
        else:
            start, v0 = s, None
            sbasis = (f"no stored snapshot within {SNAPSHOT_TOLERANCE_DAYS} days of "
                      f"{s.isoformat()} (rebuilding a past account value is not done)")
        if to_now:
            end, v1 = today, current_value
            ebasis = ("live account value" if current_value is not None
                      else current_missing or "no account connected")
        else:
            en = nearest_snapshot(snapshots, e)
            if en:
                end, v1, ebasis = en[0], en[1], f"stored snapshot {en[2]}"
            else:
                end, v1 = e, None
                ebasis = (f"no stored snapshot within {SNAPSHOT_TOLERANCE_DAYS} days of "
                          f"{e.isoformat()}")
        if end <= start:
            end = max(end, start)
        periods.append(period_return(label, start, end, start_value=v0, start_basis=sbasis,
                                     end_value=v1, end_basis=ebasis,
                                     transactions=transactions, tx_from=tx_from,
                                     benchmark=bench, benchmark_bars=benchmark_bars,
                                     price_on=price_on, tx_missing=tx_missing))
    return {"benchmark": bench, "method": METHOD, "periods": periods,
            "notes": ["dividends: included in the account figure (they stay in the "
                      "account); not included in the benchmark (price return)",
                      "periods shorter than a year are not annualized",
                      "the app sees only the connected account"]}
