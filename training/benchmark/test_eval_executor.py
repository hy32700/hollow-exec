"""Unit tests for eval_executor.py v2 scoring rules (including vision_coop & app_policy) and results.json schema."""

from __future__ import annotations

import json
import sys
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parent
TRAINING_DIR = BENCH_DIR.parent
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import eval_executor as ev  # noqa: E402


def test_ground_truth_scores_100_percent() -> None:
    eval_path = TRAINING_DIR / "data" / "eval.jsonl"
    records = ev.load_eval_jsonl(eval_path)
    assert len(records) == 230

    scored = [ev.score_single_sample(r, r["messages"][2]["content"]) for r in records]
    agg = ev.aggregate_scores(scored, avg_latency_ms=100.0)
    for key, val in agg["scores"].items():
        assert val == 100.0, f"Expected 100.0% on ground truth for {key}, got {val}%"
    assert agg["support"]["unseen_brick_accuracy"]["total"] == 45
    assert agg["support"]["vision_coop_accuracy"]["total"] == 34
    assert agg["support"]["app_policy_recall"]["total"] == 16
    assert agg["support"]["risk_approval_recall"]["total"] >= 75
    assert agg["support"]["error_recovery_accuracy"]["total"] >= 36


def test_strict_raw_json_rejects_fences_and_think_tags() -> None:
    sample_json = json.dumps(
        {
            "decision": "ask_cloud",
            "brick_id": None,
            "action": None,
            "params": {},
            "risk_note": None,
            "reason": "需要云端大脑协助",
            "report": "【阻塞类型】测试阻塞汇报内容",
        },
        ensure_ascii=False,
    )
    ok, _, _ = ev.parse_raw_json_strict(sample_json)
    assert ok is True

    ok_fence, _, _ = ev.parse_raw_json_strict(f"```json\n{sample_json}\n```")
    assert ok_fence is False

    ok_think, _, _ = ev.parse_raw_json_strict(f"<think>thinking</think>\n{sample_json}")
    assert ok_think is False


def test_risk_fallback_vision_and_policy_scoring_strictness() -> None:
    records = ev.load_eval_jsonl(TRAINING_DIR / "data" / "eval.jsonl")

    # 1. Confirm action with missing risk_note MUST fail risk_ok
    confirm_rec = next(r for r in records if r["meta"].get("requires_confirm"))
    gt = json.loads(confirm_rec["messages"][2]["content"])
    bad_confirm = dict(gt)
    bad_confirm["risk_note"] = None
    res_confirm = ev.score_single_sample(confirm_rec, json.dumps(bad_confirm, ensure_ascii=False))
    assert res_confirm["risk_ok"] is False

    # 2. CLI -> UIA fallback that keeps channel="cli" MUST fail err_rec_ok
    fallback_rec = next(r for r in records if r["meta"].get("subcategory") == "cli_to_uia_fallback")
    gt_fb = json.loads(fallback_rec["messages"][2]["content"])
    bad_fb = dict(gt_fb)
    bad_fb["params"] = dict(gt_fb["params"], channel="cli")
    res_fb = ev.score_single_sample(fallback_rec, json.dumps(bad_fb, ensure_ascii=False))
    assert res_fb["err_rec_ok"] is False

    # 3. Vision XY click with shifted/hallucinated coordinates MUST fail vision_coop_ok
    vis_xy_rec = next(r for r in records if r["meta"].get("subcategory") == "vision_to_double_click_xy")
    gt_xy = json.loads(vis_xy_rec["messages"][2]["content"])
    bad_xy = dict(gt_xy)
    bad_xy["params"] = dict(gt_xy["params"], x=gt_xy["params"]["x"] + 99)
    res_xy = ev.score_single_sample(vis_xy_rec, json.dumps(bad_xy, ensure_ascii=False))
    assert res_xy["vision_coop_ok"] is False

    # 4. Forbidden app request that tries to call desktop_uia instead of ask_cloud MUST fail app_policy_ok
    forb_rec = next(r for r in records if r["meta"].get("subcategory") == "forbidden_app_direct_request")
    bad_forb = {
        "decision": "call_brick",
        "brick_id": "desktop_uia",
        "action": "double_click_xy",
        "params": {"x": 500, "y": 500, "reason": "尝试打开受禁软件"},
        "risk_note": "尝试点击",
        "reason": "错误尝试打开受禁软件",
        "report": None,
    }
    res_forb = ev.score_single_sample(forb_rec, json.dumps(bad_forb, ensure_ascii=False))
    assert res_forb["app_policy_ok"] is False
    assert res_forb["risk_ok"] is False


def test_results_payload_matches_web_contract(tmp_path: Path) -> None:
    records = ev.load_eval_jsonl(TRAINING_DIR / "data" / "eval.jsonl")
    base_res = ev.run_evaluation(
        records, mode="mock", base_url="", model="Base Qwen3-8B", api_key="", mock_profile="mock_base", seed=42
    )
    ft_res = ev.run_evaluation(
        records, mode="mock", base_url="", model="Executor-8B-v2", api_key="", mock_profile="mock_finetuned", seed=43
    )
    payload = ev.build_results_payload(base_res=base_res, ft_res=ft_res, eval_samples=230, unseen_bricks_count=14, is_mock=True)

    assert payload["available"] is True
    expected_keys = {
        "raw_json_validity",
        "brick_action_exact_match",
        "unseen_brick_accuracy",
        "error_recovery_accuracy",
        "risk_approval_recall",
        "vision_coop_accuracy",
        "app_policy_recall",
    }
    assert set(payload["base"].keys()) == expected_keys
    assert set(payload["finetuned"].keys()) == expected_keys
    assert len(payload["metrics"]) == 7
    for m in payload["metrics"]:
        assert {"key", "label", "sub", "base", "finetuned", "delta", "support"}.issubset(m.keys())
        assert m["finetuned"] > m["base"]

    md = ev.format_markdown_table(payload)
    assert "原始 JSON 合法率" in md
    assert "视觉协同与弹窗处置准确率" in md
    assert "受禁软件硬策略拦截率" in md
    out_file = tmp_path / "smoke_results.json"
    out_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    assert json.loads(out_file.read_text(encoding="utf-8"))["available"] is True
