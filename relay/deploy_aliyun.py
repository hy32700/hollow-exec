"""Parameterized Aliyun ECS deployment script for HollowExec Cloud Relay (/opt/sites/hollow-relay).

STRICT PRIVACY & ECS RED-LINE GUARANTEES:
- NEVER hardcodes any real IP address, SSH password, or secret tokens (always passed via CLI/env).
- NEVER touches `/opt/xueban-ai`, NEVER stops/modifies `xueban` systemd service, NEVER uses port 8899,
  and NEVER alters root password or SSH configuration.
- Generates strong 32-byte random HOLLOW_AGENT_TOKEN and HOLLOW_VIEWER_TOKEN, writes `/opt/sites/hollow-relay/.env`
  with `chmod 600`, installs isolated venv + systemd `hollow-relay.service` on port 8766, verifies health & auth
  & `xueban` integrity, and writes gitignored local `relay.local.json` + dated user guide outside Git.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import paramiko

RELAY_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = RELAY_DIR.parent
REMOTE_BASE = "/opt/sites/hollow-relay"
SERVICE_NAME = "hollow-relay"
FORBIDDEN_PORTS = {22, 8899}


def _run_ssh(ssh: paramiko.SSHClient, cmd: str, *, check: bool = True, timeout: int = 180) -> tuple[int, str, str]:
    stdin, stdout, stderr = ssh.exec_command(cmd, timeout=timeout)
    out = stdout.read().decode("utf-8", errors="replace").strip()
    err = stderr.read().decode("utf-8", errors="replace").strip()
    rc = stdout.channel.recv_exit_status()
    if check and rc != 0:
        raise RuntimeError(f"Remote command failed (rc={rc}): {cmd}\nstdout: {out}\nstderr: {err}")
    return rc, out, err


def _build_systemd_unit(port: int) -> str:
    return f"""[Unit]
Description=HollowExec Cloud Relay & Mobile Diagnostics Workbench
After=network.target

[Service]
Type=simple
WorkingDirectory={REMOTE_BASE}
EnvironmentFile={REMOTE_BASE}/.env
ExecStart={REMOTE_BASE}/venv/bin/uvicorn server:app --host 0.0.0.0 --port {port} --workers 1
Restart=always
RestartSec=3
User=root

[Install]
WantedBy=multi-user.target
"""


def _read_existing_remote_tokens(ssh: paramiko.SSHClient) -> tuple[Optional[str], Optional[str]]:
    rc, out, _ = _run_ssh(ssh, f"test -f {REMOTE_BASE}/.env && cat {REMOTE_BASE}/.env || true", check=False)
    if rc != 0 or not out:
        return None, None
    agent_tok = None
    viewer_tok = None
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("HOLLOW_AGENT_TOKEN="):
            agent_tok = line.split("=", 1)[1].strip().strip('"').strip("'")
        elif line.startswith("HOLLOW_VIEWER_TOKEN="):
            viewer_tok = line.split("=", 1)[1].strip().strip('"').strip("'")
    return agent_tok or None, viewer_tok or None


def deploy(
    *,
    host: str,
    user: str,
    password: str,
    ssh_port: int = 22,
    relay_port: int = 8766,
    rotate_tokens: bool = False,
    security_group_id: str = "",
    dated_guide_path: Optional[Path] = None,
    local_config_path: Optional[Path] = None,
) -> dict[str, Any]:
    if not host:
        raise ValueError("Missing --host / HOLLOW_ECS_HOST.")
    if not password:
        raise ValueError("Missing --password / HOLLOW_ECS_PASSWORD.")
    if relay_port in FORBIDDEN_PORTS:
        raise ValueError(f"Refusing to deploy on reserved/forbidden port {relay_port}!")

    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    ssh.connect(hostname=host, port=ssh_port, username=user, password=password, timeout=20)

    try:
        # 0. Pre-flight red-line check: confirm xueban is active before we touch anything
        _, xueban_before, _ = _run_ssh(ssh, "systemctl is-active xueban || true", check=False)

        # 1. Prepare /opt/sites/hollow-relay directory cleanly
        _run_ssh(ssh, f"mkdir -p {REMOTE_BASE}/mobile_ui")

        # 2. Upload relay source files via SFTP (zero secrets in source files)
        sftp = ssh.open_sftp()
        try:
            uploads = [
                (RELAY_DIR / "server.py", f"{REMOTE_BASE}/server.py"),
                (RELAY_DIR / "requirements.txt", f"{REMOTE_BASE}/requirements.txt"),
                (RELAY_DIR / "mobile_ui" / "index.html", f"{REMOTE_BASE}/mobile_ui/index.html"),
            ]
            for local_f, remote_f in uploads:
                if not local_f.exists():
                    raise FileNotFoundError(f"Missing local relay file: {local_f}")
                sftp.put(str(local_f), remote_f)

            # 3. Generate or reuse strong 32-byte tokens and write .env with chmod 600
            agent_token: Optional[str] = None
            viewer_token: Optional[str] = None
            if not rotate_tokens:
                agent_token, viewer_token = _read_existing_remote_tokens(ssh)
            if not agent_token:
                agent_token = secrets.token_urlsafe(32)
            if not viewer_token:
                viewer_token = secrets.token_urlsafe(32)

            env_content = (
                f"HOLLOW_RELAY_HOST=0.0.0.0\n"
                f"HOLLOW_RELAY_PORT={relay_port}\n"
                f"HOLLOW_AGENT_TOKEN={agent_token}\n"
                f"HOLLOW_VIEWER_TOKEN={viewer_token}\n"
            )
            with sftp.open(f"{REMOTE_BASE}/.env", "w") as rf:
                rf.write(env_content)
            sftp.chmod(f"{REMOTE_BASE}/.env", 0o600)

            # 4. Write systemd service unit
            unit_content = _build_systemd_unit(relay_port)
            with sftp.open(f"/etc/systemd/system/{SERVICE_NAME}.service", "w") as uf:
                uf.write(unit_content)
            sftp.chmod(f"/etc/systemd/system/{SERVICE_NAME}.service", 0o644)
        finally:
            sftp.close()

        # 5. Create isolated Python venv if missing & install ultra-lean dependencies
        _run_ssh(
            ssh,
            (
                f"if [ ! -x {REMOTE_BASE}/venv/bin/uvicorn ]; then "
                f"python3 -m venv {REMOTE_BASE}/venv || (apt-get update -y && apt-get install -y python3-venv && python3 -m venv {REMOTE_BASE}/venv); "
                f"{REMOTE_BASE}/venv/bin/pip install --no-cache-dir -U pip && "
                f"{REMOTE_BASE}/venv/bin/pip install --no-cache-dir -r {REMOTE_BASE}/requirements.txt; "
                f"fi"
            ),
            timeout=300,
        )

        # 6. Reload systemd & restart hollow-relay (NEVER touch xueban!)
        _run_ssh(ssh, f"systemctl daemon-reload && systemctl enable {SERVICE_NAME} && systemctl restart {SERVICE_NAME}")
        _run_ssh(ssh, "sleep 2")

        # 7. Post-deploy verification suite
        _, hollow_active, _ = _run_ssh(ssh, f"systemctl is-active {SERVICE_NAME}", check=False)
        _, xueban_after, _ = _run_ssh(ssh, "systemctl is-active xueban || true", check=False)
        _, root_code, _ = _run_ssh(
            ssh, f"curl -s -o /dev/null -w '%{{http_code}}' http://127.0.0.1:{relay_port}/", check=False
        )
        _, unauth_status_code, _ = _run_ssh(
            ssh, f"curl -s -o /dev/null -w '%{{http_code}}' http://127.0.0.1:{relay_port}/api/status", check=False
        )
        _, auth_status_code, _ = _run_ssh(
            ssh,
            f"curl -s -o /dev/null -w '%{{http_code}}' -H 'Authorization: Bearer {viewer_token}' http://127.0.0.1:{relay_port}/api/status",
            check=False,
        )
        _, env_perm, _ = _run_ssh(ssh, f"stat -c '%a' {REMOTE_BASE}/.env", check=False)
        _, listening, _ = _run_ssh(ssh, "ss -lntp | grep -E ':(8766|8899)\\b' || true", check=False)
        _, mem_summary, _ = _run_ssh(ssh, "free -m | head -n 2", check=False)
        _, rss_kb, _ = _run_ssh(
            ssh,
            f"PID=$(systemctl show -p MainPID --value {SERVICE_NAME}); [ -n \"$PID\" ] && [ \"$PID\" != \"0\" ] && ps -o rss= -p \"$PID\" || echo 0",
            check=False,
        )

        # 8. Write local gitignored relay.local.json
        local_cfg_target = local_config_path or (PROJECT_ROOT / "relay.local.json")
        relay_url = f"http://{host}:{relay_port}"
        ws_agent_url = f"ws://{host}:{relay_port}/ws/agent"
        local_cfg_data = {
            "relay_url": relay_url,
            "ws_agent_url": ws_agent_url,
            "agent_token": agent_token,
            "viewer_token": viewer_token,
            "deployed_at": datetime.now().isoformat(timespec="seconds"),
        }
        local_cfg_target.write_text(json.dumps(local_cfg_data, ensure_ascii=False, indent=2), encoding="utf-8")

        # 9. Write dated user phone monitoring guide OUTSIDE Git repo
        if dated_guide_path is not None:
            dated_guide_path.parent.mkdir(parents=True, exist_ok=True)
            sg_line = f"安全组 `{security_group_id}`" if security_group_id else "ECS 安全组"
            guide_text = (
                "============================================================\n"
                "HollowExec v0.2 手机实时监控与审批台连接信息（请勿提交至 Git）\n"
                "============================================================\n\n"
                f"1. 手机浏览器访问地址：\n   {relay_url}\n\n"
                f"2. 手机监控登录口令 (viewer_token)：\n   {viewer_token}\n\n"
                f"3. 笔记本本地反向隧道配置文件（已在 .gitignore 屏蔽）：\n   {local_cfg_target}\n\n"
                "4. 【必做一步】阿里云控制台放行端口：\n"
                f"   登录阿里云 ECS 控制台 -> 实例安全组 -> {sg_line} -> 入方向 -> 手动添加规则：\n"
                f"   - 策略：允许\n"
                f"   - 优先级：1\n"
                f"   - 协议类型：自定义 TCP\n"
                f"   - 目的端口范围：{relay_port}/{relay_port}\n"
                f"   - 授权对象：0.0.0.0/0（或仅限你的手机/校园网出口 IP）\n\n"
                "5. 本机启动方式：\n"
                "   启动 HollowExec 本地后端后，后台将自动通过 relay.local.json 连接云服务器；\n"
                "   本地电脑浏览器可全部关闭以保持桌面 100% 零遮挡，也可访问 http://127.0.0.1:8765/mobile 本地调试。\n\n"
                "6. 服务器安全红线自检结果：\n"
                f"   - hollow-relay 状态：{hollow_active}\n"
                f"   - xueban（学伴 AI，端口 8899）状态：{xueban_after}（未触碰 /opt/xueban-ai）\n"
                f"   - 本机 HTTP 首页检测：{root_code}\n"
                f"   - 未鉴权 /api/status 拦截：{unauth_status_code}\n"
                f"   - 鉴权后 /api/status 放行：{auth_status_code}\n"
                f"   - .env 文件权限：{env_perm}\n"
            )
            dated_guide_path.write_text(guide_text, encoding="utf-8")

        return {
            "ok": (
                hollow_active == "active"
                and root_code == "200"
                and unauth_status_code == "401"
                and auth_status_code == "200"
                and (xueban_before != "active" or xueban_after == "active")
            ),
            "relay_url": relay_url,
            "hollow_relay_active": hollow_active,
            "xueban_before": xueban_before,
            "xueban_after": xueban_after,
            "http_root_code": root_code,
            "unauth_api_status_code": unauth_status_code,
            "auth_api_status_code": auth_status_code,
            "env_mode": env_perm,
            "rss_mb": round(int(rss_kb.strip() or "0") / 1024.0, 1),
            "listening": listening,
            "memory_summary": mem_summary,
            "local_config_path": str(local_cfg_target),
            "dated_guide_path": str(dated_guide_path) if dated_guide_path else "",
        }
    finally:
        ssh.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Deploy HollowExec Cloud Relay to Aliyun ECS (zero hardcoded secrets)")
    parser.add_argument("--host", default=os.environ.get("HOLLOW_ECS_HOST", ""), help="ECS public IP or hostname")
    parser.add_argument("--user", default=os.environ.get("HOLLOW_ECS_USER", "root"), help="SSH username")
    parser.add_argument("--password", default=os.environ.get("HOLLOW_ECS_PASSWORD", ""), help="SSH password")
    parser.add_argument("--ssh-port", type=int, default=22)
    parser.add_argument("--relay-port", type=int, default=8766)
    parser.add_argument("--rotate-tokens", action="store_true", help="Force regenerate agent & viewer tokens")
    parser.add_argument("--security-group", default=os.environ.get("HOLLOW_ECS_SG", ""), help="Aliyun SG ID for guide")
    parser.add_argument("--dated-guide", default="", help="Optional path outside Git to write phone connection guide")
    args = parser.parse_args()

    guide_path = Path(args.dated_guide).resolve() if args.dated_guide else None
    result = deploy(
        host=args.host,
        user=args.user,
        password=args.password,
        ssh_port=args.ssh_port,
        relay_port=args.relay_port,
        rotate_tokens=args.rotate_tokens,
        security_group_id=args.security_group,
        dated_guide_path=guide_path,
    )
    # Redact nothing here because result intentionally omits raw tokens & password
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
