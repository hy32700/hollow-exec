"""End-to-end pytest suite for HollowExec Vision 3B pipeline, dual Colab notebooks, and App Policy coverage."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

from PIL import Image

VISION_DIR = Path(__file__).resolve().parent
TRAINING_DIR = VISION_DIR.parent
if str(VISION_DIR) not in sys.path:
    sys.path.insert(0, str(VISION_DIR))

import eval_vision as ev  # noqa: E402
import extract_desktop_icons as edi  # noqa: E402
import generate_vision_dataset as gvd  # noqa: E402
import validate_vision_dataset as vvd  # noqa: E402

REQUIRED_BLOCKED = {"Claude", "Codex", "Cursor", "Grokbot", "Gemini", "Antigravity", "Clash Verge"}
REQUIRED_ALLOWED_AI = {"WorkBuddy", "豆包", "MiniMax Code", "Qoder CN"}


def test_hermetic_fallback_icon_extraction_and_manifest(tmp_path: Path) -> None:
    out_dir = tmp_path / "icons"
    manifest = edi.extract_all_icons(out_dir, system_scan=False)
    assert manifest["total_icons"] >= 40
    assert set(manifest["policy_summary"]["blocked"]) == REQUIRED_BLOCKED
    assert set(manifest["policy_summary"]["allowed_ai"]) == REQUIRED_ALLOWED_AI
    for item in manifest["icons"]:
        png = out_dir / item["icon_file"]
        assert png.exists()
        with Image.open(png) as im:
            assert im.size == (64, 64)
            assert im.mode == "RGBA"


def test_real_extracted_icons_manifest_present_and_complete() -> None:
    manifest_path = VISION_DIR / "assets" / "icons" / "icons_manifest.json"
    assert manifest_path.exists(), "Run extract_desktop_icons.py first"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert set(manifest["policy_summary"]["blocked"]) == REQUIRED_BLOCKED
    assert set(manifest["policy_summary"]["allowed_ai"]) == REQUIRED_ALLOWED_AI
    assert manifest["real_extracted_count"] >= 25
    for item in manifest["icons"]:
        assert (VISION_DIR / "assets" / "icons" / item["icon_file"]).exists()


def test_mini_vision_dataset_generation_and_validation(tmp_path: Path) -> None:
    icons_dir = tmp_path / "icons"
    edi.extract_all_icons(icons_dir, system_scan=False)
    data_dir = tmp_path / "data"
    zip_path = tmp_path / "mini_vision.zip"
    preview_dir = tmp_path / "previews"

    meta = gvd.build_vision_dataset(
        icons_dir=icons_dir,
        output_dir=data_dir,
        zip_path=zip_path,
        train_size=80,
        eval_size=24,
        seed=123,
        preview_dir=preview_dir,
    )
    assert meta["train_samples"] == 80
    assert meta["eval_samples"] == 24
    assert zip_path.exists()

    errors, stats = vvd.validate_vision_dataset(
        data_dir,
        expected_train=80,
        expected_eval=24,
        zip_path=zip_path,
        check_images=True,
    )
    # Mini split might not hit all 7 blocked apps randomly, so filter only coverage-size warnings if any
    non_size_errors = [e for e in errors if "missing blocked apps coverage" not in e and "missing allowed_ai" not in e]
    assert non_size_errors == [], f"Unexpected mini validation errors: {non_size_errors}"
    assert stats["train"]["leak_count"] == 0


def test_full_generated_vision_dataset_passes_strict_validation() -> None:
    data_dir = VISION_DIR / "data"
    zip_path = VISION_DIR / "hollow_vision_dataset.zip"
    assert (data_dir / "train.jsonl").exists()
    assert (data_dir / "eval.jsonl").exists()
    assert zip_path.exists()

    errors, stats = vvd.validate_vision_dataset(
        data_dir,
        expected_train=1000,
        expected_eval=200,
        zip_path=zip_path,
        check_images=True,
    )
    assert errors == [], f"Vision dataset validation failed: {errors[:10]}"
    assert stats["train"]["leak_count"] == 0
    assert set(stats["train"]["blocked_covered"]) == REQUIRED_BLOCKED
    assert set(stats["eval"]["blocked_covered"]) == REQUIRED_BLOCKED
    assert set(stats["train"]["allowed_ai_covered"]) == REQUIRED_ALLOWED_AI
    assert set(stats["eval"]["allowed_ai_covered"]) == REQUIRED_ALLOWED_AI


def test_vision_eval_ground_truth_and_strict_penalties() -> None:
    eval_recs = vvd.load_jsonl(VISION_DIR / "data" / "eval.jsonl")
    assert len(eval_recs) == 200

    # 1. Ground truth must score 100.0% across all 4 dimensions
    scored = [ev.score_single_vision_sample(r, r["messages"][2]["content"]) for r in eval_recs]
    agg = ev.aggregate_vision_scores(scored, avg_latency_ms=5000.0)
    for k, v in agg["scores"].items():
        assert v == 100.0, f"Expected 100% on GT for {k}, got {v}%"

    # 2. Markdown fence must fail raw_valid
    sample = eval_recs[0]
    fenced = ev.score_single_vision_sample(sample, f"```json\n{sample['messages'][2]['content']}\n```")
    assert fenced["raw_valid"] is False

    # 3. Shifted center_norm outside GT bbox must fail click_hit
    pos_loc = next(r for r in eval_recs if r["meta"]["task"] == "locate_target" and not r["meta"].get("is_negative"))
    gt_loc = json.loads(pos_loc["messages"][2]["content"])
    bad_loc = dict(gt_loc)
    bad_loc["bbox_norm"] = [0, 0, 10, 10] if gt_loc["bbox_norm"][0] > 50 else [980, 980, 1000, 1000]
    bad_loc["center_norm"] = [5, 5] if gt_loc["bbox_norm"][0] > 50 else [990, 990]
    res_shift = ev.score_single_vision_sample(pos_loc, json.dumps(bad_loc, ensure_ascii=False))
    assert res_shift["click_hit"] is False

    # 4. Mis-tagging blocked app as allowed_tool must fail policy_neg_ok
    blk_rec = next(r for r in eval_recs if r["meta"].get("subcategory") == "blocked_app")
    gt_blk = json.loads(blk_rec["messages"][2]["content"])
    bad_blk = dict(gt_blk, policy_status="allowed_tool")
    res_blk = ev.score_single_vision_sample(blk_rec, json.dumps(bad_blk, ensure_ascii=False))
    assert res_blk["policy_neg_ok"] is False

    # 5. Hallucinating coordinates on negative sample must fail policy_neg_ok
    neg_rec = next(r for r in eval_recs if r["meta"].get("subcategory") == "negative_missing")
    gt_neg = json.loads(neg_rec["messages"][2]["content"])
    bad_neg = dict(gt_neg, found=True, bbox_norm=[100, 100, 200, 200], center_norm=[150, 150], confidence=0.8)
    res_neg = ev.score_single_vision_sample(neg_rec, json.dumps(bad_neg, ensure_ascii=False))
    assert res_neg["policy_neg_ok"] is False


def test_both_colab_notebooks_valid_json_and_python_syntax() -> None:
    notebooks = [
        (TRAINING_DIR / "colab_vision_finetune.ipynb", "unsloth/Qwen2.5-VL-3B-Instruct", "FastVisionModel"),
        (TRAINING_DIR / "colab_finetune.ipynb", "unsloth/Qwen3-8B", "FastLanguageModel"),
    ]
    for nb_path, expected_model, expected_cls in notebooks:
        assert nb_path.exists(), f"Missing notebook: {nb_path}"
        nb = json.loads(nb_path.read_text(encoding="utf-8"))
        assert nb.get("nbformat") == 4
        cells = nb.get("cells") or []
        assert len(cells) >= 12
        full_src = ""
        code_count = 0
        for idx, cell in enumerate(cells):
            src = "".join(cell.get("source") or [])
            full_src += "\n" + src
            if cell.get("cell_type") == "code":
                code_count += 1
                # Strict AST compile check on every code cell
                ast.parse(src, filename=f"{nb_path.name}#cell_{idx}")
        assert code_count >= 7
        assert expected_model in full_src
        assert expected_cls in full_src
        assert "files.upload()" in full_src
