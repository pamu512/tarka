"""Observe-only holiday return / INR / wardrobing seed stays shadow and locked."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from author_catalog import PAYLOAD_FIELDS
from decision_api.json_rules import evaluate_adhoc_packs_json
from decision_api.rule_pack_validation import validate_rule_pack
from decision_api.shadow import get_observations, record_observation
from decision_api.shadow_auto_promote import (
    ObserveLocked,
    activate_shadow_pack,
    shadow_packs_eligible_for_auto_promote,
)
from field_registry import seed_names

_RULES = Path(__file__).resolve().parents[1] / "rules"
_NAME = "seed_holiday_return_inr_wardrobing_observe_v1.json"
_REFUND_OBSERVE = "seed_refund_observe_v1.json"
_DELIVERY_OBSERVE = "seed_delivery_observe_v1.json"
_FIELDS = ("wardrobing", "false_inr", "empty_box")
_AUTHOR_NOTES = (
    "Observe only. Cannot leave Observe or auto-Promote. "
    "First-party wardrobing / false-INR / empty-box flags on existing refund + delivery. "
    "Fail-closed when the fields are absent. Not production loss-prevention evidence."
)


def _load(name: str = _NAME) -> dict:
    return json.loads((_RULES / name).read_text(encoding="utf-8"))


def _hits(features: dict) -> list[str]:
    hits, _tags, _delta, _pf = evaluate_adhoc_packs_json([_load()], features, [])
    return hits


def test_seed_stays_shadow_locked_and_fields_are_registered(monkeypatch):
    from decision_api import json_rules
    from decision_api.config import settings

    monkeypatch.setattr(settings, "rules_path", str(_RULES))
    json_rules.load_rules()
    pack = _load()
    assert pack["mode"] == "shadow"
    assert pack["observe_locked"] is True
    assert pack["authored_by"] == "seed"
    assert pack["is_ai_authored"] is False
    assert pack["author_notes"].startswith(_AUTHOR_NOTES)
    assert "Promote to live" not in pack["author_notes"]
    shadow = {p.get("name") for p in json_rules.get_shadow_packs()}
    active = {p.get("name") for p in json_rules.get_active_packs_snapshot()}
    assert pack["name"] in shadow
    assert pack["name"] not in active
    assert validate_rule_pack(pack) == []
    allowed = seed_names()
    for rule in pack["rules"]:
        assert rule["description"].strip()
        for cond in rule["when"]:
            assert cond["field"] in allowed
            if cond["field"] in _FIELDS:
                assert cond["op"] == "eq"
                assert cond["value"] is True
            assert cond["op"] not in ("not_in", "not_exists")
    for name in _FIELDS:
        assert name in seed_names()
        assert name in PAYLOAD_FIELDS
    assert {r["id"] for r in pack["rules"]} == {
        "seed_refund_wardrobing",
        "seed_delivery_or_refund_false_inr",
        "seed_delivery_or_refund_empty_box",
    }


def test_refund_wardrobing_hits_rule_one():
    assert _hits({"event_type": "refund", "wardrobing": True}) == [
        "seed_refund_wardrobing"
    ]


def test_delivery_or_refund_false_inr_hits_rule_two():
    assert _hits({"event_type": "delivery", "false_inr": True}) == [
        "seed_delivery_or_refund_false_inr"
    ]
    assert _hits({"event_type": "refund", "false_inr": True}) == [
        "seed_delivery_or_refund_false_inr"
    ]


def test_delivery_or_refund_empty_box_hits_rule_three():
    assert _hits({"event_type": "delivery", "empty_box": True}) == [
        "seed_delivery_or_refund_empty_box"
    ]
    assert _hits({"event_type": "refund", "empty_box": True}) == [
        "seed_delivery_or_refund_empty_box"
    ]


def test_refund_with_all_flags_may_hit_all_rules():
    hits = _hits(
        {
            "event_type": "refund",
            "wardrobing": True,
            "false_inr": True,
            "empty_box": True,
        }
    )
    assert set(hits) == {
        "seed_refund_wardrobing",
        "seed_delivery_or_refund_false_inr",
        "seed_delivery_or_refund_empty_box",
    }


def test_fail_closed_when_required_fields_missing_empty_or_false():
    hits, _tags, delta, _pf = evaluate_adhoc_packs_json(
        [_load()], {"event_type": "refund"}, []
    )
    assert hits == []
    assert delta == 0
    assert _hits({"event_type": "refund"}) == []
    assert _hits({"event_type": "delivery"}) == []
    assert _hits({"event_type": "refund", "wardrobing": ""}) == []
    assert _hits({"event_type": "refund", "false_inr": ""}) == []
    assert _hits({"event_type": "refund", "empty_box": ""}) == []
    assert _hits({"event_type": "delivery", "false_inr": ""}) == []
    assert _hits({"event_type": "delivery", "empty_box": ""}) == []
    assert _hits({"event_type": "refund", "wardrobing": False}) == []
    assert _hits({"event_type": "refund", "false_inr": False}) == []
    assert _hits({"event_type": "refund", "empty_box": False}) == []
    assert _hits({"event_type": "delivery", "false_inr": False}) == []
    assert _hits({"event_type": "delivery", "empty_box": False}) == []
    assert _hits({}) == []


def test_partial_flags_do_not_hit_unrelated_rules():
    assert _hits({"event_type": "refund", "wardrobing": True}) == [
        "seed_refund_wardrobing"
    ]
    assert "seed_delivery_or_refund_false_inr" not in _hits(
        {"event_type": "refund", "wardrobing": True}
    )
    assert _hits({"event_type": "refund", "false_inr": True}) == [
        "seed_delivery_or_refund_false_inr"
    ]
    assert "seed_refund_wardrobing" not in _hits(
        {"event_type": "refund", "empty_box": True}
    )


def test_delivery_wardrobing_only_does_not_hit_rule_one():
    assert _hits({"event_type": "delivery", "wardrobing": True}) == []


def test_amount_only_refund_or_delivery_does_not_hit_this_pack():
    assert _hits({"event_type": "refund", "amount": 200}) == []
    assert _hits({"event_type": "refund", "amount": 999}) == []
    assert _hits({"event_type": "delivery", "amount": 150}) == []
    assert _hits({"event_type": "delivery", "amount": 999}) == []


def test_wrong_event_with_flags_does_not_hit():
    flags = {"wardrobing": True, "false_inr": True, "empty_box": True}
    assert _hits({"event_type": "claim", **flags}) == []
    assert _hits({"event_type": "payment", **flags}) == []
    assert _hits({"event_type": "promo", **flags}) == []
    assert _hits({"event_type": "payout", **flags}) == []


def test_missing_or_empty_event_type_with_flags_true_does_not_hit_rules_two_three():
    flags = {"false_inr": True, "empty_box": True}
    assert _hits({**flags}) == []
    assert _hits({"event_type": "", **flags}) == []
    assert "seed_delivery_or_refund_false_inr" not in _hits(
        {**flags, "wardrobing": True}
    )
    assert "seed_delivery_or_refund_empty_box" not in _hits(
        {"event_type": "", "empty_box": True}
    )


def test_seed_refund_and_delivery_observe_amount_packs_are_unchanged():
    refund = _load(_REFUND_OBSERVE)
    assert refund["name"] == "seed_refund_observe"
    assert refund["author_notes"] == "Promote to live; seeds are Observe."
    assert "observe_locked" not in refund
    assert [r["id"] for r in refund["rules"]] == ["seed_refund_amount"]
    refund_hits, _t, _d, _p = evaluate_adhoc_packs_json(
        [refund], {"event_type": "refund", "amount": 200}, []
    )
    assert refund_hits == ["seed_refund_amount"]
    delivery = _load(_DELIVERY_OBSERVE)
    assert delivery["name"] == "seed_delivery_observe"
    assert delivery["author_notes"] == "Promote to live; seeds are Observe."
    assert "observe_locked" not in delivery
    assert [r["id"] for r in delivery["rules"]] == ["seed_delivery_amount"]
    delivery_hits, _t2, _d2, _p2 = evaluate_adhoc_packs_json(
        [delivery], {"event_type": "delivery", "amount": 150}, []
    )
    assert delivery_hits == ["seed_delivery_amount"]
    this_refund, _t3, _d3, _p3 = evaluate_adhoc_packs_json(
        [_load()], {"event_type": "refund", "amount": 200}, []
    )
    this_delivery, _t4, _d4, _p4 = evaluate_adhoc_packs_json(
        [_load()], {"event_type": "delivery", "amount": 150}, []
    )
    assert this_refund == []
    assert this_delivery == []


def test_observe_receipt_does_not_rewrite_production_decision():
    hits = _hits({"event_type": "refund", "wardrobing": True})
    record_observation(
        "trace-holiday-wardrobing",
        {"decision": "allow", "score": 5},
        {"shadow_decision": "review", "shadow_rule_hits": hits},
    )
    rows = [
        row
        for row in get_observations(10000)
        if row.get("trace_id") == "trace-holiday-wardrobing"
    ]
    assert rows[-1]["production_decision"] == "allow"
    assert rows[-1]["production_score"] == 5


def test_auto_promote_skips_observe_locked_seed():
    locked = _load()
    locked["is_ai_authored"] = True
    other = {"name": "ai_draft", "is_ai_authored": True}
    assert shadow_packs_eligible_for_auto_promote([locked, other]) == ["ai_draft"]


def test_activate_refuses_observe_locked(tmp_path, monkeypatch):
    from decision_api import json_rules
    from decision_api.config import settings

    dest = tmp_path / _NAME
    dest.write_text((_RULES / _NAME).read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(settings, "rules_path", str(tmp_path))
    json_rules.load_rules()
    with pytest.raises(ObserveLocked):
        activate_shadow_pack(
            "seed_holiday_return_inr_wardrobing_observe", actor="ops", reason="nope"
        )
    assert json.loads(dest.read_text(encoding="utf-8"))["mode"] == "shadow"
