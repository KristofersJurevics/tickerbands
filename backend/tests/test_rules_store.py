"""
My rules — the rules store (docs/RULES_SPEC.md §1–§2): load with defaults,
version-1 import, validation, atomic writes, malformed files never
overwritten, and the /api/rules routes. Fictional ZZ tickers only.
"""
import json
import os

import pytest

import config
from analysis import rules_store


@pytest.fixture()
def rules_path(tmp_path, monkeypatch):
    p = tmp_path / "rules.json"
    monkeypatch.setattr(config, "RULES_PATH", str(p))
    return p


V1_DOC = {
    "updated": "2031-03-10",
    "limits": {"single_stock_cap_pct": 10, "related_group_cap_pct": 35,
               "cash_floor_usd": 3000, "max_new_purchase_pct": 3,
               "max_new_purchases_per_month": 1, "cooling_off_hours_after_news": 48,
               "borrowing_allowed": False, "harvest_loss_min_usd": 2000,
               "harvest_loss_min_pct": 5, "wash_sale_days_each_side": 30,
               "review_max_days": 90},
    "groups": {"ai": ["ZZAA", "ZZBB"]},
    "holdings": [
        {"symbol": "ZZAA", "kind": "conviction", "reason": "Sells picks to miners",
         "falsifiers": ["Gross margin below 60%", "Top customer leaves"],
         "status": "intact", "next_review": "2031-05-01", "confirmed_by_user": True},
        {"symbol": "ZZFD", "kind": "core_fund", "reason": "Broad index ballast",
         "falsifiers": [], "status": "intact", "next_review": "2031-06-01",
         "confirmed_by_user": True},
    ],
    "overrides_log": [],
}


def test_missing_file_is_no_rules_with_defaults(rules_path):
    st = rules_store.load()
    assert st["exists"] is False and st["error"] is None
    assert st["doc"]["limits"] == rules_store.DEFAULT_LIMITS
    assert all(st["doc"]["enabled"].values())
    assert st["doc"]["holdings"] == [] and st["doc"]["groups"] == {}


def test_v1_import_converts_only_what_the_spec_says(rules_path):
    doc, notes = rules_store.upgrade(json.loads(json.dumps(V1_DOC)))
    assert doc["schema_version"] == 2
    a = next(h for h in doc["holdings"] if h["symbol"] == "ZZAA")
    assert a["falsifiers"] == [
        {"id": "zzaa-1", "text": "Gross margin below 60%", "check_by": None},
        {"id": "zzaa-2", "text": "Top customer leaves", "check_by": None}]
    assert a["falsifiers_required"] is True
    assert a["last_reviewed"] == "2031-03-10"           # ← the file's `updated`
    f = next(h for h in doc["holdings"] if h["symbol"] == "ZZFD")
    assert f["falsifiers_required"] is False             # core_fund
    # defaults filled, nothing else changed
    assert doc["limits"]["at_limit_tolerance_pct"] == 0.25
    assert doc["limits"]["benchmark"] == "SPY" and doc["limits"]["scoreboard_start"] is None
    assert doc["enabled"] == rules_store.DEFAULT_ENABLED
    for k, v in V1_DOC["limits"].items():
        assert doc["limits"][k] == v
    assert a["reason"] == "Sells picks to miners" and a["status"] == "intact"
    assert doc["groups"] == {"ai": ["ZZAA", "ZZBB"]}
    assert any("version 1" in n for n in notes)


def test_v1_file_is_read_without_rewriting_it(rules_path):
    rules_path.write_text(json.dumps(V1_DOC))
    before = rules_path.read_text()
    st = rules_store.load()
    assert st["exists"] and st["error"] is None and st["converted_from_v1"]
    assert st["doc"]["holdings"][0]["falsifiers"][0]["id"] == "zzaa-1"
    assert rules_path.read_text() == before


def test_malformed_file_reported_and_never_overwritten(rules_path):
    rules_path.write_text("{not json")
    st = rules_store.load()
    assert st["exists"] is True
    assert st["error"].startswith("rules file could not be read: ")
    with pytest.raises(rules_store.RulesError) as e:
        rules_store.set_section("limits", rules_store.DEFAULT_LIMITS)
    assert "could not be read" in str(e.value)
    assert rules_path.read_text() == "{not json"


def test_atomic_write_leaves_no_temp_and_valid_json(rules_path):
    rules_store.put_holding("zzaa", {"reason": "r", "status": "intact",
                                     "falsifiers": ["a", "b"], "confirmed_by_user": True})
    files = os.listdir(rules_path.parent)
    assert files == ["rules.json"]
    doc = json.loads(rules_path.read_text())
    assert doc["schema_version"] == 2
    h = doc["holdings"][0]
    assert h["symbol"] == "ZZAA" and h["falsifiers"][1]["id"] == "zzaa-2"
    assert h["last_reviewed"]                          # set to today's NY date


def test_atomic_write_failure_keeps_old_file(rules_path, monkeypatch):
    rules_store.put_holding("ZZAA", {"reason": "first", "status": "intact"})
    good = rules_path.read_text()

    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(rules_store.os, "replace", boom)
    with pytest.raises(OSError):
        rules_store.put_holding("ZZAA", {"reason": "second", "status": "intact"})
    assert rules_path.read_text() == good
    assert os.listdir(rules_path.parent) == ["rules.json"]


@pytest.mark.parametrize("mutate, word", [
    (lambda d: d["limits"].update(single_stock_cap_pct=140), "single_stock_cap_pct"),
    (lambda d: d["limits"].update(cash_floor_usd="lots"), "cash_floor_usd"),
    (lambda d: d["holdings"].append(dict(d["holdings"][0])), "duplicate symbol"),
    (lambda d: d["holdings"][0].update(status="shaky"), "status"),
    (lambda d: d["holdings"][0]["falsifiers"].append(
        {"id": "zzaa-1", "text": "again", "check_by": None}), "falsifier id"),
    (lambda d: d["enabled"].update(tax="yes"), "enabled"),
    (lambda d: d["groups"].update(ai="ZZAA"), "group"),
])
def test_validation_rejects_with_readable_message(mutate, word):
    doc, _ = rules_store.upgrade(json.loads(json.dumps(V1_DOC)))
    mutate(doc)
    errs = rules_store.validate(doc)
    assert errs and any(word in e for e in errs), errs


def test_import_replace_and_merge(rules_path):
    out = rules_store.import_document(json.loads(json.dumps(V1_DOC)), "replace")
    assert sorted(out["imported"]["holdings"]) == ["ZZAA", "ZZFD"]
    assert out["converted_from_v1"] is True
    # merge: an existing symbol is skipped, a new one added, limits kept
    rules_store.set_section("limits", {**rules_store.load()["doc"]["limits"],
                                       "single_stock_cap_pct": 8})
    new = {"schema_version": 2, "limits": {"single_stock_cap_pct": 20},
           "holdings": [{"symbol": "ZZAA", "reason": "other", "status": "broken"},
                        {"symbol": "ZZCC", "reason": "new one", "status": "unproven"}],
           "groups": {"ai": ["ZZCC"], "metals": ["ZZGL"]}}
    out = rules_store.import_document(new, "merge")
    assert out["imported"]["holdings"] == ["ZZCC"]
    assert any(s["what"] == "holding ZZAA" for s in out["skipped"])
    doc = rules_store.load()["doc"]
    assert doc["limits"]["single_stock_cap_pct"] == 8
    assert next(h for h in doc["holdings"] if h["symbol"] == "ZZAA")["reason"] == \
        "Sells picks to miners"
    assert doc["groups"]["metals"] == ["ZZGL"] and doc["groups"]["ai"] == ["ZZAA", "ZZBB"]


def test_import_invalid_document_rejected_and_file_untouched(rules_path):
    rules_store.import_document(json.loads(json.dumps(V1_DOC)), "replace")
    before = rules_path.read_text()
    bad = json.loads(json.dumps(V1_DOC))
    bad["holdings"][0]["status"] = "great"
    with pytest.raises(rules_store.RulesError):
        rules_store.import_document(bad, "replace")
    assert rules_path.read_text() == before


# ─── API ───────────────────────────────────────────────────────────────────────

@pytest.fixture()
def api(tmp_db, mock_mode, rules_path):
    from fastapi.testclient import TestClient
    from app import app
    with TestClient(app) as c:
        yield c


def test_api_rules_roundtrip(api, rules_path):
    r = api.get("/api/rules").json()
    assert r["exists"] is False and r["error"] is None and r["limits"]["benchmark"] == "SPY"
    lim = {**r["limits"], "single_stock_cap_pct": 12}
    assert api.put("/api/rules/limits", json=lim).status_code == 200
    assert api.put("/api/rules/groups", json={"ai": ["zzaa", "ZZBB"]}).status_code == 200
    assert api.put("/api/rules/enabled",
                   json={**r["enabled"], "scoreboard": False}).status_code == 200
    h = {"reason": "Thesis", "falsifiers": [{"id": "zzaa-m", "text": "Margin < 60%"},
                                            {"id": "zzaa-c", "text": "Customer leaves"}],
         "status": "intact", "next_review": "2031-05-01", "confirmed_by_user": True}
    assert api.put("/api/rules/holdings/zzaa", json=h).status_code == 200
    assert api.post("/api/rules/overrides", json={
        "date": "2031-03-01", "symbol": "ZZAA", "rule": "falsifier",
        "falsifier_id": "zzaa-m", "what_fired": "x", "decision": "hold",
        "reason_given": "y"}).status_code == 200
    r = api.get("/api/rules").json()
    assert r["exists"] is True and r["limits"]["single_stock_cap_pct"] == 12
    assert r["groups"] == {"ai": ["ZZAA", "ZZBB"]}
    assert r["enabled"]["scoreboard"] is False
    assert r["holdings"][0]["symbol"] == "ZZAA" and len(r["overrides_log"]) == 1
    assert api.delete("/api/rules/holdings/ZZAA").status_code == 200
    assert api.get("/api/rules").json()["holdings"] == []
    assert api.delete("/api/rules/holdings/ZZAA").status_code == 404


def test_api_rejects_invalid_writes(api, rules_path):
    r = api.put("/api/rules/limits", json={**rules_store.DEFAULT_LIMITS,
                                           "single_stock_cap_pct": -1})
    assert r.status_code == 422 and "single_stock_cap_pct" in r.json()["detail"]
    r = api.put("/api/rules/holdings/ZZAA", json={"status": "fine"})
    assert r.status_code == 422 and "status" in r.json()["detail"]
    assert not rules_path.exists()


def test_api_import_and_malformed_conflict(api, rules_path):
    r = api.post("/api/rules/import", json={"document": V1_DOC, "mode": "replace"})
    assert r.status_code == 200 and sorted(r.json()["imported"]["holdings"]) == ["ZZAA", "ZZFD"]
    rules_path.write_text("[1, 2")
    g = api.get("/api/rules").json()
    assert g["exists"] is True and g["error"].startswith("rules file could not be read")
    r = api.put("/api/rules/groups", json={})
    assert r.status_code == 409
    assert rules_path.read_text() == "[1, 2"
