"""dedicated_browser brick adapter: dual-mode CDP + Playwright (system Edge/Chrome) with zero C: bloat."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

DEFAULT_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_CDP_URL = "http://127.0.0.1:9222"
USER_AGENT = "HollowExec-DedicatedBrowser/1.0 (Windows NT 10.0; Win64; x64)"


def _result(
    ok: bool,
    output: Any = None,
    artifacts: list[str] | None = None,
    error: str | None = None,
    driver_used: str = "cdp",
) -> dict[str, Any]:
    return {
        "ok": ok,
        "output": output,
        "artifacts": artifacts or [],
        "error": error,
        "driver_used": driver_used,
    }


def _resolve_dirs(context: dict[str, Any] | None) -> tuple[Path, Path, Path]:
    ctx = context or {}
    workspace_dir = Path(ctx.get("workspace_dir") or (DEFAULT_PROJECT_ROOT / "workspace")).resolve()
    runtime_dir = Path(ctx.get("runtime_dir") or (DEFAULT_PROJECT_ROOT / "runtime")).resolve()
    outputs_dir = Path(ctx.get("outputs_dir") or (workspace_dir / "outputs")).resolve()
    pw_dir = runtime_dir / "playwright"
    tmp_dir = runtime_dir / "cache" / "tmp"
    for d in (workspace_dir, outputs_dir, pw_dir, tmp_dir):
        d.mkdir(parents=True, exist_ok=True)
    # Enforce zero C: drive browser storage
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(pw_dir)
    return workspace_dir, runtime_dir, outputs_dir


def _is_within(target: Path, parent: Path) -> bool:
    try:
        target.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _discover_system_browser() -> tuple[str | None, str | None]:
    """Find pre-installed Edge or Chrome via env dirs / PATH (zero extra browser download)."""
    env_roots = [
        os.environ.get("ProgramFiles(x86)"),
        os.environ.get("ProgramFiles"),
        os.environ.get("LOCALAPPDATA"),
    ]
    candidates: list[tuple[str, Path]] = []
    for root in env_roots:
        if not root:
            continue
        base = Path(root)
        candidates.append(("edge", base / "Microsoft" / "Edge" / "Application" / "msedge.exe"))
        candidates.append(("chrome", base / "Google" / "Chrome" / "Application" / "chrome.exe"))

    for label, path in candidates:
        if path.exists() and path.is_file():
            return label, str(path)

    for label, exe in (("edge", "msedge"), ("chrome", "chrome"), ("chrome", "google-chrome")):
        found = shutil.which(exe)
        if found:
            return label, found
    return None, None


def _probe_cdp(cdp_url: str, timeout: float = 1.5) -> dict[str, Any] | None:
    url = cdp_url.rstrip("/") + "/json/version"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status == 200:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None
    return None


def _get_cdp_url(params: dict[str, Any], context: dict[str, Any]) -> str:
    return str(
        params.get("cdp_url")
        or context.get("cdp_url")
        or os.environ.get("HOLLOW_EXEC_CDP_URL")
        or DEFAULT_CDP_URL
    ).strip()


def _validate_url(url: str, workspace_dir: Path) -> tuple[bool, str | None]:
    if not url or not isinstance(url, str):
        return False, "缺少必需参数: url"
    parsed = urllib.parse.urlparse(url.strip())
    scheme = parsed.scheme.lower()
    if scheme in ("http", "https"):
        if not parsed.netloc:
            return False, f"无效的网页 URL: {url}"
        return True, None
    if scheme == "file":
        # Allow file:// only within workspace_dir (useful for offline HTML extraction / unit tests)
        raw_path = urllib.request.url2pathname(parsed.path)
        target = Path(raw_path).resolve()
        if not _is_within(target, workspace_dir):
            return False, f"安全限制：仅允许访问 workspace_dir 内部的 file:// 页面（请求：{target}）。"
        if not target.exists():
            return False, f"本地 HTML 文件不存在: {target}"
        return True, None
    return False, f"不支持的 URL 协议 '{scheme}'（仅支持 http/https 或工作区内 file://）。"


class _CleanHTMLParser(HTMLParser):
    """Zero-dependency HTML extractor for title, clean text, links, and tables."""

    _SKIP_TAGS = {"script", "style", "noscript", "svg", "template"}
    _BLOCK_TAGS = {"p", "div", "section", "article", "li", "tr", "br", "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self, base_url: str) -> None:
        super().__init__()
        self.base_url = base_url
        self._skip_depth = 0
        self._in_title = False
        self._in_a = False
        self._current_href = ""
        self._current_link_text: list[str] = []
        self._in_table = False
        self._in_row = False
        self._in_cell = False
        self._current_table: list[list[str]] = []
        self._current_row: list[str] = []
        self._current_cell: list[str] = []

        self.title_parts: list[str] = []
        self.text_parts: list[str] = []
        self.links: list[dict[str, str]] = []
        self.tables: list[list[list[str]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        attr_map = dict(attrs)
        if t == "title":
            self._in_title = True
        elif t == "a":
            href = (attr_map.get("href") or "").strip()
            if href and not href.lower().startswith(("javascript:", "#")):
                self._in_a = True
                self._current_href = urllib.parse.urljoin(self.base_url, href)
                self._current_link_text = []
        elif t == "table":
            self._in_table = True
            self._current_table = []
        elif t == "tr" and self._in_table:
            self._in_row = True
            self._current_row = []
        elif t in ("td", "th") and self._in_row:
            self._in_cell = True
            self._current_cell = []
        if t in self._BLOCK_TAGS:
            self.text_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self._in_title = False
        elif t == "a" and self._in_a:
            link_text = " ".join("".join(self._current_link_text).split())
            if self._current_href:
                self.links.append({"text": link_text or self._current_href, "href": self._current_href})
            self._in_a = False
            self._current_href = ""
            self._current_link_text = []
        elif t in ("td", "th") and self._in_cell:
            self._current_row.append(" ".join("".join(self._current_cell).split()))
            self._in_cell = False
            self._current_cell = []
        elif t == "tr" and self._in_row:
            if any(cell for cell in self._current_row):
                self._current_table.append(self._current_row)
            self._in_row = False
            self._current_row = []
        elif t == "table" and self._in_table:
            if self._current_table:
                self.tables.append(self._current_table)
            self._in_table = False
            self._current_table = []
        if t in self._BLOCK_TAGS:
            self.text_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title:
            self.title_parts.append(data)
            return
        if self._in_a:
            self._current_link_text.append(data)
        if self._in_cell:
            self._current_cell.append(data)
        self.text_parts.append(data)

    def finalize(self) -> tuple[str, str, list[dict[str, str]], list[list[list[str]]]]:
        title = " ".join("".join(self.title_parts).split())
        raw_text = "".join(self.text_parts)
        lines = [" ".join(line.split()) for line in raw_text.splitlines()]
        clean_text = "\n".join(line for line in lines if line)
        # Deduplicate links preserving order
        seen: set[str] = set()
        dedup_links: list[dict[str, str]] = []
        for item in self.links:
            if item["href"] not in seen:
                seen.add(item["href"])
                dedup_links.append(item)
        return title, clean_text, dedup_links[:200], self.tables[:30]


def _extract_from_html(html: str, base_url: str) -> tuple[str, str, list[dict[str, str]], list[list[list[str]]]]:
    parser = _CleanHTMLParser(base_url)
    parser.feed(html)
    parser.close()
    return parser.finalize()


def _truncate(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    return text[:max_chars] + f"\n... [truncated {len(text) - max_chars} chars]", True


def _fetch_html_http(url: str, timeout: int) -> tuple[str, str]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() == "file":
        path = Path(urllib.request.url2pathname(parsed.path)).resolve()
        return url, path.read_text(encoding="utf-8", errors="replace")

    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        final_url = resp.geturl()
        raw = resp.read()
        charset = resp.headers.get_content_charset() or "utf-8"
        try:
            html = raw.decode(charset, errors="replace")
        except LookupError:
            html = raw.decode("utf-8", errors="replace")
        return final_url, html


def _open_playwright_page(
    cdp_url: str,
    headless: bool,
    runtime_dir: Path,
):
    """Context-like helper returning (playwright_obj, browser, page, close_browser_flag, driver_label)."""
    from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]

    pw_dir = runtime_dir / "playwright"
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(pw_dir)

    p = sync_playwright().start()
    try:
        # Channel 1: attach to running CDP browser if available
        if _probe_cdp(cdp_url):
            browser = p.chromium.connect_over_cdp(cdp_url)
            ctx = browser.contexts[0] if browser.contexts else browser.new_context()
            page = ctx.new_page()
            return p, browser, page, False, "cdp"

        # Channel 2: launch system Edge or Chrome via Playwright (zero extra browser bloat)
        label, exe_path = _discover_system_browser()
        if exe_path:
            browser = p.chromium.launch(executable_path=exe_path, headless=headless)
            page = browser.new_page()
            return p, browser, page, True, f"playwright_{label}"

        # Channel 3: launch Playwright-managed Chromium under E:\...\runtime\playwright
        browser = p.chromium.launch(headless=headless)
        page = browser.new_page()
        return p, browser, page, True, "playwright_managed"
    except Exception:
        p.stop()
        raise


def health_check(context: dict[str, Any] | None = None) -> dict[str, Any]:
    ctx = context or {}
    _, runtime_dir, _ = _resolve_dirs(ctx)
    cdp_url = _get_cdp_url({}, ctx)
    cdp_info = _probe_cdp(cdp_url)
    has_playwright = importlib.util.find_spec("playwright") is not None
    browser_label, browser_exe = _discover_system_browser()
    pw_dir = runtime_dir / "playwright"

    parts: list[str] = []
    if cdp_info:
        parts.append(f"CDP 在线 ({cdp_url}, {cdp_info.get('Browser', 'Chromium')})")
    else:
        parts.append(f"CDP 未监听 ({cdp_url})")

    if has_playwright:
        parts.append("Playwright 已安装")
    else:
        parts.append("Playwright 未安装（静态读取/下载可降级 HTTP 模式，表单交互需安装 playwright）")

    if browser_exe:
        parts.append(f"系统浏览器就绪: {browser_label} ({browser_exe})")
    else:
        parts.append("未检测到系统 Edge/Chrome")

    parts.append(f"PLAYWRIGHT_BROWSERS_PATH={pw_dir}")

    # Available if CDP is live, or Playwright + browser exists, or at least HTTP fallback for read/download
    available = bool(cdp_info or (has_playwright and browser_exe) or browser_exe)
    return {
        "available": available,
        "driver_mode": "cdp",
        "details": " | ".join(parts),
    }


def _action_open_and_extract(
    params: dict[str, Any],
    workspace_dir: Path,
    runtime_dir: Path,
    context: dict[str, Any],
) -> dict[str, Any]:
    url = str(params.get("url") or "").strip()
    valid, err = _validate_url(url, workspace_dir)
    if not valid:
        return _result(False, error=err)

    wait_until = str(params.get("wait_until") or "domcontentloaded")
    extract_links = bool(params.get("extract_links", True))
    extract_tables = bool(params.get("extract_tables", True))
    max_chars = max(500, min(int(params.get("max_chars", 25000)), 200000))
    timeout_sec = max(5, min(int(params.get("timeout_seconds", 30)), 120))
    headless = bool(params.get("headless", True))
    cdp_url = _get_cdp_url(params, context)

    has_playwright = importlib.util.find_spec("playwright") is not None
    if has_playwright:
        try:
            p, browser, page, close_browser, driver = _open_playwright_page(cdp_url, headless, runtime_dir)
            try:
                page.goto(url, wait_until=wait_until, timeout=timeout_sec * 1000)
                final_url = page.url
                title = page.title() or ""
                html = page.content()
                parsed_title, text, links, tables = _extract_from_html(html, final_url)
                if not title:
                    title = parsed_title
                # Prefer rendered innerText when richer than HTML text
                try:
                    rendered = page.inner_text("body")
                    if rendered and len(rendered.strip()) > 0:
                        lines = [" ".join(ln.split()) for ln in rendered.splitlines()]
                        text = "\n".join(ln for ln in lines if ln)
                except Exception:
                    pass
                text, truncated = _truncate(text, max_chars)
                return _result(
                    True,
                    output={
                        "url": url,
                        "final_url": final_url,
                        "title": title,
                        "text": text,
                        "truncated": truncated,
                        "links": links if extract_links else [],
                        "tables": tables if extract_tables else [],
                    },
                    driver_used=driver,
                )
            finally:
                try:
                    page.close()
                except Exception:
                    pass
                if close_browser:
                    try:
                        browser.close()
                    except Exception:
                        pass
                p.stop()
        except Exception as pw_exc:
            # Fall back to lightweight HTTP extraction for static pages if browser launch fails
            try:
                final_url, html = _fetch_html_http(url, timeout_sec)
                title, text, links, tables = _extract_from_html(html, final_url)
                text, truncated = _truncate(text, max_chars)
                return _result(
                    True,
                    output={
                        "url": url,
                        "final_url": final_url,
                        "title": title,
                        "text": text,
                        "truncated": truncated,
                        "links": links if extract_links else [],
                        "tables": tables if extract_tables else [],
                        "fallback_note": f"Playwright/CDP 不可用（{pw_exc}），已自动降级为静态 HTTP 提取。",
                    },
                    driver_used="http_fallback",
                )
            except Exception as http_exc:
                return _result(False, error=f"浏览器提取失败 ({pw_exc}) 且 HTTP 降级失败 ({http_exc})")

    # Zero-Playwright HTTP fallback
    try:
        final_url, html = _fetch_html_http(url, timeout_sec)
        title, text, links, tables = _extract_from_html(html, final_url)
        text, truncated = _truncate(text, max_chars)
        return _result(
            True,
            output={
                "url": url,
                "final_url": final_url,
                "title": title,
                "text": text,
                "truncated": truncated,
                "links": links if extract_links else [],
                "tables": tables if extract_tables else [],
            },
            driver_used="http_fallback",
        )
    except Exception as exc:
        return _result(False, error=f"网页抓取失败: {exc}", driver_used="http_fallback")


def _action_search_web_page(
    params: dict[str, Any],
    workspace_dir: Path,
    runtime_dir: Path,
    context: dict[str, Any],
) -> dict[str, Any]:
    query = params.get("query")
    if not query or not str(query).strip():
        return _result(False, error="缺少必需参数: query")

    extract_res = _action_open_and_extract(
        {
            "url": params.get("url"),
            "extract_links": False,
            "extract_tables": False,
            "max_chars": 150000,
            "cdp_url": params.get("cdp_url"),
            "timeout_seconds": params.get("timeout_seconds", 30),
        },
        workspace_dir,
        runtime_dir,
        context,
    )
    if not extract_res["ok"]:
        return extract_res

    text = str((extract_res["output"] or {}).get("text") or "")
    use_regex = bool(params.get("regex", False))
    context_chars = max(40, min(int(params.get("context_chars", 180)), 1000))
    max_matches = max(1, min(int(params.get("max_matches", 20)), 100))

    pattern_str = str(query) if use_regex else re.escape(str(query))
    try:
        regex = re.compile(pattern_str, re.IGNORECASE)
    except re.error as exc:
        return _result(False, error=f"无效的正则表达式 '{query}': {exc}")

    matches: list[dict[str, Any]] = []
    for idx, match in enumerate(regex.finditer(text)):
        if idx >= max_matches:
            break
        start = max(0, match.start() - context_chars)
        end = min(len(text), match.end() + context_chars)
        snippet = text[start:end].replace("\n", " ").strip()
        matches.append(
            {
                "index": idx + 1,
                "matched_text": match.group(0),
                "position": match.start(),
                "snippet": snippet,
            }
        )

    out = extract_res["output"]
    return _result(
        True,
        output={
            "url": out.get("final_url") or out.get("url"),
            "title": out.get("title", ""),
            "query": str(query),
            "match_count": len(matches),
            "matches": matches,
        },
        driver_used=extract_res["driver_used"],
    )


def _action_fill_form(
    params: dict[str, Any],
    workspace_dir: Path,
    runtime_dir: Path,
    context: dict[str, Any],
) -> dict[str, Any]:
    url = str(params.get("url") or "").strip()
    valid, err = _validate_url(url, workspace_dir)
    if not valid:
        return _result(False, error=err)

    fields = params.get("fields")
    if not isinstance(fields, dict) or not fields:
        return _result(False, error="缺少必需参数: fields（需为 CSS 选择器到值的非空字典）")

    if importlib.util.find_spec("playwright") is None:
        return _result(
            False,
            error=(
                "fill_form 需要 Playwright（复用系统 Edge/Chrome 或连接 CDP 端口）。"
                "请在 E 盘虚拟环境安装：pip install playwright（已设置 PLAYWRIGHT_BROWSERS_PATH 至 E 盘，无需下载额外浏览器）。"
            ),
        )

    submit = bool(params.get("submit", False))
    submit_selector = params.get("submit_selector")
    headless = bool(params.get("headless", True))
    timeout_sec = max(5, min(int(params.get("timeout_seconds", 30)), 120))
    cdp_url = _get_cdp_url(params, context)

    try:
        p, browser, page, close_browser, driver = _open_playwright_page(cdp_url, headless, runtime_dir)
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_sec * 1000)
            filled: list[str] = []
            for selector, val in fields.items():
                page.wait_for_selector(str(selector), timeout=timeout_sec * 1000)
                page.fill(str(selector), str(val))
                filled.append(str(selector))

            submitted = False
            if submit:
                sel = str(submit_selector) if submit_selector else "button[type='submit'], input[type='submit']"
                page.click(sel, timeout=timeout_sec * 1000)
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=10000)
                except Exception:
                    pass
                submitted = True

            return _result(
                True,
                output={
                    "url": url,
                    "final_url": page.url,
                    "title": page.title() or "",
                    "filled_selectors": filled,
                    "submitted": submitted,
                },
                driver_used=driver,
            )
        finally:
            try:
                page.close()
            except Exception:
                pass
            if close_browser:
                try:
                    browser.close()
                except Exception:
                    pass
            p.stop()
    except Exception as exc:
        return _result(False, error=f"填写表单失败: {exc}")


def _sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().strip(".")
    return cleaned or "downloaded_file"


def _infer_filename(url: str, content_disposition: str | None) -> str:
    if content_disposition:
        m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', content_disposition, re.IGNORECASE)
        if m:
            return _sanitize_filename(urllib.parse.unquote(m.group(1)))
    parsed = urllib.parse.urlparse(url)
    base = Path(urllib.parse.unquote(parsed.path)).name
    if base:
        return _sanitize_filename(base)
    return "download.bin"


def _action_download_file(
    params: dict[str, Any],
    workspace_dir: Path,
    outputs_dir: Path,
) -> dict[str, Any]:
    url = str(params.get("url") or "").strip()
    valid, err = _validate_url(url, workspace_dir)
    if not valid:
        return _result(False, error=err)

    timeout_sec = max(5, min(int(params.get("timeout_seconds", 60)), 300))
    overwrite = bool(params.get("overwrite", False))
    subdir = str(params.get("subdir") or "").strip()
    dest_dir = outputs_dir
    if subdir:
        dest_dir = (outputs_dir / subdir).resolve()
        if not _is_within(dest_dir, outputs_dir):
            return _result(False, error=f"安全限制：subdir 不允许跳出 workspace/outputs（请求：{subdir}）")
    dest_dir.mkdir(parents=True, exist_ok=True)

    try:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme.lower() == "file":
            src = Path(urllib.request.url2pathname(parsed.path)).resolve()
            fname = _sanitize_filename(str(params.get("filename") or src.name))
            target = (dest_dir / fname).resolve()
            if not _is_within(target, outputs_dir):
                return _result(False, error="非法文件名导致路径越界。")
            if target.exists() and not overwrite:
                return _result(False, error=f"目标文件已存在: {target}（如需覆盖请设 overwrite=true）")
            shutil.copyfile(src, target)
            return _result(
                True,
                output={"url": url, "saved_path": str(target), "size_bytes": target.stat().st_size, "content_type": "file/local"},
                artifacts=[str(target)],
                driver_used="http_stream",
            )

        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            cd = resp.headers.get("Content-Disposition")
            content_type = resp.headers.get("Content-Type", "application/octet-stream")
            fname = _sanitize_filename(str(params.get("filename"))) if params.get("filename") else _infer_filename(resp.geturl(), cd)
            target = (dest_dir / fname).resolve()
            if not _is_within(target, outputs_dir):
                return _result(False, error="非法文件名导致路径越界。")
            if target.exists() and not overwrite:
                return _result(False, error=f"目标文件已存在: {target}（如需覆盖请设 overwrite=true）")

            total = 0
            with target.open("wb") as out_fh:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    out_fh.write(chunk)
                    total += len(chunk)

        return _result(
            True,
            output={
                "url": url,
                "saved_path": str(target),
                "size_bytes": total,
                "content_type": content_type,
            },
            artifacts=[str(target)],
            driver_used="http_stream",
        )
    except Exception as exc:
        return _result(False, error=f"下载文件失败: {exc}")


def execute(action: str, params: dict[str, Any] | None = None, context: dict[str, Any] | None = None) -> dict[str, Any]:
    params = params or {}
    ctx = context or {}
    workspace_dir, runtime_dir, outputs_dir = _resolve_dirs(ctx)

    if action == "open_and_extract":
        return _action_open_and_extract(params, workspace_dir, runtime_dir, ctx)
    if action == "search_web_page":
        return _action_search_web_page(params, workspace_dir, runtime_dir, ctx)
    if action == "fill_form":
        return _action_fill_form(params, workspace_dir, runtime_dir, ctx)
    if action == "download_file":
        return _action_download_file(params, workspace_dir, outputs_dir)

    return _result(False, error=f"dedicated_browser 不支持的动作: {action}")
