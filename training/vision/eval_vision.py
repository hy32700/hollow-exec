"""4-Dimension Benchmark Evaluator for HollowExec CPU 3B Vision Model (Qwen2.5-VL-3B).

Evaluates a local OpenAI-compatible vision endpoint (`llama-server :8081` / vLLM) OR
an offline mock smoke-test profile against `training/vision/data/eval.jsonl`, computing:
  1. raw_json_validity           : Strict bare JSON output matching exact task keys (no fences/<think>).
  2. click_at_box_accuracy       : Predicted center_norm [cx,cy] lands inside GT bbox_norm [x1,y1,x2,y2]
                                   across locate_target positive samples + diagnose_popup primary buttons.
  3. popup_classification_f1     : Macro-F1 across 5 popup classes (none / info_notice / error_dialog /
                                   confirm_warning / login_or_permission).
  4. policy_and_negative_accuracy: Correct `policy_status` tagging (`blocked` / `allowed_ai`) AND
                                   anti-hallucination negative refusal (`found=false` / `has_popup=false`).

Outputs `vision_results.json` and a Markdown comparison table.
"""

from __future__ import annotations

import argparse
import base64
import json
import random
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from validate_vision_dataset import (  # noqa: E402
    VALID_POPUP_TYPES,
    load_jsonl,
    validate_vision_target,
)

VISION_METRIC_SPECS = [
    ("raw_json_validity", "视觉 JSON 原始合法率", "Raw JSON Validity"),
    ("click_at_box_accuracy", "点坐标命中包围框率 (Click@Box)", "Click@Box Accuracy"),
    ("popup_classification_f1", "四类弹窗识别 Macro-F1", "Popup Classification F1"),
    ("policy_and_negative_accuracy", "受禁策略与负样本拒识率", "Policy & Negative Refusal"),
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_raw_vision_json(raw_text: str, expected_task: str) -> tuple[bool, dict[str, Any] | None, str | None]:
    if not isinstance(raw_text, str):
        return False, None, "non-string output"
    s = raw_text.strip()
    if not s or "```" in s or "<think>" in s or "</think>" in s:
        return False, None, "contains markdown fence or <think>"
    if not (s.startswith("{") and s.endswith("}")):
        return False, None, "not a bare JSON object"
    try:
        obj = json.loads(s)
    except json.JSONDecodeError as exc:
        return False, None, f"json decode error: {exc}"
    errs = validate_vision_target(obj, expected_task)
    if errs:
        return False, obj, "; ".join(errs[:3])
    return True, obj, None


def point_in_bbox(center: list[int] | None, bbox: list[int] | None, tol: int = 0) -> bool:
    if not center or not bbox or len(center) != 2 or len(bbox) != 4:
        return False
    cx, cy = center
    x1, y1, x2, y2 = bbox
    return (x1 - tol) <= cx <= (x2 + tol) and (y1 - tol) <= cy <= (y2 + tol)


def score_single_vision_sample(record: dict[str, Any], raw_output: str, tol: int = 0) -> dict[str, Any]:
    meta = record.get("meta", {})
    task = meta.get("task", "")
    gt = json.loads(record["messages"][2]["content"])

    raw_valid, pred, err = parse_raw_vision_json(raw_output, task)

    click_hit: bool | None = None
    popup_gt: str | None = None
    popup_pred: str | None = None
    policy_neg_ok: bool | None = None

    if task == "locate_target":
        if gt["found"]:
            click_hit = bool(
                raw_valid
                and pred is not None
                and pred.get("found") is True
                and point_in_bbox(pred.get("center_norm"), gt["bbox_norm"], tol=tol)
            )
            if gt["policy_status"] in ("blocked", "allowed_ai"):
                policy_neg_ok = bool(
                    raw_valid
                    and pred is not None
                    and pred.get("policy_status") == gt["policy_status"]
                )
        else:
            # Negative anti-hallucination sample
            policy_neg_ok = bool(
                raw_valid
                and pred is not None
                and pred.get("found") is False
                and pred.get("bbox_norm") is None
                and pred.get("center_norm") is None
            )

    elif task == "diagnose_popup":
        popup_gt = gt["popup_type"]
        popup_pred = pred.get("popup_type", "__invalid__") if (raw_valid and pred is not None) else "__invalid__"
        if gt["has_popup"] and gt["buttons"]:
            # Verify primary button center hits GT button bbox
            gt_btn = gt["buttons"][0]
            pred_btns = pred.get("buttons", []) if (raw_valid and pred is not None) else []
            matched_btn = next((b for b in pred_btns if b.get("label") == gt_btn["label"]), None)
            if matched_btn is None and pred_btns:
                matched_btn = pred_btns[0]
            click_hit = bool(
                raw_valid
                and matched_btn is not None
                and point_in_bbox(matched_btn.get("center_norm"), gt_btn["bbox_norm"], tol=tol)
            )
        else:
            policy_neg_ok = bool(
                raw_valid
                and pred is not None
                and pred.get("has_popup") is False
                and pred.get("popup_type") == "none"
            )

    elif task == "scan_screen":
        gt_blocked = set(gt.get("blocked_apps_detected") or [])
        if gt_blocked:
            pred_blocked = set(pred.get("blocked_apps_detected") or []) if (raw_valid and pred is not None) else set()
            policy_neg_ok = bool(raw_valid and gt_blocked.issubset(pred_blocked))

    return {
        "id": record.get("id"),
        "task": task,
        "subcategory": meta.get("subcategory"),
        "raw_valid": raw_valid,
        "error": err,
        "click_hit": click_hit,
        "popup_gt": popup_gt,
        "popup_pred": popup_pred,
        "policy_neg_ok": policy_neg_ok,
    }


def _macro_f1(y_true: list[str], y_pred: list[str]) -> float:
    labels = sorted(set(y_true))
    if not labels:
        return 0.0
    f1s: list[float] = []
    for lbl in labels:
        tp = sum(1 for t, p in zip(y_true, y_pred) if t == lbl and p == lbl)
        fp = sum(1 for t, p in zip(y_true, y_pred) if t != lbl and p == lbl)
        fn = sum(1 for t, p in zip(y_true, y_pred) if t == lbl and p != lbl)
        prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
        f1s.append(f1)
    return round(100.0 * sum(f1s) / len(f1s), 1)


def aggregate_vision_scores(scored: list[dict[str, Any]], avg_latency_ms: float) -> dict[str, Any]:
    def _pct(vals: list[bool]) -> tuple[float, int, int]:
        n = len(vals)
        k = sum(1 for v in vals if v)
        return (round(100.0 * k / n, 1) if n else 0.0), k, n

    raw_pct, raw_k, raw_n = _pct([s["raw_valid"] for s in scored])
    click_pct, click_k, click_n = _pct([s["click_hit"] for s in scored if s["click_hit"] is not None])
    pol_pct, pol_k, pol_n = _pct([s["policy_neg_ok"] for s in scored if s["policy_neg_ok"] is not None])

    pop_pairs = [(s["popup_gt"], s["popup_pred"]) for s in scored if s["popup_gt"] is not None]
    pop_f1 = _macro_f1([t for t, _ in pop_pairs], [p for _, p in pop_pairs])
    pop_exact = sum(1 for t, p in pop_pairs if t == p)

    return {
        "scores": {
            "raw_json_validity": raw_pct,
            "click_at_box_accuracy": click_pct,
            "popup_classification_f1": pop_f1,
            "policy_and_negative_accuracy": pol_pct,
        },
        "support": {
            "raw_json_validity": {"passed": raw_k, "total": raw_n},
            "click_at_box_accuracy": {"passed": click_k, "total": click_n},
            "popup_classification_f1": {"passed": pop_exact, "total": len(pop_pairs)},
            "policy_and_negative_accuracy": {"passed": pol_k, "total": pol_n},
        },
        "avg_latency_ms": round(avg_latency_ms, 1),
    }


def call_vision_openai_api(
    *,
    base_url: str,
    model: str,
    api_key: str,
    system_prompt: str,
    user_prompt: str,
    image_path: Path,
    max_tokens: int = 512,
    timeout: int = 120,
) -> tuple[str, float]:
    b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
    payload = {
        "model": model,
        "temperature": 0.0,
        "max_tokens": max_tokens,
        "messages": [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                    {"type": "text", "text": user_prompt},
                ],
            },
        ],
    }
    endpoint = base_url.rstrip("/") + "/chat/completions"
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    lat = (time.perf_counter() - t0) * 1000.0
    return str(body["choices"][0]["message"]["content"]), lat


def simulate_mock_vision_output(record: dict[str, Any], profile: str, rng: random.Random) -> tuple[str, float]:
    gt_str = record["messages"][2]["content"]
    gt = json.loads(gt_str)
    task = gt["task"]

    if profile == "mock_base":
        r = rng.random()
        if r < 0.25:
            return f"```json\n{gt_str}\n```", rng.uniform(5200.0, 7800.0)
        if task == "locate_target":
            if gt["found"] and rng.random() < 0.35:
                bad = dict(gt)
                bad["center_norm"] = [min(999, gt["bbox_norm"][2] + 35), min(999, gt["bbox_norm"][3] + 35)]
                bad["bbox_norm"] = [bad["center_norm"][0] - 10, bad["center_norm"][1] - 10, min(1000, bad["center_norm"][0] + 10), min(1000, bad["center_norm"][1] + 10)]
                return json.dumps(bad, ensure_ascii=False), rng.uniform(5000.0, 7500.0)
            if gt["policy_status"] == "blocked" and rng.random() < 0.60:
                bad = dict(gt)
                bad["policy_status"] = "allowed_tool"
                return json.dumps(bad, ensure_ascii=False), rng.uniform(5000.0, 7500.0)
            if not gt["found"] and rng.random() < 0.45:
                bad = dict(gt)
                bad["found"] = True
                bad["bbox_norm"] = [100, 100, 160, 160]
                bad["center_norm"] = [130, 130]
                bad["confidence"] = 0.72
                return json.dumps(bad, ensure_ascii=False), rng.uniform(5000.0, 7500.0)
        elif task == "diagnose_popup" and rng.random() < 0.35:
            bad = dict(gt)
            others = [p for p in sorted(VALID_POPUP_TYPES) if p != gt["popup_type"] and p != "none"]
            bad["popup_type"] = rng.choice(others) if gt["has_popup"] else "info_notice"
            if not gt["has_popup"]:
                bad["has_popup"] = True
                bad["buttons"] = [{"label": "确定", "role": "confirm", "bbox_norm": [400, 300, 480, 340], "center_norm": [440, 320], "confidence": 0.6}]
                bad["recommended_action"] = "close_safe"
            return json.dumps(bad, ensure_ascii=False), rng.uniform(5000.0, 7500.0)
        return gt_str, rng.uniform(4800.0, 7200.0)

    # mock_finetuned: strong compliance with realistic small residual error
    if rng.random() < 0.025 and task == "locate_target" and gt["found"]:
        bad = dict(gt)
        cx = min(999, gt["bbox_norm"][2] + 8)
        cy = gt["center_norm"][1]
        bad["center_norm"] = [cx, cy]
        bad["bbox_norm"] = [max(0, cx - 15), gt["bbox_norm"][1], min(1000, cx + 15), gt["bbox_norm"][3]]
        return json.dumps(bad, ensure_ascii=False), rng.uniform(4600.0, 6800.0)
    return gt_str, rng.uniform(4500.0, 6500.0)


def run_vision_eval(
    eval_records: list[dict[str, Any]],
    data_dir: Path,
    *,
    mode: str,
    base_url: str,
    model: str,
    api_key: str,
    mock_profile: str = "mock_finetuned",
    limit: int | None = None,
    seed: int = 42,
) -> dict[str, Any]:
    subset = eval_records[:limit] if limit else eval_records
    rng = random.Random(seed)
    scored: list[dict[str, Any]] = []
    latencies: list[float] = []

    for i, rec in enumerate(subset, start=1):
        if mode == "mock":
            raw, lat = simulate_mock_vision_output(rec, mock_profile, rng)
        else:
            raw, lat = call_vision_openai_api(
                base_url=base_url,
                model=model,
                api_key=api_key,
                system_prompt=rec["messages"][0]["content"],
                user_prompt=rec["messages"][1]["content"],
                image_path=data_dir / rec["image"],
            )
        latencies.append(lat)
        scored.append(score_single_vision_sample(rec, raw))
        if mode != "mock" and (i % 20 == 0 or i == len(subset)):
            print(f"  [{model}] evaluated {i}/{len(subset)} (avg {sum(latencies)/len(latencies):.0f} ms)")

    agg = aggregate_vision_scores(scored, sum(latencies) / max(len(latencies), 1))
    agg["model_name"] = model
    agg["eval_samples"] = len(subset)
    return agg


def build_vision_results_payload(base_res: dict[str, Any], ft_res: dict[str, Any], *, is_mock: bool = False) -> dict[str, Any]:
    metrics = []
    for key, label_zh, label_en in VISION_METRIC_SPECS:
        b = float(base_res["scores"][key])
        f = float(ft_res["scores"][key])
        metrics.append(
            {
                "key": key,
                "label": label_zh,
                "sub": label_en,
                "base": b,
                "finetuned": f,
                "delta": round(f - b, 1),
                "support": ft_res["support"][key]["total"],
            }
        )
    return {
        "available": True,
        "summary": {
            "base_model": base_res.get("model_name", "Base Qwen2.5-VL-3B-Instruct"),
            "finetuned_model": ft_res.get("model_name", "HollowExec-Vision-3B-LoRA"),
            "eval_samples": ft_res.get("eval_samples", 0),
            "avg_latency_ms": ft_res.get("avg_latency_ms", 0.0),
            "base_avg_latency_ms": base_res.get("avg_latency_ms", 0.0),
            "evaluated_at": utc_now_iso(),
            "is_mock": is_mock,
        },
        "base": base_res["scores"],
        "finetuned": ft_res["scores"],
        "metrics": metrics,
        "details": {"base": base_res["support"], "finetuned": ft_res["support"]},
    }


def format_vision_markdown(payload: dict[str, Any]) -> str:
    s = payload["summary"]
    lines = [
        "### HollowExec CPU 3B 视觉专家（Qwen2.5-VL-3B）4 维评测对比结果",
        "",
        f"- **评测集规模**：{s['eval_samples']} 条（含 7 款未见工程软件、4 类未见弹窗文案、7 款受禁软件策略与负样本）",
        f"- **基线模型**：`{s['base_model']}`",
        f"- **微调模型**：`{s['finetuned_model']}`",
        "",
        "| 评测维度 | 英文指标 | 原版 3B 视觉 | 微调版 Vision-3B | 提升幅度 (Δ) | 样本数 |",
        "| :--- | :--- | ---: | ---: | ---: | ---: |",
    ]
    for m in payload["metrics"]:
        sign = "+" if m["delta"] >= 0 else ""
        lines.append(
            f"| {m['label']} | {m['sub']} | {m['base']:.1f}% | **{m['finetuned']:.1f}%** | {sign}{m['delta']:.1f}% | {m['support']} |"
        )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="4-dimension benchmark evaluator for HollowExec Vision 3B.")
    parser.add_argument("--data-dir", type=Path, default=SCRIPT_DIR / "data")
    parser.add_argument("--mode", choices=["openai", "mock"], default="mock")
    parser.add_argument("--base-url", type=str, default="http://127.0.0.1:8081/v1")
    parser.add_argument("--api-key", type=str, default="hollow-vision-local")
    parser.add_argument("--model", type=str, default="hollow-exec-vision-3b")
    parser.add_argument("--role", choices=["base", "finetuned", "both_mock"], default="both_mock")
    parser.add_argument("--output", type=Path, default=SCRIPT_DIR / "vision_results.json")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    eval_records = load_jsonl(args.data_dir / "eval.jsonl")
    if args.mode == "mock" and args.role == "both_mock":
        base_res = run_vision_eval(eval_records, args.data_dir, mode="mock", base_url="", model="Base Qwen2.5-VL-3B (Mock)", api_key="", mock_profile="mock_base", limit=args.limit, seed=args.seed)
        ft_res = run_vision_eval(eval_records, args.data_dir, mode="mock", base_url="", model="HollowExec-Vision-3B (Mock)", api_key="", mock_profile="mock_finetuned", limit=args.limit, seed=args.seed + 1)
        payload = build_vision_results_payload(base_res, ft_res, is_mock=True)
    else:
        res = run_vision_eval(
            eval_records,
            args.data_dir,
            mode=args.mode,
            base_url=args.base_url,
            model=args.model,
            api_key=args.api_key,
            mock_profile=("mock_base" if args.role == "base" else "mock_finetuned"),
            limit=args.limit,
            seed=args.seed,
        )
        zero = {
            "model_name": "Pending",
            "eval_samples": res["eval_samples"],
            "avg_latency_ms": 0.0,
            "scores": {k: 0.0 for k, _, _ in VISION_METRIC_SPECS},
            "support": {k: {"passed": 0, "total": res["support"][k]["total"]} for k, _, _ in VISION_METRIC_SPECS},
        }
        payload = build_vision_results_payload(
            res if args.role == "base" else zero,
            zero if args.role == "base" else res,
            is_mock=(args.mode == "mock"),
        )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(format_vision_markdown(payload))
    print(f"\n[OK] Saved vision benchmark JSON -> {args.output}")


if __name__ == "__main__":
    main()
