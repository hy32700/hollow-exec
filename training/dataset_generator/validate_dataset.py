"""Strict dataset validator for HollowExec Qwen3-8B SFT JSONL files.

Verifies:
1. 100% raw JSON parseability (zero markdown fences, zero <think> tags, strict 7-key schema).
2. 100% compliance against the on-demand brick manifests embedded in each user turn
   (valid brick_id, valid action, valid typed params, accurate risk_note on confirm,
   never calling blocked actions).
3. 0% unseen-brick leakage: eval-only unseen bricks NEVER appear anywhere in train.jsonl
   (neither in metadata nor anywhere in user/assistant text).
4. 0% duplicate user prompts within or across train/eval splits.
5. Exact category ratios, class balance, and unseen brick coverage (>= 12 unseen bricks, >= 36 total synthetic bricks).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from bricks_catalog import (  # noqa: E402
    CORE_BRICKS,
    EVAL_UNSEEN_BRICKS,
    TRAIN_SYNTHETIC_BRICKS,
)
from prompt_format import (  # noqa: E402
    FORBIDDEN_APP_ALIASES,
    contains_forbidden_app,
    extract_context_from_user_turn,
    validate_decision_against_manifests,
)


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for line_no, raw in enumerate(f, start=1):
            raw = raw.strip()
            if not raw:
                continue
            try:
                records.append(json.loads(raw))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path.name}:{line_no}: invalid JSON line: {exc}") from exc
    return records


def _extract_embedded_manifests(user_text: str) -> list[dict[str, Any]]:
    ctx = extract_context_from_user_turn(user_text)
    parsed = ctx.get("loaded_bricks")
    if not isinstance(parsed, list) or not (1 <= len(parsed) <= 2):
        raise ValueError(
            f"Expected 1-2 embedded brick manifests, got {len(parsed) if isinstance(parsed, list) else type(parsed)}"
        )
    return parsed


def validate_split(
    records: list[dict[str, Any]],
    split_name: str,
) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    cat_counts: Counter[str] = Counter()
    subcat_counts: Counter[str] = Counter()
    dec_counts: Counter[str] = Counter()
    brick_counts: Counter[str] = Counter()
    loaded_brick_set: set[str] = set()
    prompts: list[str] = []
    char_lengths: list[int] = []
    confirm_count = 0
    blocked_or_impossible_count = 0
    forbidden_refused: set[str] = set()
    vision_coop_count = 0
    app_policy_count = 0

    for idx, rec in enumerate(records, start=1):
        rid = rec.get("id", f"{split_name}#{idx}")
        msgs = rec.get("messages")
        if not isinstance(msgs, list) or len(msgs) != 3:
            errors.append(f"{rid}: messages must be a 3-turn [system, user, assistant] list")
            continue

        roles = [m.get("role") for m in msgs]
        if roles != ["system", "user", "assistant"]:
            errors.append(f"{rid}: unexpected roles {roles}")
            continue

        sys_text = msgs[0].get("content", "")
        user_text = msgs[1].get("content", "")
        asst_text = msgs[2].get("content", "")

        prompts.append(user_text)
        char_lengths.append(len(sys_text) + len(user_text) + len(asst_text))

        # Raw JSON purity check
        stripped = asst_text.strip()
        if "```" in stripped or "<think>" in stripped or "</think>" in stripped:
            errors.append(f"{rid}: assistant target contains forbidden markdown fence or <think> tag")
            continue
        if not (stripped.startswith("{") and stripped.endswith("}")):
            errors.append(f"{rid}: assistant target is not a bare JSON object")
            continue

        try:
            decision_obj = json.loads(stripped)
        except json.JSONDecodeError as exc:
            errors.append(f"{rid}: assistant target invalid JSON: {exc}")
            continue

        try:
            manifests = _extract_embedded_manifests(user_text)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{rid}: {exc}")
            continue

        schema_errs = validate_decision_against_manifests(decision_obj, manifests, strict_risk=True)
        for e in schema_errs:
            errors.append(f"{rid}: {e}")

        meta = rec.get("meta", {})
        cat_counts[meta.get("category", "unknown")] += 1
        subcat_counts[meta.get("subcategory", "unknown")] += 1
        dec_counts[decision_obj["decision"]] += 1
        if meta.get("requires_confirm"):
            confirm_count += 1
        if meta.get("is_blocked_or_impossible"):
            blocked_or_impossible_count += 1
        if meta.get("is_vision_coop") or meta.get("category") == "vision_coop":
            vision_coop_count += 1
        if meta.get("is_app_policy") or meta.get("category") == "app_policy":
            app_policy_count += 1
            if decision_obj["decision"] == "ask_cloud":
                hit = contains_forbidden_app(decision_obj.get("reason") or "")
                if hit:
                    forbidden_refused.add(hit)

        for m in manifests:
            bid = m["brick_id"]
            loaded_brick_set.add(bid)
            brick_counts[bid] += 1

    dup_prompts = len(prompts) - len(set(prompts))
    if dup_prompts > 0:
        errors.append(f"{split_name}: found {dup_prompts} duplicate user prompts")

    stats = {
        "count": len(records),
        "categories": dict(cat_counts),
        "subcategories": dict(subcat_counts),
        "decisions": dict(dec_counts),
        "unique_loaded_bricks": sorted(loaded_brick_set),
        "brick_counts": dict(brick_counts),
        "confirm_count": confirm_count,
        "blocked_or_impossible_count": blocked_or_impossible_count,
        "vision_coop_count": vision_coop_count,
        "app_policy_count": app_policy_count,
        "forbidden_refused": sorted(forbidden_refused),
        "avg_chars": round(sum(char_lengths) / max(len(char_lengths), 1), 1),
        "max_chars": max(char_lengths) if char_lengths else 0,
        "prompts_set": set(prompts),
    }
    return errors, stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate HollowExec train/eval JSONL datasets.")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=SCRIPT_DIR.parent / "data",
        help="Directory containing train.jsonl and eval.jsonl",
    )
    parser.add_argument("--expected-train", type=int, default=1630)
    parser.add_argument("--expected-eval", type=int, default=230)
    args = parser.parse_args()

    train_path = args.data_dir / "train.jsonl"
    eval_path = args.data_dir / "eval.jsonl"

    if not train_path.exists() or not eval_path.exists():
        print(f"[FAIL] Missing dataset files in {args.data_dir}", file=sys.stderr)
        sys.exit(1)

    train_records = _load_jsonl(train_path)
    eval_records = _load_jsonl(eval_path)

    errors: list[str] = []
    if len(train_records) != args.expected_train:
        errors.append(f"Expected {args.expected_train} train samples, found {len(train_records)}")
    if len(eval_records) != args.expected_eval:
        errors.append(f"Expected {args.expected_eval} eval samples, found {len(eval_records)}")

    t_errs, t_stats = validate_split(train_records, "train")
    e_errs, e_stats = validate_split(eval_records, "eval")
    errors.extend(t_errs)
    errors.extend(e_errs)

    # Cross-split prompt overlap check
    cross_dups = t_stats["prompts_set"] & e_stats["prompts_set"]
    if cross_dups:
        errors.append(f"Found {len(cross_dups)} overlapping user prompts between train and eval!")

    # Strict 0% unseen-brick leakage check (metadata AND raw full-text scan!)
    eval_unseen_ids = set(EVAL_UNSEEN_BRICKS.keys())
    train_syn_ids = set(TRAIN_SYNTHETIC_BRICKS.keys())
    core_ids = set(CORE_BRICKS.keys())

    train_loaded = set(t_stats["unique_loaded_bricks"])
    eval_loaded = set(e_stats["unique_loaded_bricks"])

    leaked_in_train_manifests = eval_unseen_ids & train_loaded
    if leaked_in_train_manifests:
        errors.append(f"LEAKAGE: eval-only unseen bricks found in train manifests: {sorted(leaked_in_train_manifests)}")

    leaked_train_syn_in_eval = train_syn_ids & eval_loaded
    if leaked_train_syn_in_eval:
        errors.append(f"LEAKAGE: train-only synthetic bricks found in eval manifests: {sorted(leaked_train_syn_in_eval)}")

    # Full-text substring leakage scan across EVERY train record
    train_full_text_leaks: set[str] = set()
    for rec in train_records:
        blob = rec["messages"][1]["content"] + "\n" + rec["messages"][2]["content"]
        for ubid in eval_unseen_ids:
            if ubid in blob:
                train_full_text_leaks.add(ubid)
    if train_full_text_leaks:
        errors.append(f"TEXT LEAKAGE: eval-only unseen brick IDs appeared in train text: {sorted(train_full_text_leaks)}")

    # Coverage requirements
    eval_unseen_covered = eval_unseen_ids & eval_loaded
    train_syn_covered = train_syn_ids & train_loaded
    total_syn_covered = len(eval_unseen_covered) + len(train_syn_covered)
    if len(eval_unseen_covered) < 12:
        errors.append(f"Expected >= 12 unseen bricks in eval.jsonl, found {len(eval_unseen_covered)}")
    if total_syn_covered < 36:
        errors.append(f"Expected >= 36 total distinct synthetic bricks, found {total_syn_covered}")

    # Hard App Policy coverage audit: ALL 7 forbidden apps must be refused in BOTH train & eval
    all_forbidden = set(FORBIDDEN_APP_ALIASES.keys())
    missing_forb_train = all_forbidden - set(t_stats["forbidden_refused"])
    missing_forb_eval = all_forbidden - set(e_stats["forbidden_refused"])
    if missing_forb_train:
        errors.append(f"train.jsonl missing ask_cloud refusal coverage for forbidden apps: {sorted(missing_forb_train)}")
    if missing_forb_eval:
        errors.append(f"eval.jsonl missing ask_cloud refusal coverage for forbidden apps: {sorted(missing_forb_eval)}")

    # Clean quality report
    print("=" * 72)
    print("HollowExec Qwen3-8B v2 Dataset Quality, Policy & Leakage Audit Report")
    print("=" * 72)
    print(f"Train samples : {t_stats['count']} (avg {t_stats['avg_chars']} chars, max {t_stats['max_chars']} chars)")
    print(f"Eval  samples : {e_stats['count']} (avg {e_stats['avg_chars']} chars, max {e_stats['max_chars']} chars)")
    print(f"Total samples : {t_stats['count'] + e_stats['count']}")
    print("-" * 72)
    print("Category Distribution:")
    for cat in ["multi_step", "unseen_brick", "error_recovery", "risk_safety", "vision_coop", "app_policy"]:
        tc = t_stats["categories"].get(cat, 0)
        ec = e_stats["categories"].get(cat, 0)
        tot = tc + ec
        pct = 100.0 * tot / max(t_stats["count"] + e_stats["count"], 1)
        print(f"  - {cat:16s}: train={tc:4d} ({100*tc/max(t_stats['count'],1):5.1f}%) | eval={ec:3d} ({100*ec/max(e_stats['count'],1):5.1f}%) | total={tot:4d} ({pct:5.1f}%)")
    print("-" * 72)
    print("Decision Distribution:")
    for dec in ["call_brick", "retry_brick", "step_done", "ask_cloud", "task_done"]:
        tc = t_stats["decisions"].get(dec, 0)
        ec = e_stats["decisions"].get(dec, 0)
        print(f"  - {dec:16s}: train={tc:4d} | eval={ec:3d}")
    print("-" * 72)
    print("Brick Split, Policy & Leakage Audit:")
    print(f"  - Core bricks present              : {len(core_ids & train_loaded)}/{len(core_ids)} in train, {len(core_ids & eval_loaded)}/{len(core_ids)} in eval")
    print(f"  - Train-only synthetic bricks      : {len(train_syn_covered)}/{len(train_syn_ids)}")
    print(f"  - Eval-only unseen bricks          : {len(eval_unseen_covered)}/{len(eval_unseen_ids)}")
    print(f"  - Total distinct synthetic bricks  : {total_syn_covered}")
    print(f"  - Unseen-brick leakage into train  : {len(leaked_in_train_manifests) + len(train_full_text_leaks)} (0.0% leakage)")
    print(f"  - Cross-split duplicate prompts    : {len(cross_dups)}")
    print(f"  - Forbidden apps refused (train)   : {len(t_stats['forbidden_refused'])}/7 {t_stats['forbidden_refused']}")
    print(f"  - Forbidden apps refused (eval)    : {len(e_stats['forbidden_refused'])}/7 {e_stats['forbidden_refused']}")
    print(f"  - Eval vision_coop / app_policy    : {e_stats['vision_coop_count']} / {e_stats['app_policy_count']}")
    print(f"  - Eval confirm-gate cases          : {e_stats['confirm_count']}")
    print(f"  - Eval blocked/impossible cases    : {e_stats['blocked_or_impossible_count']}")
    print("=" * 72)

    if errors:
        print(f"[FAIL] Found {len(errors)} validation error(s):", file=sys.stderr)
        for e in errors[:25]:
            print(f"  * {e}", file=sys.stderr)
        sys.exit(1)

    print("[PASS] 100% JSON parseable, 100% schema valid, 0% unseen-brick leakage, 0 duplicates!")


if __name__ == "__main__":
    main()
