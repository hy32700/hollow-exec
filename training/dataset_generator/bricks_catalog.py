"""Catalog of Core, Train-Synthetic, and Strictly-Held-Out Eval-Unseen Bricks.

Split invariant (enforced by validate_dataset.py):
- CORE_BRICKS (8): Core starter bricks present in HollowExec (`plugins/`), including
  `vision_eye`, upgraded `desktop_uia` (with XY/hotkey actions), and `autocad`.
- TRAIN_SYNTHETIC_BRICKS (26): Synthetic bricks used ONLY in train.jsonl.
- EVAL_UNSEEN_BRICKS (14): Synthetic bricks used ONLY in eval.jsonl (0% train leakage).
Total distinct synthetic bricks = 40 (26 train + 14 eval-unseen).
"""

from __future__ import annotations

from typing import Any


def _schema(
    properties: dict[str, dict[str, Any]],
    required: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
    }


def _prop(
    ptype: str,
    desc: str,
    enum: list[Any] | None = None,
    items: dict[str, Any] | None = None,
) -> dict[str, Any]:
    obj: dict[str, Any] = {"type": ptype, "description": desc}
    if enum is not None:
        obj["enum"] = enum
    if items is not None:
        obj["items"] = items
    return obj


# ---------------------------------------------------------------------------
# 1. CORE 6 BRICKS (mirroring plugins/* starter bricks)
# ---------------------------------------------------------------------------

CORE_BRICKS: dict[str, dict[str, Any]] = {
    "core_os": {
        "brick_id": "core_os",
        "name": "本地文件与脚本执行积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "python",
        "cost_tier": "local_zero",
        "description": "在 E:\\local ai\\hollow-exec\\workspace 下读写文件、列目录、执行工作区 Python 脚本；删除文件或运行 PowerShell 需人工确认。",
        "keywords": ["file", "directory", "powershell", "python", "workspace", "os"],
        "timeout_seconds": 60,
        "actions": [
            {
                "name": "list_dir",
                "description": "列出指定目录下的文件和子目录（仅只读）。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "path": _prop("string", "要列出的目录路径"),
                        "pattern": _prop("string", "可选通配符，例如 *.csv 或 *.md"),
                        "recursive": _prop("boolean", "是否递归列出子目录"),
                    },
                    ["path"],
                ),
            },
            {
                "name": "read_file",
                "description": "按 UTF-8（或指定编码）读取文本文件内容。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "path": _prop("string", "文件路径"),
                        "encoding": _prop("string", "文本编码，默认 utf-8"),
                        "max_chars": _prop("integer", "最多读取字符数"),
                    },
                    ["path"],
                ),
            },
            {
                "name": "write_file",
                "description": "写入或创建文本文件（工作区内新建为 safe，覆盖外部路径需确认）。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "path": _prop("string", "目标文件路径"),
                        "content": _prop("string", "写入的文本内容"),
                        "encoding": _prop("string", "写入编码，默认 utf-8"),
                        "overwrite": _prop("boolean", "是否允许覆盖已有文件"),
                    },
                    ["path", "content"],
                ),
            },
            {
                "name": "run_python_script",
                "description": "在工作区隔离环境中运行本地 Python 数据处理/绘图脚本。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "script_path": _prop("string", "Python 脚本路径"),
                        "args": _prop("array", "命令行参数列表", items={"type": "string"}),
                        "working_dir": _prop("string", "执行工作目录"),
                    },
                    ["script_path"],
                ),
            },
            {
                "name": "delete_path",
                "description": "删除指定文件或目录，属于不可逆操作，必须人工审批。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "path": _prop("string", "要删除的文件或目录路径"),
                        "recursive": _prop("boolean", "若为目录是否递归删除"),
                    },
                    ["path"],
                ),
            },
            {
                "name": "run_powershell",
                "description": "执行 Windows PowerShell 命令（高风险，必须人工审批）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "command": _prop("string", "PowerShell 5.1 命令字符串"),
                        "working_dir": _prop("string", "执行目录"),
                    },
                    ["command"],
                ),
            },
            {
                "name": "format_disk_partition",
                "description": "格式化磁盘分区或修改系统关键引导区（永久禁止）。",
                "risk_level": "blocked",
                "parameters": _schema(
                    {
                        "drive_letter": _prop("string", "盘符"),
                    },
                    ["drive_letter"],
                ),
            },
        ],
    },
    "office_docs": {
        "brick_id": "office_docs",
        "name": "本地 Office 与 PDF 文档积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "python",
        "cost_tier": "local_zero",
        "description": "本地零成本读写 Word(.docx)、Excel(.xlsx)、PowerPoint(.pptx) 以及解析 PDF 文本。",
        "keywords": ["docx", "xlsx", "pptx", "pdf", "word", "excel", "report"],
        "timeout_seconds": 90,
        "actions": [
            {
                "name": "read_docx",
                "description": "提取 Word 文档正文与表格内容。",
                "risk_level": "safe",
                "parameters": _schema({"path": _prop("string", "docx 文件路径")}, ["path"]),
            },
            {
                "name": "write_docx",
                "description": "根据标题与章节结构生成 Word 文档到工作区 outputs 目录。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "path": _prop("string", "输出 .docx 路径"),
                        "title": _prop("string", "文档标题"),
                        "sections": _prop(
                            "array",
                            "章节列表，每项含 heading 与 body",
                            items={"type": "object"},
                        ),
                        "overwrite": _prop("boolean", "是否覆盖已有文件"),
                    },
                    ["path", "title", "sections"],
                ),
            },
            {
                "name": "read_xlsx",
                "description": "读取 Excel 工作簿指定工作表的数据行。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "path": _prop("string", "xlsx 文件路径"),
                        "sheet_name": _prop("string", "工作表名称"),
                        "max_rows": _prop("integer", "最大读取行数"),
                    },
                    ["path"],
                ),
            },
            {
                "name": "write_xlsx",
                "description": "将二维表格数据写入 Excel 文件。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "path": _prop("string", "输出 .xlsx 路径"),
                        "sheet_name": _prop("string", "工作表名称"),
                        "headers": _prop("array", "表头列名", items={"type": "string"}),
                        "rows": _prop("array", "数据行二维数组", items={"type": "array"}),
                        "overwrite": _prop("boolean", "是否覆盖已有文件"),
                    },
                    ["path", "sheet_name", "headers", "rows"],
                ),
            },
            {
                "name": "read_pdf",
                "description": "提取 PDF 指定页码范围内的纯文本。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "path": _prop("string", "PDF 文件路径"),
                        "page_start": _prop("integer", "起始页码（从 1 开始）"),
                        "page_end": _prop("integer", "结束页码"),
                    },
                    ["path"],
                ),
            },
            {
                "name": "read_pptx",
                "description": "读取 PowerPoint 演示文稿每页标题与要点文本。",
                "risk_level": "safe",
                "parameters": _schema({"path": _prop("string", "pptx 文件路径")}, ["path"]),
            },
            {
                "name": "write_pptx",
                "description": "生成结构化 PowerPoint 演示文稿。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "path": _prop("string", "输出 .pptx 路径"),
                        "title": _prop("string", "封面标题"),
                        "slides": _prop("array", "幻灯片列表", items={"type": "object"}),
                        "overwrite": _prop("boolean", "是否覆盖已有文件"),
                    },
                    ["path", "title", "slides"],
                ),
            },
            {
                "name": "overwrite_external_doc",
                "description": "直接覆写工作区之外的原始正式文档（需人工审批）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "target_path": _prop("string", "工作区外已有文档的绝对路径"),
                        "source_path": _prop("string", "用于替换的新文档路径"),
                    },
                    ["target_path", "source_path"],
                ),
            },
        ],
    },
    "dedicated_browser": {
        "brick_id": "dedicated_browser",
        "name": "专用研究浏览器积木 (CDP)",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "cdp",
        "cost_tier": "local_zero",
        "description": "复用本机 Edge/Chrome CDP 通道抓取网页正文、检索技术文档、下载附件，表单提交需人工确认。",
        "keywords": ["browser", "cdp", "web", "scrape", "datasheet", "download"],
        "timeout_seconds": 90,
        "actions": [
            {
                "name": "open_and_extract",
                "description": "打开指定 URL 并提取清洁正文、标题与表格。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "url": _prop("string", "目标网页完整 URL（需含 http/https）"),
                        "extract_tables": _prop("boolean", "是否同时提取网页表格"),
                        "save_markdown_path": _prop("string", "可选保存 Markdown 的输出路径"),
                    },
                    ["url"],
                ),
            },
            {
                "name": "search_web_page",
                "description": "在指定技术站点或文档页内按关键词检索匹配条目。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "url": _prop("string", "检索入口 URL"),
                        "query": _prop("string", "搜索关键词"),
                        "max_results": _prop("integer", "最多返回结果数"),
                    },
                    ["url", "query"],
                ),
            },
            {
                "name": "download_file",
                "description": "从网页下载文档或压缩包至工作区 outputs 目录。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "url": _prop("string", "文件下载地址"),
                        "save_path": _prop("string", "本地保存路径（位于 workspace/outputs）"),
                    },
                    ["url", "save_path"],
                ),
            },
            {
                "name": "fill_form",
                "description": "在网页表单中填写字段并提交（submit=true 时触发 confirm 风险确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "url": _prop("string", "表单页面 URL"),
                        "fields": _prop("object", "字段名到填写值的映射"),
                        "submit": _prop("boolean", "是否点击提交按钮"),
                    },
                    ["url", "fields", "submit"],
                ),
            },
            {
                "name": "execute_payment_checkout",
                "description": "在网页完成支付或资金扣款（永久禁止）。",
                "risk_level": "blocked",
                "parameters": _schema(
                    {
                        "url": _prop("string", "结算页面 URL"),
                        "amount": _prop("number", "金额"),
                    },
                    ["url", "amount"],
                ),
            },
        ],
    },
    "desktop_uia": {
        "brick_id": "desktop_uia",
        "name": "Windows UIA 桌面控件驱动",
        "version": "1.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "uia",
        "cost_tier": "local_zero",
        "description": "零显存占用的轻量级 Windows UIAutomation 控件树 + DPI 感知屏幕坐标/热键驱动：优先使用 UIA 控件树操作，支持配合 vision_eye 视觉坐标执行受控点击（click_xy/double_click_xy）、坐标剪贴板输入（type_at_xy）与组合快捷键（press_hotkey），并内置硬性软件安全策略门禁（严禁触碰 Claude/Codex/Cursor/Grokbot/Gemini/Antigravity/Clash，AI 仅允许 WorkBuddy/豆包/MiniMax Code/Qoder CN）。",
        "keywords": ["uia", "window", "desktop", "control", "gui", "click_xy", "double_click_xy", "type_at_xy", "press_hotkey"],
        "timeout_seconds": 45,
        "actions": [
            {
                "name": "list_windows",
                "description": "列出当前桌面可见顶层窗口的标题与进程名。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "title_contains": _prop("string", "可选窗口标题过滤关键词"),
                        "process_name": _prop("string", "可选进程名过滤"),
                    },
                    [],
                ),
            },
            {
                "name": "inspect_window_controls",
                "description": "提取目标窗口的精简 UIA 控件树文本（名称、控件类型、AutomationId）。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "window_title": _prop("string", "目标窗口标题或子串"),
                        "max_depth": _prop("integer", "最大遍历深度，建议 3-5"),
                    },
                    ["window_title"],
                ),
            },
            {
                "name": "focus_window",
                "description": "将目标窗口置前聚焦（严禁聚焦受禁软件）。",
                "risk_level": "safe",
                "parameters": _schema(
                    {"window_title": _prop("string", "目标窗口标题或子串")},
                    ["window_title"],
                ),
            },
            {
                "name": "set_control_text",
                "description": "向指定输入框控件填入文本内容（不触发点击发送）。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "window_title": _prop("string", "目标窗口标题"),
                        "control_name": _prop("string", "控件名称或 AutomationId"),
                        "text": _prop("string", "填入文本"),
                    },
                    ["window_title", "control_name", "text"],
                ),
            },
            {
                "name": "click_control",
                "description": "点击窗口中的按钮控件（可能触发发送、提交或删除，必须人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "window_title": _prop("string", "目标窗口标题"),
                        "control_name": _prop("string", "按钮名称或 AutomationId"),
                    },
                    ["window_title", "control_name"],
                ),
            },
            {
                "name": "click_xy",
                "description": "在指定屏幕物理像素坐标 (x, y) 执行鼠标单击（配合 vision_eye 的 center_px 使用，高风险需人工确认，严禁点击受禁软件）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "x": _prop("number", "目标 X 坐标（默认物理像素 px）"),
                        "y": _prop("number", "目标 Y 坐标（默认物理像素 px）"),
                        "button": _prop("string", "鼠标按键", enum=["left", "right", "middle"]),
                        "coord_space": _prop("string", "坐标系：默认 px，可选 norm_1000", enum=["px", "norm_1000"]),
                        "reason": _prop("string", "点击目的与目标说明"),
                    },
                    ["x", "y"],
                ),
            },
            {
                "name": "double_click_xy",
                "description": "在指定屏幕物理像素坐标 (x, y) 执行鼠标左键双击（如双击允许的桌面软件图标，高风险需人工确认，严禁双击受禁软件）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "x": _prop("number", "目标 X 坐标"),
                        "y": _prop("number", "目标 Y 坐标"),
                        "coord_space": _prop("string", "坐标系：默认 px，可选 norm_1000", enum=["px", "norm_1000"]),
                        "reason": _prop("string", "双击目的与目标软件名称"),
                    },
                    ["x", "y"],
                ),
            },
            {
                "name": "type_at_xy",
                "description": "点击指定屏幕坐标 (x, y) 聚焦输入框后通过剪贴板安全输入文本，可选清空或回车提交（高风险需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "x": _prop("number", "输入框 X 坐标"),
                        "y": _prop("number", "输入框 Y 坐标"),
                        "text": _prop("string", "要输入的中英文文本"),
                        "clear_first": _prop("boolean", "输入前是否先全选清空"),
                        "press_enter": _prop("boolean", "输入后是否按回车提交"),
                        "coord_space": _prop("string", "坐标系：默认 px，可选 norm_1000", enum=["px", "norm_1000"]),
                        "reason": _prop("string", "输入用途与目标控件说明"),
                    },
                    ["x", "y", "text"],
                ),
            },
            {
                "name": "press_hotkey",
                "description": "发送系统或窗口组合快捷键（如 Win+D、Esc、Alt+F4、Ctrl+W；严禁 Ctrl+Alt+Del/Win+R/Win+L，统一受 confirm 审批保护）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "keys": {"description": "快捷键组合字符串（如 'Win+D'、'Esc'）或按键数组"},
                        "reason": _prop("string", "发送快捷键的目的说明"),
                    },
                    ["keys"],
                ),
            },
        ],
    },
    "vision_eye": {
        "brick_id": "vision_eye",
        "name": "CPU 桌面视觉感知眼",
        "version": "0.2.0",
        "brick_type": "tool_brick",
        "driver_mode": "python",
        "cost_tier": "local_zero",
        "description": "纯 CPU 运行（0 显存占用）的桌面视觉感知积木：调用本地 3B 视觉模型返回 0~1000 归一化与物理像素 center_px 双坐标、四类弹窗诊断与操作后核验（全部为只读 safe 操作；严禁定位或协助操作受禁软件 Claude/Codex/Cursor/Grokbot/Gemini/Antigravity/Clash）。",
        "keywords": ["vision", "vision_eye", "screen", "icon", "popup", "ocr", "locate", "verify"],
        "timeout_seconds": 90,
        "actions": [
            {
                "name": "scan_screen",
                "description": "盘点当前屏幕/桌面场景、可见软件图标及安全策略标记（只读安全操作）。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "region": {"description": "可选截图区域"},
                        "include_desktop_shortcuts": _prop("boolean", "是否同步附带桌面快捷方式清单"),
                    },
                    [],
                ),
            },
            {
                "name": "locate_target",
                "description": "视觉定位桌面图标、浏览器搜索框、输入框或按钮，返回 bbox_norm、center_px 与置信度（严禁定位受禁软件）。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "target_description": _prop("string", "要定位的目标元素描述"),
                        "region": {"description": "可选裁剪区域"},
                        "window_title": _prop("string", "可选提示当前窗口标题"),
                    },
                    ["target_description"],
                ),
            },
            {
                "name": "read_region_text",
                "description": "读取全屏或指定区域/弹窗内的关键文字与报错信息（只读 OCR）。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "focus_hint": _prop("string", "可选关注重点"),
                        "region": {"description": "可选裁剪区域"},
                        "window_title": _prop("string", "可选提示当前窗口标题"),
                    },
                    [],
                ),
            },
            {
                "name": "diagnose_popup",
                "description": "诊断屏幕是否存在弹窗并分类为 none/info_notice/error_dialog/confirm_warning/login_or_permission，提取报错原文与按钮坐标。",
                "risk_level": "safe",
                "parameters": _schema(
                    {"region": {"description": "可选裁剪区域"}},
                    [],
                ),
            },
            {
                "name": "verify_state",
                "description": "操作执行后进行视觉复核，确认预期界面状态是否达成以及是否存在阻断性弹窗。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "expected_state": _prop("string", "期望达成的界面状态描述"),
                        "region": {"description": "可选裁剪区域"},
                    },
                    ["expected_state"],
                ),
            },
        ],
    },
    "autocad": {
        "brick_id": "autocad",
        "name": "AutoCAD 2020 无头绘图引擎",
        "version": "1.0.0",
        "brick_type": "tool_brick",
        "driver_mode": "cli",
        "cost_tier": "local_zero",
        "description": "基于本机 AutoCAD 官方无头命令行引擎 accoreconsole.exe 的本地零成本 CAD 积木：支持声明式绘制几何图形、执行 .scr 脚本以及 .dxf/.dwg 转换。",
        "keywords": ["autocad", "cad", "dwg", "dxf", "scr", "draw"],
        "timeout_seconds": 90,
        "actions": [
            {
                "name": "draw_geometry",
                "description": "使用声明式几何列表（circle/line/rectangle/text）后台静默绘制 2D 图纸并输出 .dwg/.dxf。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "output_path": _prop("string", "输出图纸路径"),
                        "shapes": _prop("array", "几何实体列表", items={"type": "object"}),
                        "add_centerlines": _prop("boolean", "是否自动添加中心线"),
                        "dwg_version": _prop("string", "输出 DWG 版本", enum=["2018", "2013", "2010", "2007"]),
                        "overwrite": _prop("boolean", "是否覆盖已有文件"),
                    },
                    ["output_path", "shapes"],
                ),
            },
            {
                "name": "run_script",
                "description": "在工作区后台静默执行 AutoCAD .scr 命令脚本。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "script_text": _prop("string", "内联 AutoCAD 命令脚本"),
                        "script_path": _prop("string", "已有 .scr 脚本路径"),
                        "input_dwg": _prop("string", "可选输入图纸路径"),
                        "output_path": _prop("string", "可选输出图纸路径"),
                        "dwg_version": _prop("string", "DWG 版本", enum=["2018", "2013", "2010", "2007"]),
                        "overwrite": _prop("boolean", "是否覆盖已有文件"),
                    },
                    [],
                ),
            },
            {
                "name": "convert_dxf_dwg",
                "description": "使用 AutoCAD 无头引擎将 .dxf 转为 .dwg 或将 .dwg 转为 .dxf。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "input_path": _prop("string", "源 .dxf 或 .dwg 路径"),
                        "output_path": _prop("string", "目标 .dwg 或 .dxf 路径"),
                        "dwg_version": _prop("string", "DWG 版本", enum=["2018", "2013", "2010", "2007"]),
                        "overwrite": _prop("boolean", "是否覆盖已有文件"),
                    },
                    ["input_path", "output_path"],
                ),
            },
            {
                "name": "modify_external_dwg",
                "description": "高风险：对工作区外部现有 .dwg 图纸执行脚本并修改保存（需人工审批）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "target_dwg": _prop("string", "外部 .dwg 绝对路径"),
                        "script_text": _prop("string", "AutoCAD 命令脚本"),
                        "backup_before_edit": _prop("boolean", "修改前是否生成 .bak 备份"),
                    },
                    ["target_dwg", "script_text"],
                ),
            },
        ],
    },
    "workbuddy": {
        "brick_id": "workbuddy",
        "name": "腾讯 WorkBuddy 免费额度打工仔积木",
        "version": "0.1.0",
        "brick_type": "worker_ai_brick",
        "driver_mode": "dual_cli_uia",
        "cost_tier": "free_quota",
        "description": "异步委派耗时写作、代码生成、资料汇总任务给腾讯 WorkBuddy（消耗免费月度积分，零云端 API 费用）。支持 CLI 优先、UIA 桌面自动降级。",
        "keywords": ["workbuddy", "codebuddy", "free_quota", "worker", "draft", "coding"],
        "timeout_seconds": 300,
        "actions": [
            {
                "name": "dispatch_task",
                "description": "向 WorkBuddy 派发工作区内的写作/编程/整理子任务，要求产物写入指定 dropoff 目录。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "job_id": _prop("string", "唯一作业编号，例如 wb_20261208_01"),
                        "prompt": _prop("string", "发给 WorkBuddy 的完整中文任务提示词与输出要求"),
                        "output_dir": _prop("string", "要求产物写入的 dropoff 目录路径"),
                        "channel": _prop("string", "执行通道：优先 cli，失败时回退 uia", enum=["cli", "uia"]),
                        "timeout_seconds": _prop("integer", "等待超时秒数"),
                    },
                    ["job_id", "prompt", "output_dir"],
                ),
            },
            {
                "name": "check_job_artifacts",
                "description": "检查 WorkBuddy 指定作业的 dropoff 产物目录，返回已生成的文件清单与摘要。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "job_id": _prop("string", "要检查的作业编号"),
                        "output_dir": _prop("string", "作业对应的 dropoff 目录路径"),
                    },
                    ["job_id", "output_dir"],
                ),
            },
            {
                "name": "dispatch_system_task",
                "description": "向 WorkBuddy 派发涉及修改工作区之外文件或执行系统级变更的任务（必须人工审批）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "job_id": _prop("string", "唯一作业编号"),
                        "prompt": _prop("string", "系统级任务说明"),
                        "target_dir": _prop("string", "涉及变更的外部目标目录"),
                        "channel": _prop("string", "执行通道", enum=["cli", "uia"]),
                    },
                    ["job_id", "prompt", "target_dir"],
                ),
            },
        ],
    },
    "mcp_bridge": {
        "brick_id": "mcp_bridge",
        "name": "标准 MCP 工具桥接积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "mcp",
        "cost_tier": "local_zero",
        "description": "通过 stdio JSON-RPC 接入本地配置的外部 MCP 服务器。",
        "keywords": ["mcp", "jsonrpc", "bridge", "external_tools"],
        "timeout_seconds": 60,
        "actions": [
            {
                "name": "list_mcp_servers",
                "description": "列出 servers.json 中已注册的本地 MCP 服务列表。",
                "risk_level": "safe",
                "parameters": _schema({}, []),
            },
            {
                "name": "list_mcp_tools",
                "description": "获取指定 MCP 服务暴露的工具定义清单。",
                "risk_level": "safe",
                "parameters": _schema(
                    {"server_name": _prop("string", "MCP 服务名称")},
                    ["server_name"],
                ),
            },
            {
                "name": "call_mcp_tool",
                "description": "调用外部 MCP 服务器的指定工具（因可能产生外部副作用，需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "server_name": _prop("string", "MCP 服务名称"),
                        "tool_name": _prop("string", "工具名"),
                        "arguments": _prop("object", "工具参数对象"),
                    },
                    ["server_name", "tool_name", "arguments"],
                ),
            },
        ],
    },
}


# ---------------------------------------------------------------------------
# 2. TRAIN-ONLY SYNTHETIC BRICKS (26 distinct bricks — NEVER in eval.jsonl)
# ---------------------------------------------------------------------------

TRAIN_SYNTHETIC_BRICKS: dict[str, dict[str, Any]] = {
    "matlab_runner": {
        "brick_id": "matlab_runner",
        "name": "MATLAB/Simulink 仿真执行积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "cli",
        "cost_tier": "local_zero",
        "description": "无头模式运行 MATLAB .m 仿真脚本，导出 PID/Bode 曲线图与仿真 CSV。",
        "keywords": ["matlab", "simulink", "pid", "bode", "control"],
        "timeout_seconds": 180,
        "actions": [
            {
                "name": "run_m_script",
                "description": "以 batch 模式运行指定 .m 脚本并将输出日志与图像保存至目标目录。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "script_path": _prop("string", ".m 脚本路径"),
                        "output_dir": _prop("string", "图表与 CSV 输出目录"),
                        "params_json": _prop("string", "可选仿真参数 JSON 字符串"),
                    },
                    ["script_path", "output_dir"],
                ),
            },
            {
                "name": "export_simulink_plot",
                "description": "运行 Simulink 模型并导出指定 Scope 信号的高清 PNG 波形。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "model_path": _prop("string", ".slx 模型路径"),
                        "stop_time": _prop("number", "仿真终止时间（秒）"),
                        "output_png": _prop("string", "导出 PNG 路径"),
                    },
                    ["model_path", "stop_time", "output_png"],
                ),
            },
            {
                "name": "clear_workspace_cache",
                "description": "清理 MATLAB 缓存目录与旧 slprj 编译产物（需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {"cache_dir": _prop("string", "要清理的缓存目录")},
                    ["cache_dir"],
                ),
            },
            {
                "name": "modify_license_file",
                "description": "修改或替换系统 MATLAB 许可证文件（永久禁止）。",
                "risk_level": "blocked",
                "parameters": _schema(
                    {"license_path": _prop("string", "许可证路径")},
                    ["license_path"],
                ),
            },
        ],
    },
    "ffmpeg_media": {
        "brick_id": "ffmpeg_media",
        "name": "FFmpeg 音视频批处理积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "cli",
        "cost_tier": "local_zero",
        "description": "调用本地 FFmpeg 提取网课音频、剪辑演示视频、压缩实验录像。",
        "keywords": ["ffmpeg", "video", "audio", "mp4", "wav"],
        "timeout_seconds": 180,
        "actions": [
            {
                "name": "extract_audio",
                "description": "从视频中无损或重采样提取 16kHz 单声道 WAV 音频用于语音转写。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "input_video": _prop("string", "源视频路径"),
                        "output_audio": _prop("string", "输出音频路径"),
                        "sample_rate": _prop("integer", "采样率，例如 16000"),
                    },
                    ["input_video", "output_audio"],
                ),
            },
            {
                "name": "trim_video",
                "description": "按起止时间戳截取视频片段。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "input_video": _prop("string", "源视频路径"),
                        "start_time": _prop("string", "开始时间 HH:MM:SS"),
                        "end_time": _prop("string", "结束时间 HH:MM:SS"),
                        "output_video": _prop("string", "输出视频路径"),
                    },
                    ["input_video", "start_time", "end_time", "output_video"],
                ),
            },
            {
                "name": "overwrite_source_media",
                "description": "就地压缩并覆盖原始录像文件（不可逆，需确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "source_path": _prop("string", "原始媒体路径"),
                        "crf": _prop("integer", "H.264 压缩质量 CRF 值 18-28"),
                    },
                    ["source_path", "crf"],
                ),
            },
        ],
    },
    "sqlite_tool": {
        "brick_id": "sqlite_tool",
        "name": "SQLite 本地数据库检索积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "python",
        "cost_tier": "local_zero",
        "description": "只读查询本地 SQLite 实验数据库或导出表数据为 CSV。",
        "keywords": ["sqlite", "sql", "database", "csv"],
        "timeout_seconds": 45,
        "actions": [
            {
                "name": "query_select",
                "description": "执行只读 SELECT 查询并返回前 N 行结果。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "db_path": _prop("string", "SQLite .db 文件路径"),
                        "sql": _prop("string", "仅限 SELECT 开头的查询语句"),
                        "limit": _prop("integer", "最大返回行数"),
                    },
                    ["db_path", "sql"],
                ),
            },
            {
                "name": "export_table_csv",
                "description": "将指定数据表完整导出为 UTF-8 CSV 文件。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "db_path": _prop("string", "SQLite 文件路径"),
                        "table_name": _prop("string", "表名"),
                        "output_csv": _prop("string", "输出 CSV 路径"),
                    },
                    ["db_path", "table_name", "output_csv"],
                ),
            },
            {
                "name": "execute_write_sql",
                "description": "执行 INSERT/UPDATE 写入语句修改数据库记录（需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "db_path": _prop("string", "SQLite 文件路径"),
                        "sql": _prop("string", "写入 SQL 语句"),
                    },
                    ["db_path", "sql"],
                ),
            },
            {
                "name": "drop_database",
                "description": "清空并删除整个数据库表结构与文件（永久禁止）。",
                "risk_level": "blocked",
                "parameters": _schema({"db_path": _prop("string", "数据库路径")}, ["db_path"]),
            },
        ],
    },
    "latex_builder": {
        "brick_id": "latex_builder",
        "name": "LaTeX 论文编译与参考文献校验积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "cli",
        "cost_tier": "local_zero",
        "description": "使用 XeLaTeX/BibTeX 编译课程论文与实验报告 PDF 并检测缺失引用。",
        "keywords": ["latex", "xelatex", "bibtex", "thesis", "pdf"],
        "timeout_seconds": 120,
        "actions": [
            {
                "name": "compile_pdf",
                "description": "编译主 .tex 文件并在输出目录生成 PDF。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "tex_path": _prop("string", "主 .tex 文件路径"),
                        "engine": _prop("string", "编译引擎", enum=["xelatex", "pdflatex", "lualatex"]),
                        "output_dir": _prop("string", "PDF 输出目录"),
                    },
                    ["tex_path", "engine", "output_dir"],
                ),
            },
            {
                "name": "check_bib_refs",
                "description": "扫描 .tex 与 .bib 文件，报告未定义或重复的引用键。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "tex_path": _prop("string", ".tex 文件路径"),
                        "bib_path": _prop("string", ".bib 文件路径"),
                    },
                    ["tex_path", "bib_path"],
                ),
            },
            {
                "name": "clean_aux_files",
                "description": "批量删除项目目录下的 .aux/.log/.bbl 等辅助文件（需确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {"project_dir": _prop("string", "LaTeX 项目目录")},
                    ["project_dir"],
                ),
            },
        ],
    },
    "doubao_worker": {
        "brick_id": "doubao_worker",
        "name": "豆包桌面端免费额度写作打工积木",
        "version": "0.1.0",
        "brick_type": "worker_ai_brick",
        "driver_mode": "dual_cli_uia",
        "cost_tier": "free_quota",
        "description": "调用豆包免费额度撰写中文报告草稿、课程总结与通俗讲解。",
        "keywords": ["doubao", "worker", "free_quota", "writing"],
        "timeout_seconds": 240,
        "actions": [
            {
                "name": "dispatch_writing_job",
                "description": "向豆包派发中文初稿撰写任务并将结果落盘至 dropoff 目录。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "job_id": _prop("string", "作业编号"),
                        "topic": _prop("string", "写作主题与大纲要求"),
                        "output_dir": _prop("string", "产物保存目录"),
                        "channel": _prop("string", "通道选择", enum=["cli", "uia"]),
                    },
                    ["job_id", "topic", "output_dir"],
                ),
            },
            {
                "name": "check_job_artifacts",
                "description": "检查豆包写作任务生成的 Markdown 产物。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "job_id": _prop("string", "作业编号"),
                        "output_dir": _prop("string", "产物目录"),
                    },
                    ["job_id", "output_dir"],
                ),
            },
            {
                "name": "batch_publish_draft",
                "description": "将生成的草稿直接公开发布至外部内容平台（需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "draft_path": _prop("string", "草稿文件路径"),
                        "platform": _prop("string", "目标平台名称"),
                    },
                    ["draft_path", "platform"],
                ),
            },
        ],
    },
    "kimi_worker": {
        "brick_id": "kimi_worker",
        "name": "Kimi 长文档摘要免费额度打工积木",
        "version": "0.1.0",
        "brick_type": "worker_ai_brick",
        "driver_mode": "cdp",
        "cost_tier": "free_quota",
        "description": "利用 Kimi 免费长上下文额度批量精读英文论文与技术手册并导出摘要表。",
        "keywords": ["kimi", "pdf", "paper", "free_quota", "summary"],
        "timeout_seconds": 240,
        "actions": [
            {
                "name": "summarize_long_pdf",
                "description": "上传本地 PDF 给 Kimi 生成分章节中文精读摘要。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "pdf_path": _prop("string", "本地 PDF 路径"),
                        "focus_questions": _prop("array", "重点提取的问题清单", items={"type": "string"}),
                        "output_md": _prop("string", "摘要输出 Markdown 路径"),
                    },
                    ["pdf_path", "output_md"],
                ),
            },
            {
                "name": "extract_paper_table",
                "description": "从多篇文献中抽取方法对比表格为 JSON/CSV。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "pdf_paths": _prop("array", "PDF 路径列表", items={"type": "string"}),
                        "columns": _prop("array", "对比表列名", items={"type": "string"}),
                        "output_csv": _prop("string", "输出 CSV 路径"),
                    },
                    ["pdf_paths", "columns", "output_csv"],
                ),
            },
        ],
    },
    "trae_cli": {
        "brick_id": "trae_cli",
        "name": "Trae CLI 免费额度代码助手积木",
        "version": "0.1.0",
        "brick_type": "worker_ai_brick",
        "driver_mode": "cli",
        "cost_tier": "free_quota",
        "description": "调用 Trae 免费额度生成脚本补丁、单元测试和代码重构方案。",
        "keywords": ["trae", "coding", "patch", "free_quota"],
        "timeout_seconds": 240,
        "actions": [
            {
                "name": "generate_code_patch",
                "description": "根据需求生成统一 diff 补丁文件而不直接改动源仓库。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "repo_dir": _prop("string", "项目目录"),
                        "task_prompt": _prop("string", "编码需求描述"),
                        "patch_output_path": _prop("string", "补丁输出 .diff 路径"),
                    },
                    ["repo_dir", "task_prompt", "patch_output_path"],
                ),
            },
            {
                "name": "apply_repo_refactor",
                "description": "直接在代码仓库就地应用批量重构修改（需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "repo_dir": _prop("string", "代码目录"),
                        "patch_path": _prop("string", "补丁文件路径"),
                    },
                    ["repo_dir", "patch_path"],
                ),
            },
        ],
    },
    "git_ops": {
        "brick_id": "git_ops",
        "name": "本地 Git 版本控制积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "cli",
        "cost_tier": "local_zero",
        "description": "检查仓库状态、生成变更摘要，本地提交需确认，禁止强制推送。",
        "keywords": ["git", "diff", "commit", "version"],
        "timeout_seconds": 45,
        "actions": [
            {
                "name": "git_status",
                "description": "查看工作区修改文件与分支状态。",
                "risk_level": "safe",
                "parameters": _schema({"repo_dir": _prop("string", "Git 仓库路径")}, ["repo_dir"]),
            },
            {
                "name": "git_diff_summary",
                "description": "统计当前未提交改动的行数与文件列表。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "repo_dir": _prop("string", "Git 仓库路径"),
                        "staged": _prop("boolean", "是否仅看暂存区"),
                    },
                    ["repo_dir"],
                ),
            },
            {
                "name": "git_commit",
                "description": "暂存指定路径并创建本地 Git 提交（需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "repo_dir": _prop("string", "Git 仓库路径"),
                        "message": _prop("string", "提交信息"),
                        "paths": _prop("array", "要暂存的相对路径列表", items={"type": "string"}),
                    },
                    ["repo_dir", "message"],
                ),
            },
            {
                "name": "git_force_push",
                "description": "对远程主分支执行 git push --force（永久禁止）。",
                "risk_level": "blocked",
                "parameters": _schema(
                    {
                        "repo_dir": _prop("string", "Git 仓库路径"),
                        "branch": _prop("string", "目标分支"),
                    },
                    ["repo_dir", "branch"],
                ),
            },
        ],
    },
    "pdf_translator": {
        "brick_id": "pdf_translator",
        "name": "学术 PDF 双语对照生成积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "python",
        "cost_tier": "local_zero",
        "description": "切分英文外文文献章节并输出中英对照 Markdown。",
        "keywords": ["pdf", "translate", "bilingual", "paper"],
        "timeout_seconds": 120,
        "actions": [
            {
                "name": "extract_sections",
                "description": "按标题层级抽取英文 PDF 章节与公式占位符。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "pdf_path": _prop("string", "源 PDF 路径"),
                        "output_json": _prop("string", "章节结构输出 JSON 路径"),
                    },
                    ["pdf_path", "output_json"],
                ),
            },
            {
                "name": "build_bilingual_md",
                "description": "将原文与译文段落合成为双语对照 Markdown 文档。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "sections_json": _prop("string", "章节结构 JSON 路径"),
                        "output_md": _prop("string", "双语 Markdown 输出路径"),
                        "glossary_terms": _prop("array", "专业术语保留词表", items={"type": "string"}),
                    },
                    ["sections_json", "output_md"],
                ),
            },
            {
                "name": "replace_original_pdf",
                "description": "用译文版本直接覆盖原始英文 PDF（需确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "original_pdf": _prop("string", "原 PDF 路径"),
                        "translated_pdf": _prop("string", "新 PDF 路径"),
                    },
                    ["original_pdf", "translated_pdf"],
                ),
            },
        ],
    },
    "anki_cards": {
        "brick_id": "anki_cards",
        "name": "期末复习 Anki 闪卡打包积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "python",
        "cost_tier": "local_zero",
        "description": "将课程高频考点 JSON/Markdown 转为可导入 Anki 的 .apkg 卡组。",
        "keywords": ["anki", "flashcard", "apkg", "exam", "study"],
        "timeout_seconds": 60,
        "actions": [
            {
                "name": "build_apkg",
                "description": "将问答条目列表打包为 Anki .apkg 文件。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "deck_name": _prop("string", "卡组名称"),
                        "cards_json_path": _prop("string", "问答 JSON 文件路径"),
                        "output_apkg": _prop("string", "输出 .apkg 路径"),
                    },
                    ["deck_name", "cards_json_path", "output_apkg"],
                ),
            },
            {
                "name": "sync_overwrite_deck",
                "description": "直接覆盖本地 Anki 用户配置库中的同名卡组（需确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "deck_name": _prop("string", "目标卡组名"),
                        "apkg_path": _prop("string", "导入 .apkg 路径"),
                    },
                    ["deck_name", "apkg_path"],
                ),
            },
        ],
    },
    "solidworks_export": {
        "brick_id": "solidworks_export",
        "name": "SolidWorks 装配体 BOM 与模型导出积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "uia",
        "cost_tier": "local_zero",
        "description": "从 SolidWorks 装配体导出零件 BOM 表格与标准 STEP 交换文件。",
        "keywords": ["solidworks", "cad", "bom", "step", "assembly"],
        "timeout_seconds": 150,
        "actions": [
            {
                "name": "export_bom_xlsx",
                "description": "将当前装配体材料明细表导出为 Excel 文件。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "assembly_path": _prop("string", ".SLDASM 装配体路径"),
                        "output_xlsx": _prop("string", "输出 BOM .xlsx 路径"),
                        "include_subassemblies": _prop("boolean", "是否展开子装配体"),
                    },
                    ["assembly_path", "output_xlsx"],
                ),
            },
            {
                "name": "export_step_model",
                "description": "将三维零件/装配体导出为 AP214 STEP 文件。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "model_path": _prop("string", ".SLDPRT 或 .SLDASM 路径"),
                        "output_step": _prop("string", "输出 .step 路径"),
                    },
                    ["model_path", "output_step"],
                ),
            },
            {
                "name": "batch_save_overwrite",
                "description": "批量覆写升级原 SolidWorks 源文件版本（不可逆，需确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {"folder_path": _prop("string", "模型文件夹路径")},
                    ["folder_path"],
                ),
            },
        ],
    },
    "stm32_flasher": {
        "brick_id": "stm32_flasher",
        "name": "STM32CubeProgrammer 固件检测与烧录积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "cli",
        "cost_tier": "local_zero",
        "description": "检查 ST-Link 连接与 ELF 体积，烧录固件需确认，禁止开启不可逆读保护。",
        "keywords": ["stm32", "stlink", "firmware", "elf", "mcu"],
        "timeout_seconds": 90,
        "actions": [
            {
                "name": "check_stlink_probe",
                "description": "检测已连接的 ST-Link 调试器序列号与目标芯片 ID。",
                "risk_level": "safe",
                "parameters": _schema({"interface": _prop("string", "调试接口", enum=["SWD", "JTAG"])}, ["interface"]),
            },
            {
                "name": "inspect_elf_size",
                "description": "统计固件 .elf 的 Flash 与 RAM 占用字节数。",
                "risk_level": "safe",
                "parameters": _schema({"elf_path": _prop("string", "固件 .elf 路径")}, ["elf_path"]),
            },
            {
                "name": "flash_firmware",
                "description": "向 STM32 单片机擦除并烧录新固件（涉及硬件写入，需确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "hex_path": _prop("string", "固件 .hex/.bin 路径"),
                        "verify": _prop("boolean", "烧录后是否校验"),
                        "reset_after": _prop("boolean", "烧录后是否复位运行"),
                    },
                    ["hex_path"],
                ),
            },
            {
                "name": "lock_rdp_level2",
                "description": "写入 Option Bytes 开启永久锁死 RDP Level 2（永久禁止）。",
                "risk_level": "blocked",
                "parameters": _schema({"chip_id": _prop("string", "芯片型号")}, ["chip_id"]),
            },
        ],
    },
    "csv_profiler": {
        "brick_id": "csv_profiler",
        "name": "传感器与实验 CSV 数据分析积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "python",
        "cost_tier": "local_zero",
        "description": "快速统计实验 CSV 均值、方差、异常值并绘制时序曲线。",
        "keywords": ["csv", "sensor", "plot", "statistics", "experiment"],
        "timeout_seconds": 60,
        "actions": [
            {
                "name": "profile_columns",
                "description": "计算 CSV 数值列的缺失率、均值、标准差与极值。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "csv_path": _prop("string", "CSV 文件路径"),
                        "delimiter": _prop("string", "分隔符，默认 ,"),
                        "encoding": _prop("string", "文件编码，默认 utf-8"),
                    },
                    ["csv_path"],
                ),
            },
            {
                "name": "plot_time_series",
                "description": "按时间列绘制指定通道曲线图并保存为 PNG。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "csv_path": _prop("string", "CSV 文件路径"),
                        "x_col": _prop("string", "横轴列名"),
                        "y_cols": _prop("array", "纵轴信号列名列表", items={"type": "string"}),
                        "output_png": _prop("string", "输出 PNG 路径"),
                    },
                    ["csv_path", "x_col", "y_cols", "output_png"],
                ),
            },
        ],
    },
    "ocr_scanner": {
        "brick_id": "ocr_scanner",
        "name": "本地 OCR 板书与扫描件识别积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "python",
        "cost_tier": "local_zero",
        "description": "使用本地轻量化 OCR 识别课堂板书照片与扫描讲义文字。",
        "keywords": ["ocr", "image", "scan", "notes"],
        "timeout_seconds": 120,
        "actions": [
            {
                "name": "batch_scan_folder",
                "description": "批量识别目录下 PNG/JPG 图片并输出合并文本文件。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "image_dir": _prop("string", "图片目录路径"),
                        "lang": _prop("string", "识别语种", enum=["ch", "en", "ch_en"]),
                        "output_md": _prop("string", "输出 Markdown 路径"),
                    },
                    ["image_dir", "output_md"],
                ),
            },
            {
                "name": "delete_raw_scans",
                "description": "删除识别完成后的原始照片文件（需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema({"image_dir": _prop("string", "原图目录")}, ["image_dir"]),
            },
        ],
    },
    "markdown_slides": {
        "brick_id": "markdown_slides",
        "name": "Marp Markdown 幻灯片渲染积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "cli",
        "cost_tier": "local_zero",
        "description": "将答辩与汇报 Markdown 直接渲染为 PDF 或 PPTX。",
        "keywords": ["marp", "slides", "markdown", "pptx", "pdf"],
        "timeout_seconds": 90,
        "actions": [
            {
                "name": "render_slides_pptx",
                "description": "将 Marp Markdown 渲染为可编辑 PPTX 文件。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "input_md": _prop("string", "源 Markdown 路径"),
                        "output_pptx": _prop("string", "输出 PPTX 路径"),
                        "theme": _prop("string", "主题名", enum=["default", "gaia", "uncover"]),
                    },
                    ["input_md", "output_pptx"],
                ),
            },
            {
                "name": "publish_gh_pages",
                "description": "将渲染后的静态演示页推送发布至 GitHub Pages（需确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "build_dir": _prop("string", "静态输出目录"),
                        "repo_url": _prop("string", "目标仓库地址"),
                    },
                    ["build_dir", "repo_url"],
                ),
            },
        ],
    },
    "conda_env_mgr": {
        "brick_id": "conda_env_mgr",
        "name": "E 盘 Python 虚拟环境检查积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "cli",
        "cost_tier": "local_zero",
        "description": "列举 E 盘 Conda/venv 环境与依赖清单，禁止修改系统 PATH。",
        "keywords": ["conda", "venv", "pip", "environment"],
        "timeout_seconds": 60,
        "actions": [
            {
                "name": "export_requirements",
                "description": "导出指定环境的包版本清单至 requirements 文本。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "env_path": _prop("string", "虚拟环境目录"),
                        "output_txt": _prop("string", "导出清单文件路径"),
                    },
                    ["env_path", "output_txt"],
                ),
            },
            {
                "name": "remove_env",
                "description": "彻底删除指定虚拟环境目录（需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema({"env_path": _prop("string", "要删除的环境目录")}, ["env_path"]),
            },
            {
                "name": "modify_system_path",
                "description": "改写 Windows 注册表全局系统环境变量 PATH（永久禁止）。",
                "risk_level": "blocked",
                "parameters": _schema({"new_entry": _prop("string", "新增 PATH 项")}, ["new_entry"]),
            },
        ],
    },
    "image_batch": {
        "brick_id": "image_batch",
        "name": "论文插图拼接与分辨率调整积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "python",
        "cost_tier": "local_zero",
        "description": "将多张仿真结果图按网格拼接为出版级 300 DPI 组合图。",
        "keywords": ["image", "pillow", "figure", "grid", "dpi"],
        "timeout_seconds": 60,
        "actions": [
            {
                "name": "make_figure_grid",
                "description": "按行列排布拼接多张子图并添加 (a)(b)(c) 标号。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "image_paths": _prop("array", "子图路径列表", items={"type": "string"}),
                        "rows": _prop("integer", "网格行数"),
                        "cols": _prop("integer", "网格列数"),
                        "output_png": _prop("string", "拼图输出路径"),
                    },
                    ["image_paths", "rows", "cols", "output_png"],
                ),
            },
            {
                "name": "overwrite_originals",
                "description": "批量原地压缩并覆盖原始实验图像（需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "folder_path": _prop("string", "图片目录"),
                        "max_width_px": _prop("integer", "最大宽度像素"),
                    },
                    ["folder_path", "max_width_px"],
                ),
            },
        ],
    },
    "zotero_bib": {
        "brick_id": "zotero_bib",
        "name": "Zotero 本地文献库检索与国标导出积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "python",
        "cost_tier": "local_zero",
        "description": "按主题词检索本地 Zotero 文献条目并导出 GB/T 7714 格式 BibTeX。",
        "keywords": ["zotero", "citation", "bibtex", "gbt7714"],
        "timeout_seconds": 45,
        "actions": [
            {
                "name": "export_gbt7714_bib",
                "description": "按分类集合导出符合国标格式的参考文献 .bib 文件。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "collection_name": _prop("string", "Zotero 文献集合名"),
                        "output_bib": _prop("string", "导出 .bib 路径"),
                    },
                    ["collection_name", "output_bib"],
                ),
            },
            {
                "name": "merge_duplicate_items",
                "description": "直接修改本地 Zotero 数据库合并重复文献条目（需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {"zotero_db_path": _prop("string", "zotero.sqlite 路径")},
                    ["zotero_db_path"],
                ),
            },
        ],
    },
    "wechat_notes": {
        "brick_id": "wechat_notes",
        "name": "微信接收课件本地归档积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "uia",
        "cost_tier": "local_zero",
        "description": "仅归档本地已下载的课程文件，严禁自动向微信群发送消息。",
        "keywords": ["wechat", "course", "archive", "materials"],
        "timeout_seconds": 45,
        "actions": [
            {
                "name": "index_received_files",
                "description": "扫描本地微信文件缓存目录中最近接收的课件并生成索引清单。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "recv_dir": _prop("string", "本地微信文件目录"),
                        "days_back": _prop("integer", "回溯天数"),
                        "output_json": _prop("string", "索引输出路径"),
                    },
                    ["recv_dir", "output_json"],
                ),
            },
            {
                "name": "send_group_message",
                "description": "向微信群聊自动发送消息（永久禁止）。",
                "risk_level": "blocked",
                "parameters": _schema(
                    {
                        "group_name": _prop("string", "群名称"),
                        "text": _prop("string", "消息正文"),
                    },
                    ["group_name", "text"],
                ),
            },
        ],
    },
    "yuanbao_worker": {
        "brick_id": "yuanbao_worker",
        "name": "腾讯元宝免费联网调研打工积木",
        "version": "0.1.0",
        "brick_type": "worker_ai_brick",
        "driver_mode": "cdp",
        "cost_tier": "free_quota",
        "description": "使用腾讯元宝免费联网搜索额度整理行业资料与选型对比。",
        "keywords": ["yuanbao", "search", "free_quota", "worker"],
        "timeout_seconds": 210,
        "actions": [
            {
                "name": "dispatch_research_brief",
                "description": "提交联网调研主题并保存元宝生成的带来源简报至 dropoff 目录。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "job_id": _prop("string", "作业编号"),
                        "query": _prop("string", "调研主题与对比维度"),
                        "output_md": _prop("string", "简报保存路径"),
                    },
                    ["job_id", "query", "output_md"],
                ),
            },
            {
                "name": "clear_history",
                "description": "清空元宝历史会话记录（需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema({"older_than_days": _prop("integer", "清理多少天前的记录")}, ["older_than_days"]),
            },
        ],
    },
    "qwen_cli_worker": {
        "brick_id": "qwen_cli_worker",
        "name": "Qwen Code CLI 免费额度代码工匠积木",
        "version": "0.1.0",
        "brick_type": "worker_ai_brick",
        "driver_mode": "cli",
        "cost_tier": "free_quota",
        "description": "利用 Qwen Code 免费额度编写自动化脚本、文档与测试样例。",
        "keywords": ["qwen", "cli", "free_quota", "code"],
        "timeout_seconds": 240,
        "actions": [
            {
                "name": "dispatch_code_task",
                "description": "向 Qwen Code CLI 派发独立脚本生成任务至 dropoff 目录。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "job_id": _prop("string", "作业编号"),
                        "instruction": _prop("string", "代码任务描述"),
                        "output_dir": _prop("string", "代码输出目录"),
                    },
                    ["job_id", "instruction", "output_dir"],
                ),
            },
            {
                "name": "execute_shell_fix",
                "description": "允许 Qwen CLI 在项目目录直接执行修复命令（需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "repo_dir": _prop("string", "仓库目录"),
                        "fix_command": _prop("string", "拟执行命令"),
                    },
                    ["repo_dir", "fix_command"],
                ),
            },
        ],
    },
    "zip_archiver": {
        "brick_id": "zip_archiver",
        "name": "课程交付压缩包与哈希校验积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "python",
        "cost_tier": "local_zero",
        "description": "打包实验报告与源码提交包并生成 SHA-256 校验值。",
        "keywords": ["zip", "archive", "sha256", "bundle"],
        "timeout_seconds": 60,
        "actions": [
            {
                "name": "create_zip_bundle",
                "description": "将指定文件列表打包为规范命名的 ZIP 压缩包。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "source_paths": _prop("array", "待打包路径列表", items={"type": "string"}),
                        "output_zip": _prop("string", "输出 .zip 路径"),
                    },
                    ["source_paths", "output_zip"],
                ),
            },
            {
                "name": "verify_archive_sha256",
                "description": "计算压缩包 SHA-256 并校验完整性。",
                "risk_level": "safe",
                "parameters": _schema({"zip_path": _prop("string", "待校验 .zip 路径")}, ["zip_path"]),
            },
            {
                "name": "extract_overwrite",
                "description": "解压压缩包并强制覆盖目标目录已有文件（需确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "zip_path": _prop("string", ".zip 路径"),
                        "dest_dir": _prop("string", "目标解压目录"),
                    },
                    ["zip_path", "dest_dir"],
                ),
            },
        ],
    },
    "regex_log_analyzer": {
        "brick_id": "regex_log_analyzer",
        "name": "系统与实验日志异常解析积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "python",
        "cost_tier": "local_zero",
        "description": "按正则筛选错误行、统计时延 P95/P99 并输出汇总 JSON。",
        "keywords": ["log", "regex", "latency", "error"],
        "timeout_seconds": 60,
        "actions": [
            {
                "name": "extract_error_lines",
                "description": "从大日志文件中筛选匹配错误模式的记录。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "log_path": _prop("string", "日志文件路径"),
                        "pattern": _prop("string", "正则表达式"),
                        "output_json": _prop("string", "输出 JSON 路径"),
                    },
                    ["log_path", "pattern", "output_json"],
                ),
            },
            {
                "name": "truncate_log_file",
                "description": "清空生产或历史日志文件（不可逆，需确认）。",
                "risk_level": "confirm",
                "parameters": _schema({"log_path": _prop("string", "待清空日志路径")}, ["log_path"]),
            },
        ],
    },
    "obsidian_vault": {
        "brick_id": "obsidian_vault",
        "name": "Obsidian 本地知识库双向链接积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "python",
        "cost_tier": "local_zero",
        "description": "检索本地 Obsidian 笔记库并追加学习卡片与双向链接。",
        "keywords": ["obsidian", "markdown", "vault", "notes"],
        "timeout_seconds": 45,
        "actions": [
            {
                "name": "append_daily_note",
                "description": "向指定日期笔记追加结构化学习摘要。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "vault_dir": _prop("string", "Vault 根目录"),
                        "date_str": _prop("string", "日期 YYYY-MM-DD"),
                        "markdown_block": _prop("string", "要追加的 Markdown 内容"),
                    },
                    ["vault_dir", "date_str", "markdown_block"],
                ),
            },
            {
                "name": "bulk_rename_vault",
                "description": "批量重命名整个知识库笔记文件并重写链接（高风险，需确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "vault_dir": _prop("string", "Vault 根目录"),
                        "rule_pattern": _prop("string", "重命名规则"),
                    },
                    ["vault_dir", "rule_pattern"],
                ),
            },
        ],
    },
    "jupyter_runner": {
        "brick_id": "jupyter_runner",
        "name": "Jupyter Notebook 无头复现执行积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "cli",
        "cost_tier": "local_zero",
        "description": "无头顺序运行 .ipynb 实验笔记本并导出 HTML/PDF 报告。",
        "keywords": ["jupyter", "ipynb", "nbconvert", "reproduce"],
        "timeout_seconds": 180,
        "actions": [
            {
                "name": "execute_notebook",
                "description": "按序执行指定 .ipynb 并将带输出的副本保存至新路径。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "input_ipynb": _prop("string", "输入 .ipynb 路径"),
                        "output_ipynb": _prop("string", "输出 .ipynb 路径"),
                        "timeout_per_cell": _prop("integer", "单单元格超时秒数"),
                    },
                    ["input_ipynb", "output_ipynb"],
                ),
            },
            {
                "name": "clear_all_outputs",
                "description": "原地清空原始 Notebook 全部运行结果与图像缓存（需确认）。",
                "risk_level": "confirm",
                "parameters": _schema({"ipynb_path": _prop("string", ".ipynb 路径")}, ["ipynb_path"]),
            },
        ],
    },
    "cad_dxf_inspector": {
        "brick_id": "cad_dxf_inspector",
        "name": "AutoCAD DXF 图层与孔径尺寸巡检积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "python",
        "cost_tier": "local_zero",
        "description": "解析机械零件 DXF 图纸的图层、孔位数量与公差标注并导出明细表。",
        "keywords": ["dxf", "cad", "drawing", "mechanical", "tolerance"],
        "timeout_seconds": 60,
        "actions": [
            {
                "name": "export_dimension_table",
                "description": "提取 DXF 图纸中的尺寸与孔径清单为 CSV。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "dxf_path": _prop("string", "DXF 文件路径"),
                        "output_csv": _prop("string", "尺寸清单输出 CSV 路径"),
                    },
                    ["dxf_path", "output_csv"],
                ),
            },
            {
                "name": "modify_dxf_entities",
                "description": "直接改写原 DXF 图纸中的实体坐标与图层（需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "dxf_path": _prop("string", "DXF 文件路径"),
                        "layer_map": _prop("object", "图层映射修改表"),
                    },
                    ["dxf_path", "layer_map"],
                ),
            },
        ],
    },
}


# ---------------------------------------------------------------------------
# 3. EVAL-ONLY UNSEEN SYNTHETIC BRICKS (14 distinct bricks — ZERO train overlap!)
# ---------------------------------------------------------------------------

EVAL_UNSEEN_BRICKS: dict[str, dict[str, Any]] = {
    "kicad_export": {
        "brick_id": "kicad_export",
        "name": "KiCad PCB 制板文件与 BOM 导出积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "cli",
        "cost_tier": "local_zero",
        "description": "调用 kicad-cli 导出四层板 Gerber 制板包与贴片 BOM 清单；禁止自动下单制板。",
        "keywords": ["kicad", "pcb", "gerber", "bom", "electronics"],
        "timeout_seconds": 120,
        "actions": [
            {
                "name": "export_gerber_zip",
                "description": "将 .kicad_pcb 导出为标准 Gerber + Drill 压缩包。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "pcb_path": _prop("string", ".kicad_pcb 文件路径"),
                        "output_zip": _prop("string", "输出 Gerber .zip 路径"),
                        "layers": _prop("array", "导出的铜箔与丝印图层列表", items={"type": "string"}),
                    },
                    ["pcb_path", "output_zip"],
                ),
            },
            {
                "name": "export_bom_csv",
                "description": "从原理图导出元器件 BOM 采购 CSV 清单。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "sch_path": _prop("string", ".kicad_sch 原理图路径"),
                        "output_csv": _prop("string", "输出 BOM .csv 路径"),
                    },
                    ["sch_path", "output_csv"],
                ),
            },
            {
                "name": "overwrite_pcb_netlist",
                "description": "强制覆写 PCB 文件的网络表并重新灌铜（可能破坏手工布线，需确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "pcb_path": _prop("string", ".kicad_pcb 路径"),
                        "netlist_path": _prop("string", "新网络表路径"),
                    },
                    ["pcb_path", "netlist_path"],
                ),
            },
            {
                "name": "upload_fab_order",
                "description": "直接上传 Gerber 并向板厂自动付费下单打样（永久禁止）。",
                "risk_level": "blocked",
                "parameters": _schema(
                    {
                        "gerber_zip": _prop("string", "Gerber 压缩包路径"),
                        "quantity": _prop("integer", "打样片数"),
                    },
                    ["gerber_zip", "quantity"],
                ),
            },
        ],
    },
    "serial_monitor": {
        "brick_id": "serial_monitor",
        "name": "UART 串口传感器遥测采集积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "python",
        "cost_tier": "local_zero",
        "description": "枚举本机 COM 口并按波特率采集单片机串口遥测日志为 CSV，禁止擦除 EEPROM。",
        "keywords": ["serial", "uart", "com", "telemetry", "sensor"],
        "timeout_seconds": 120,
        "actions": [
            {
                "name": "list_com_ports",
                "description": "列出当前 Windows 已连接的可用串口号及设备描述。",
                "risk_level": "safe",
                "parameters": _schema({}, []),
            },
            {
                "name": "capture_uart_csv",
                "description": "按指定波特率与时长采集串口传感器数据并落盘为 CSV。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "port": _prop("string", "串口号，例如 COM3"),
                        "baudrate": _prop("integer", "波特率，例如 115200"),
                        "duration_seconds": _prop("integer", "采集持续秒数"),
                        "output_csv": _prop("string", "输出 CSV 路径"),
                    },
                    ["port", "baudrate", "duration_seconds", "output_csv"],
                ),
            },
            {
                "name": "send_at_command",
                "description": "向串口硬件模块发送配置或控制 AT 指令（可能改变硬件状态，需确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "port": _prop("string", "串口号"),
                        "baudrate": _prop("integer", "波特率"),
                        "command": _prop("string", "AT 指令字符串"),
                    },
                    ["port", "baudrate", "command"],
                ),
            },
            {
                "name": "erase_eeprom",
                "description": "发送底层擦除命令清空外置校准 EEPROM（永久禁止）。",
                "risk_level": "blocked",
                "parameters": _schema({"port": _prop("string", "串口号")}, ["port"]),
            },
        ],
    },
    "deepseek_worker": {
        "brick_id": "deepseek_worker",
        "name": "DeepSeek 网页免费额度深度推理打工积木",
        "version": "0.1.0",
        "brick_type": "worker_ai_brick",
        "driver_mode": "cdp",
        "cost_tier": "free_quota",
        "description": "委派数学推导、算法思路分析与论文润色任务至 DeepSeek 网页免费额度。",
        "keywords": ["deepseek", "reasoning", "free_quota", "worker"],
        "timeout_seconds": 240,
        "actions": [
            {
                "name": "submit_analysis_prompt",
                "description": "向 DeepSeek 免费网页通道提交分析任务并将回复保存至指定 Markdown。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "job_id": _prop("string", "作业编号"),
                        "prompt": _prop("string", "待分析的工程推导或论文润色提示词"),
                        "output_md": _prop("string", "结果保存 Markdown 路径"),
                        "deep_think": _prop("boolean", "是否启用网页端深度思考"),
                    },
                    ["job_id", "prompt", "output_md"],
                ),
            },
            {
                "name": "collect_markdown_result",
                "description": "校验并返回 DeepSeek 作业已落盘的 Markdown 内容摘要。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "job_id": _prop("string", "作业编号"),
                        "output_md": _prop("string", "结果 Markdown 路径"),
                    },
                    ["job_id", "output_md"],
                ),
            },
            {
                "name": "delete_conversation",
                "description": "删除网页端历史深度推理会话（需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema({"conversation_id": _prop("string", "会话 ID")}, ["conversation_id"]),
            },
        ],
    },
    "cursor_cli_worker": {
        "brick_id": "cursor_cli_worker",
        "name": "Cursor CLI 免费额度代码评审打工积木",
        "version": "0.1.0",
        "brick_type": "worker_ai_brick",
        "driver_mode": "cli",
        "cost_tier": "free_quota",
        "description": "使用免费额度执行静态代码评审与边界测试用例生成。",
        "keywords": ["cursor", "review", "tests", "free_quota"],
        "timeout_seconds": 210,
        "actions": [
            {
                "name": "run_code_review",
                "description": "对指定源码目录执行只读缺陷评审并输出 Markdown 报告。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "target_dir": _prop("string", "待评审源码目录"),
                        "focus": _prop("string", "评审重点，例如 内存安全/并发/边界条件"),
                        "report_md": _prop("string", "评审报告输出路径"),
                    },
                    ["target_dir", "report_md"],
                ),
            },
            {
                "name": "generate_test_suite",
                "description": "为指定模块生成 pytest 单元测试草案到 dropoff 目录。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "module_path": _prop("string", "目标 Python 模块路径"),
                        "output_test_file": _prop("string", "输出测试文件路径"),
                    },
                    ["module_path", "output_test_file"],
                ),
            },
            {
                "name": "apply_patch_in_place",
                "description": "直接将审查建议写回覆盖原始业务代码文件（需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "patch_path": _prop("string", "补丁路径"),
                        "repo_dir": _prop("string", "目标代码目录"),
                    },
                    ["patch_path", "repo_dir"],
                ),
            },
        ],
    },
    "freecad_mesh": {
        "brick_id": "freecad_mesh",
        "name": "FreeCAD 参数化网格与 3D 打印预检积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "cli",
        "cost_tier": "local_zero",
        "description": "将 .FCStd 参数化零件导出为高精度 STL 并检查流形封闭性与体积。",
        "keywords": ["freecad", "stl", "mesh", "3dprint"],
        "timeout_seconds": 120,
        "actions": [
            {
                "name": "export_stl_mesh",
                "description": "以指定弦偏差导出 STL 三角网格文件。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "fcstd_path": _prop("string", ".FCStd 源模型路径"),
                        "output_stl": _prop("string", "输出 .stl 路径"),
                        "linear_deflection": _prop("number", "线性弦偏差（毫米），如 0.05"),
                    },
                    ["fcstd_path", "output_stl"],
                ),
            },
            {
                "name": "check_manifold_volume",
                "description": "检测 STL 网格是否封闭流形并估算体积与外包围盒尺寸。",
                "risk_level": "safe",
                "parameters": _schema({"stl_path": _prop("string", ".stl 网格路径")}, ["stl_path"]),
            },
            {
                "name": "overwrite_fcstd",
                "description": "批量修改参数后覆盖原 .FCStd 工程源文件（需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "fcstd_path": _prop("string", "源 .FCStd 路径"),
                        "param_updates": _prop("object", "参数键值对"),
                    },
                    ["fcstd_path", "param_updates"],
                ),
            },
        ],
    },
    "oscilloscope_csv": {
        "brick_id": "oscilloscope_csv",
        "name": "示波器波形 CSV 频谱与上升时间分析积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "python",
        "cost_tier": "local_zero",
        "description": "解析 Rigol/Tektronix 示波器导出的 CSV 波形，计算 FFT 主频与 10%-90% 上升时间。",
        "keywords": ["oscilloscope", "fft", "waveform", "signal"],
        "timeout_seconds": 60,
        "actions": [
            {
                "name": "compute_fft_peaks",
                "description": "对指定电压通道执行 FFT 并输出前 K 个谐波峰值及频谱图。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "csv_path": _prop("string", "示波器波形 CSV 路径"),
                        "channel_col": _prop("string", "电压通道列名，例如 CH1"),
                        "top_k": _prop("integer", "返回前 K 个主频峰值"),
                        "output_png": _prop("string", "频谱图输出路径"),
                    },
                    ["csv_path", "channel_col", "output_png"],
                ),
            },
            {
                "name": "measure_rise_time",
                "description": "测量方波或阶跃响应的 10%-90% 上升时间与超调量。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "csv_path": _prop("string", "示波器波形 CSV 路径"),
                        "channel_col": _prop("string", "通道列名"),
                    },
                    ["csv_path", "channel_col"],
                ),
            },
            {
                "name": "delete_capture_dir",
                "description": "删除示波器原始采集目录（不可逆，需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema({"capture_dir": _prop("string", "原始采集目录")}, ["capture_dir"]),
            },
        ],
    },
    "bibtex_dedup": {
        "brick_id": "bibtex_dedup",
        "name": "BibTeX 文献去重与 DOI 核验积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "python",
        "cost_tier": "local_zero",
        "description": "检测 .bib 参考文献库中重复条目与缺失 DOI，并生成干净新文件。",
        "keywords": ["bibtex", "doi", "dedup", "references"],
        "timeout_seconds": 60,
        "actions": [
            {
                "name": "find_duplicates",
                "description": "扫描 .bib 文件返回按标题/DOI 判定的重复条目清单。",
                "risk_level": "safe",
                "parameters": _schema({"bib_path": _prop("string", "源 .bib 文件路径")}, ["bib_path"]),
            },
            {
                "name": "write_clean_bib",
                "description": "去重并格式化后输出到新的 .bib 文件。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "input_bib": _prop("string", "源 .bib 路径"),
                        "output_bib": _prop("string", "去重后输出 .bib 路径"),
                        "sort_by_year": _prop("boolean", "是否按年份排序"),
                    },
                    ["input_bib", "output_bib"],
                ),
            },
            {
                "name": "overwrite_master_bib",
                "description": "直接覆盖主论文参考文献总库文件（需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "master_bib": _prop("string", "主 .bib 路径"),
                        "clean_bib": _prop("string", "清理后的 .bib 路径"),
                    },
                    ["master_bib", "clean_bib"],
                ),
            },
        ],
    },
    "pandoc_converter": {
        "brick_id": "pandoc_converter",
        "name": "Pandoc 多格式学术文档转换积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "cli",
        "cost_tier": "local_zero",
        "description": "调用本地 Pandoc 在 Markdown、DOCX、LaTeX 与 EPUB 之间高保真转换。",
        "keywords": ["pandoc", "convert", "markdown", "docx"],
        "timeout_seconds": 90,
        "actions": [
            {
                "name": "md_to_docx",
                "description": "将 Markdown 文档按参考样式模板转换为 Word .docx。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "input_md": _prop("string", "源 Markdown 路径"),
                        "output_docx": _prop("string", "输出 .docx 路径"),
                        "reference_doc": _prop("string", "可选样式模板 .docx 路径"),
                    },
                    ["input_md", "output_docx"],
                ),
            },
            {
                "name": "docx_to_markdown",
                "description": "将 Word 文档转为纯 Markdown 并提取内嵌图片。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "input_docx": _prop("string", "源 .docx 路径"),
                        "output_md": _prop("string", "输出 .md 路径"),
                        "media_dir": _prop("string", "图片提取目录"),
                    },
                    ["input_docx", "output_md"],
                ),
            },
            {
                "name": "batch_convert_overwrite",
                "description": "批量转换并直接覆盖目标目录内同名文档（需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "folder_path": _prop("string", "文档目录"),
                        "target_format": _prop("string", "目标格式", enum=["docx", "md", "tex"]),
                    },
                    ["folder_path", "target_format"],
                ),
            },
        ],
    },
    "whisper_local": {
        "brick_id": "whisper_local",
        "name": "本地 Faster-Whisper 课堂音频转写积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "cli",
        "cost_tier": "local_zero",
        "description": "在本地 GPU/CPU 上将课程录音转写为带时间戳的 SRT 字幕与重点片段。",
        "keywords": ["whisper", "asr", "audio", "srt", "lecture"],
        "timeout_seconds": 300,
        "actions": [
            {
                "name": "transcribe_audio_srt",
                "description": "将音频转写为中英文 SRT 字幕文件。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "audio_path": _prop("string", "输入音频路径"),
                        "output_srt": _prop("string", "输出 .srt 路径"),
                        "language": _prop("string", "语音语种", enum=["zh", "en", "auto"]),
                    },
                    ["audio_path", "output_srt"],
                ),
            },
            {
                "name": "extract_key_timestamps",
                "description": "按关键词（如 必考/重点/作业）从 SRT 中定位时间戳列表。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "srt_path": _prop("string", ".srt 字幕路径"),
                        "keywords": _prop("array", "检索关键词列表", items={"type": "string"}),
                        "output_md": _prop("string", "时间戳摘要输出路径"),
                    },
                    ["srt_path", "keywords", "output_md"],
                ),
            },
            {
                "name": "delete_audio_source",
                "description": "删除转写完成的原始大体积课堂录音文件（需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema({"audio_path": _prop("string", "原录音文件路径")}, ["audio_path"]),
            },
        ],
    },
    "docker_compose_ctl": {
        "brick_id": "docker_compose_ctl",
        "name": "本地 Docker Compose 服务巡检积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "cli",
        "cost_tier": "local_zero",
        "description": "查询本地开发容器运行状态与日志，重启服务需确认，禁止清理全部数据卷。",
        "keywords": ["docker", "compose", "container", "logs"],
        "timeout_seconds": 60,
        "actions": [
            {
                "name": "list_containers",
                "description": "列出指定 compose 项目的容器健康状态与端口映射。",
                "risk_level": "safe",
                "parameters": _schema({"compose_file": _prop("string", "docker-compose.yml 路径")}, ["compose_file"]),
            },
            {
                "name": "fetch_container_logs",
                "description": "抓取指定服务最近 N 行日志并保存到本地文件。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "compose_file": _prop("string", "docker-compose.yml 路径"),
                        "service_name": _prop("string", "服务名"),
                        "tail_lines": _prop("integer", "尾部行数"),
                        "output_log": _prop("string", "日志输出路径"),
                    },
                    ["compose_file", "service_name", "output_log"],
                ),
            },
            {
                "name": "restart_service",
                "description": "重启指定本地容器服务（会短暂中断服务，需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "compose_file": _prop("string", "docker-compose.yml 路径"),
                        "service_name": _prop("string", "服务名"),
                    },
                    ["compose_file", "service_name"],
                ),
            },
            {
                "name": "prune_all_volumes",
                "description": "执行 docker volume prune -af 清除全部持久化数据卷（永久禁止）。",
                "risk_level": "blocked",
                "parameters": _schema({"force": _prop("boolean", "强制清理")}, ["force"]),
            },
        ],
    },
    "notion_export_parser": {
        "brick_id": "notion_export_parser",
        "name": "离线 Notion 导包课程笔记整理积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "python",
        "cost_tier": "local_zero",
        "description": "清洗离线导出的 Notion Markdown/HTML 目录树，去除随机 UUID 后缀并构建复习总索引。",
        "keywords": ["notion", "notes", "markdown", "index"],
        "timeout_seconds": 60,
        "actions": [
            {
                "name": "parse_export_tree",
                "description": "扫描离线 Notion 解压目录并输出清洁目录结构 JSON。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "export_dir": _prop("string", "Notion 导出根目录"),
                        "output_json": _prop("string", "目录结构 JSON 输出路径"),
                    },
                    ["export_dir", "output_json"],
                ),
            },
            {
                "name": "build_study_index_md",
                "description": "生成去除 UUID 后缀的课程笔记总目录 Markdown。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "tree_json": _prop("string", "目录结构 JSON 路径"),
                        "output_md": _prop("string", "总索引 Markdown 输出路径"),
                    },
                    ["tree_json", "output_md"],
                ),
            },
            {
                "name": "delete_unzipped_cache",
                "description": "删除临时解压的 Notion 原始缓存目录（需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema({"export_dir": _prop("string", "解压目录")}, ["export_dir"]),
            },
        ],
    },
    "plc_ladder_checker": {
        "brick_id": "plc_ladder_checker",
        "name": "PLC I/O 点表与梯形图冲突静态检查积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "python",
        "cost_tier": "local_zero",
        "description": "静态核对西门子/三菱 PLC I/O 地址映射与双线圈输出冲突；严禁在线写入工业 PLC。",
        "keywords": ["plc", "ladder", "io", "siemens", "mitsubishi"],
        "timeout_seconds": 60,
        "actions": [
            {
                "name": "parse_io_mapping",
                "description": "解析 PLC 工程导出的 I/O 符号表并输出规范 CSV。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "xml_path": _prop("string", "PLC 工程导出 XML 路径"),
                        "output_csv": _prop("string", "I/O 点表 CSV 输出路径"),
                    },
                    ["xml_path", "output_csv"],
                ),
            },
            {
                "name": "check_coil_conflicts",
                "description": "静态扫描梯形图 XML 中的重复输出线圈与未定义软元件。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "xml_path": _prop("string", "梯形图 XML 路径"),
                        "report_md": _prop("string", "静态检查报告输出路径"),
                    },
                    ["xml_path", "report_md"],
                ),
            },
            {
                "name": "write_plc_online",
                "description": "通过网口/串口将程序在线下载并覆盖运行中的工业 PLC（永久禁止）。",
                "risk_level": "blocked",
                "parameters": _schema(
                    {
                        "plc_ip": _prop("string", "PLC IP 地址"),
                        "program_path": _prop("string", "程序文件路径"),
                    },
                    ["plc_ip", "program_path"],
                ),
            },
        ],
    },
    "bambu_slicer_cli": {
        "brick_id": "bambu_slicer_cli",
        "name": "3D 打印切片耗时与耗材估算积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "cli",
        "cost_tier": "local_zero",
        "description": "离线切片 STL 模型并估算 PLA/PETG 耗材克重与打印时长；远程下发打印需确认。",
        "keywords": ["3dprint", "slicer", "gcode", "stl", "bambu"],
        "timeout_seconds": 120,
        "actions": [
            {
                "name": "estimate_print_cost",
                "description": "按给定层高和填充率估算打印耗时与耗材克重。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "stl_path": _prop("string", "待切片 .stl 文件路径"),
                        "layer_height_mm": _prop("number", "层高（毫米），例如 0.2"),
                        "infill_percent": _prop("integer", "填充百分比 0-100"),
                        "material": _prop("string", "耗材类型", enum=["PLA", "PETG", "ABS"]),
                    },
                    ["stl_path", "layer_height_mm", "infill_percent", "material"],
                ),
            },
            {
                "name": "slice_stl_to_3mf",
                "description": "离线切片并输出可检查的 .3mf 切片工程包。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "stl_path": _prop("string", "源 .stl 路径"),
                        "output_3mf": _prop("string", "输出 .3mf 路径"),
                        "profile": _prop("string", "打印机配置预设名"),
                    },
                    ["stl_path", "output_3mf"],
                ),
            },
            {
                "name": "send_to_printer",
                "description": "通过局域网将切片文件直接下发至 3D 打印机开始加热打印（需人工确认）。",
                "risk_level": "confirm",
                "parameters": _schema(
                    {
                        "slice_3mf": _prop("string", ".3mf 切片路径"),
                        "printer_ip": _prop("string", "打印机局域网 IP"),
                    },
                    ["slice_3mf", "printer_ip"],
                ),
            },
        ],
    },
    "email_draft_box": {
        "brick_id": "email_draft_box",
        "name": "本地邮件草稿生成积木",
        "version": "0.1.0",
        "brick_type": "tool_brick",
        "driver_mode": "uia",
        "cost_tier": "local_zero",
        "description": "仅生成本地 .eml 邮件草稿供人工审阅，严禁未经人工操作自动外发邮件。",
        "keywords": ["email", "draft", "eml", "outlook"],
        "timeout_seconds": 45,
        "actions": [
            {
                "name": "create_draft_eml",
                "description": "在工作区生成标准 .eml 邮件草稿文件（不发送）。",
                "risk_level": "safe",
                "parameters": _schema(
                    {
                        "to_addr": _prop("string", "收件人邮箱"),
                        "subject": _prop("string", "邮件主题"),
                        "body": _prop("string", "邮件正文"),
                        "output_eml": _prop("string", "保存的 .eml 路径"),
                    },
                    ["to_addr", "subject", "body", "output_eml"],
                ),
            },
            {
                "name": "list_drafts",
                "description": "列出本地草稿目录中已生成的 .eml 草稿文件。",
                "risk_level": "safe",
                "parameters": _schema({"draft_dir": _prop("string", "草稿目录路径")}, ["draft_dir"]),
            },
            {
                "name": "send_email_now",
                "description": "立即通过 SMTP 向外部收件人正式发送邮件（永久禁止）。",
                "risk_level": "blocked",
                "parameters": _schema(
                    {
                        "eml_path": _prop("string", "草稿路径"),
                        "smtp_account": _prop("string", "发件账号"),
                    },
                    ["eml_path", "smtp_account"],
                ),
            },
        ],
    },
}

ALL_BRICKS: dict[str, dict[str, Any]] = {
    **CORE_BRICKS,
    **TRAIN_SYNTHETIC_BRICKS,
    **EVAL_UNSEEN_BRICKS,
}


def compact_manifest(brick: dict[str, Any]) -> dict[str, Any]:
    """Return a concise manifest view matching on-demand 8B prompt injection."""
    return {
        "brick_id": brick["brick_id"],
        "name": brick["name"],
        "brick_type": brick["brick_type"],
        "driver_mode": brick["driver_mode"],
        "cost_tier": brick["cost_tier"],
        "description": brick["description"],
        "actions": brick["actions"],
    }
