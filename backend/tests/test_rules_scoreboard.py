"""
My rules — the quarterly scoreboard (docs/RULES_SPEC.md §6): money-weighted
return with external flows removed, the benchmark over the same dates, no
annualizing under a year, "—" when the starting value is unknown.
Hand-computed fictional numbers.
"""
import datetime as dt

import pytest

from analysis import rules_scoreboard as sb

D = dt.date


def bars(points):
    return [{"date": d, "close": c} for d, c in points]


BENCH = bars([("2026-10-29", 395.0), ("2026-10-30", 400.0), ("2026-11-16", 405.0),
              ("2026-11-30", 410.0), ("2026-12-01", 412.0)])


def test_modified_dietz_hand_computed():
    # V0 10,000; +1,000 deposited halfway (day 15 of 30); V1 11,550
    # R = (11,550 − 10,000 − 1,000) ÷ (10,000 + 0.5 × 1,000) = 550 ÷ 10,500
    r = sb.modified_dietz(10_000, 11_550, [(D(2026, 11, 16), 1_000)],
                          D(2026, 11, 1), D(2026, 12, 1))
    assert r == pytest.approx(550 / 10_500)


def test_period_with_deposit_and_transfer_in_and_benchmark():
    txs = [{"date": "2026-11-16", "type": "deposit", "symbol": None, "qty": None,
            "price": None, "amount": 1_000.0},
           {"date": "2026-11-16", "type": "transfer_in", "symbol": "ZZAA", "qty": 10,
            "price": 50.0, "amount": 0.0},
           {"date": "2026-11-20", "type": "dividend", "symbol": "ZZAA", "qty": None,
            "price": None, "amount": 25.0},
           {"date": "2026-11-21", "type": "buy", "symbol": "ZZAA", "qty": 1,
            "price": 100.0, "amount": -100.0}]
    p = sb.period_return("test", D(2026, 11, 1), D(2026, 12, 1),
                         start_value=10_000.0, start_basis="snapshot",
                         end_value=12_050.0, end_basis="live account",
                         transactions=txs, tx_from="2026-06-01",
                         benchmark="SPY", benchmark_bars=BENCH)
    assert p["status"] == "ok"
    # flows: +1,000 deposit and +500 transferred-in shares, both at w = 0.5
    assert p["net_flows"] == pytest.approx(1_500.0)
    exp = (12_050 - 10_000 - 1_500) / (10_000 + 0.5 * 1_500)
    assert p["return_pct"] == pytest.approx(exp * 100, abs=1e-6)
    assert p["annualized_pct"] is None and p["annualized"] is False
    assert p["dividends_included"] is True
    b = p["benchmark"]
    # same dates: last close on/before Nov 1 (Oct 30, 400) → Dec 1 (412)
    assert b["start_close"] == 400.0 and b["end_close"] == 412.0
    assert b["return_pct"] == pytest.approx(3.0)
    assert b["dividends_included"] is False


def test_transfer_in_without_value_makes_the_period_unknown():
    txs = [{"date": "2026-11-16", "type": "transfer_in", "symbol": "ZZAA", "qty": 10,
            "price": None, "amount": 0.0}]
    p = sb.period_return("test", D(2026, 11, 1), D(2026, 12, 1), start_value=10_000.0,
                         start_basis="snapshot", end_value=11_000.0, end_basis="live",
                         transactions=txs, tx_from="2026-06-01",
                         benchmark="SPY", benchmark_bars=BENCH)
    assert p["status"] == "unknown" and p["result"] == "—"
    assert "ZZAA" in p["detail"]
    # …unless a price for that date is supplied
    p = sb.period_return("test", D(2026, 11, 1), D(2026, 12, 1), start_value=10_000.0,
                         start_basis="snapshot", end_value=11_000.0, end_basis="live",
                         transactions=txs, tx_from="2026-06-01",
                         benchmark="SPY", benchmark_bars=BENCH,
                         price_on=lambda s, d: 50.0)
    assert p["status"] == "ok" and p["net_flows"] == pytest.approx(500.0)


def test_unknown_start_value_is_a_dash():
    p = sb.period_return("test", D(2026, 11, 1), D(2026, 12, 1), start_value=None,
                         start_basis="no stored snapshot within 5 days of 2026-11-01",
                         end_value=11_000.0, end_basis="live", transactions=[],
                         tx_from="2026-06-01", benchmark="SPY", benchmark_bars=BENCH)
    assert p["status"] == "unknown" and p["result"] == "—"
    assert "no stored snapshot" in p["detail"]
    assert p["benchmark"]["return_pct"] == pytest.approx(3.0)   # still shown beside it


def test_transactions_not_covering_the_period_is_a_dash():
    p = sb.period_return("test", D(2026, 11, 1), D(2026, 12, 1), start_value=10_000.0,
                         start_basis="snapshot", end_value=11_000.0, end_basis="live",
                         transactions=[], tx_from="2026-11-10",
                         benchmark="SPY", benchmark_bars=BENCH)
    assert p["status"] == "unknown" and "2026-11-10" in p["detail"]


def test_longer_than_a_year_is_annualized():
    p = sb.period_return("since", D(2025, 1, 2), D(2027, 1, 2), start_value=10_000.0,
                         start_basis="snapshot", end_value=12_100.0, end_basis="live",
                         transactions=[], tx_from="2024-01-01",
                         benchmark="SPY", benchmark_bars=[])
    assert p["return_pct"] == pytest.approx(21.0)
    assert p["annualized"] is True
    assert p["annualized_pct"] == pytest.approx(((1.21) ** (365 / 730) - 1) * 100, abs=0.01)
    assert p["benchmark"]["return_pct"] is None


def test_quarter_bounds_and_build_from_snapshots():
    today = D(2026, 11, 25)
    (cs, ce), (ps, pe) = sb.quarter_bounds(today)
    assert (cs, ce) == (D(2026, 10, 1), today)
    assert (ps, pe) == (D(2026, 7, 1), D(2026, 9, 30))
    snaps = [{"ts": "2026-09-30T16:30:00", "total_value": 10_000.0},
             {"ts": "2026-07-02T10:00:00", "total_value": 9_000.0}]
    out = sb.build_scoreboard({"benchmark": "SPY", "scoreboard_start": None}, snaps,
                              current_value=10_500.0, transactions=[],
                              tx_from="2026-01-01", tx_missing=None,
                              benchmark_bars=[], today=today)
    cur, prev = out["periods"][0], out["periods"][1]
    assert cur["status"] == "ok" and cur["return_pct"] == pytest.approx(5.0)
    assert cur["start"] == "2026-09-30"           # measured from the snapshot's date
    # previous quarter: start snapshot 07-02 (within 5 days), end snapshot 09-30
    assert prev["status"] == "ok"
    assert prev["return_pct"] == pytest.approx((10_000 / 9_000 - 1) * 100)
    assert len(out["periods"]) == 2                # no scoreboard_start → no third row


def test_build_without_snapshots_or_transactions():
    out = sb.build_scoreboard({"benchmark": "SPY", "scoreboard_start": "2026-01-02"}, [],
                              current_value=10_500.0, transactions=None,
                              tx_from=None, tx_missing="transactions not available",
                              benchmark_bars=[], today=D(2026, 11, 25))
    assert len(out["periods"]) == 3
    for p in out["periods"]:
        assert p["result"] == "—" and p["status"] == "unknown"
