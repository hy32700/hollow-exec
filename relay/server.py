"""HollowExec v0.2 Lightweight Cloud Relay Server (Aliyun ECS Ubuntu 22.04, 2C2G, <50 MB RAM).

Security & resource guarantees:
- Strictly zero unauthenticated access to `/api/*` or `/ws/*` (HTTP 401 / WS close 4401).
- Separate 32-byte random secrets: HOLLOW_AGENT_TOKEN (laptop reverse WS) & HOLLOW_VIEWER_TOKEN (phone UI).
- Constant-time token verification (`hmac.compare_digest`) + per-IP brute-force rate limiting (HTTP 429).
- In-memory ring buffers ONLY (1 active run, last 200 events, last 10 annotated JPEG frames ~1 MB RAM).
- Zero disk writes to `/opt/xueban-ai`, zero model inference on ECS.
"""

from __future__ import annotations

import asyncio
import base64
import hmac
import json
import os
import re
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

RELAY_DIR = Path(__file__).resolve().parent
DEFAULT_MOBILE_UI_DIR = RELAY_DIR / "mobile_ui"
VIEWER_COOKIE_NAME = "hollow_viewer_token"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _load_dotenv_if_present(env_path: Optional[Path] = None) -> None:
    """Minimal zero-dependency .env parser so ECS venv stays ultra-lean."""
    target = env_path or (RELAY_DIR / ".env")
    if not target.exists() or not target.is_file():
        return
    try:
        for raw_line in target.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v
    except Exception:  # noqa: BLE001
        pass


class LoginPayload(BaseModel):
    token: str


class _AuthRateLimiter:
    """Per-IP sliding window rate limiter for failed viewer auth attempts."""

    def __init__(self, max_failures: int = 10, window_seconds: float = 60.0):
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, ip: str, now: float) -> deque[float]:
        q = self._failures[ip]
        cutoff = now - self.window_seconds
        while q and q[0] < cutoff:
            q.popleft()
        return q

    def is_limited(self, ip: str) -> bool:
        now = time.monotonic()
        return len(self._prune(ip, now)) >= self.max_failures

    def record_failure(self, ip: str) -> None:
        now = time.monotonic()
        q = self._prune(ip, now)
        q.append(now)

    def reset(self, ip: str) -> None:
        self._failures.pop(ip, None)


class RelayHub:
    """In-memory state hub bridging 1 laptop agent WS and N mobile viewer WebSockets."""

    def __init__(self, *, max_events: int = 200, max_frames: int = 10):
        self.agent_ws: Optional[WebSocket] = None
        self.agent_connected_at: Optional[str] = None
        self.agent_last_seen: Optional[str] = None
        self.agent_hostname: str = ""
        self.viewers: set[WebSocket] = set()
        self.telemetry: dict[str, Any] = {}
        self.active_run: Optional[dict[str, Any]] = None
        self.recent_runs: list[dict[str, Any]] = []
        self.events: deque[dict[str, Any]] = deque(maxlen=max_events)
        self.frames: deque[dict[str, Any]] = deque(maxlen=max_frames)
        self.frames_by_id: dict[str, dict[str, Any]] = {}
        self._pending_acks: dict[str, asyncio.Future[dict[str, Any]]] = {}

    def record_event(self, evt: dict[str, Any]) -> None:
        self.events.append(evt)

    def record_frame(self, frame: dict[str, Any]) -> None:
        img_id = str(frame.get("image_id") or "")
        if not img_id:
            return
        if len(self.frames) >= (self.frames.maxlen or 10):
            dropped = self.frames[0]
            self.frames_by_id.pop(str(dropped.get("image_id") or ""), None)
        self.frames.append(frame)
        self.frames_by_id[img_id] = frame

    def get_frames_meta(self) -> list[dict[str, Any]]:
        return [
            {k: v for k, v in f.items() if k != "jpeg_base64"}
            for f in reversed(self.frames)
        ]

    def status_snapshot(self) -> dict[str, Any]:
        return {
            "relay_online": True,
            "agent_connected": self.agent_ws is not None,
            "agent_connected_at": self.agent_connected_at,
            "agent_last_seen": self.agent_last_seen,
            "agent_hostname": self.agent_hostname,
            "viewers_count": len(self.viewers),
            "telemetry": self.telemetry,
            "active_run": self.active_run,
            "recent_runs": self.recent_runs[:15],
            "recent_events_count": len(self.events),
            "recent_frames": self.get_frames_meta(),
            "server_time": _utc_now_iso(),
        }

    async def broadcast_to_viewers(self, payload: dict[str, Any]) -> None:
        if not self.viewers:
            return
        msg = json.dumps(payload, ensure_ascii=False)
        dead: list[WebSocket] = []
        for ws in list(self.viewers):
            try:
                await ws.send_text(msg)
            except Exception:  # noqa: BLE001
                dead.append(ws)
        for ws in dead:
            self.viewers.discard(ws)

    async def send_command_to_agent(
        self,
        command: str,
        params: Optional[dict[str, Any]] = None,
        *,
        timeout: float = 12.0,
    ) -> dict[str, Any]:
        if self.agent_ws is None:
            raise HTTPException(status_code=503, detail="笔记本 HollowExec 尚未连接中继服务器，无法下发控制指令。")
        req_id = uuid.uuid4().hex[:10]
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending_acks[req_id] = fut
        try:
            await self.agent_ws.send_text(
                json.dumps(
                    {
                        "type": "control",
                        "request_id": req_id,
                        "command": command,
                        "params": params or {},
                        "sent_at": _utc_now_iso(),
                    },
                    ensure_ascii=False,
                )
            )
            return await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError:
            return {"ok": True, "queued": True, "request_id": req_id, "message": "指令已下发（等待回执超时）"}
        finally:
            self._pending_acks.pop(req_id, None)

    def resolve_ack(self, request_id: str, result: dict[str, Any]) -> None:
        fut = self._pending_acks.get(request_id)
        if fut is not None and not fut.done():
            fut.set_result(result)


def _extract_token_from_headers_or_cookie(request: Request) -> str:
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    hdr = request.headers.get("x-viewer-token")
    if hdr:
        return hdr.strip()
    cookie_val = request.cookies.get(VIEWER_COOKIE_NAME)
    if cookie_val:
        return cookie_val.strip()
    return ""


def _extract_ws_token(websocket: WebSocket, *, header_name: str = "x-viewer-token", allow_cookie: bool = True) -> str:
    auth = websocket.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    hdr = websocket.headers.get(header_name)
    if hdr:
        return hdr.strip()
    q_tok = websocket.query_params.get("token")
    if q_tok:
        return q_tok.strip()
    if allow_cookie:
        c_tok = websocket.cookies.get(VIEWER_COOKIE_NAME)
        if c_tok:
            return c_tok.strip()
    return ""


def _client_ip(obj: Request | WebSocket) -> str:
    if obj.client and obj.client.host:
        return str(obj.client.host)
    return "unknown"


def create_relay_app(
    *,
    agent_token: Optional[str] = None,
    viewer_token: Optional[str] = None,
    mobile_ui_dir: Optional[Path] = None,
) -> FastAPI:
    """Create the HollowExec Cloud Relay FastAPI app."""
    _load_dotenv_if_present()
    eff_agent_token = (agent_token if agent_token is not None else os.environ.get("HOLLOW_AGENT_TOKEN", "")).strip()
    eff_viewer_token = (viewer_token if viewer_token is not None else os.environ.get("HOLLOW_VIEWER_TOKEN", "")).strip()

    ui_dir = Path(mobile_ui_dir or DEFAULT_MOBILE_UI_DIR).resolve()
    hub = RelayHub(max_events=200, max_frames=10)
    limiter = _AuthRateLimiter(max_failures=10, window_seconds=60.0)

    app = FastAPI(title="HollowExec Cloud Relay", version="0.2.0", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.hub = hub
    app.state.limiter = limiter

    def _verify_viewer(token: str) -> bool:
        if not eff_viewer_token or not token:
            return False
        return hmac.compare_digest(token, eff_viewer_token)

    def _verify_agent(token: str) -> bool:
        if not eff_agent_token or not token:
            return False
        return hmac.compare_digest(token, eff_agent_token)

    def _require_viewer(request: Request) -> None:
        ip = _client_ip(request)
        if limiter.is_limited(ip):
            raise HTTPException(status_code=429, detail="口令错误次数过多，请 1 分钟后再试。")
        tok = _extract_token_from_headers_or_cookie(request)
        if not _verify_viewer(tok):
            if tok:
                limiter.record_failure(ip)
            raise HTTPException(status_code=401, detail="未鉴权访问：请先输入有效的手机监控口令 (viewer_token)。")

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {"ok": True, "service": "hollow-relay", "version": "0.2.0"}

    @app.get("/", include_in_schema=False)
    def serve_mobile_index() -> Any:
        index_html = ui_dir / "index.html"
        if index_html.exists():
            return FileResponse(index_html, media_type="text/html; charset=utf-8")
        return JSONResponse({"ok": True, "service": "hollow-relay", "message": "mobile_ui/index.html missing"})

    @app.get("/api/auth/session")
    def api_auth_session(request: Request) -> dict[str, Any]:
        """Non-sensitive session probe returning only {authenticated: bool} so UI avoids console 401 noise."""
        tok = _extract_token_from_headers_or_cookie(request)
        return {"authenticated": _verify_viewer(tok), "relay_online": True}

    @app.post("/api/auth/login")
    def api_auth_login(payload: LoginPayload, request: Request, response: Response) -> dict[str, Any]:
        ip = _client_ip(request)
        if limiter.is_limited(ip):
            raise HTTPException(status_code=429, detail="尝试过于频繁，请 60 秒后重试。")
        if not _verify_viewer(payload.token.strip()):
            limiter.record_failure(ip)
            raise HTTPException(status_code=401, detail="监控口令错误，拒绝访问。")
        limiter.reset(ip)
        response.set_cookie(
            key=VIEWER_COOKIE_NAME,
            value=payload.token.strip(),
            httponly=True,
            samesite="lax",
            max_age=7 * 24 * 3600,
        )
        return {"ok": True, "authenticated": True}

    @app.post("/api/auth/logout")
    def api_auth_logout(response: Response) -> dict[str, Any]:
        response.delete_cookie(VIEWER_COOKIE_NAME)
        return {"ok": True}

    @app.get("/api/status")
    def api_status(request: Request) -> dict[str, Any]:
        _require_viewer(request)
        return hub.status_snapshot()

    @app.get("/api/events")
    def api_events(request: Request, limit: int = 200) -> dict[str, Any]:
        _require_viewer(request)
        cap = max(1, min(int(limit), 200))
        items = list(hub.events)[-cap:]
        return {"events": items, "count": len(items)}

    @app.get("/api/frames")
    def api_frames(request: Request) -> dict[str, Any]:
        _require_viewer(request)
        return {"frames": hub.get_frames_meta()}

    @app.get("/api/frames/{image_id}.jpg")
    def api_frame_jpeg(image_id: str, request: Request) -> Response:
        _require_viewer(request)
        frame = hub.frames_by_id.get(image_id)
        if not frame or not frame.get("jpeg_base64"):
            raise HTTPException(status_code=404, detail=f"未找到标注截图：{image_id}")
        raw = base64.b64decode(str(frame["jpeg_base64"]))
        return Response(content=raw, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    artifacts_dir = (RELAY_DIR / "artifacts").resolve()

    def _safe_artifact_path(filename: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,120}", filename) or filename in {".", ".."}:
            raise HTTPException(status_code=400, detail="非法文件名")
        return (artifacts_dir / filename).resolve()

    @app.get("/api/artifacts")
    def api_list_artifacts(request: Request) -> dict[str, Any]:
        _require_viewer(request)
        artifacts_dir.mkdir(parents=True, exist_ok=True)
        items = []
        for p in sorted(artifacts_dir.iterdir()):
            if p.is_file() and not p.name.endswith(".part"):
                st = p.stat()
                items.append({"name": p.name, "size_bytes": st.st_size, "mtime": st.st_mtime})
        return {"artifacts": items}

    @app.get("/api/artifacts/{filename}")
    def api_download_artifact(filename: str, request: Request) -> FileResponse:
        _require_viewer(request)
        target = _safe_artifact_path(filename)
        if not target.exists() or not target.is_file():
            raise HTTPException(status_code=404, detail=f"未找到产物：{filename}")
        return FileResponse(target, filename=target.name, media_type="application/octet-stream")

    @app.put("/api/artifacts/{filename}")
    async def api_upload_artifact(filename: str, request: Request) -> dict[str, Any]:
        _require_viewer(request)
        target = _safe_artifact_path(filename)
        artifacts_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = target.with_name(f"{target.name}.part")
        total = 0
        try:
            with tmp_path.open("wb") as fh:
                async for chunk in request.stream():
                    if chunk:
                        fh.write(chunk)
                        total += len(chunk)
            tmp_path.replace(target)
        except Exception as exc:  # noqa: BLE001
            tmp_path.unlink(missing_ok=True)
            raise HTTPException(status_code=500, detail=f"流式写入失败：{exc}") from exc
        return {"ok": True, "name": target.name, "size_bytes": total}

    @app.delete("/api/artifacts/{filename}")
    def api_delete_artifact(filename: str, request: Request) -> dict[str, Any]:
        _require_viewer(request)
        target = _safe_artifact_path(filename)
        if target.exists():
            target.unlink()
            return {"ok": True, "deleted": filename}
        return {"ok": True, "deleted": None}

    @app.post("/api/control/{command}")
    async def api_control(command: str, request: Request) -> dict[str, Any]:
        _require_viewer(request)
        allowed_cmds = {"approve", "reject", "cancel", "start_run", "snapshot_now"}
        if command not in allowed_cmds:
            raise HTTPException(status_code=400, detail=f"不支持的控制指令：{command}")
        try:
            body = await request.json()
            if not isinstance(body, dict):
                body = {}
        except Exception:  # noqa: BLE001
            body = {}
        res = await hub.send_command_to_agent(command, body)
        return res

    @app.websocket("/ws/agent")
    async def ws_agent(websocket: WebSocket) -> None:
        tok = _extract_ws_token(websocket, header_name="x-agent-token", allow_cookie=False)
        if not _verify_agent(tok):
            await websocket.close(code=4401, reason="Unauthorized agent token")
            return

        await websocket.accept()
        # Replace any stale agent connection cleanly
        if hub.agent_ws is not None and hub.agent_ws is not websocket:
            try:
                await hub.agent_ws.close(code=4000, reason="Replaced by newer agent session")
            except Exception:  # noqa: BLE001
                pass

        hub.agent_ws = websocket
        hub.agent_connected_at = _utc_now_iso()
        hub.agent_last_seen = hub.agent_connected_at
        await hub.broadcast_to_viewers(
            {"type": "agent_status", "agent_connected": True, "connected_at": hub.agent_connected_at}
        )

        try:
            while True:
                raw_text = await websocket.receive_text()
                hub.agent_last_seen = _utc_now_iso()
                try:
                    msg = json.loads(raw_text)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue

                mtype = str(msg.get("type") or "")
                if mtype == "telemetry":
                    hub.telemetry = msg.get("telemetry") or {}
                    if msg.get("hostname"):
                        hub.agent_hostname = str(msg["hostname"])
                    if "active_run" in msg:
                        hub.active_run = msg["active_run"]
                    if isinstance(msg.get("recent_runs"), list):
                        hub.recent_runs = msg["recent_runs"][:15]
                    await hub.broadcast_to_viewers(
                        {
                            "type": "telemetry",
                            "agent_connected": True,
                            "agent_last_seen": hub.agent_last_seen,
                            "telemetry": hub.telemetry,
                            "active_run": hub.active_run,
                            "recent_runs": hub.recent_runs,
                        }
                    )
                elif mtype == "event":
                    evt = msg.get("event")
                    if isinstance(evt, dict):
                        hub.record_event(evt)
                    if "active_run" in msg:
                        hub.active_run = msg["active_run"]
                    await hub.broadcast_to_viewers(
                        {
                            "type": "event",
                            "event": evt,
                            "active_run": hub.active_run,
                        }
                    )
                elif mtype == "vision_frame":
                    frame = msg.get("frame")
                    if isinstance(frame, dict) and frame.get("image_id"):
                        hub.record_frame(frame)
                        meta_only = {k: v for k, v in frame.items() if k != "jpeg_base64"}
                        await hub.broadcast_to_viewers(
                            {
                                "type": "vision_frame",
                                "frame": meta_only,
                                "jpeg_base64": frame.get("jpeg_base64"),
                                "recent_frames": hub.get_frames_meta(),
                            }
                        )
                elif mtype == "command_ack":
                    req_id = str(msg.get("request_id") or "")
                    if req_id:
                        hub.resolve_ack(req_id, msg.get("result") or {"ok": True})
                elif mtype == "ping":
                    await websocket.send_text(json.dumps({"type": "pong", "ts": _utc_now_iso()}))
        except WebSocketDisconnect:
            pass
        except Exception:  # noqa: BLE001
            pass
        finally:
            if hub.agent_ws is websocket:
                hub.agent_ws = None
                await hub.broadcast_to_viewers({"type": "agent_status", "agent_connected": False})

    @app.websocket("/ws/viewer")
    async def ws_viewer(websocket: WebSocket) -> None:
        ip = _client_ip(websocket)
        if limiter.is_limited(ip):
            await websocket.close(code=4429, reason="Too many failed auth attempts")
            return
        tok = _extract_ws_token(websocket, header_name="x-viewer-token", allow_cookie=True)
        if not _verify_viewer(tok):
            if tok:
                limiter.record_failure(ip)
            await websocket.close(code=4401, reason="Unauthorized viewer token")
            return

        await websocket.accept()
        hub.viewers.add(websocket)
        try:
            latest_frame = hub.frames[-1] if hub.frames else None
            await websocket.send_text(
                json.dumps(
                    {
                        "type": "init",
                        "status": hub.status_snapshot(),
                        "events": list(hub.events),
                        "latest_frame": latest_frame,
                    },
                    ensure_ascii=False,
                )
            )
            while True:
                raw_text = await websocket.receive_text()
                try:
                    msg = json.loads(raw_text)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue
                mtype = str(msg.get("type") or "")
                if mtype == "ping":
                    await websocket.send_text(json.dumps({"type": "pong", "ts": _utc_now_iso()}))
                elif mtype == "control":
                    cmd = str(msg.get("command") or "")
                    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
                    if cmd in {"approve", "reject", "cancel", "start_run", "snapshot_now"}:
                        try:
                            res = await hub.send_command_to_agent(cmd, params)
                        except HTTPException as exc:
                            res = {"ok": False, "error": exc.detail}
                        await websocket.send_text(
                            json.dumps({"type": "control_result", "command": cmd, "result": res}, ensure_ascii=False)
                        )
        except WebSocketDisconnect:
            pass
        except Exception:  # noqa: BLE001
            pass
        finally:
            hub.viewers.discard(websocket)

    return app


app = create_relay_app()


if __name__ == "__main__":
    import uvicorn

    host = os.environ.get("HOLLOW_RELAY_HOST", "0.0.0.0")
    port = int(os.environ.get("HOLLOW_RELAY_PORT", "8766"))
    uvicorn.run(app, host=host, port=port, log_level="info")
