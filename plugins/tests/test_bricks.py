"""Comprehensive unit tests for all 6 HollowExec software bricks under plugins/."""

from __future__ import annotations

import builtins
import http.server
import importlib.util
import json
import os
import shutil
import socketserver
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

PLUGINS_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = PLUGINS_DIR.parent
EXPECTED_BRICKS = [
    "core_os",
    "office_docs",
    "dedicated_browser",
    "desktop_uia",
    "workbuddy",
    "mcp_bridge",
]

VALID_BRICK_TYPES = {"tool_brick", "worker_ai_brick"}
VALID_DRIVER_MODES = {"python", "cli", "cdp", "uia", "dual_cli_uia", "mcp"}
VALID_COST_TIERS = {"local_zero", "free_quota", "paid"}
VALID_RISK_LEVELS = {"safe", "confirm", "blocked"}


def load_adapter(brick_id: str) -> Any:
    adapter_path = PLUGINS_DIR / brick_id / "adapter.py"
    spec = importlib.util.spec_from_file_location(f"test_hollow_brick_{brick_id}", adapter_path)
    assert spec is not None and spec.loader is not None, f"Failed to load spec for {brick_id}"
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_manifest(brick_id: str) -> dict[str, Any]:
    manifest_path = PLUGINS_DIR / brick_id / "manifest.json"
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def make_e_drive_tempdir(prefix: str = "brick_test_") -> Path:
    base = PROJECT_ROOT / "runtime" / "cache" / "tmp"
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=str(base)))


class BrickTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_root = make_e_drive_tempdir()
        self.workspace_dir = self.tmp_root / "workspace"
        self.runtime_dir = self.tmp_root / "runtime"
        self.dropoff_dir = self.workspace_dir / "dropoff"
        self.outputs_dir = self.workspace_dir / "outputs"
        for d in (self.workspace_dir, self.runtime_dir, self.dropoff_dir, self.outputs_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.ctx: dict[str, Any] = {
            "workspace_dir": str(self.workspace_dir),
            "runtime_dir": str(self.runtime_dir),
            "dropoff_dir": str(self.dropoff_dir),
            "outputs_dir": str(self.outputs_dir),
        }

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_root, ignore_errors=True)

    def assert_result_contract(self, res: dict[str, Any]) -> None:
        self.assertIsInstance(res, dict)
        for key in ("ok", "output", "artifacts", "error", "driver_used"):
            self.assertIn(key, res, f"Missing BrickResult key: {key}")
        self.assertIsInstance(res["ok"], bool)
        self.assertIsInstance(res["artifacts"], list)
        self.assertIsInstance(res["driver_used"], str)
        if res["error"] is not None:
            self.assertIsInstance(res["error"], str)


class TestManifestsAndContracts(BrickTestCase):
    def test_all_six_bricks_exist_and_conform_to_schema(self) -> None:
        # Optional Pydantic check if core.schemas is importable
        brick_manifest_cls = None
        if str(PROJECT_ROOT) not in sys.path:
            sys.path.insert(0, str(PROJECT_ROOT))
        try:
            from core.schemas import BrickManifest  # type: ignore[import-not-found]
            brick_manifest_cls = BrickManifest
        except Exception:
            pass

        for brick_id in EXPECTED_BRICKS:
            brick_dir = PLUGINS_DIR / brick_id
            self.assertTrue(brick_dir.is_dir(), f"Missing brick dir: {brick_dir}")
            manifest = load_manifest(brick_id)

            for req_key in (
                "brick_id",
                "name",
                "version",
                "brick_type",
                "driver_mode",
                "cost_tier",
                "description",
                "keywords",
                "timeout_seconds",
                "actions",
            ):
                self.assertIn(req_key, manifest, f"{brick_id} manifest missing {req_key}")

            self.assertEqual(manifest["brick_id"], brick_id)
            self.assertIn(manifest["brick_type"], VALID_BRICK_TYPES)
            self.assertIn(manifest["driver_mode"], VALID_DRIVER_MODES)
            self.assertIn(manifest["cost_tier"], VALID_COST_TIERS)
            self.assertIsInstance(manifest["keywords"], list)
            self.assertGreater(len(manifest["keywords"]), 0)
            self.assertIsInstance(manifest["timeout_seconds"], int)
            self.assertGreater(manifest["timeout_seconds"], 0)
            self.assertIsInstance(manifest["actions"], list)
            self.assertGreater(len(manifest["actions"]), 0)

            for act in manifest["actions"]:
                for akey in ("name", "description", "risk_level", "parameters"):
                    self.assertIn(akey, act, f"{brick_id} action missing {akey}")
                self.assertIn(act["risk_level"], VALID_RISK_LEVELS)
                self.assertEqual(act["parameters"].get("type"), "object")
                self.assertIn("properties", act["parameters"])

            if brick_manifest_cls is not None:
                validated = brick_manifest_cls.model_validate(manifest)
                self.assertEqual(validated.brick_id, brick_id)

            mod = load_adapter(brick_id)
            self.assertTrue(callable(getattr(mod, "execute", None)))
            self.assertTrue(callable(getattr(mod, "health_check", None)))
            hc = mod.health_check(self.ctx)
            self.assertIsInstance(hc, dict)
            for hkey in ("available", "driver_mode", "details"):
                self.assertIn(hkey, hc, f"{brick_id} health_check missing {hkey}")
            self.assertIsInstance(hc["available"], bool)
            self.assertIsInstance(hc["driver_mode"], str)
            self.assertIsInstance(hc["details"], str)

    def test_requirements_and_workbuddy_readme_exist(self) -> None:
        req_file = PLUGINS_DIR / "requirements-bricks.txt"
        self.assertTrue(req_file.exists())
        req_text = req_file.read_text(encoding="utf-8")
        for pkg in ("python-docx", "openpyxl", "pypdf", "python-pptx", "playwright"):
            self.assertIn(pkg, req_text)

        readme = PLUGINS_DIR / "workbuddy" / "README.md"
        self.assertTrue(readme.exists())
        self.assertIn("WorkBuddy", readme.read_text(encoding="utf-8"))

    def test_no_hardcoded_c_drive_cache_paths_in_plugins(self) -> None:
        for brick_id in EXPECTED_BRICKS:
            for ext in ("*.py", "*.json"):
                for fpath in (PLUGINS_DIR / brick_id).glob(ext):
                    text = fpath.read_text(encoding="utf-8")
                    self.assertNotIn("C:\\Users", text, f"Found hardcoded C:\\Users in {fpath}")
                    self.assertNotIn("C:/Users", text, f"Found hardcoded C:/Users in {fpath}")
                    self.assertNotIn("C:\\Program Files", text, f"Found hardcoded C:\\Program Files in {fpath}")


class TestCoreOSBrick(BrickTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.mod = load_adapter("core_os")

    def test_write_read_list_and_delete(self) -> None:
        w = self.mod.execute(
            "write_file",
            {"path": "notes/hello.txt", "content": "第一行：空心执行器\n第二行：HollowExec"},
            self.ctx,
        )
        self.assert_result_contract(w)
        self.assertTrue(w["ok"], w["error"])
        self.assertEqual(len(w["artifacts"]), 1)

        r = self.mod.execute("read_file", {"path": "notes/hello.txt", "start_line": 2, "end_line": 2}, self.ctx)
        self.assert_result_contract(r)
        self.assertTrue(r["ok"])
        self.assertEqual(r["output"]["content"], "第二行：HollowExec")

        ls = self.mod.execute("list_dir", {"path": "notes", "pattern": "*.txt"}, self.ctx)
        self.assertTrue(ls["ok"])
        self.assertEqual(ls["output"]["count"], 1)
        self.assertEqual(ls["output"]["entries"][0]["name"], "hello.txt")

        # write_file must reject paths outside workspace
        outside = self.tmp_root / "outside_secret.txt"
        denied = self.mod.execute("write_file", {"path": str(outside), "content": "nope"}, self.ctx)
        self.assertFalse(denied["ok"])
        self.assertIn("overwrite_outside_workspace", denied["error"] or "")

        # overwrite_outside_workspace succeeds
        allowed = self.mod.execute("overwrite_outside_workspace", {"path": str(outside), "content": "ok"}, self.ctx)
        self.assertTrue(allowed["ok"])
        self.assertEqual(outside.read_text(encoding="utf-8"), "ok")

        # delete_path removes file cleanly and rejects deleting workspace root
        d_ok = self.mod.execute("delete_path", {"path": "notes/hello.txt"}, self.ctx)
        self.assertTrue(d_ok["ok"])
        self.assertFalse((self.workspace_dir / "notes" / "hello.txt").exists())

        d_root = self.mod.execute("delete_path", {"path": str(self.workspace_dir), "recursive": True}, self.ctx)
        self.assertFalse(d_root["ok"])

    def test_run_python_script_utf8_env_and_timeout(self) -> None:
        code = (
            "import os, json\n"
            "print(json.dumps({'msg': '中文测试OK', 'tmp': os.environ.get('TMP'), 'pw': os.environ.get('PLAYWRIGHT_BROWSERS_PATH')}, ensure_ascii=False))\n"
        )
        res = self.mod.execute("run_python_script", {"code": code}, self.ctx)
        self.assert_result_contract(res)
        self.assertTrue(res["ok"], res["error"])
        parsed = json.loads(res["output"]["stdout"].strip())
        self.assertEqual(parsed["msg"], "中文测试OK")
        self.assertTrue(Path(parsed["tmp"]).is_relative_to(self.runtime_dir))
        self.assertTrue(Path(parsed["pw"]).is_relative_to(self.runtime_dir))

        # Timeout protection
        t_res = self.mod.execute(
            "run_python_script",
            {"code": "import time; time.sleep(5)", "timeout_seconds": 1},
            self.ctx,
        )
        self.assertFalse(t_res["ok"])
        self.assertIn("超时", t_res["error"] or "")

    def test_run_powershell_utf8(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows only")
        res = self.mod.execute("run_powershell", {"command": "Write-Output '你好 HollowExec PS51'"}, self.ctx)
        self.assert_result_contract(res)
        self.assertTrue(res["ok"], res["error"])
        self.assertIn("你好 HollowExec PS51", res["output"]["stdout"])


class TestOfficeDocsBrick(BrickTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.mod = load_adapter("office_docs")

    def test_graceful_missing_dependency_errors(self) -> None:
        real_import = builtins.__import__

        def fake_import(name: str, *args: Any, **kwargs: Any) -> Any:
            if name in ("docx", "openpyxl", "pypdf", "PyPDF2", "pptx"):
                raise ImportError(f"mock missing {name}")
            return real_import(name, *args, **kwargs)

        with mock.patch("builtins.__import__", side_effect=fake_import):
            for action, pkg in (
                ("read_docx", "python-docx"),
                ("write_docx", "python-docx"),
                ("read_xlsx", "openpyxl"),
                ("write_xlsx", "openpyxl"),
                ("read_pdf", "pypdf"),
                ("read_pptx", "python-pptx"),
                ("write_pptx", "python-pptx"),
            ):
                res = self.mod.execute(action, {"path": "outputs/demo"}, self.ctx)
                self.assert_result_contract(res)
                self.assertFalse(res["ok"])
                self.assertIn(pkg, res["error"] or "")
                self.assertIn("requirements-bricks.txt", res["error"] or "")

    def test_docx_xlsx_pptx_roundtrip_if_installed(self) -> None:
        # DOCX
        if importlib.util.find_spec("docx") is not None:
            w = self.mod.execute(
                "write_docx",
                {
                    "path": "outputs/report.docx",
                    "title": "机电综合实训总结",
                    "markdown": "## 概述\n- 第一点：本地零成本\n- 第二点：WorkBuddy 免费额度\n正文段落。",
                    "tables": [[["指标", "数值"], ["准确率", "98%"]]],
                },
                self.ctx,
            )
            self.assertTrue(w["ok"], w["error"])
            self.assertEqual(len(w["artifacts"]), 1)

            # Overwrite guard
            w_dup = self.mod.execute("write_docx", {"path": "outputs/report.docx", "title": "dup"}, self.ctx)
            self.assertFalse(w_dup["ok"])
            self.assertIn("overwrite=true", w_dup["error"] or "")

            r = self.mod.execute("read_docx", {"path": "outputs/report.docx"}, self.ctx)
            self.assertTrue(r["ok"], r["error"])
            self.assertIn("机电综合实训总结", r["output"]["text"])
            self.assertEqual(r["output"]["table_count"], 1)

        # XLSX
        if importlib.util.find_spec("openpyxl") is not None:
            wx = self.mod.execute(
                "write_xlsx",
                {
                    "path": "outputs/metrics.xlsx",
                    "sheet_name": "Benchmark",
                    "headers": ["Model", "JSON_Valid"],
                    "rows": [["Qwen3-8B-Base", 0.72], ["Executor-8B", 0.99]],
                },
                self.ctx,
            )
            self.assertTrue(wx["ok"], wx["error"])
            rx = self.mod.execute("read_xlsx", {"path": "outputs/metrics.xlsx"}, self.ctx)
            self.assertTrue(rx["ok"], rx["error"])
            self.assertEqual(rx["output"]["sheets"]["Benchmark"]["rows"][2][0], "Executor-8B")

        # PPTX
        if importlib.util.find_spec("pptx") is not None:
            wp = self.mod.execute(
                "write_pptx",
                {
                    "path": "outputs/deck.pptx",
                    "title": "HollowExec 架构",
                    "subtitle": "Cloud Brain + 8B Executor",
                    "slides": [{"title": "核心亮点", "bullets": ["免费额度优先", "零 C 盘膨胀"], "notes": "演示备注"}],
                },
                self.ctx,
            )
            self.assertTrue(wp["ok"], wp["error"])
            rp = self.mod.execute("read_pptx", {"path": "outputs/deck.pptx"}, self.ctx)
            self.assertTrue(rp["ok"], rp["error"])
            self.assertEqual(rp["output"]["slide_count"], 2)
            self.assertIn("演示备注", rp["output"]["text"])


class TestDedicatedBrowserBrick(BrickTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.mod = load_adapter("dedicated_browser")

    def test_extract_search_and_download_local_page(self) -> None:
        html_file = self.workspace_dir / "sample.html"
        html_file.write_text(
            """<!doctype html>
            <html><head><meta charset="utf-8"><title>HollowExec 调研页</title></head>
            <body>
              <script>const hidden = "do not extract";</script>
              <h1>空心执行器基准</h1>
              <p>本地 Qwen3-8B 负责将云端任务单拆解为可复用软件积木调用。</p>
              <a href="https://example.com/docs">官方文档</a>
              <table><tr><th>积木</th><th>成本</th></tr><tr><td>workbuddy</td><td>free_quota</td></tr></table>
            </body></html>""",
            encoding="utf-8",
        )
        file_url = html_file.as_uri()

        hc = self.mod.health_check(self.ctx)
        self.assertIn(str(self.runtime_dir / "playwright"), hc["details"])
        self.assertEqual(os.environ.get("PLAYWRIGHT_BROWSERS_PATH"), str(self.runtime_dir / "playwright"))

        ext = self.mod.execute("open_and_extract", {"url": file_url}, self.ctx)
        self.assert_result_contract(ext)
        self.assertTrue(ext["ok"], ext["error"])
        self.assertEqual(ext["output"]["title"], "HollowExec 调研页")
        self.assertIn("Qwen3-8B", ext["output"]["text"])
        self.assertNotIn("do not extract", ext["output"]["text"])
        self.assertEqual(len(ext["output"]["tables"]), 1)
        self.assertEqual(ext["output"]["links"][0]["href"], "https://example.com/docs")

        srch = self.mod.execute("search_web_page", {"url": file_url, "query": "Qwen3-8B"}, self.ctx)
        self.assertTrue(srch["ok"], srch["error"])
        self.assertGreaterEqual(srch["output"]["match_count"], 1)

        # Serve over local HTTP to test streaming download_file into workspace/outputs
        src_dir = self.workspace_dir / "http_root"
        src_dir.mkdir(exist_ok=True)
        (src_dir / "data.txt").write_text("hollow-exec download payload", encoding="utf-8")

        class _QuietHandler(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                super().__init__(*args, directory=str(src_dir), **kwargs)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                pass

        with socketserver.TCPServer(("127.0.0.1", 0), _QuietHandler) as httpd:
            port = httpd.server_address[1]
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            try:
                dl = self.mod.execute(
                    "download_file",
                    {"url": f"http://127.0.0.1:{port}/data.txt", "filename": "fetched.txt"},
                    self.ctx,
                )
                self.assert_result_contract(dl)
                self.assertTrue(dl["ok"], dl["error"])
                saved = Path(dl["artifacts"][0])
                self.assertTrue(saved.is_relative_to(self.outputs_dir))
                self.assertEqual(saved.read_text(encoding="utf-8"), "hollow-exec download payload")

                # Path traversal protection
                bad = self.mod.execute(
                    "download_file",
                    {"url": f"http://127.0.0.1:{port}/data.txt", "subdir": "..\\..\\outside"},
                    self.ctx,
                )
                self.assertFalse(bad["ok"])
            finally:
                httpd.shutdown()

        manifest = load_manifest("dedicated_browser")
        risk_map = {a["name"]: a["risk_level"] for a in manifest["actions"]}
        self.assertEqual(risk_map["fill_form"], "confirm")
        self.assertEqual(risk_map["open_and_extract"], "safe")


class TestDesktopUIABrick(BrickTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.mod = load_adapter("desktop_uia")

    def test_health_and_list_windows(self) -> None:
        manifest = load_manifest("desktop_uia")
        risk_map = {a["name"]: a["risk_level"] for a in manifest["actions"]}
        self.assertEqual(risk_map["list_windows"], "safe")
        self.assertEqual(risk_map["inspect_window_controls"], "safe")
        self.assertEqual(risk_map["focus_window"], "safe")
        self.assertEqual(risk_map["set_control_text"], "safe")
        self.assertEqual(risk_map["click_control"], "confirm")

        hc = self.mod.health_check(self.ctx)
        if sys.platform == "win32":
            self.assertTrue(hc["available"])
            self.assertEqual(hc["driver_mode"], "uia")

            res = self.mod.execute("list_windows", {"max_windows": 20}, self.ctx)
            self.assert_result_contract(res)
            self.assertTrue(res["ok"], res["error"])
            self.assertIsInstance(res["output"]["windows"], list)
            self.assertEqual(res["output"]["count"], len(res["output"]["windows"]))

        # Parameter validation check
        err_res = self.mod.execute("inspect_window_controls", {}, self.ctx)
        self.assertFalse(err_res["ok"])


class TestWorkBuddyBrick(BrickTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.mod = load_adapter("workbuddy")

    def test_manifest_and_live_health_check(self) -> None:
        manifest = load_manifest("workbuddy")
        self.assertEqual(manifest["brick_type"], "worker_ai_brick")
        self.assertEqual(manifest["cost_tier"], "free_quota")
        self.assertEqual(manifest["driver_mode"], "dual_cli_uia")
        risk_map = {a["name"]: a["risk_level"] for a in manifest["actions"]}
        self.assertEqual(risk_map["dispatch_task"], "safe")
        self.assertEqual(risk_map["check_job_artifacts"], "safe")
        self.assertEqual(risk_map["dispatch_system_task"], "confirm")

        hc = self.mod.health_check(self.ctx)
        self.assertIn("available", hc)
        self.assertIn(hc["driver_mode"], ("dual_cli_uia", "cli", "uia"))

    def test_mocked_cli_channel_and_dropoff_collection(self) -> None:
        fake_cli = self.tmp_root / "fake_codebuddy.py"
        fake_cli.write_text(
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "job_dir = Path(os.environ['HOLLOW_EXEC_JOB_DIR'])\n"
            "(job_dir / 'summary.md').write_text('# WorkBuddy 产出\\n免费额度起草完成。', encoding='utf-8')\n"
            "(job_dir / '_DONE.json').write_text(json.dumps({'status': 'completed', 'summary': 'ok'}), encoding='utf-8')\n"
            "print('WorkBuddy CLI 完成任务: ' + (sys.argv[-1][:40] if len(sys.argv) > 1 else ''))\n",
            encoding="utf-8",
        )
        ctx = {**self.ctx, "workbuddy_cli_cmd": [sys.executable, str(fake_cli)]}

        hc = self.mod.health_check(ctx)
        self.assertTrue(hc["available"])
        self.assertIn(hc["driver_mode"], ("cli", "dual_cli_uia"))

        res = self.mod.execute(
            "dispatch_task",
            {
                "job_id": "job_cli_demo",
                "prompt": "请整理一份齿轮箱选型对比表",
                "expected_files": ["summary.md"],
                "channel": "cli",
            },
            ctx,
        )
        self.assert_result_contract(res)
        self.assertTrue(res["ok"], res["error"])
        self.assertEqual(res["driver_used"], "cli")
        self.assertEqual(res["output"]["job_id"], "job_cli_demo")
        self.assertIn("WorkBuddy CLI 完成任务", res["output"]["stdout"])
        artifact_names = {Path(a).name for a in res["artifacts"]}
        self.assertIn("summary.md", artifact_names)
        self.assertIn("_DONE.json", artifact_names)

        # Verify check_job_artifacts reads dropoff previews cleanly
        chk = self.mod.execute("check_job_artifacts", {"job_id": "job_cli_demo"}, ctx)
        self.assertTrue(chk["ok"], chk["error"])
        self.assertEqual(chk["output"]["done_marker"], "_DONE.json")
        md_items = [f for f in chk["output"]["files"] if f["name"] == "summary.md"]
        self.assertEqual(len(md_items), 1)
        self.assertIn("免费额度起草完成", md_items[0]["preview"])

        # List all jobs
        all_jobs = self.mod.execute("check_job_artifacts", {}, ctx)
        self.assertTrue(all_jobs["ok"])
        self.assertGreaterEqual(all_jobs["output"]["job_count"], 1)

    def test_mocked_uia_fallback_channel(self) -> None:
        dropoff_wb = self.dropoff_dir / "workbuddy"

        class _FakeUIA:
            def execute(self, action: str, params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
                if action == "list_windows":
                    return {
                        "ok": True,
                        "output": {"windows": [{"title": "WorkBuddy", "handle": 12345, "process_name": "WorkBuddy-app"}], "count": 1},
                        "artifacts": [],
                        "error": None,
                        "driver_used": "mock_uia",
                    }
                if action == "focus_window":
                    return {"ok": True, "output": {"focused": True}, "artifacts": [], "error": None, "driver_used": "mock_uia"}
                if action == "inspect_window_controls":
                    return {
                        "ok": True,
                        "output": {
                            "controls": [
                                {"depth": 1, "control_type": "Document", "name": "输入任务提示词", "automation_id": "wb-chat-input", "enabled": True}
                            ]
                        },
                        "artifacts": [],
                        "error": None,
                        "driver_used": "mock_uia",
                    }
                if action == "set_control_text":
                    # Simulate WorkBuddy writing deliverables to the dropoff folder asynchronously
                    job_dir = dropoff_wb / "job_uia_demo"
                    (job_dir / "draft.md").write_text("UIA 通道生成的草稿", encoding="utf-8")
                    (job_dir / "_DONE.json").write_text('{"status": "completed"}', encoding="utf-8")
                    return {"ok": True, "output": {"chars_written": len(params.get("text", ""))}, "artifacts": [], "error": None, "driver_used": "mock_uia"}
                return {"ok": False, "output": None, "artifacts": [], "error": f"unexpected {action}", "driver_used": "mock_uia"}

        ctx = {**self.ctx, "desktop_uia_adapter": _FakeUIA(), "workbuddy_settle_seconds": 0.1}
        res = self.mod.execute(
            "dispatch_task",
            {
                "job_id": "job_uia_demo",
                "prompt": "帮我写一段课程汇报提纲",
                "channel": "uia",
                "poll_interval_seconds": 0.05,
                "timeout_seconds": 10,
            },
            ctx,
        )
        self.assert_result_contract(res)
        self.assertTrue(res["ok"], res["error"])
        self.assertEqual(res["driver_used"], "uia")
        self.assertIn("draft.md", {Path(a).name for a in res["artifacts"]})

    def test_dispatch_system_task_requires_target_dir(self) -> None:
        bad = self.mod.execute("dispatch_system_task", {"prompt": "test"}, self.ctx)
        self.assertFalse(bad["ok"])
        self.assertIn("target_dir", bad["error"] or "")


class TestMCPBridgeBrick(BrickTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.mod = load_adapter("mcp_bridge")

    def test_default_servers_json_lists_cleanly(self) -> None:
        hc = self.mod.health_check(self.ctx)
        self.assertTrue(hc["available"], hc["details"])
        self.assertEqual(hc["driver_mode"], "mcp")

        res = self.mod.execute("list_mcp_servers", {}, self.ctx)
        self.assert_result_contract(res)
        self.assertTrue(res["ok"], res["error"])
        self.assertGreaterEqual(res["output"]["count"], 1)

    def test_stdio_jsonrpc_handshake_list_and_call_tool(self) -> None:
        mock_server = self.tmp_root / "mock_mcp_server.py"
        mock_server.write_text(
            "import json, sys\n"
            "for line in sys.stdin:\n"
            "    line = line.strip()\n"
            "    if not line:\n"
            "        continue\n"
            "    msg = json.loads(line)\n"
            "    method = msg.get('method')\n"
            "    req_id = msg.get('id')\n"
            "    if method == 'initialize':\n"
            "        resp = {'jsonrpc': '2.0', 'id': req_id, 'result': {'protocolVersion': '2024-11-05', 'serverInfo': {'name': 'mock-math', 'version': '0.1'}, 'capabilities': {'tools': {}}}}\n"
            "        sys.stdout.write(json.dumps(resp) + '\\n'); sys.stdout.flush()\n"
            "    elif method == 'tools/list':\n"
            "        resp = {'jsonrpc': '2.0', 'id': req_id, 'result': {'tools': [{'name': 'add_numbers', 'description': 'Add two integers', 'inputSchema': {'type': 'object', 'properties': {'a': {'type': 'integer'}, 'b': {'type': 'integer'}}}}]}}\n"
            "        sys.stdout.write(json.dumps(resp) + '\\n'); sys.stdout.flush()\n"
            "    elif method == 'tools/call':\n"
            "        args = msg['params'].get('arguments', {})\n"
            "        total = int(args.get('a', 0)) + int(args.get('b', 0))\n"
            "        resp = {'jsonrpc': '2.0', 'id': req_id, 'result': {'isError': False, 'content': [{'type': 'text', 'text': f'sum={total}'}]}}\n"
            "        sys.stdout.write(json.dumps(resp) + '\\n'); sys.stdout.flush()\n",
            encoding="utf-8",
        )
        cfg_file = self.tmp_root / "servers.json"
        cfg_file.write_text(
            json.dumps(
                {
                    "servers": {
                        "mock_math": {
                            "enabled": True,
                            "transport": "stdio",
                            "command": sys.executable,
                            "args": ["-u", str(mock_server)],
                            "description": "Local mock stdio MCP server",
                        }
                    }
                }
            ),
            encoding="utf-8",
        )

        ls = self.mod.execute("list_mcp_servers", {"config_path": str(cfg_file)}, self.ctx)
        self.assertTrue(ls["ok"], ls["error"])
        self.assertEqual(ls["output"]["servers"][0]["name"], "mock_math")
        self.assertTrue(ls["output"]["servers"][0]["command_available"])

        tools = self.mod.execute("list_mcp_tools", {"server_name": "mock_math", "config_path": str(cfg_file)}, self.ctx)
        self.assert_result_contract(tools)
        self.assertTrue(tools["ok"], tools["error"])
        self.assertEqual(tools["output"]["tool_count"], 1)
        self.assertEqual(tools["output"]["tools"][0]["name"], "add_numbers")

        call = self.mod.execute(
            "call_mcp_tool",
            {
                "server_name": "mock_math",
                "tool_name": "add_numbers",
                "arguments": {"a": 17, "b": 25},
                "config_path": str(cfg_file),
            },
            self.ctx,
        )
        self.assert_result_contract(call)
        self.assertTrue(call["ok"], call["error"])
        self.assertEqual(call["output"]["text"], "sum=42")


if __name__ == "__main__":
    unittest.main(verbosity=2)
