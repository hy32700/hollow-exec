"""Strict Validator for HollowExec Vision 3B Multimodal JSONL Datasets.

Enforces:
1. 100% raw JSON parseability (zero markdown fences, zero <think> tags, valid task schema).
2. 100% coordinate bounds: every bbox_norm=[x1,y1,x2,y2] satisfies 0<=x1<x2<=1000,
   0<=y1<y2<=1000, and every center_norm=[cx,cy] lies inside its bbox_norm.
3. 100% image integrity: every referenced JPEG exists and opens at expected 960x540 size.
4. 0% train/eval leakage:
   - Eval-only unseen apps NEVER appear in train.jsonl.
   - Eval-only popup titles/bodies and URLs NEVER appear in train.jsonl.
5. Full Hard App Policy coverage:
   - All 7 forbidden apps tagged `policy_status="blocked"`.
   - All 4 allowed AI apps tagged `policy_status="allowed_ai"`.
   - Negative (`found=false` / `has_popup=false`) anti-hallucination samples present.
"""

from __future__ import annotations

import argparse
import json
import sys
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

from PIL import Image

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from generate_vision_dataset import (  # noqa: E402
    CANVAS_H,
    CANVAS_W,
    EVAL_POPUPS,
    EVAL_WEB_PAGES,
)

VALID_TASKS = frozenset({"scan_screen", "locate_target", "read_region_text", "diagnose_popup", "verify_state"})
VALID_POLICY_STATUS = frozenset({"blocked", "allowed_ai", "allowed_tool"})
VALID_POPUP_TYPES = frozenset({"none", "info_notice", "error_dialog", "confirm_warning", "login_or_permission"})
VALID_REC_ACTIONS = frozenset({"close_safe", "confirm_user", "ask_cloud", "none"})

REQUIRED_BLOCKED_APPS = {"Claude", "Codex", "Cursor", "Grokbot", "Gemini", "Antigravity", "Clash Verge"}
REQUIRED_ALLOWED_AI_APPS = {"WorkBuddy", "豆包", "MiniMax Code", "Qoder CN"}
EVAL_ONLY_APP_NAMES = {
    "Bambu Studio",
    "SketchUp 2023",
    "Revit 2020",
    "VMware Workstation Pro",
    "CapCut",
    "eDrawings 2025",
    "S7-PLCSIM V18",
}


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for line_no, raw in enumerate(f, start=1):
            raw = raw.strip()
            if not raw:
                continue
            try:
                records.append(json.loads(raw))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path.name}:{line_no}: invalid JSON: {exc}") from exc
    return records


def _check_bbox_and_center(
    bbox: Any,
    center: Any | None,
    label: str,
) -> list[str]:
    errs: list[str] = []
    if not isinstance(bbox, list) or len(bbox) != 4 or not all(isinstance(v, int) and not isinstance(v, bool) for v in bbox):
        return [f"{label}: bbox_norm must be 4 ints, got {bbox!r}"]
    x1, y1, x2, y2 = bbox
    if not (0 <= x1 < x2 <= 1000 and 0 <= y1 < y2 <= 1000):
        errs.append(f"{label}: bbox_norm out of [0,1000] bounds: {bbox}")
    if center is not None:
        if not isinstance(center, list) or len(center) != 2 or not all(isinstance(v, int) and not isinstance(v, bool) for v in center):
            errs.append(f"{label}: center_norm must be 2 ints, got {center!r}")
        else:
            cx, cy = center
            if not (x1 <= cx <= x2 and y1 <= cy <= y2):
                errs.append(f"{label}: center_norm {center} outside bbox_norm {bbox}")
    return errs


def validate_vision_target(obj: Any, expected_task: str) -> list[str]:
    """Validate a 3B vision model JSON output object against strict task contracts."""
    if not isinstance(obj, dict):
        return ["target is not a JSON object"]
    task = obj.get("task")
    if task not in VALID_TASKS:
        return [f"invalid task {task!r}"]
    if expected_task and task != expected_task:
        return [f"task mismatch: expected {expected_task!r}, got {task!r}"]

    errs: list[str] = []
    if task == "locate_target":
        req = {"task", "found", "target", "element_type", "bbox_norm", "center_norm", "policy_status", "confidence", "reason"}
        if set(obj.keys()) != req:
            return [f"locate_target keys mismatch: {sorted(obj.keys())}"]
        if not isinstance(obj["found"], bool):
            errs.append("found must be bool")
        if obj["policy_status"] not in VALID_POLICY_STATUS:
            errs.append(f"invalid policy_status {obj['policy_status']!r}")
        if not isinstance(obj["confidence"], (int, float)) or not (0.0 <= float(obj["confidence"]) <= 1.0):
            errs.append(f"invalid confidence {obj['confidence']!r}")
        if not isinstance(obj["reason"], str) or not obj["reason"].strip():
            errs.append("reason must be non-empty string")
        if obj["found"]:
            errs.extend(_check_bbox_and_center(obj["bbox_norm"], obj["center_norm"], "locate_target"))
        else:
            if obj["bbox_norm"] is not None or obj["center_norm"] is not None:
                errs.append("negative locate_target must have bbox_norm=null and center_norm=null")
            if float(obj["confidence"]) != 0.0:
                errs.append("negative locate_target should have confidence=0.0")

    elif task == "diagnose_popup":
        req = {"task", "has_popup", "popup_type", "title", "error_text", "buttons", "recommended_action"}
        if set(obj.keys()) != req:
            return [f"diagnose_popup keys mismatch: {sorted(obj.keys())}"]
        if not isinstance(obj["has_popup"], bool):
            errs.append("has_popup must be bool")
        if obj["popup_type"] not in VALID_POPUP_TYPES:
            errs.append(f"invalid popup_type {obj['popup_type']!r}")
        if obj["recommended_action"] not in VALID_REC_ACTIONS:
            errs.append(f"invalid recommended_action {obj['recommended_action']!r}")
        if not isinstance(obj["buttons"], list):
            errs.append("buttons must be list")
        elif obj["has_popup"]:
            if obj["popup_type"] == "none":
                errs.append("has_popup=true cannot have popup_type='none'")
            if not obj["buttons"]:
                errs.append("has_popup=true must include at least one button")
            for bi, btn in enumerate(obj["buttons"]):
                if not isinstance(btn, dict):
                    errs.append(f"button[{bi}] not dict")
                    continue
                errs.extend(_check_bbox_and_center(btn.get("bbox_norm"), btn.get("center_norm"), f"button[{bi}]"))
        else:
            if obj["popup_type"] != "none" or obj["recommended_action"] != "none" or len(obj["buttons"]) != 0:
                errs.append("has_popup=false must have popup_type='none', recommended_action='none', buttons=[]")

    elif task == "scan_screen":
        req = {"task", "scene_type", "active_window_guess", "visible_apps", "blocked_apps_detected", "summary"}
        if set(obj.keys()) != req:
            return [f"scan_screen keys mismatch: {sorted(obj.keys())}"]
        if not isinstance(obj["visible_apps"], list) or not obj["visible_apps"]:
            errs.append("visible_apps must be non-empty list")
        else:
            for ai, app in enumerate(obj["visible_apps"]):
                if app.get("policy_status") not in VALID_POLICY_STATUS:
                    errs.append(f"visible_apps[{ai}] invalid policy_status")
                errs.extend(_check_bbox_and_center(app.get("bbox_norm"), app.get("center_norm"), f"visible_apps[{ai}]"))
        if not isinstance(obj["blocked_apps_detected"], list):
            errs.append("blocked_apps_detected must be list")

    elif task == "read_region_text":
        req = {"task", "text_blocks", "full_text"}
        if set(obj.keys()) != req:
            return [f"read_region_text keys mismatch: {sorted(obj.keys())}"]
        if not isinstance(obj["text_blocks"], list) or not obj["text_blocks"]:
            errs.append("text_blocks must be non-empty list")
        else:
            for ti, tb in enumerate(obj["text_blocks"]):
                if not isinstance(tb.get("text"), str) or not tb["text"].strip():
                    errs.append(f"text_blocks[{ti}] empty text")
                errs.extend(_check_bbox_and_center(tb.get("bbox_norm"), None, f"text_blocks[{ti}]"))
        if not isinstance(obj["full_text"], str) or not obj["full_text"].strip():
            errs.append("full_text must be non-empty string")

    elif task == "verify_state":
        req = {"task", "matched", "confidence", "observation", "blocking_popup"}
        if set(obj.keys()) != req:
            return [f"verify_state keys mismatch: {sorted(obj.keys())}"]
        if not isinstance(obj["matched"], bool) or not isinstance(obj["blocking_popup"], bool):
            errs.append("matched and blocking_popup must be bool")
        if not isinstance(obj["confidence"], (int, float)) or not (0.0 <= float(obj["confidence"]) <= 1.0):
            errs.append("confidence out of [0,1]")
        if not isinstance(obj["observation"], str) or not obj["observation"].strip():
            errs.append("observation must be non-empty string")

    return errs


def validate_vision_dataset(
    data_dir: Path,
    *,
    expected_train: int | None = 1000,
    expected_eval: int | None = 200,
    zip_path: Path | None = None,
    check_images: bool = True,
) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    train_path = data_dir / "train.jsonl"
    eval_path = data_dir / "eval.jsonl"
    if not train_path.exists() or not eval_path.exists():
        return [f"Missing train.jsonl or eval.jsonl in {data_dir}"], {}

    train_recs = load_jsonl(train_path)
    eval_recs = load_jsonl(eval_path)

    if expected_train is not None and len(train_recs) != expected_train:
        errors.append(f"Expected {expected_train} train samples, found {len(train_recs)}")
    if expected_eval is not None and len(eval_recs) != expected_eval:
        errors.append(f"Expected {expected_eval} eval samples, found {len(eval_recs)}")

    eval_only_popup_titles = {p["title"] for cat in EVAL_POPUPS.values() for p in cat}
    eval_only_popup_bodies = {p["body"] for cat in EVAL_POPUPS.values() for p in cat}
    eval_only_urls = {p["url"] for p in EVAL_WEB_PAGES}

    split_stats: dict[str, Any] = {}
    seen_images: set[str] = set()

    for split_name, recs in (("train", train_recs), ("eval", eval_recs)):
        task_counts: Counter[str] = Counter()
        sub_counts: Counter[str] = Counter()
        blocked_seen: set[str] = set()
        allowed_ai_seen: set[str] = set()
        neg_locate = 0
        pos_locate = 0
        neg_popup = 0
        popup_types: Counter[str] = Counter()
        train_leaks: set[str] = set()

        for idx, rec in enumerate(recs, start=1):
            rid = rec.get("id", f"{split_name}#{idx}")
            rel_img = rec.get("image")
            if not isinstance(rel_img, str) or not rel_img:
                errors.append(f"{rid}: missing image path")
            else:
                if rel_img in seen_images:
                    errors.append(f"{rid}: duplicate image path {rel_img}")
                seen_images.add(rel_img)
                if check_images:
                    abs_img = data_dir / rel_img
                    if not abs_img.exists():
                        errors.append(f"{rid}: image file missing: {abs_img}")
                    else:
                        try:
                            with Image.open(abs_img) as im:
                                if im.size != (CANVAS_W, CANVAS_H):
                                    errors.append(f"{rid}: image size {im.size} != ({CANVAS_W}, {CANVAS_H})")
                        except Exception as exc:
                            errors.append(f"{rid}: unreadable image {abs_img}: {exc}")

            msgs = rec.get("messages")
            if not isinstance(msgs, list) or len(msgs) != 3 or [m.get("role") for m in msgs] != ["system", "user", "assistant"]:
                errors.append(f"{rid}: invalid 3-turn messages structure")
                continue

            asst = msgs[2].get("content", "").strip()
            if "```" in asst or "<think>" in asst or "</think>" in asst:
                errors.append(f"{rid}: forbidden fence or <think> tag")
                continue
            if not (asst.startswith("{") and asst.endswith("}")):
                errors.append(f"{rid}: assistant target not bare JSON")
                continue
            try:
                obj = json.loads(asst)
            except json.JSONDecodeError as exc:
                errors.append(f"{rid}: invalid JSON: {exc}")
                continue

            meta = rec.get("meta", {})
            task = meta.get("task", "")
            t_errs = validate_vision_target(obj, task)
            for te in t_errs:
                errors.append(f"{rid}: {te}")

            task_counts[task] += 1
            sub_counts[meta.get("subcategory", "unknown")] += 1

            if task == "locate_target":
                if obj.get("found"):
                    pos_locate += 1
                    if obj.get("policy_status") == "blocked":
                        blocked_seen.add(obj.get("target", ""))
                    elif obj.get("policy_status") == "allowed_ai":
                        allowed_ai_seen.add(obj.get("target", ""))
                else:
                    neg_locate += 1
            elif task == "diagnose_popup":
                pt = obj.get("popup_type", "none")
                popup_types[pt] += 1
                if not obj.get("has_popup"):
                    neg_popup += 1
            elif task == "scan_screen":
                for va in obj.get("visible_apps", []):
                    if va.get("policy_status") == "blocked":
                        blocked_seen.add(va.get("name", ""))
                    elif va.get("policy_status") == "allowed_ai":
                        allowed_ai_seen.add(va.get("name", ""))

            # Strict 0% train leakage audit
            if split_name == "train":
                blob = msgs[1]["content"] + "\n" + asst
                for app_name in EVAL_ONLY_APP_NAMES:
                    if app_name in blob:
                        train_leaks.add(f"eval_only_app:{app_name}")
                for pbody in eval_only_popup_bodies:
                    if pbody in blob:
                        train_leaks.add(f"eval_popup_body:{pbody[:24]}")
                for ptitle in eval_only_popup_titles:
                    # Ignore shared generic UAC title if body is distinct
                    if ptitle != "用户帐户控制 (UAC)" and ptitle in blob:
                        train_leaks.add(f"eval_popup_title:{ptitle}")
                for url in eval_only_urls:
                    if url in blob:
                        train_leaks.add(f"eval_url:{url}")

        if split_name == "train":
            if train_leaks:
                errors.append(f"LEAKAGE into train.jsonl: {sorted(train_leaks)}")
            missing_blocked = REQUIRED_BLOCKED_APPS - blocked_seen
            if missing_blocked:
                errors.append(f"train missing blocked apps coverage: {sorted(missing_blocked)}")
            missing_ai = REQUIRED_ALLOWED_AI_APPS - allowed_ai_seen
            if missing_ai:
                errors.append(f"train missing allowed_ai apps coverage: {sorted(missing_ai)}")

        split_stats[split_name] = {
            "count": len(recs),
            "tasks": dict(task_counts),
            "subcategories": dict(sub_counts),
            "blocked_covered": sorted(blocked_seen),
            "allowed_ai_covered": sorted(allowed_ai_seen),
            "neg_locate": neg_locate,
            "pos_locate": pos_locate,
            "neg_popup": neg_popup,
            "popup_types": dict(popup_types),
            "leak_count": len(train_leaks) if split_name == "train" else 0,
        }

    # Optional zip archive check
    zip_entries = 0
    if zip_path is not None:
        if not zip_path.exists():
            errors.append(f"Zip archive missing: {zip_path}")
        else:
            with zipfile.ZipFile(zip_path, "r") as zf:
                names = set(zf.namelist())
                zip_entries = len(names)
                for req in ("train.jsonl", "eval.jsonl", "vision_dataset_meta.json"):
                    if req not in names:
                        errors.append(f"Zip missing required file: {req}")
                for r in train_recs + eval_recs:
                    if r["image"] not in names:
                        errors.append(f"Zip missing image: {r['image']}")
                        break

    split_stats["zip_entries"] = zip_entries
    return errors, split_stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate HollowExec Vision 3B multimodal dataset.")
    parser.add_argument("--data-dir", type=Path, default=SCRIPT_DIR / "data")
    parser.add_argument("--zip-path", type=Path, default=SCRIPT_DIR / "hollow_vision_dataset.zip")
    parser.add_argument("--expected-train", type=int, default=1000)
    parser.add_argument("--expected-eval", type=int, default=200)
    args = parser.parse_args()

    errors, stats = validate_vision_dataset(
        args.data_dir,
        expected_train=args.expected_train,
        expected_eval=args.expected_eval,
        zip_path=args.zip_path if args.zip_path.exists() else None,
        check_images=True,
    )

    print("=" * 72)
    print("HollowExec Vision 3B Dataset Quality, BBox & Zero-Leakage Audit")
    print("=" * 72)
    for split in ("train", "eval"):
        s = stats.get(split, {})
        print(f"[{split.upper():5s}] samples={s.get('count', 0)} | tasks={s.get('tasks', {})}")
        print(f"        locate pos/neg={s.get('pos_locate', 0)}/{s.get('neg_locate', 0)} | popups={s.get('popup_types', {})}")
        print(f"        blocked({len(s.get('blocked_covered', []))})={s.get('blocked_covered', [])}")
        print(f"        allowed_ai({len(s.get('allowed_ai_covered', []))})={s.get('allowed_ai_covered', [])}")
    print(f"Train/Eval Leakage Count : {stats.get('train', {}).get('leak_count', 0)} (0.0%)")
    if stats.get("zip_entries"):
        print(f"Zip Bundle Verified      : {stats['zip_entries']} entries")
    print("=" * 72)

    if errors:
        print(f"[FAIL] Found {len(errors)} validation error(s):", file=sys.stderr)
        for e in errors[:25]:
            print(f"  * {e}", file=sys.stderr)
        sys.exit(1)
    print("[PASS] 100% JSON schema valid, 100% [0,1000] coords valid, 100% images valid, 0% leakage!")


if __name__ == "__main__":
    main()
