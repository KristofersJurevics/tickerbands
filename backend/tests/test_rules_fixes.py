"""
My rules — fixes from the independent review (docs/RULES_SPEC.md): the
overview tax cell text, rule 1 in room to add, cached transactions on a
forced analysis, the store's write lock, unknown holding keys kept, merge
import into an empty store, falsifier ids never reused, dollars-only room
without a price, the broken-status sentence in the prompt, splits and
dividend reinvestments, positions summed across accounts, the cooling-off
wording, and the scoreboard / schema-version / dropped-key reports.
Fictional ZZ tickers and round numbers only.
"""
import datetime as dt
import json
import threading
import time

import pytest

import config
from analysis import market_clock as mc
from analysis import rules_check, rules_scoreboard, rules_store


def ny(*a):
    return dt.datetime(*a, tzinfo=mc.NY)


NOW = ny(2026, 11, 18, 12, 0)


@pytest.fixture()
def rules_path(tmp_path, monkeypatch):
    p = tmp_path / "rules.json"
    monkeypatch.setattr(config, "RULES_PATH", str(p))
    return p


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


def account(positions, cash=20_000.0, total=None):
    pos = [{"symbol": s, "qty": q, "market_value": mv, "cost_basis": cb}
           for s, q, mv, cb in positions]
    return {"total_value": total or round(sum(p["market_value"] for p in pos) + cash, 2),
            "cash": cash, "positions": pos, "as_of": "2026-11-18T11:55:00"}


def ctx(acct, price, **kw):
    base = {"price": price, "account": acct, "sessions": [], "filings": [],
            "regulatory_hits": [], "transactions": [], "transactions_from": "2025-10-01",
            "falsifier_watch": None}
    base.update(kw)
    return base


def row(out, key):
    return next(r for r in out["rows"] if r["key"] == key)


FILL = ("ZZFILL", 1, 70_000.0, 70_000.0)


# ─── 1. overview tax cell carries display text ─────────────────────────────────

def test_overview_tax_cell_has_result_state_detail():
    acct = account([("ZZAA", 100, 9_000.0, 12_000.0), FILL], cash=21_000.0)
    out = rules_check.build_overview(state([holding("ZZAA")]),
                                     {"account": acct, "transactions": []}, NOW)
    cell = next(r for r in out["holdings"] if r["symbol"] == "ZZAA")["tax"]
    for k in ("missing", "qualifies", "gain", "gain_pct", "recent_purchase",
              "loss_sale_clears"):
        assert k in cell
    assert cell["qualifies"] is True
    assert cell["result"] == "Loss of $3,000 (−25.0%) qualifies for a tax-loss sale"
    assert cell["state"] == "attention"
    assert "lots (FIFO)" in cell["detail"]
    # the same text as the ticker page's Tax row
    page = rules_check.build_rules_check("ZZAA", state([holding("ZZAA")]),
                                         ctx(acct, 90.0), NOW)
    assert row(page, "tax")["result"] == cell["result"]


# ─── 2. room to add follows rule 1 ─────────────────────────────────────────────

@pytest.mark.parametrize("h, why", [
    (holding("ZZAA", reason=""), "no written reason"),
    (holding("ZZAA", status="unproven", reason="  "), "no written reason"),
    (holding("ZZAA", falsifiers=1), "fewer than two falsifiers"),
])
def test_room_zero_without_written_reason(h, why):
    acct = account([("ZZAA", 10, 1_000.0, 1_000.0), FILL], cash=29_000.0)
    out = rules_check.build_rules_check("ZZAA", state([h]), ctx(acct, 100.0), NOW)
    ra = out["room_to_add"]
    assert ra["amount_usd"] == 0 and ra["reason_key"] == "written_reason"
    assert ra["reason"].startswith(why)
    assert row(out, "room_to_add")["result"] == f"No room — {why}"


def test_room_positive_when_falsifiers_not_required():
    h = holding("ZZAA", falsifiers=0, falsifiers_required=False)
    acct = account([("ZZAA", 10, 1_000.0, 1_000.0), FILL], cash=29_000.0)
    ra = rules_check.build_rules_check("ZZAA", state([h]), ctx(acct, 100.0),
                                       NOW)["room_to_add"]
    assert ra["amount_usd"] > 0


def test_status_blocks_before_written_reason():
    h = holding("ZZAA", status="weakened", reason="")
    acct = account([("ZZAA", 10, 1_000.0, 1_000.0), FILL], cash=29_000.0)
    ra = rules_check.build_rules_check("ZZAA", state([h]), ctx(acct, 100.0),
                                       NOW)["room_to_add"]
    assert ra["reason_key"] == "status"


# ─── 3. a forced analysis uses the cached transactions ─────────────────────────

def test_forced_analysis_does_not_force_transactions(rules_path, monkeypatch):
    from analysis import composer
    rules_store.put_holding("ZZAA", holding("ZZAA"))
    calls = []
    monkeypatch.setattr(composer, "account_transactions",
                        lambda force=False: calls.append(force) or
                        {"transactions": [], "from": None, "missing": None})
    out = composer._rules_check_for("ZZAA", {"price": 100.0}, {"status": "disabled"}, [],
                                    [], [], [], [], [], True, NOW)
    assert out["status"] == "ok"
    assert calls == [False]
    monkeypatch.setattr(composer, "_account_for_rules", lambda force: (None, "none", None))
    monkeypatch.setattr(composer, "portfolio_history", lambda n: [])
    monkeypatch.setattr(composer, "_bars_2y", lambda s, f: [])
    composer.rules_overview(force=True)
    assert calls[-1] is True


# ─── 4. writes are serialized ──────────────────────────────────────────────────

def test_concurrent_writes_do_not_lose_changes(rules_path, monkeypatch):
    rules_store.save(rules_store.defaults())
    real = rules_store._write_atomic

    def slow(doc, p):
        time.sleep(0.05)
        real(doc, p)

    monkeypatch.setattr(rules_store, "_write_atomic", slow)
    threads = [threading.Thread(target=rules_store.put_holding,
                                args=(s, holding(s))) for s in ("ZZAA", "ZZBB", "ZZCC")]
    threads.append(threading.Thread(target=rules_store.add_override,
                                    args=({"symbol": "ZZAA", "rule": "falsifier"},)))
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    doc = rules_store.load()["doc"]
    assert sorted(h["symbol"] for h in doc["holdings"]) == ["ZZAA", "ZZBB", "ZZCC"]
    assert len(doc["overrides_log"]) == 1


# ─── 5. put_holding keeps keys the app does not know ───────────────────────────

def test_put_holding_keeps_unknown_keys(rules_path):
    rules_store.put_holding("ZZAA", {**holding("ZZAA"), "my_tag": "x", "notes2": [1]})
    rules_store.put_holding("ZZAA", {"reason": "New reason", "status": "intact",
                                     "notes2": [2]})
    h = rules_store.load()["doc"]["holdings"][0]
    assert h["my_tag"] == "x"            # kept from the existing entry
    assert h["notes2"] == [2]            # the request wins for a key it sends
    assert h["reason"] == "New reason"
    assert h["falsifiers"] == []         # a known key not sent takes its default


# ─── 6. merge into an empty store takes the file's limits ──────────────────────

def test_merge_import_without_store_takes_limits_and_enabled(rules_path):
    doc = {"schema_version": 2, "limits": {"single_stock_cap_pct": 8},
           "enabled": {"tax": False}, "holdings": [holding("ZZAA")]}
    rep = rules_store.import_document(doc, "merge")
    assert rep["store_existed"] is False
    assert rep["imported"]["limits"] is True and rep["imported"]["enabled"] is True
    assert any("no rules file yet" in n for n in rep["notes"])
    st = rules_store.load()["doc"]
    assert st["limits"]["single_stock_cap_pct"] == 8
    assert st["limits"]["cash_floor_usd"] == 3000
    assert st["enabled"]["tax"] is False
    # with a store, merge keeps the user's limits
    rep2 = rules_store.import_document({**doc, "limits": {"single_stock_cap_pct": 5}},
                                       "merge")
    assert rep2["store_existed"] is True and rep2["imported"]["limits"] is False
    assert rules_store.load()["doc"]["limits"]["single_stock_cap_pct"] == 8


# ─── 7. falsifier ids are never reused ─────────────────────────────────────────

def test_falsifier_ids_never_reused_after_delete(rules_path):
    rules_store.put_holding("ZZAA", {"reason": "r", "status": "intact",
                                     "falsifiers": ["one", "two", "three"]})
    h = rules_store.load()["doc"]["holdings"][0]
    assert [f["id"] for f in h["falsifiers"]] == ["zzaa-1", "zzaa-2", "zzaa-3"]
    keep = [f for f in h["falsifiers"] if f["id"] != "zzaa-3"]
    rules_store.put_holding("ZZAA", {"reason": "r", "status": "intact",
                                     "falsifiers": keep + [{"text": "four"}]})
    doc = rules_store.load()["doc"]
    ids = [f["id"] for f in doc["holdings"][0]["falsifiers"]]
    assert ids == ["zzaa-1", "zzaa-2", "zzaa-4"]
    assert doc["falsifier_seq"]["ZZAA"] == 4
    # deleting the whole holding keeps the counter
    assert rules_store.delete_holding("ZZAA")
    rules_store.put_holding("ZZAA", {"reason": "r", "status": "intact",
                                     "falsifiers": ["again"]})
    assert rules_store.load()["doc"]["holdings"][0]["falsifiers"][0]["id"] == "zzaa-5"


def test_client_ids_kept_and_no_positional_collision(rules_path):
    rules_store.put_holding("ZZAA", {"reason": "r", "status": "intact", "falsifiers": [
        {"id": "zzaa-2", "text": "kept"}, {"text": "new"}, {"id": "zzaa-margin", "text": "m"}]})
    ids = [f["id"] for f in rules_store.load()["doc"]["holdings"][0]["falsifiers"]]
    assert ids == ["zzaa-2", "zzaa-3", "zzaa-margin"]


def test_v1_import_continues_counter_and_keeps_matching_ids(rules_path):
    rules_store.put_holding("ZZAA", {"reason": "r", "status": "intact",
                                     "falsifiers": ["alpha", "beta", "gamma"]})
    h = rules_store.load()["doc"]["holdings"][0]
    rules_store.put_holding("ZZAA", {**h, "falsifiers": h["falsifiers"][:2]})
    v1 = {"updated": "2026-11-01", "holdings": [
        {"symbol": "ZZAA", "reason": "r", "status": "intact",
         "falsifiers": ["alpha", "beta", "delta"]}]}
    rules_store.import_document(v1, "replace")
    ids = {f["text"]: f["id"] for f in rules_store.load()["doc"]["holdings"][0]["falsifiers"]}
    assert ids == {"alpha": "zzaa-1", "beta": "zzaa-2", "delta": "zzaa-4"}


# ─── 8. room display without a price ───────────────────────────────────────────

def test_overview_room_display_dollars_only_when_not_held():
    acct = account([FILL], cash=30_000.0)
    out = rules_check.build_overview(state([holding("ZZAA")], limits={"cash_floor_usd": 0}),
                                     {"account": acct, "transactions": []}, NOW)
    r = next(r for r in out["holdings"] if r["symbol"] == "ZZAA")
    assert r["held"] is False
    assert r["room_to_add"]["shares"] is None and r["room_to_add"]["price"] is None
    assert r["room_display"] == "$3,000"
    assert "None" not in r["room_display"]


# ─── 9. the prompt's broken status sentence ────────────────────────────────────

def test_prompt_broken_status_sentence():
    from api import research_prompt as rp
    assert rp.RULE_STATUS_WORDS["broken"].endswith(
        "your rule says sell, or record why you are overriding it")
    assert rp.OVERRIDE_SENTENCE in rp.RULE_STATUS_WORDS["broken"]


# ─── 10. splits and dividend reinvestments ─────────────────────────────────────

def test_split_on_record_hides_per_lot_gains_keeps_total():
    tx = [{"date": "2026-03-02", "type": "buy", "symbol": "ZZAA", "qty": 50, "price": 200.0},
          {"date": "2026-06-01", "type": "other", "symbol": "ZZAA", "qty": None,
           "price": None, "description": "STOCK SPLIT 2 FOR 1"}]
    acct = account([("ZZAA", 100, 8_000.0, 10_000.0), FILL], cash=22_000.0)
    out = rules_check.build_rules_check("ZZAA", state([holding("ZZAA")]),
                                        ctx(acct, 80.0, transactions=tx), NOW)
    t = row(out, "tax")
    assert t["inputs"]["split_dates"] == ["2026-06-01"]
    assert t["inputs"]["lots_rebuilt"] is False
    assert all(lt["gain"] is None for lt in t["inputs"]["lots"])
    assert t["inputs"]["gain"] == -2000.0          # broker cost basis
    assert t["inputs"]["qualifies"] is True        # 20% loss
    assert rules_check.SPLIT_NOTE in t["detail"]
    assert "(—)" in t["detail"]


def test_dividend_reinvestment_does_not_use_the_months_purchase():
    tx = [{"date": "2026-11-05", "type": "dividend", "symbol": "ZZAA", "amount": 50.0},
          {"date": "2026-11-05", "type": "buy", "symbol": "ZZAA", "qty": 0.5, "price": 100.0,
           "amount": -50.0},
          {"date": "2026-11-09", "type": "buy", "symbol": "ZZBB", "qty": 1, "price": 30.0,
           "amount": -30.0, "description": "Dividend reinvestment"}]
    acct = account([("ZZAA", 10, 1_000.0, 1_000.0), FILL], cash=29_000.0)
    out = rules_check.build_rules_check("ZZAA", state([holding("ZZAA")]),
                                        ctx(acct, 100.0, transactions=tx), NOW)
    p = row(out, "purchase_this_month")
    assert p["result"] == "Available"
    assert [b["symbol"] for b in p["inputs"]["reinvested"]] == ["ZZAA", "ZZBB"]
    assert "dividend reinvestments do not count" in p["detail"]
    assert out["room_to_add"]["amount_usd"] > 0
    # an ordinary buy still counts
    tx.append({"date": "2026-11-10", "type": "buy", "symbol": "ZZCC", "qty": 1,
               "price": 40.0, "amount": -40.0})
    out = rules_check.build_rules_check("ZZAA", state([holding("ZZAA")]),
                                        ctx(acct, 100.0, transactions=tx), NOW)
    assert row(out, "purchase_this_month")["result"] == "Used on 2026-11-10 (ZZCC)"


# ─── 11. the same symbol in two accounts ───────────────────────────────────────

def test_positions_summed_across_accounts():
    acct = account([("ZZAA", 40, 4_000.0, 3_000.0), ("ZZAA", 60, 6_000.0, 5_000.0), FILL],
                   cash=20_000.0)
    out = rules_check.build_rules_check("ZZAA", state([holding("ZZAA")]),
                                        ctx(acct, 100.0), NOW)
    ps = row(out, "position_size")
    assert ps["inputs"]["qty"] == 100 and ps["inputs"]["position_value"] == 10_000.0
    assert row(out, "tax")["inputs"]["cost_basis"] == 8_000.0
    ov = rules_check.build_overview(state([holding("ZZAA")]),
                                    {"account": acct, "transactions": []}, NOW)
    r = next(r for r in ov["holdings"] if r["symbol"] == "ZZAA")
    assert r["market_value"] == 10_000.0 and r["weight_pct"] == 10.0
    assert r["tax"]["gain"] == 2_000.0


def test_merge_positions_cost_basis_none_when_one_missing():
    m = rules_check.merge_positions([{"symbol": "zzaa", "qty": 1, "market_value": 10,
                                      "cost_basis": 5},
                                     {"symbol": "ZZAA", "qty": 2, "market_value": 20,
                                      "cost_basis": None}])
    assert m["ZZAA"]["qty"] == 3 and m["ZZAA"]["market_value"] == 30
    assert m["ZZAA"]["cost_basis"] is None and m["ZZAA"]["accounts"] == 2


# ─── 12. cooling-off covers sales too ──────────────────────────────────────────

def test_cooling_off_detail_mentions_sales():
    acct = account([("ZZAA", 10, 1_000.0, 1_000.0), FILL], cash=29_000.0)
    sessions = [{"session_date": "2026-11-17", "z": 2.5, "market_net_pct": None}]
    out = rules_check.build_rules_check("ZZAA", state([holding("ZZAA")]),
                                        ctx(acct, 100.0, sessions=sessions), NOW)
    c = row(out, "cooling_off")
    assert c["state"] == "blocked"
    assert "a sale as well as an add" in c["detail"]
    assert out["room_to_add"]["reason_key"] == "cooling_off"


# ─── 13. scoreboard start-date flows, newer schema, dropped keys ───────────────

def test_flow_on_start_date_is_documented():
    tx = [{"date": "2026-10-01", "type": "deposit", "amount": 1000.0},
          {"date": "2026-10-15", "type": "deposit", "amount": 500.0}]
    p = rules_scoreboard.period_return(
        "Q4", dt.date(2026, 10, 1), dt.date(2026, 11, 18), start_value=10_000.0,
        start_basis="snap", end_value=11_000.0, end_basis="live", transactions=tx,
        tx_from="2025-10-01", benchmark="ZZBM",
        benchmark_bars=[{"date": "2026-10-01", "close": 100.0},
                        {"date": "2026-11-18", "close": 101.0}])
    assert p["status"] == "ok"
    assert p["net_flows"] == 500.0
    assert [f["amount"] for f in p["flows_on_start_date"]] == [1000.0]
    assert "flows dated 2026-10-01" in p["detail"] and "1 such flow" in p["detail"]


def test_newer_schema_version_is_an_error(rules_path):
    rules_path.write_text(json.dumps({"schema_version": 99, "holdings": []}))
    st = rules_store.load()
    assert st["error"] and "rules file is from a newer version" in st["error"]
    with pytest.raises(rules_store.RulesError, match="newer version"):
        rules_store.import_document({"schema_version": 3}, "replace",
                                    overwrite_unreadable=True)


def test_import_reports_dropped_top_level_keys(rules_path):
    rep = rules_store.import_document({"schema_version": 2, "holdings": [],
                                       "colour": "blue", "exists": True}, "replace")
    assert rep["dropped_keys"] == ["colour"]
    assert any(s["what"] == "top-level key 'colour'" for s in rep["skipped"])
    assert "colour" not in json.loads(rules_path.read_text())
