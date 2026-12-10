"""mcp_bridge brick adapter: zero-dependency stdio JSON-RPC 2.0 client for standard MCP servers."""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

DEFAULT_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
PLUGIN_DIR = Path(__file__).resolve().parent
MCP_PROTOCOL_VERSION = "2024-11-05"


def _result(
    ok: bool,
    output: Any = None,
    artifacts: list[str] | None = None,
    error: str | None = None,
    driver_used: str = "mcp_stdio",
) -> dict[str, Any]:
    return {
        "ok": ok,
        "output": output,
        "artifacts": artifacts or [],
        "error": error,
        "driver_used": driver_used,
    }


def _resolve_config_path(params: dict[str, Any], context: dict[str, Any]) -> Path:
    explicit = params.get("config_path") or context.get("mcp_config_path")
    if explicit:
        return Path(str(explicit)).resolve()
    local_cfg = PLUGIN_DIR / "servers.local.json"
    if local_cfg.exists():
        return local_cfg
    return PLUGIN_DIR / "servers.json"


def _load_servers(config_path: Path) -> tuple[dict[str, dict[str, Any]], str | None]:
    if not config_path.exists():
        return {}, f"MCP 配置文件不存在: {config_path}"
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {}, f"解析 MCP 配置文件失败 ({config_path}): {exc}"
    if not isinstance(raw, dict):
        return {}, f"MCP 配置文件根节点必须为 JSON 对象: {config_path}"

    servers = raw.get("servers")
    if servers is None:
        servers = raw.get("mcpServers")
    if servers is None:
        return {}, None
    if not isinstance(servers, dict):
        return {}, "MCP 配置中的 servers / mcpServers 字段必须为对象。"

    normalized: dict[str, dict[str, Any]] = {}
    for name, spec in servers.items():
        if isinstance(spec, dict):
            normalized[str(name)] = spec
    return normalized, None


def _build_safe_env(context: dict[str, Any], extra_env: dict[str, Any] | None = None) -> dict[str, str]:
    runtime_dir = Path(context.get("runtime_dir") or (DEFAULT_PROJECT_ROOT / "runtime")).resolve()
    cache_dir = runtime_dir / "cache"
    for sub in ("pip", "hf", "tmp"):
        (cache_dir / sub).mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PIP_CACHE_DIR"] = str(cache_dir / "pip")
    env["HF_HOME"] = str(cache_dir / "hf")
    env["TMP"] = str(cache_dir / "tmp")
    env["TEMP"] = str(cache_dir / "tmp")
    if isinstance(extra_env, dict):
        for k, v in extra_env.items():
            env[str(k)] = str(v)
    return env


def _command_available(command: str) -> str | None:
    if not command:
        return None
    p = Path(command)
    if p.exists() and p.is_file():
        return str(p)
    return shutil.which(command)


class _StdioMCPClient:
    """Minimal, Windows-safe stdio JSON-RPC 2.0 MCP client with thread-backed timeout reads."""

    def __init__(self, command: list[str], env: dict[str, str], cwd: Path | None = None) -> None:
        self._proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(cwd) if cwd else None,
            env=env,
        )
        self._msg_queue: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._stderr_chunks: list[str] = []
        self._next_id = 1
        self._stdout_thread = threading.Thread(target=self._read_stdout_loop, daemon=True)
        self._stderr_thread = threading.Thread(target=self._read_stderr_loop, daemon=True)
        self._stdout_thread.start()
        self._stderr_thread.start()

    def _read_stderr_loop(self) -> None:
        assert self._proc.stderr is not None
        try:
            for raw in iter(self._proc.stderr.readline, b""):
                if not raw:
                    break
                if len(self._stderr_chunks) < 50:
                    self._stderr_chunks.append(raw.decode("utf-8", errors="replace").rstrip())
        except Exception:
            pass

    def _read_stdout_loop(self) -> None:
        assert self._proc.stdout is not None
        stream = self._proc.stdout
        try:
            while True:
                line = stream.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue

                # Tolerate LSP-style Content-Length framing if a server uses it
                if text.lower().startswith("content-length:"):
                    try:
                        length = int(text.split(":", 1)[1].strip())
                    except ValueError:
                        continue
                    # Consume header separator line(s)
                    while True:
                        hdr = stream.readline()
                        if not hdr or hdr in (b"\r\n", b"\n"):
                            break
                    body = stream.read(length)
                    if body:
                        try:
                            parsed = json.loads(body.decode("utf-8", errors="replace"))
                            if isinstance(parsed, dict):
                                self._msg_queue.put(parsed)
                        except json.JSONDecodeError:
                            pass
                    continue

                # Standard MCP newline-delimited JSON-RPC 2.0
                if text.startswith("{"):
                    try:
                        parsed = json.loads(text)
                        if isinstance(parsed, dict):
                            self._msg_queue.put(parsed)
                    except json.JSONDecodeError:
                        continue
        finally:
            self._msg_queue.put(None)

    def _send(self, message: dict[str, Any]) -> None:
        assert self._proc.stdin is not None
        encoded = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
        self._proc.stdin.write(encoded)
        self._proc.stdin.flush()

    def request(self, method: str, params: dict[str, Any] | None, timeout: float) -> dict[str, Any]:
        req_id = self._next_id
        self._next_id += 1
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        self._send(payload)

        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"MCP 请求 '{method}' 超时（>{timeout}s）。stderr: {self.stderr_summary()}")
            try:
                msg = self._msg_queue.get(timeout=remaining)
            except queue.Empty:
                raise TimeoutError(f"MCP 请求 '{method}' 超时（>{timeout}s）。stderr: {self.stderr_summary()}") from None
            if msg is None:
                raise RuntimeError(f"MCP Server 提前关闭输出流（方法: {method}）。stderr: {self.stderr_summary()}")
            if msg.get("id") == req_id:
                if "error" in msg and msg["error"] is not None:
                    err = msg["error"]
                    err_msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
                    raise RuntimeError(f"MCP JSON-RPC 错误 ({method}): {err_msg}")
                return msg.get("result") if isinstance(msg.get("result"), dict) else {"value": msg.get("result")}

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        self._send(payload)

    def stderr_summary(self) -> str:
        return " | ".join(self._stderr_chunks[-6:])

    def close(self) -> None:
        try:
            if self._proc.stdin and not self._proc.stdin.closed:
                self._proc.stdin.close()
        except Exception:
            pass
        if self._proc.poll() is None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=2)
            except Exception:
                try:
                    self._proc.kill()
                    self._proc.wait(timeout=2)
                except Exception:
                    pass
        for stream in (self._proc.stdout, self._proc.stderr):
            try:
                if stream and not stream.closed:
                    stream.close()
            except Exception:
                pass
        self._stdout_thread.join(timeout=1)
        self._stderr_thread.join(timeout=1)


def _open_and_initialize(
    server_name: str,
    servers: dict[str, dict[str, Any]],
    context: dict[str, Any],
    timeout: float,
) -> tuple[_StdioMCPClient | None, dict[str, Any] | None, str | None]:
    spec = servers.get(server_name)
    if spec is None:
        return None, None, f"未在配置中找到 MCP Server '{server_name}'（可用：{list(servers.keys())}）。"
    if spec.get("enabled") is False:
        return None, None, f"MCP Server '{server_name}' 当前处于禁用状态（enabled=false）。请在 servers.json 中启用。"

    transport = str(spec.get("transport") or "stdio").lower()
    if transport != "stdio":
        return None, None, f"暂仅支持 stdio 传输，'{server_name}' 配置为 '{transport}'。"

    cmd_exe = str(spec.get("command") or "").strip()
    resolved_exe = _command_available(cmd_exe)
    if not resolved_exe:
        return None, None, f"MCP Server '{server_name}' 的启动命令不可用: '{cmd_exe}'"

    raw_args = spec.get("args") or []
    cmd = [resolved_exe, *[str(a) for a in raw_args]]
    env = _build_safe_env(context, spec.get("env"))
    cwd_raw = spec.get("cwd") or context.get("workspace_dir")
    cwd = Path(str(cwd_raw)).resolve() if cwd_raw else None
    if cwd and not cwd.exists():
        cwd = None

    client = _StdioMCPClient(cmd, env=env, cwd=cwd)
    try:
        init_res = client.request(
            "initialize",
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "hollow-exec-mcp-bridge", "version": "1.0.0"},
            },
            timeout=min(timeout, 15.0),
        )
        client.notify("notifications/initialized", {})
        return client, init_res, None
    except Exception as exc:
        client.close()
        return None, None, f"MCP 握手失败 ({server_name}): {exc}"


def health_check(context: dict[str, Any] | None = None) -> dict[str, Any]:
    ctx = context or {}
    cfg_path = _resolve_config_path({}, ctx)
    servers, err = _load_servers(cfg_path)
    if err:
        return {"available": False, "driver_mode": "mcp", "details": err}

    enabled = [name for name, spec in servers.items() if spec.get("enabled", True) is not False]
    ready = [name for name in enabled if _command_available(str(spec_cmd := servers[name].get("command", "")))]
    return {
        "available": True,
        "driver_mode": "mcp",
        "details": (
            f"MCP Bridge 就绪 ({cfg_path.name})：共配置 {len(servers)} 个服务，"
            f"已启用 {len(enabled)} 个，命令可执行 {len(ready)} 个"
        ),
    }


def _action_list_mcp_servers(params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    cfg_path = _resolve_config_path(params, context)
    servers, err = _load_servers(cfg_path)
    if err:
        return _result(False, error=err)

    include_disabled = bool(params.get("include_disabled", True))
    items: list[dict[str, Any]] = []
    for name, spec in servers.items():
        enabled = spec.get("enabled", True) is not False
        if not include_disabled and not enabled:
            continue
        cmd = str(spec.get("command") or "")
        resolved = _command_available(cmd)
        items.append(
            {
                "name": name,
                "enabled": enabled,
                "transport": str(spec.get("transport") or "stdio"),
                "command": cmd,
                "command_resolved": resolved,
                "command_available": resolved is not None,
                "args": spec.get("args") or [],
                "description": str(spec.get("description") or ""),
            }
        )
    return _result(
        True,
        output={
            "config_path": str(cfg_path),
            "count": len(items),
            "servers": items,
        },
    )


def _action_list_mcp_tools(params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    server_name = params.get("server_name")
    if not server_name:
        return _result(False, error="缺少必需参数: server_name")
    timeout = max(3.0, min(float(params.get("timeout_seconds", 20)), 120.0))

    cfg_path = _resolve_config_path(params, context)
    servers, err = _load_servers(cfg_path)
    if err:
        return _result(False, error=err)

    client, init_res, init_err = _open_and_initialize(str(server_name), servers, context, timeout)
    if init_err or client is None:
        return _result(False, error=init_err or "MCP 初始化失败")

    try:
        tools_res = client.request("tools/list", {}, timeout=timeout)
        tools = tools_res.get("tools") or []
        return _result(
            True,
            output={
                "server_name": str(server_name),
                "server_info": (init_res or {}).get("serverInfo", {}),
                "protocol_version": (init_res or {}).get("protocolVersion", MCP_PROTOCOL_VERSION),
                "tool_count": len(tools),
                "tools": tools,
            },
        )
    except Exception as exc:
        return _result(False, error=f"获取 MCP 工具列表失败 ({server_name}): {exc}")
    finally:
        client.close()


def _action_call_mcp_tool(params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    server_name = params.get("server_name")
    tool_name = params.get("tool_name")
    if not server_name:
        return _result(False, error="缺少必需参数: server_name")
    if not tool_name:
        return _result(False, error="缺少必需参数: tool_name")

    arguments = params.get("arguments")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        return _result(False, error="参数 arguments 必须为 JSON 对象。")

    timeout = max(3.0, min(float(params.get("timeout_seconds", 45)), 300.0))
    cfg_path = _resolve_config_path(params, context)
    servers, err = _load_servers(cfg_path)
    if err:
        return _result(False, error=err)

    client, init_res, init_err = _open_and_initialize(str(server_name), servers, context, timeout)
    if init_err or client is None:
        return _result(False, error=init_err or "MCP 初始化失败")

    try:
        call_res = client.request(
            "tools/call",
            {"name": str(tool_name), "arguments": arguments},
            timeout=timeout,
        )
        is_error = bool(call_res.get("isError", False))
        content = call_res.get("content") or []
        text_parts = [
            str(item.get("text", ""))
            for item in content
            if isinstance(item, dict) and item.get("type") == "text"
        ]
        return _result(
            not is_error,
            output={
                "server_name": str(server_name),
                "tool_name": str(tool_name),
                "server_info": (init_res or {}).get("serverInfo", {}),
                "is_error": is_error,
                "content": content,
                "text": "\n".join(text_parts),
                "structured_content": call_res.get("structuredContent"),
            },
            error=("\n".join(text_parts) or "MCP 工具返回 isError=true") if is_error else None,
        )
    except Exception as exc:
        return _result(False, error=f"调用 MCP 工具失败 ({server_name}.{tool_name}): {exc}")
    finally:
        client.close()


def execute(action: str, params: dict[str, Any] | None = None, context: dict[str, Any] | None = None) -> dict[str, Any]:
    params = params or {}
    ctx = context or {}

    if action == "list_mcp_servers":
        return _action_list_mcp_servers(params, ctx)
    if action == "list_mcp_tools":
        return _action_list_mcp_tools(params, ctx)
    if action == "call_mcp_tool":
        return _action_call_mcp_tool(params, ctx)

    return _result(False, error=f"mcp_bridge 不支持的动作: {action}")
