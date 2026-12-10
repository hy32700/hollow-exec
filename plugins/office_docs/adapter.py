"""office_docs brick adapter: read/write .docx, .xlsx, .pdf, .pptx with graceful optional dependencies."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

DEFAULT_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

_OPTIONAL_PACKAGES = [
    ("python-docx", "docx", "docx"),
    ("openpyxl", "openpyxl", "xlsx"),
    ("pypdf", "pypdf", "pdf"),
    ("python-pptx", "pptx", "pptx"),
]


def _result(
    ok: bool,
    output: Any = None,
    artifacts: list[str] | None = None,
    error: str | None = None,
    driver_used: str = "python",
) -> dict[str, Any]:
    return {
        "ok": ok,
        "output": output,
        "artifacts": artifacts or [],
        "error": error,
        "driver_used": driver_used,
    }


def _workspace_dir(context: dict[str, Any] | None) -> Path:
    ctx = context or {}
    ws = Path(ctx.get("workspace_dir") or (DEFAULT_PROJECT_ROOT / "workspace")).resolve()
    ws.mkdir(parents=True, exist_ok=True)
    return ws


def _is_within(target: Path, parent: Path) -> bool:
    try:
        target.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _resolve_path(raw_path: str, workspace_dir: Path) -> Path:
    cleaned = (raw_path or "").strip()
    if cleaned.lower() in ("", ".", "workspace", "workspace_dir", "./workspace"):
        return workspace_dir.resolve()
    p = Path(cleaned)
    if not p.is_absolute():
        if p.parts and p.parts[0].lower() in (workspace_dir.name.lower(), "workspace_dir"):
            p = Path(*p.parts[1:]) if len(p.parts) > 1 else Path(".")
        p = workspace_dir / p
    return p.resolve()


def _missing_pkg_error(pip_name: str, feature: str) -> dict[str, Any]:
    return _result(
        False,
        error=(
            f"缺少可选依赖 '{pip_name}'，无法处理 {feature} 文档。"
            "请先在 E 盘虚拟环境中安装砖块依赖（确保 PIP_CACHE_DIR 指向 E 盘 runtime\\cache\\pip）："
            "pip install -r plugins/requirements-bricks.txt"
        ),
    )


def _check_write_guard(target: Path, workspace_dir: Path, overwrite: bool, context: dict[str, Any]) -> dict[str, Any] | None:
    if not _is_within(target, workspace_dir) and not context.get("approved"):
        return _result(
            False,
            error=(
                f"拒绝在工作区外部写入文档 '{target}'（当前工作区：{workspace_dir}）。"
                "请输出到 workspace/outputs/，或在人工确认后执行。"
            ),
        )
    if target.exists() and not overwrite:
        return _result(
            False,
            error=(
                f"目标文件已存在: {target}。为防止误覆盖，请改用新文件名，"
                "或确认后显式传入 overwrite=true。"
            ),
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    return None


def _truncate(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    return text[:max_chars] + f"\n... [truncated {len(text) - max_chars} chars]", True


def health_check(context: dict[str, Any] | None = None) -> dict[str, Any]:
    ready: list[str] = []
    missing: list[str] = []
    for pip_name, mod_name, fmt in _OPTIONAL_PACKAGES:
        found = importlib.util.find_spec(mod_name) is not None
        if mod_name == "pypdf" and not found:
            found = importlib.util.find_spec("PyPDF2") is not None
        if found:
            ready.append(f"{fmt}({pip_name})")
        else:
            missing.append(pip_name)

    if ready and not missing:
        details = f"全部格式就绪: {', '.join(ready)}"
    elif ready:
        details = f"部分格式就绪: {', '.join(ready)}；缺少: {', '.join(missing)}（见 plugins/requirements-bricks.txt）"
    else:
        details = (
            f"尚未安装文档依赖: {', '.join(missing)}。"
            "请运行 pip install -r plugins/requirements-bricks.txt"
        )
    return {
        "available": len(ready) > 0,
        "driver_mode": "python",
        "details": details,
    }


def _action_read_docx(params: dict[str, Any], workspace_dir: Path) -> dict[str, Any]:
    try:
        import docx  # type: ignore[import-not-found]
    except ImportError:
        return _missing_pkg_error("python-docx", ".docx")

    raw_path = params.get("path")
    if not raw_path:
        return _result(False, error="缺少必需参数: path")
    target = _resolve_path(str(raw_path), workspace_dir)
    if not target.exists() or not target.is_file():
        return _result(False, error=f"文件不存在: {target}")

    include_tables = bool(params.get("include_tables", True))
    max_chars = max(500, int(params.get("max_chars", 60000)))

    doc = docx.Document(str(target))
    paragraphs = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
    tables: list[list[list[str]]] = []
    if include_tables:
        for tbl in doc.tables:
            rows_data = [[cell.text.strip() for cell in row.cells] for row in tbl.rows]
            tables.append(rows_data)

    full_text, truncated = _truncate("\n\n".join(paragraphs), max_chars)
    return _result(
        True,
        output={
            "path": str(target),
            "paragraph_count": len(paragraphs),
            "table_count": len(tables),
            "truncated": truncated,
            "text": full_text,
            "paragraphs": paragraphs[:200],
            "tables": tables,
        },
        driver_used="python-docx",
    )


def _append_markdown_to_docx(doc: Any, markdown_text: str) -> None:
    for raw_line in markdown_text.splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("### "):
            doc.add_heading(stripped[4:].strip(), level=3)
        elif stripped.startswith("## "):
            doc.add_heading(stripped[3:].strip(), level=2)
        elif stripped.startswith("# "):
            doc.add_heading(stripped[2:].strip(), level=1)
        elif stripped.startswith(("- ", "* ", "• ")):
            doc.add_paragraph(stripped[2:].strip(), style="List Bullet")
        else:
            doc.add_paragraph(stripped)


def _append_table_to_docx(doc: Any, table_data: list[list[Any]]) -> None:
    if not table_data:
        return
    cols = max((len(r) for r in table_data if isinstance(r, (list, tuple))), default=0)
    if cols == 0:
        return
    tbl = doc.add_table(rows=len(table_data), cols=cols)
    try:
        tbl.style = "Table Grid"
    except KeyError:
        pass
    for r_idx, row in enumerate(table_data):
        if not isinstance(row, (list, tuple)):
            continue
        for c_idx in range(min(cols, len(row))):
            tbl.cell(r_idx, c_idx).text = "" if row[c_idx] is None else str(row[c_idx])


def _action_write_docx(params: dict[str, Any], workspace_dir: Path, context: dict[str, Any]) -> dict[str, Any]:
    try:
        import docx  # type: ignore[import-not-found]
    except ImportError:
        return _missing_pkg_error("python-docx", ".docx")

    raw_path = params.get("path")
    if not raw_path:
        return _result(False, error="缺少必需参数: path")
    target = _resolve_path(str(raw_path), workspace_dir)
    if target.suffix.lower() != ".docx":
        target = target.with_suffix(".docx")

    guard = _check_write_guard(target, workspace_dir, bool(params.get("overwrite", False)), context)
    if guard is not None:
        return guard

    doc = docx.Document()
    title = params.get("title")
    if title:
        doc.add_heading(str(title), level=0)

    markdown = params.get("markdown")
    if markdown:
        _append_markdown_to_docx(doc, str(markdown))

    for para in params.get("paragraphs") or []:
        if isinstance(para, dict):
            text = str(para.get("text", ""))
            level = para.get("level")
            if level is not None:
                doc.add_heading(text, level=max(0, min(int(level), 4)))
            else:
                doc.add_paragraph(text)
        else:
            doc.add_paragraph(str(para))

    for sec in params.get("sections") or []:
        if not isinstance(sec, dict):
            continue
        heading = sec.get("heading")
        if heading:
            level = max(1, min(int(sec.get("level", 1)), 4))
            doc.add_heading(str(heading), level=level)
        for p in sec.get("paragraphs") or []:
            doc.add_paragraph(str(p))
        for b in sec.get("bullets") or []:
            doc.add_paragraph(str(b), style="List Bullet")
        if sec.get("table"):
            _append_table_to_docx(doc, sec["table"])

    for tbl in params.get("tables") or []:
        if isinstance(tbl, list):
            _append_table_to_docx(doc, tbl)

    doc.save(str(target))
    return _result(
        True,
        output={
            "path": str(target),
            "size_bytes": target.stat().st_size,
            "paragraphs": len(doc.paragraphs),
            "tables": len(doc.tables),
        },
        artifacts=[str(target)],
        driver_used="python-docx",
    )


def _action_read_xlsx(params: dict[str, Any], workspace_dir: Path) -> dict[str, Any]:
    try:
        import openpyxl  # type: ignore[import-not-found]
    except ImportError:
        return _missing_pkg_error("openpyxl", ".xlsx")

    raw_path = params.get("path")
    if not raw_path:
        return _result(False, error="缺少必需参数: path")
    target = _resolve_path(str(raw_path), workspace_dir)
    if not target.exists() or not target.is_file():
        return _result(False, error=f"文件不存在: {target}")

    requested_sheet = params.get("sheet_name")
    max_rows = max(1, min(int(params.get("max_rows", 500)), 5000))
    data_only = bool(params.get("data_only", True))

    wb = openpyxl.load_workbook(str(target), data_only=data_only, read_only=True)
    try:
        sheet_names = list(wb.sheetnames)
        if requested_sheet:
            if requested_sheet not in sheet_names:
                return _result(
                    False,
                    error=f"未找到工作表 '{requested_sheet}'（可用工作表：{sheet_names}）",
                )
            targets = [str(requested_sheet)]
        else:
            targets = sheet_names

        sheets_out: dict[str, dict[str, Any]] = {}
        for name in targets:
            ws = wb[name]
            rows_data: list[list[Any]] = []
            truncated = False
            for idx, row in enumerate(ws.iter_rows(values_only=True)):
                if idx >= max_rows:
                    truncated = True
                    break
                normalized = [
                    val if isinstance(val, (int, float, bool, str)) or val is None else str(val)
                    for val in row
                ]
                rows_data.append(normalized)
            sheets_out[name] = {
                "row_count": len(rows_data),
                "truncated": truncated,
                "rows": rows_data,
            }
    finally:
        wb.close()

    return _result(
        True,
        output={
            "path": str(target),
            "sheet_names": sheet_names,
            "sheets": sheets_out,
        },
        driver_used="openpyxl",
    )


def _populate_xlsx_sheet(ws: Any, headers: list[Any] | None, rows: list[Any]) -> int:
    from openpyxl.styles import Font  # type: ignore[import-not-found]
    from openpyxl.utils import get_column_letter  # type: ignore[import-not-found]

    written_rows = 0
    inferred_headers = list(headers) if headers else None

    # Support list-of-dicts seamlessly
    if inferred_headers is None and rows and isinstance(rows[0], dict):
        inferred_headers = list(rows[0].keys())

    if inferred_headers:
        ws.append([str(h) for h in inferred_headers])
        for cell in ws[1]:
            cell.font = Font(bold=True)
        written_rows += 1

    for row in rows:
        if isinstance(row, dict):
            cols = inferred_headers or list(row.keys())
            ws.append([row.get(k) for k in cols])
        elif isinstance(row, (list, tuple)):
            ws.append(list(row))
        else:
            ws.append([row])
        written_rows += 1

    # Auto-fit column widths conservatively
    for col_idx in range(1, ws.max_column + 1):
        max_len = 8
        for row_idx in range(1, min(ws.max_row, 200) + 1):
            val = ws.cell(row=row_idx, column=col_idx).value
            if val is not None:
                text_len = len(str(val))
                if text_len > max_len:
                    max_len = text_len
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len + 4, 52)

    return written_rows


def _action_write_xlsx(params: dict[str, Any], workspace_dir: Path, context: dict[str, Any]) -> dict[str, Any]:
    try:
        import openpyxl  # type: ignore[import-not-found]
    except ImportError:
        return _missing_pkg_error("openpyxl", ".xlsx")

    raw_path = params.get("path")
    if not raw_path:
        return _result(False, error="缺少必需参数: path")
    target = _resolve_path(str(raw_path), workspace_dir)
    if target.suffix.lower() != ".xlsx":
        target = target.with_suffix(".xlsx")

    guard = _check_write_guard(target, workspace_dir, bool(params.get("overwrite", False)), context)
    if guard is not None:
        return guard

    wb = openpyxl.Workbook()
    sheets_param = params.get("sheets")
    summary: dict[str, int] = {}

    if isinstance(sheets_param, dict) and sheets_param:
        first = True
        for name, data in sheets_param.items():
            ws = wb.active if first else wb.create_sheet(title=str(name)[:31])
            if first:
                ws.title = str(name)[:31]
                first = False
            if isinstance(data, dict):
                count = _populate_xlsx_sheet(ws, data.get("headers"), data.get("rows") or [])
            elif isinstance(data, list):
                count = _populate_xlsx_sheet(ws, None, data)
            else:
                count = _populate_xlsx_sheet(ws, None, [[data]])
            summary[ws.title] = count
    elif isinstance(sheets_param, list) and sheets_param:
        first = True
        for idx, item in enumerate(sheets_param, start=1):
            if not isinstance(item, dict):
                continue
            title = str(item.get("name") or f"Sheet{idx}")[:31]
            ws = wb.active if first else wb.create_sheet(title=title)
            if first:
                ws.title = title
                first = False
            count = _populate_xlsx_sheet(ws, item.get("headers"), item.get("rows") or [])
            summary[ws.title] = count
    else:
        ws = wb.active
        ws.title = str(params.get("sheet_name") or "Sheet1")[:31]
        count = _populate_xlsx_sheet(ws, params.get("headers"), params.get("rows") or [])
        summary[ws.title] = count

    wb.save(str(target))
    wb.close()
    return _result(
        True,
        output={
            "path": str(target),
            "size_bytes": target.stat().st_size,
            "sheets": summary,
        },
        artifacts=[str(target)],
        driver_used="openpyxl",
    )


def _action_read_pdf(params: dict[str, Any], workspace_dir: Path) -> dict[str, Any]:
    pdf_reader_cls = None
    driver = "pypdf"
    try:
        from pypdf import PdfReader  # type: ignore[import-not-found]
        pdf_reader_cls = PdfReader
    except ImportError:
        try:
            from PyPDF2 import PdfReader  # type: ignore[import-not-found]
            pdf_reader_cls = PdfReader
            driver = "PyPDF2"
        except ImportError:
            return _missing_pkg_error("pypdf", ".pdf")

    raw_path = params.get("path")
    if not raw_path:
        return _result(False, error="缺少必需参数: path")
    target = _resolve_path(str(raw_path), workspace_dir)
    if not target.exists() or not target.is_file():
        return _result(False, error=f"文件不存在: {target}")

    max_chars = max(500, int(params.get("max_chars", 60000)))
    reader = pdf_reader_cls(str(target))
    total_pages = len(reader.pages)
    start_page = max(1, int(params.get("start_page") or 1))
    end_page = min(total_pages, int(params.get("end_page") or total_pages))

    pages_out: list[dict[str, Any]] = []
    combined_parts: list[str] = []
    for page_num in range(start_page, end_page + 1):
        txt = (reader.pages[page_num - 1].extract_text() or "").strip()
        pages_out.append({"page": page_num, "text": txt})
        combined_parts.append(f"--- Page {page_num} ---\n{txt}")

    combined_text, truncated = _truncate("\n\n".join(combined_parts), max_chars)
    return _result(
        True,
        output={
            "path": str(target),
            "total_pages": total_pages,
            "extracted_range": [start_page, end_page],
            "truncated": truncated,
            "text": combined_text,
            "pages": pages_out,
        },
        driver_used=driver,
    )


def _action_read_pptx(params: dict[str, Any], workspace_dir: Path) -> dict[str, Any]:
    try:
        from pptx import Presentation  # type: ignore[import-not-found]
    except ImportError:
        return _missing_pkg_error("python-pptx", ".pptx")

    raw_path = params.get("path")
    if not raw_path:
        return _result(False, error="缺少必需参数: path")
    target = _resolve_path(str(raw_path), workspace_dir)
    if not target.exists() or not target.is_file():
        return _result(False, error=f"文件不存在: {target}")

    include_notes = bool(params.get("include_notes", True))
    max_chars = max(500, int(params.get("max_chars", 60000)))

    prs = Presentation(str(target))
    slides_out: list[dict[str, Any]] = []
    text_blocks: list[str] = []

    for idx, slide in enumerate(prs.slides, start=1):
        title_text = ""
        texts: list[str] = []
        tables: list[list[list[str]]] = []

        if slide.shapes.title and slide.shapes.title.has_text_frame:
            title_text = slide.shapes.title.text.strip()

        for shape in slide.shapes:
            if shape.has_text_frame:
                content = shape.text_frame.text.strip()
                if content and content != title_text:
                    texts.append(content)
            if shape.has_table:
                tbl = [[cell.text.strip() for cell in row.cells] for row in shape.table.rows]
                tables.append(tbl)

        notes_text = ""
        if include_notes and slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes_text = slide.notes_slide.notes_text_frame.text.strip()

        slides_out.append(
            {
                "slide_number": idx,
                "title": title_text,
                "texts": texts,
                "tables": tables,
                "notes": notes_text,
            }
        )
        block = [f"[Slide {idx}] {title_text}".strip(), *texts]
        if notes_text:
            block.append(f"(Notes: {notes_text})")
        text_blocks.append("\n".join(b for b in block if b))

    full_text, truncated = _truncate("\n\n".join(text_blocks), max_chars)
    return _result(
        True,
        output={
            "path": str(target),
            "slide_count": len(slides_out),
            "truncated": truncated,
            "text": full_text,
            "slides": slides_out,
        },
        driver_used="python-pptx",
    )


def _action_write_pptx(params: dict[str, Any], workspace_dir: Path, context: dict[str, Any]) -> dict[str, Any]:
    try:
        from pptx import Presentation  # type: ignore[import-not-found]
        from pptx.util import Inches  # type: ignore[import-not-found]
    except ImportError:
        return _missing_pkg_error("python-pptx", ".pptx")

    raw_path = params.get("path")
    if not raw_path:
        return _result(False, error="缺少必需参数: path")
    target = _resolve_path(str(raw_path), workspace_dir)
    if target.suffix.lower() != ".pptx":
        target = target.with_suffix(".pptx")

    guard = _check_write_guard(target, workspace_dir, bool(params.get("overwrite", False)), context)
    if guard is not None:
        return guard

    prs = Presentation()
    cover_title = params.get("title")
    cover_subtitle = params.get("subtitle")
    if cover_title or cover_subtitle:
        cover = prs.slides.add_slide(prs.slide_layouts[0])
        if cover.shapes.title:
            cover.shapes.title.text = str(cover_title or "")
        if len(cover.placeholders) > 1 and cover_subtitle:
            cover.placeholders[1].text = str(cover_subtitle)

    for slide_spec in params.get("slides") or []:
        if not isinstance(slide_spec, dict):
            continue
        layout_idx = 1 if len(prs.slide_layouts) > 1 else 0
        slide = prs.slides.add_slide(prs.slide_layouts[layout_idx])
        if slide.shapes.title and slide_spec.get("title"):
            slide.shapes.title.text = str(slide_spec["title"])

        bullets = slide_spec.get("bullets") or []
        body = slide_spec.get("body")
        if len(slide.placeholders) > 1 and (bullets or body):
            tf = slide.placeholders[1].text_frame
            tf.clear()
            items: list[str] = []
            if body:
                items.extend(str(body).splitlines())
            items.extend(str(b) for b in bullets)
            for idx, item_text in enumerate(items):
                p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
                p.text = item_text

        table_data = slide_spec.get("table")
        if isinstance(table_data, list) and table_data:
            cols = max((len(r) for r in table_data if isinstance(r, (list, tuple))), default=0)
            if cols > 0:
                shape = slide.shapes.add_table(
                    len(table_data), cols, Inches(0.8), Inches(3.8), Inches(8.4), Inches(2.6)
                )
                tbl = shape.table
                for r_idx, row in enumerate(table_data):
                    if not isinstance(row, (list, tuple)):
                        continue
                    for c_idx in range(min(cols, len(row))):
                        tbl.cell(r_idx, c_idx).text = "" if row[c_idx] is None else str(row[c_idx])

        notes = slide_spec.get("notes")
        if notes:
            slide.notes_slide.notes_text_frame.text = str(notes)

    prs.save(str(target))
    return _result(
        True,
        output={
            "path": str(target),
            "size_bytes": target.stat().st_size,
            "slide_count": len(prs.slides),
        },
        artifacts=[str(target)],
        driver_used="python-pptx",
    )


def execute(action: str, params: dict[str, Any] | None = None, context: dict[str, Any] | None = None) -> dict[str, Any]:
    params = params or {}
    ctx = context or {}
    workspace_dir = _workspace_dir(ctx)

    if action == "read_docx":
        return _action_read_docx(params, workspace_dir)
    if action == "write_docx":
        return _action_write_docx(params, workspace_dir, ctx)
    if action == "read_xlsx":
        return _action_read_xlsx(params, workspace_dir)
    if action == "write_xlsx":
        return _action_write_xlsx(params, workspace_dir, ctx)
    if action == "read_pdf":
        return _action_read_pdf(params, workspace_dir)
    if action == "read_pptx":
        return _action_read_pptx(params, workspace_dir)
    if action == "write_pptx":
        return _action_write_pptx(params, workspace_dir, ctx)

    return _result(False, error=f"office_docs 不支持的动作: {action}")
