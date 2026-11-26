"""
My rules — the Rules check rows and room to add (docs/RULES_SPEC.md §3),
as pure functions over fictional data (ZZ tickers, round numbers).
"""
import datetime as dt

import pytest

from analysis import market_clock as mc
from analysis import rules_check, rules_store


def ny(*a):
    return dt.datetime(*a, tzinfo=mc.NY)


NOW = ny(2026, 11, 18, 12, 0)          # a Wednesday, market open


def state(holdings=None, groups=None, limits=None, enabled=None):
    doc, _ = rules_store.upgrade({"schema_version": 2, "holdings": holdings or [],
                                  "groups": groups or {}, "limits": limits or {},
                                  **({"enabled": enabled} if enabled else {})})
    return {"doc": doc, "exists": True, "error": None}


def holding(sym, status="intact", reason="Fictional thesis", falsifiers=2, **kw):
    return {"symbol": sym, "reason": reason, "status": status,
            "falsifiers": [{"id": f"{sym.lower()}-{i + 1}", "text": f"business fact {i + 1}",
                            "check_by": None} for i in range(falsifiers)],
            "next_review": "2026-12-31", "last_reviewed": "2026-11-01",
            "confirmed_by_user": True, **kw}


def account(positions, cash=20_000.0):
    pos = [{"symbol": s, "qty": q, "market_value": mv, "cost_basis": cb}
           for s, q, mv, cb in positions]
    return {"total_value": round(sum(p["market_value"] for p in pos) + cash, 2),
            "cash": cash, "positions": pos, "as_of": "2026-11-18T11:55:00"}


def ctx(acct, price, **kw):
    base = {"price": price, "account": acct, "sessions": [], "filings": [],
            "regulatory_hits": [], "transactions": [], "transactions_from": "2025-10-01",
            "falsifier_watch": None}
    base.update(kw)
    return base


def run(sym, st, c, now=NOW):
    return rules_check.build_rules_check(sym, st, c, now)


def row(out, key):
    return next(r for r in out["rows"] if r["key"] == key)


# filler positions so the account totals 100,000 with 20,000 cash
def filler(used):
    return [("ZZFILL", 1, round(80_000 - used, 2), round(80_000 - used, 2))]


# ─── position size / group size ────────────────────────────────────────────────

def test_position_at_limit_within_tolerance_blocks_room():
    acct = account([("ZZAA", 100, 10_150.0, 9_000.0)] + filler(10_150))
    out = run("ZZAA", state([holding("ZZAA")]), ctx(acct, 101.50))
    ps = row(out, "position_size")
    assert ps["result"] == "10.2% of account, at the 10% limit"
    assert ps["state"] == "blocked"
    assert ps["value"] == pytest.approx(10.15)
    ra = out["room_to_add"]
    assert ra["amount_usd"] == 0 and ra["shares"] == 0
    assert ra["reason"] == "position at its limit"
    assert row(out, "room_to_add")["result"] == "No room — position at its 10% limit"


def test_position_over_and_under_limit_wording():
    acct = account([("ZZAA", 100, 10_600.0, 9_000.0)] + filler(10_600))
    assert row(run("ZZAA", state([holding("ZZAA")]), ctx(acct, 106.0)),
               "position_size")["result"] == "10.6% of account, over the 10% limit"
    acct = account([("ZZAA", 100, 6_200.0, 6_000.0)] + filler(6_200))
    r = row(run("ZZAA", state([holding("ZZAA")]), ctx(acct, 62.0)), "position_size")
    assert r["result"] == "6.2% of account (limit 10%)" and r["state"] == "ok"


def test_position_value_uses_report_price_like_the_report():
    # broker mark 10,000; report price 101 → value 10,100 and the total is
    # revalued the same way the report's position_weight is
    acct = account([("ZZAA", 100, 10_000.0, 9_000.0)] + filler(10_000))
    out = run("ZZAA", state([holding("ZZAA")]), ctx(acct, 101.0))
    ps = row(out, "position_size")
    assert ps["inputs"]["position_value"] == pytest.approx(10_100.0)
    assert ps["inputs"]["account_total"] == pytest.approx(100_100.0)
    assert ps["value"] == pytest.approx(10_100 / 100_100 * 100)


def test_five_ticker_group_at_its_cap_blocks_every_member():
    syms = [f"ZZG{i}" for i in range(1, 6)]
    acct = account([(s, 70, 7_000.0, 6_000.0) for s in syms] + filler(35_000))
    st = state([holding(s) for s in syms], groups={"ai": syms})
    for s in syms:
        out = run(s, st, ctx(acct, 100.0))
        g = row(out, "group_size")
        assert g["result"] == "ai group 35.0%, at the 35% limit", g
        assert g["state"] == "blocked"
        assert out["room_to_add"]["amount_usd"] == 0
        assert out["room_to_add"]["reason"] == "ai group at its limit"


def test_not_in_a_group():
    acct = account([("ZZAA", 10, 1_000.0, 1_000.0)] + filler(1_000))
    g = row(run("ZZAA", state([holding("ZZAA")]), ctx(acct, 100.0)), "group_size")
    assert g["state"] == "ok" and "not in any group" in g["result"].lower()


# ─── status, wash sale, harvest ────────────────────────────────────────────────

def test_weakened_status_blocks_adds_and_recent_purchase_warns_tax():
    acct = account([("ZZAA", 50, 5_000.0, 5_200.0)] + filler(5_000))
    buy = NOW.date() - dt.timedelta(days=7)
    txs = [{"date": "2026-01-05", "type": "buy", "symbol": "ZZAA", "qty": 40, "price": 110.0,
            "amount": -4_400.0},
           {"date": buy.isoformat(), "type": "buy", "symbol": "ZZAA", "qty": 10, "price": 80.0,
            "amount": -800.0}]
    out = run("ZZAA", state([holding("ZZAA", status="weakened")]),
              ctx(acct, 100.0, transactions=txs))
    s = row(out, "status")
    assert s["result"] == "Weakened — hold, no adds" and s["state"] == "blocked"
    assert out["room_to_add"]["amount_usd"] == 0
    assert out["room_to_add"]["reason_key"] == "status"
    t = row(out, "tax")
    clears = buy + dt.timedelta(days=31)
    assert (f"Shares acquired on {buy.isoformat()} — a loss sale before {clears.isoformat()} "
            "would lose its tax benefit") in t["result"]
    assert t["state"] == "attention"
    assert "other accounts are not visible" in t["detail"]


def test_harvest_loss_qualifies_above_usd_threshold_only():
    acct = account([("ZZAA", 100, 23_400.0, 25_500.0)] + filler(23_400))
    txs = [{"date": "2026-01-05", "type": "buy", "symbol": "ZZAA", "qty": 100,
            "price": 255.0, "amount": -25_500.0}]
    t = row(run("ZZAA", state([holding("ZZAA")]),
                ctx(acct, 234.00, transactions=txs)), "tax")
    assert t["result"] == "Loss of $2,100 (−8.2%) qualifies for a tax-loss sale"
    assert t["state"] == "attention"
    lots = t["inputs"]["lots"]
    assert lots[0]["date"] == "2026-01-05" and lots[0]["qty"] == 100
    assert lots[0]["gain"] == pytest.approx(-2_100.0)


def test_small_loss_under_both_thresholds_does_not_qualify():
    acct = account([("ZZAA", 100, 24_500.0, 25_500.0)] + filler(24_500))
    txs = [{"date": "2026-01-05", "type": "buy", "symbol": "ZZAA", "qty": 100,
            "price": 255.0, "amount": -25_500.0}]
    t = row(run("ZZAA", state([holding("ZZAA")]),
                ctx(acct, 245.0, transactions=txs)), "tax")
    assert "qualifies" not in t["result"] and t["state"] == "ok"


def test_transferred_in_shares_are_an_unknown_lot():
    acct = account([("ZZAA", 30, 3_000.0, 2_400.0)] + filler(3_000))
    txs = [{"date": "2026-02-02", "type": "buy", "symbol": "ZZAA", "qty": 10,
            "price": 90.0, "amount": -900.0}]
    t = row(run("ZZAA", state([holding("ZZAA")]),
                ctx(acct, 100.0, transactions=txs)), "tax")
    lots = t["inputs"]["lots"]
    unknown = [lt for lt in lots if lt["date"] is None]
    assert unknown and unknown[0]["qty"] == 20 and unknown[0]["gain"] is None
    assert "no purchase record" in t["detail"]


def test_fifo_sell_consumes_oldest_lot():
    lots = rules_check.rebuild_lots("ZZAA", [
        {"date": "2026-01-02", "type": "buy", "symbol": "ZZAA", "qty": 10, "price": 50.0},
        {"date": "2026-02-02", "type": "buy", "symbol": "ZZAA", "qty": 10, "price": 60.0},
        {"date": "2026-03-02", "type": "sell", "symbol": "ZZAA", "qty": 15, "price": 70.0},
    ], held_qty=5)
    assert [(lt["date"], lt["qty"], lt["cost"]) for lt in lots["lots"]] == \
        [("2026-02-02", 5, 60.0)]


# ─── written reason ────────────────────────────────────────────────────────────

def test_written_reason_variants():
    acct = account([("ZZAA", 10, 1_000.0, 1_000.0)] + filler(1_000))
    c = ctx(acct, 100.0)
    r = row(run("ZZAA", state([]), c), "written_reason")
    assert r["result"] == "No written reason" and r["state"] == "attention"
    fund = holding("ZZAA", falsifiers=0, falsifiers_required=False)
    r = row(run("ZZAA", state([fund]), c), "written_reason")
    assert r["result"] == "Reason on file" and r["state"] == "ok"
    assert r["detail"].startswith("Fictional thesis")
    draft = holding("ZZAA", confirmed_by_user=False)
    r = row(run("ZZAA", state([draft]), c), "written_reason")
    assert r["result"] == "Reason on file — draft, not yet confirmed"
    thin = holding("ZZAA", falsifiers=1)
    r = row(run("ZZAA", state([thin]), c), "written_reason")
    assert r["result"] == "Reason on file — fewer than two falsifiers"


def test_no_entry_blocks_adds():
    acct = account([("ZZAA", 10, 1_000.0, 1_000.0)] + filler(1_000))
    out = run("ZZAA", state([]), ctx(acct, 100.0))
    assert out["room_to_add"]["amount_usd"] == 0
    assert out["room_to_add"]["reason_key"] == "status"


def test_review_due_and_overdue():
    acct = account([("ZZAA", 10, 1_000.0, 1_000.0)] + filler(1_000))
    h = holding("ZZAA", next_review="2026-12-01")
    r = row(run("ZZAA", state([h]), ctx(acct, 100.0)), "review")
    assert r["result"] == "Next review 2026-12-01 (13 days)" and r["state"] == "ok"
    h = holding("ZZAA", next_review="2026-11-10")
    r = row(run("ZZAA", state([h]), ctx(acct, 100.0)), "review")
    assert r["result"] == "Review overdue since 2026-11-10" and r["state"] == "attention"
    h = holding("ZZAA", next_review="2027-03-01", last_reviewed="2026-07-01")
    r = row(run("ZZAA", state([h]), ctx(acct, 100.0)), "review")
    assert r["result"].startswith("Review overdue since 2026-09-29")


# ─── room to add: each amount binding ──────────────────────────────────────────

@pytest.mark.parametrize("pos_val, group_other, cash, binding, amount", [
    (9_000.0, None, 20_000.0, "position_cap", 1_000.0),      # 10% − 9%
    (5_000.0, 29_000.0, 20_000.0, "group_cap", 1_000.0),     # 35% − (5% + 29%)
    (2_000.0, None, 20_000.0, "max_new_purchase", 3_000.0),  # 3% of 100,000
    (2_000.0, None, 4_000.0, "cash_floor", 1_000.0),         # 4,000 − 3,000
])
def test_room_to_add_is_the_smallest_amount(pos_val, group_other, cash, binding, amount):
    positions = [("ZZAA", 10, pos_val, pos_val)]
    groups = {}
    if group_other:
        positions.append(("ZZBB", 10, group_other, group_other))
        groups = {"ai": ["ZZAA", "ZZBB"]}
    used = sum(p[2] for p in positions)
    positions.append(("ZZFILL", 1, 100_000 - cash - used, 100_000 - cash - used))
    acct = account(positions, cash=cash)
    price = pos_val / 10
    out = run("ZZAA", state([holding("ZZAA")], groups=groups), ctx(acct, price))
    ra = out["room_to_add"]
    assert ra["binding"] == binding, ra
    assert ra["amount_usd"] == pytest.approx(amount)
    assert ra["shares"] == int(amount // price)
    assert ra["reason"] is None


def test_room_shares_rounded_down_at_report_price():
    acct = account([("ZZAA", 10, 1_550.00, 1_400.0)] + filler(1_550.00), cash=4_240.0)
    out = run("ZZAA", state([holding("ZZAA")]), ctx(acct, 155.00))
    ra = out["room_to_add"]
    assert ra["amount_usd"] == pytest.approx(1_240.0)
    assert ra["shares"] == 8
    assert row(out, "room_to_add")["result"] == "$1,240 (8 shares at $155.00)"


# ─── cooling-off ───────────────────────────────────────────────────────────────

def test_cooling_off_after_a_two_sigma_session_counts_clock_hours():
    acct = account([("ZZAA", 10, 1_000.0, 1_000.0)] + filler(1_000))
    sess = [{"session_date": "2026-11-20", "z": -2.4, "move_pct": -6.0}]
    out = run("ZZAA", state([holding("ZZAA")]), ctx(acct, 100.0, sessions=sess),
              now=ny(2026, 11, 21, 12, 0))
    c = row(out, "cooling_off")
    assert c["result"] == "Wait until Sun Nov 22, 4:00 PM ET" and c["state"] == "blocked"
    assert out["room_to_add"]["amount_usd"] == 0
    assert out["room_to_add"]["reason_key"] == "cooling_off"
    # across the end of daylight saving: 48 real hours after Fri 4:00 PM EDT
    sess = [{"session_date": "2026-10-30", "z": 2.5, "move_pct": 7.0}]
    c = row(run("ZZAA", state([holding("ZZAA")]), ctx(acct, 100.0, sessions=sess),
                now=ny(2026, 10, 31, 12, 0)), "cooling_off")
    assert c["result"] == "Wait until Sun Nov 1, 3:00 PM ET"
    # after the wait
    c = row(run("ZZAA", state([holding("ZZAA")]), ctx(acct, 100.0, sessions=sess),
                now=ny(2026, 11, 2, 10, 0)), "cooling_off")
    assert c["result"] == "Clear" and c["state"] == "ok"


def test_market_wide_move_does_not_start_a_wait():
    acct = account([("ZZAA", 10, 1_000.0, 1_000.0)] + filler(1_000))
    sess = [{"session_date": "2026-11-20", "z": -2.4, "move_pct": -3.0,
             "market_net_pct": -0.2}]
    c = row(run("ZZAA", state([holding("ZZAA")]), ctx(acct, 100.0, sessions=sess),
                now=ny(2026, 11, 21, 12, 0)), "cooling_off")
    assert c["result"] == "Clear"
    assert "market-wide" in c["detail"]
    assert "not a full news search" in c["detail"]


def test_red_flag_filing_starts_a_wait():
    acct = account([("ZZAA", 10, 1_000.0, 1_000.0)] + filler(1_000))
    fil = [{"form": "8-K", "date": "2026-11-17", "items": "4.02", "red_flag": True,
            "desc": "non-reliance on financial statements"}]
    c = row(run("ZZAA", state([holding("ZZAA")]), ctx(acct, 100.0, filings=fil)),
            "cooling_off")
    # dated 11-17 → counted from the end of that New York day
    assert c["result"] == "Wait until Fri Nov 20, 12:00 AM ET" and c["state"] == "blocked"


# ─── purchase this month ───────────────────────────────────────────────────────

def test_purchase_this_month_new_york_month_boundary():
    acct = account([("ZZAA", 10, 1_000.0, 1_000.0)] + filler(1_000))
    now = ny(2026, 12, 1, 0, 30)          # 05:30 UTC — already December in New York
    nov = [{"date": "2026-11-30", "type": "buy", "symbol": "ZZBB", "qty": 1, "price": 10.0}]
    p = row(run("ZZAA", state([holding("ZZAA")]), ctx(acct, 100.0, transactions=nov),
                now=now), "purchase_this_month")
    assert p["result"] == "Available" and p["state"] == "ok"
    dec = [{"date": "2026-12-01", "type": "buy", "symbol": "ZZBB", "qty": 1, "price": 10.0}]
    out = run("ZZAA", state([holding("ZZAA")]), ctx(acct, 100.0, transactions=dec), now=now)
    p = row(out, "purchase_this_month")
    assert p["result"] == "Used on 2026-12-01 (ZZBB)" and p["state"] == "blocked"
    assert "other accounts are not visible" in p["detail"]
    assert out["room_to_add"]["reason_key"] == "purchase_used"


# ─── missing inputs ────────────────────────────────────────────────────────────

def test_missing_account_makes_size_room_tax_unknown():
    out = run("ZZAA", state([holding("ZZAA")]),
              ctx(None, 100.0, account_missing="no account connected"))
    for k in ("position_size", "group_size", "room_to_add", "tax"):
        r = row(out, k)
        assert r["state"] == "unknown" and r["result"] == "—", k
        assert "no account connected" in r["detail"]
    assert out["room_to_add"]["amount_usd"] is None


def test_missing_transactions_make_purchase_tax_room_unknown():
    acct = account([("ZZAA", 10, 1_000.0, 1_000.0)] + filler(1_000))
    out = run("ZZAA", state([holding("ZZAA")]),
              ctx(acct, 100.0, transactions=None,
                  transactions_missing="transactions not available"))
    for k in ("purchase_this_month", "tax", "room_to_add"):
        r = row(out, k)
        assert r["state"] == "unknown" and r["result"] == "—", k
        assert "transactions not available" in r["detail"]
    assert row(out, "position_size")["state"] == "ok"


def test_withheld_price_makes_priced_rows_unknown():
    acct = account([("ZZAA", 10, 1_000.0, 1_000.0)] + filler(1_000))
    out = run("ZZAA", state([holding("ZZAA")]),
              ctx(acct, None, price_missing="quote older than 10 minutes"))
    for k in ("position_size", "group_size", "room_to_add", "tax"):
        r = row(out, k)
        assert r["state"] == "unknown" and "report price" in r["detail"], k


def test_no_rules_file_and_error_status():
    out = run("ZZAA", {"doc": rules_store.defaults(), "exists": False, "error": None},
              ctx(None, 100.0))
    assert out["status"] == "no_rules" and out["rows"] == []
    assert out["message"] == "No rules set — add them on the Rules page"
    out = run("ZZAA", {"doc": rules_store.defaults(), "exists": True,
                       "error": "rules file could not be read: x"}, ctx(None, 100.0))
    assert out["status"] == "error" and "could not be read" in out["error"]


def test_disabled_check_produces_no_row():
    acct = account([("ZZAA", 10, 1_000.0, 1_000.0)] + filler(1_000))
    en = {**rules_store.DEFAULT_ENABLED, "tax": False, "cooling_off": False}
    out = run("ZZAA", state([holding("ZZAA")], enabled=en), ctx(acct, 100.0))
    keys = [r["key"] for r in out["rows"]]
    assert "tax" not in keys and "cooling_off" not in keys and "status" in keys


def test_row_shape():
    acct = account([("ZZAA", 10, 1_000.0, 1_000.0)] + filler(1_000))
    out = run("ZZAA", state([holding("ZZAA")]), ctx(acct, 100.0))
    assert out["status"] == "ok"
    for r in out["rows"]:
        assert set(("key", "label", "result", "detail", "state", "value", "inputs",
                    "rule")) <= set(r), r
        assert r["state"] in ("ok", "blocked", "attention", "unknown")


# ─── falsifier watch ───────────────────────────────────────────────────────────

def test_falsifier_watch_per_falsifier_and_flags():
    acct = account([("ZZAA", 10, 1_000.0, 1_000.0)] + filler(1_000))
    watch = {"created_ts": "2026-11-15T10:00:00", "status": "OK", "entries": [
        {"id": "zzaa-1", "state": "not_triggered", "fact": "margin 64%",
         "source": "10-Q", "date": "2026-11-10"},
        {"id": "zzaa-2", "state": "triggered", "fact": "customer left", "source": None,
         "date": "2026-11-12"},
        {"id": "zzaa-9", "state": "unknown", "fact": "", "source": None, "date": None}]}
    r = row(run("ZZAA", state([holding("ZZAA")]), ctx(acct, 100.0, falsifier_watch=watch)),
            "falsifier_watch")
    items = {i["id"]: i for i in r["inputs"]["items"]}
    assert items["zzaa-1"]["state"] == "not_triggered"
    assert items["zzaa-2"]["state"] == "triggered"
    assert any("without a source" in f for f in items["zzaa-2"]["flags"])
    assert r["inputs"]["unknown_ids"] == ["zzaa-9"]
    assert r["state"] == "blocked"
    assert "your rule says sell, or record why you are overriding it" in r["result"]


def test_falsifier_watch_without_a_note():
    acct = account([("ZZAA", 10, 1_000.0, 1_000.0)] + filler(1_000))
    r = row(run("ZZAA", state([holding("ZZAA")]), ctx(acct, 100.0)), "falsifier_watch")
    assert [i["state"] for i in r["inputs"]["items"]] == ["unknown", "unknown"]
    assert all(i["display"] == "unknown — not checked by a research note yet" for i in r["inputs"]["items"])
    assert r["state"] == "unknown"
