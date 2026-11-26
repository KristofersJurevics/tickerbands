"""Transaction shapes the broker really sends, which the first version of
the rules check read wrongly: a stock-award vest (notice rows, sell-to-cover,
a same-day move between the cash and margin sides), cash journals that undo
each other, and positions the broker re-records inside the account. Also
stored account values the feed froze on. Fictional tickers and amounts."""
import datetime as dt

from analysis import rules_check as rc
from analysis import rules_scoreboard as sb
from providers.schwab import normalize_transactions


def _sec(sym, amt, eff=None, price=0, cost=0):
    it = {"instrument": {"symbol": sym, "assetType": "EQUITY"}, "amount": amt,
          "cost": cost, "price": price}
    if eff:
        it["positionEffect"] = eff
    return it


def _cash(amt):
    return {"instrument": {"symbol": "CURRENCY_USD", "assetType": "CURRENCY"}, "amount": amt}


def _tx(i, typ, time, net, items, desc=""):
    return {"activityId": i, "type": typ, "time": time, "netAmount": net,
            "description": desc, "transferItems": items}


VEST = [
    # day 1: 30 shares vest and are sold at once to cover tax
    _tx(1, "RECEIVE_AND_DELIVER", "2026-03-02T21:49:00+0000", 20, [_sec("ZZRS", 20)]),
    _tx(2, "RECEIVE_AND_DELIVER", "2026-03-02T21:49:00+0000", 0, [_sec("ZZRS", 20, "CLOSING")]),
    _tx(3, "RECEIVE_AND_DELIVER", "2026-03-02T21:49:00+0000", 10, [_sec("ZZRS", 10)]),
    _tx(4, "RECEIVE_AND_DELIVER", "2026-03-02T21:49:00+0000", 0, [_sec("ZZRS", 10, "CLOSING")]),
    _tx(5, "TRADE", "2026-03-02T21:49:00+0000", 2000.0,
        [_sec("ZZRS", -20, "OPENING", 100, 2000)]),
    _tx(6, "TRADE", "2026-03-02T21:49:00+0000", 1000.0,
        [_sec("ZZRS", -10, "OPENING", 100, 1000)]),
    # day 2: the remaining 60 arrive (two notice rows repeat day 1)
    _tx(7, "RECEIVE_AND_DELIVER", "2026-03-03T12:55:00+0000", 20, [_sec("ZZRS", 20)]),
    _tx(8, "RECEIVE_AND_DELIVER", "2026-03-03T12:55:00+0000", 10, [_sec("ZZRS", 10)]),
    _tx(9, "RECEIVE_AND_DELIVER", "2026-03-03T12:56:00+0000", 0, [_sec("ZZRS", 40, "OPENING")]),
    _tx(10, "RECEIVE_AND_DELIVER", "2026-03-03T12:56:00+0000", 0, [_sec("ZZRS", 20, "OPENING")]),
    _tx(11, "JOURNAL", "2026-03-03T12:40:00+0000", -2500.0, [_cash(-2500.0)], "tax for lapse"),
    # day 3: the 60 move from one side of the account to the other
    _tx(12, "RECEIVE_AND_DELIVER", "2026-03-04T06:59:00+0000", 0, [_sec("ZZRS", -60, "CLOSING")]),
    _tx(13, "RECEIVE_AND_DELIVER", "2026-03-04T06:59:00+0000", 0, [_sec("ZZRS", 60, "OPENING")]),
    # day 4: 25 sold
    _tx(14, "TRADE", "2026-03-05T15:50:00+0000", 2500.0,
        [_sec("ZZRS", -25, "CLOSING", 100, 2500)]),
]


def test_vest_rows_add_up_to_the_shares_held():
    tx = normalize_transactions(VEST)
    kinds = {t["id"]: t["type"] for t in tx}
    assert [kinds[i] for i in (1, 3, 7, 8)] == ["other"] * 4          # notice rows
    assert kinds[2] == kinds[4] == kinds[9] == kinds[10] == "transfer_in"
    assert kinds[12] == kinds[13] == "other"                          # internal move
    assert kinds[5] == kinds[6] == kinds[14] == "sell"
    out = rc.rebuild_lots("ZZRS", tx, 35)
    assert out["warnings"] == [] and out["unexplained_qty"] == 0
    assert [(lt["date"], lt["qty"]) for lt in out["lots"]] == [
        ("2026-03-03", 15), ("2026-03-03", 20)]
    # received shares are flows; the internal move is not
    flows = [t for t in tx if t["type"] in sb.FLOW_TYPES]
    assert sorted((t["type"], t["qty"]) for t in flows if t["qty"]) == [
        ("transfer_in", 10), ("transfer_in", 20), ("transfer_in", 20), ("transfer_in", 40)]
    assert [t["amount"] for t in flows if not t["qty"]] == [-2500.0]


def test_cash_journals_that_undo_each_other_are_not_flows():
    raw = [
        _tx(1, "JOURNAL", "2026-03-02T12:00:00+0000", -830.0, [_cash(-830)], "TRF FUNDS TO TYPE 1"),
        _tx(2, "JOURNAL", "2026-03-02T12:00:00+0000", 830.0, [_cash(830)], "TRF FUNDS FRM TYPE 2"),
        _tx(3, "JOURNAL", "2026-03-02T15:00:00+0000", 900.0, [_cash(900)], "TRANSFER FROM BANK"),
        _tx(4, "CASH_RECEIPT", "2026-03-02T16:00:00+0000", 900.0, [_cash(900)], "Tfr"),
    ]
    kinds = {t["id"]: t["type"] for t in normalize_transactions(raw)}
    assert kinds == {1: "other", 2: "other", 3: "deposit", 4: "deposit"}


def test_a_position_re_recorded_by_the_broker_is_not_a_purchase_or_a_flow():
    raw = [
        _tx(1, "TRADE", "2026-01-10T15:00:00+0000", -500.0, [_sec("ZZSY", 5, "OPENING", 100, -500)]),
        _tx(2, "TRADE", "2026-03-02T06:37:00+0000", 0, [_sec("ZZSY", 20, None, 90, 1800)],
            "System transfer"),
    ]
    tx = normalize_transactions(raw)
    assert [t["type"] for t in tx] == ["buy", "restated"]
    assert "restated" not in sb.FLOW_TYPES
    out = rc.rebuild_lots("ZZSY", tx, 20)     # the earlier buy is inside the restated 20
    assert out["warnings"] == []
    assert [(lt["date"], lt["qty"], lt["cost"], lt["source"]) for lt in out["lots"]] == [
        ("2026-03-02", 20, 90.0, "re-recorded by the broker")]


def _snap(day, hour, value, cash=1000.0):
    return {"ts": f"{day}T{hour:02d}:00:00", "total_value": value, "cash": cash}


def test_values_the_feed_froze_on_are_not_used_as_a_starting_value():
    snaps = [_snap("2026-03-27", 12, 50_000.0), _snap("2026-03-30", 9, 50_100.0)]
    # frozen: the same total on four trading days, and an odd one in between
    snaps += [_snap(d, 12, 80_000.0) for d in ("2026-03-30", "2026-03-31", "2026-04-01",
                                                "2026-04-02")]
    snaps.insert(4, _snap("2026-03-31", 18, 79_990.0))
    snaps.append(_snap("2026-04-06", 12, 51_000.0))
    got = sb.nearest_snapshot(snaps, dt.date(2026, 4, 1))
    assert got is not None and got[1] == 50_100.0 and got[0] == dt.date(2026, 3, 30)


def test_a_weekend_of_identical_values_is_kept():
    snaps = [_snap("2026-03-27", 20, 50_000.0), _snap("2026-03-28", 12, 50_000.0),
             _snap("2026-03-29", 12, 50_000.0), _snap("2026-03-30", 8, 50_000.0)]
    assert sb.nearest_snapshot(snaps, dt.date(2026, 3, 29))[1] == 50_000.0


def test_an_all_cash_account_is_never_called_frozen():
    snaps = [_snap(d, 12, 5_000.0, cash=5_000.0)
             for d in ("2026-03-30", "2026-03-31", "2026-04-01", "2026-04-02")]
    assert sb.nearest_snapshot(snaps, dt.date(2026, 4, 1))[1] == 5_000.0


def test_a_regulatory_headline_prompts_but_does_not_block_room_to_add():
    from tests.test_rules_check import NOW, account, ctx, filler, holding, row, run, state
    acct = account([("ZZAA", 10, 1_000.0, 1_000.0)] + filler(1_000))
    hits = [{"date": NOW.date().isoformat(), "headline": "Regulator opens a review of ZZAA"}]
    out = run("ZZAA", state([holding("ZZAA")]), ctx(acct, 100.0, regulatory_hits=hits))
    c = row(out, "cooling_off")
    assert c["state"] == "attention" and c["inputs"]["headline_only"] is True
    assert c["result"].startswith("1 regulatory headline in the last 48 hours")
    assert out["room_to_add"]["reason_key"] != "cooling_off"
    assert out["room_to_add"]["amount_usd"] > 0
