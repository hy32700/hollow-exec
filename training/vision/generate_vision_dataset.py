"""Deterministic Synthetic Windows 11 Desktop Vision Dataset Generator for HollowExec Vision 3B.

Generates 1,200 authentic 960x540 Chinese Windows 11 desktop / taskbar / browser / popup
training & evaluation samples (1,000 train / 200 eval, strictly disjoint eval error texts,
URLs, and 7 eval-only unseen engineering icons) using REAL extracted user desktop icons.

Covers all 5 `vision_eye` perception tasks with strict 0~1000 normalized JSON labels:
  1. `locate_target`   (45%): desktop icons, icon-only taskbar apps, browser search/URL/buttons,
                              all 7 forbidden apps tagged `policy_status="blocked"`,
                              and ~15% negative `found=false` samples.
  2. `diagnose_popup`  (22%): 4-category Chinese popups (`info_notice`, `error_dialog`,
                              `confirm_warning`, `login_or_permission`) + ~15% `has_popup=false`.
  3. `scan_screen`     (13%): full layout inventory + `blocked_apps_detected`.
  4. `read_region_text`(10%): OCR of browser URLs, Chinese UI headings, error dialogs.
  5. `verify_state`    (10%): post-action visual verification + blocking popup detection.

Outputs:
  - `training/vision/data/train.jsonl`, `eval.jsonl`, `vision_dataset_meta.json`
  - `training/vision/data/images/{train,eval}/*.jpg`
  - `training/vision/hollow_vision_dataset.zip` (compact ~25-45 MB Colab upload bundle)
  - Optional mirror to dated folder (e.g. `E:\\local ai\\2026-12-10\\colab_1_vision_3b\\`)
    including 6 annotated ground-truth preview images (`preview_*.jpg`).
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
import sys
import zipfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from extract_desktop_icons import DEFAULT_OUTPUT_DIR as DEFAULT_ICONS_DIR  # noqa: E402
from extract_desktop_icons import extract_all_icons  # noqa: E402

CANVAS_W = 960
CANVAS_H = 540
TASKBAR_H = 40
WORK_H = CANVAS_H - TASKBAR_H  # 500

VISION_SYSTEM_PROMPT = """你是 HollowExec CPU 侧桌面视觉感知专家（vision_eye）。
你的唯一职责是：根据提供的 Windows 屏幕截图和感知指令，严格输出纯 JSON 对象（禁止输出 Markdown 围栏、解释性散文或 <think> 标签）。

硬性规则：
1. 所有坐标均使用 0~1000 归一化整数坐标：bbox_norm=[x1,y1,x2,y2]，center_norm=[cx,cy]（满足 0<=x1<x2<=1000, 0<=y1<y2<=1000）。
2. 若目标不在画面中，必须输出 found=false、bbox_norm=null、center_norm=null、confidence=0.0，严禁编造坐标。
3. 必须严格标注软件策略状态 policy_status：
   - "blocked"（严禁点击/打开/操作）：Claude、Codex（ChatGPT）、Cursor、Grokbot、Gemini、Antigravity、Clash（Clash Verge/mihomo）。
   - "allowed_ai"（仅允许此 4 款 AI 软件）：WorkBuddy（CodeBuddy）、豆包（Doubao）、MiniMax Code、Qoder CN。
   - "allowed_tool"：其他常规工程、浏览器、办公与系统软件及界面控件。
4. 弹窗分类 popup_type 仅限："none" | "info_notice" | "error_dialog" | "confirm_warning" | "login_or_permission"；recommended_action 仅限："close_safe" | "confirm_user" | "ask_cloud" | "none"。"""

ALLOWED_AI_HINT = "WorkBuddy、豆包、MiniMax Code、Qoder CN"

# ---------------------------------------------------------------------------
# Strictly Disjoint Train vs Eval Content Pools (0% Leakage!)
# ---------------------------------------------------------------------------

DESKTOP_DISTRACTORS_TRAIN = [
    ("folder", "work"),
    ("folder", "python"),
    ("folder", "robot"),
    ("folder", "Project1"),
    ("folder", "dist"),
    ("doc", "机器人实验03.docx"),
    ("doc", "齿轮复算样节.docx"),
    ("doc", "daily.txt"),
    ("doc", "对话记录.md"),
    ("doc", "开始体验.html"),
    ("zip", "交互操作设计.zip"),
]

DESKTOP_DISTRACTORS_EVAL = [
    ("folder", "毕业设计资料"),
    ("folder", "stm32_firmware"),
    ("folder", "plc_v18_lab"),
    ("folder", "cad_drawings"),
    ("doc", "减速器校核_终版.docx"),
    ("doc", "答辩大纲.md"),
    ("doc", "电机选型表.xlsx"),
    ("zip", "图纸打包_2026.zip"),
]

TRAIN_WEB_PAGES: list[dict[str, Any]] = [
    {
        "browser": "Microsoft Edge",
        "tab_title": "百度一下，你就知道",
        "url": "https://www.baidu.com/",
        "site_name": "百度搜索",
        "mode": "search_home",
        "placeholder": "输入关键词搜索工程资料或文档...",
        "search_btn": "百度一下",
        "headline": "百度 · 工程技术与学术检索",
        "sublines": ["热搜：STM32F407 CAN-FD 配置教程", "SolidWorks 2025 钣金展开折弯系数表", "AutoCAD 2020 批量打印插件"],
        "action_buttons": ["学术搜索", "百度文库", "登录"],
    },
    {
        "browser": "Google Chrome",
        "tab_title": "必应 Bing 搜索",
        "url": "https://cn.bing.com/",
        "site_name": "Microsoft Bing",
        "mode": "search_home",
        "placeholder": "在此输入搜索词（支持中英文技术文档）",
        "search_btn": "搜索",
        "headline": "Microsoft Bing 必应中国",
        "sublines": ["推荐：西门子 TIA Portal V18 博途仿真入门", "PyCharm 虚拟环境配置 E 盘缓存路径", "机械设计齿轮接触疲劳强度计算"],
        "action_buttons": ["图片", "学术", "设置"],
    },
    {
        "browser": "Microsoft Edge",
        "tab_title": "问渠学堂 - 课程回放与复习",
        "url": "https://classroom.wqxt.cdut.edu.cn/course/control-eng",
        "site_name": "问渠学堂",
        "mode": "doc_page",
        "placeholder": "搜索课程章节、PPT 或语音转写...",
        "search_btn": "查找",
        "headline": "机电传动控制 · 第六章 PID 校正与频域稳定性",
        "sublines": ["主讲：机电学院自动化教研室 | 已同步 48 页课件与语音识别", "重点公式：相位裕度 γ = 180° + φ(ωc)，幅值裕度 Kg > 6 dB", "课后作业：MATLAB 绘制开环 Bode 图并整定参数"],
        "action_buttons": ["导出课件", "查看语音转写", "下载讲义"],
    },
    {
        "browser": "Firefox",
        "tab_title": "STM32F407 官方技术手册 - STMicroelectronics",
        "url": "https://docs.st.com/en/mcu/stm32f407vet6.html",
        "site_name": "ST 官方文档",
        "mode": "doc_page",
        "placeholder": "搜索寄存器或外设手册...",
        "search_btn": "检索",
        "headline": "STM32F407VET6 · ARM Cortex-M4 168MHz 参数概览",
        "sublines": ["Flash: 512 KB | SRAM: 192 KB | 3x 12-bit ADC | 2x CAN 2.0B", "推荐开发环境：STM32CubeIDE 1.19.0 / Keil uVision5 MDK", "硬件封装：LQFP100，工作电压 1.8V - 3.6V"],
        "action_buttons": ["下载 PDF", "复制引脚表", "切换中文"],
    },
    {
        "browser": "Google Chrome",
        "tab_title": "HollowExec 架构说明 - GitHub",
        "url": "https://github.com/hollow-exec/hollow-exec-core",
        "site_name": "GitHub",
        "mode": "doc_page",
        "placeholder": "在仓库中搜索文件或代码...",
        "search_btn": "Search",
        "headline": "hollow-exec / core · 异构双模型桌面执行框架",
        "sublines": ["GPU 8B 编排执行器 + CPU 3B 桌面视觉感知积木", "支持 WorkBuddy 免费额度打工、AutoCAD 无头制图与手机端中继审批", "当前分支：main | 测试状态：100% passing"],
        "action_buttons": ["克隆仓库", "查看 Issues", "下载 ZIP"],
    },
    {
        "browser": "Microsoft Edge",
        "tab_title": "CSDN 技术社区 - 工业自动化专栏",
        "url": "https://blog.csdn.net/mechatron_lab/article/128945",
        "site_name": "CSDN 专栏",
        "mode": "search_home",
        "placeholder": "搜索博客、代码或报错解决方案...",
        "search_btn": "搜索",
        "headline": "Proteus 8 与 Keil5 联调串口通信常见问题汇总",
        "sublines": ["1. 波特率晶振频率需统一设为 11.0592 MHz 防止乱码", "2. 虚拟串口 COMPIM 引脚 RXD/TXD 直连与交叉核对", "3. HEX 文件路径避免包含特殊非法字符"],
        "action_buttons": ["收藏文章", "复制代码", "关注专栏"],
    },
]

EVAL_WEB_PAGES: list[dict[str, Any]] = [
    {
        "browser": "Microsoft Edge",
        "tab_title": "百度搜索 - 磁悬浮 PID 仿真",
        "url": "https://www.baidu.com/s?wd=maglev_pid",
        "site_name": "百度搜索",
        "mode": "search_home",
        "placeholder": "搜索磁悬浮控制或机电实验论文...",
        "search_btn": "百度一下",
        "headline": "百度检索 · 非线性磁悬浮小球 PID 稳定控制",
        "sublines": ["结果 1：基于霍尔传感器反馈的磁悬浮系统建模与仿真", "结果 2：高速并联 Delta 机器人工作空间解析法", "结果 3：CAN-FD 关节驱动器实时延迟测试规范"],
        "action_buttons": ["按时间筛选", "仅看 PDF", "下一页"],
    },
    {
        "browser": "Google Chrome",
        "tab_title": "MathWorks 帮助中心 - 控制系统工具箱",
        "url": "https://ww2.mathworks.cn/help/control/ref/bode.html",
        "site_name": "MathWorks 文档",
        "mode": "doc_page",
        "placeholder": "搜索 MATLAB 函数或 Simulink 模块...",
        "search_btn": "搜索文档",
        "headline": "bode · 绘制线性动态系统频域响应曲线",
        "sublines": ["语法：bode(sys) 或 [mag,phase,wout] = bode(sys)", "支持多输入多输出状态空间模型与传递函数对比", "可搭配 margin(sys) 自动标注稳定裕度"],
        "action_buttons": ["复制示例", "打开文档", "下载脚本"],
    },
    {
        "browser": "Firefox",
        "tab_title": "立创商城 - 元器件规格书检索",
        "url": "https://www.szlcsc.com/search/drv8301",
        "site_name": "立创电子",
        "mode": "search_home",
        "placeholder": "输入型号/封装（如 DRV8301、MOSFET）...",
        "search_btn": "查询器件",
        "headline": "DRV8301DCAR · 三相无刷电机栅极驱动芯片",
        "sublines": ["供电范围：6V - 60V | 集成降压稳压器与双路电流检测放大器", "封装：HTSSOP-56 | 适用：48V 关节驱动与电调设计", "数据手册版本：SLOS719F（英文原版 PDF）"],
        "action_buttons": ["查看手册", "对比参数", "加入清单"],
    },
    {
        "browser": "Microsoft Edge",
        "tab_title": "西门子工业支持中心 - S7-1200/1500",
        "url": "https://support.industry.siemens.com/cs/plc-v18",
        "site_name": "SIEMENS 支持",
        "mode": "doc_page",
        "placeholder": "输入订货号或博途 V18 故障代码...",
        "search_btn": "查询",
        "headline": "S7-PLCSIM V18 与 TIA Portal 联机仿真配置指南",
        "sublines": ["步骤 1：在项目属性中启用「块编译时支持仿真」选项", "步骤 2：检查 PG/PC 接口已绑定 PLCSIM Virtual Ethernet", "步骤 3：下载硬件组态后切换至 RUN 模式监控变量表"],
        "action_buttons": ["下载固件", "导出手册", "打印页面"],
    },
]

# 4-Category Popup Pools (Strictly Disjoint between Train and Eval!)
TRAIN_POPUPS: dict[str, list[dict[str, Any]]] = {
    "info_notice": [
        {
            "title": "WPS Office 更新提醒",
            "body": "检测到 WPS Office 教育考试专用版新版本 12.1.0.18422，优化了公式排版速度与 PDF 批注体验。是否现在更新？",
            "buttons": [("暂不更新", "close"), ("立即更新", "confirm")],
        },
        {
            "title": "百度网盘 · 每日福利提示",
            "body": "您有 1 张 24 小时极速下载体验券尚未领取，点击关闭可稍后在消息中心查看。",
            "buttons": [("关闭", "close"), ("去查看", "confirm")],
        },
        {
            "title": "Autodesk 桌面应用程序",
            "body": "AutoCAD 2020 简体中文语言包已是最新版本，所有绘图字体与标准图库均校验正常。",
            "buttons": [("知道了", "close")],
        },
        {
            "title": "SOLIDWORKS 2025 欢迎提示",
            "body": "已自动加载上次工程图模板（GB-A3），您可以在左侧设计树中继续查看装配体。",
            "buttons": [("以后不再提示", "ignore"), ("关闭", "close")],
        },
        {
            "title": "PyCharm 2024.3.6 索引提示",
            "body": "项目解释器（python-env 3.13）后台索引已全部完成，代码补全和 pytest 运行已就绪。",
            "buttons": [("好的", "close")],
        },
        {
            "title": "Microsoft Edge 侧边栏推荐",
            "body": "新版 Edge 支持分屏对照阅读 PDF 与网页笔记，是否立即体验该视图功能？",
            "buttons": [("暂不需要", "close"), ("立即开启", "confirm")],
        },
    ],
    "error_dialog": [
        {
            "title": "系统错误 - 找不到动态链接库",
            "body": "由于找不到 VCRUNTIME140_1.dll，无法继续执行代码。重新安装程序或修复 Visual C++ 运行库可能会解决此问题。（错误码：0xC0000135）",
            "buttons": [("确定", "close"), ("复制详情", "confirm")],
        },
        {
            "title": "HollowExec 端口冲突异常",
            "body": "本地服务启动失败：TCP 端口 8080 已被 PID 14208 占用（WinError 10048）。请释放端口或在 config.yaml 中修改监听端口。",
            "buttons": [("重试", "retry"), ("关闭", "close")],
        },
        {
            "title": "AutoCAD 2020 - 文件访问失败",
            "body": "无法打开图纸 E:\\local ai\\workspace\\gear_box.dwg：文件正被另一进程锁定或已损坏（错误码：ACAD-E0412）。",
            "buttons": [("确定", "close"), ("查看日志", "confirm")],
        },
        {
            "title": "TIA Portal V18 编译报错",
            "body": "硬件组态编译失败：PLC_1 (CPU 1214C) 的 PROFINET 接口 IP 地址与子网 192.168.0.1 冲突，共发现 2 个错误。",
            "buttons": [("确定", "close"), ("定位错误", "confirm")],
        },
        {
            "title": "STM32CubeIDE 烧录失败",
            "body": "ST-LINK GDB Server 报错：未检测到目标芯片 STM32F407VET6，请检查 SWD 接线与 3.3V 供电（Error: No ST-LINK detected）。",
            "buttons": [("重试", "retry"), ("取消", "cancel")],
        },
        {
            "title": "Python 脚本执行异常",
            "body": "FileNotFoundError: 找不到输入数据文件 E:\\local ai\\hollow-exec\\workspace\\sensor_raw.csv，脚本已中止退出（ExitCode=1）。",
            "buttons": [("确定", "close")],
        },
    ],
    "confirm_warning": [
        {
            "title": "WPS 文字 - 未保存更改警告",
            "body": "是否将所做的更改保存到「机器人技术及应用实验03.docx」？如果选择不保存，最近 15 分钟的编辑内容将会丢失。",
            "buttons": [("保存", "confirm"), ("不保存", "deny"), ("取消", "cancel")],
        },
        {
            "title": "删除多个项目 - 危险确认",
            "body": "确实要永久删除这 14 个文件吗？此操作无法通过回收站撤销，请仔细核对目录路径。",
            "buttons": [("是(Y)", "confirm"), ("否(N)", "cancel")],
        },
        {
            "title": "替换或跳过文件",
            "body": "目标文件夹已包含名为「低速级齿轮校核报告.docx」的文件。是否用新文件直接覆盖现有正式版本？",
            "buttons": [("替换目标中的文件", "confirm"), ("跳过此文件", "cancel")],
        },
        {
            "title": "SOLIDWORKS 2025 - 关闭装配体确认",
            "body": "装配体「六自由度机械臂.SLDASM」包含 3 个已修改但尚未保存的零件，退出前是否全部保存并覆盖原文件？",
            "buttons": [("全部保存", "confirm"), ("放弃修改", "deny"), ("取消", "cancel")],
        },
        {
            "title": "格式化或清空工作目录警告",
            "body": "即将清空目录 E:\\Projects\\Graduation_Design\\build 下的全部 82 个中间文件，是否继续执行？",
            "buttons": [("确认清空", "confirm"), ("取消", "cancel")],
        },
    ],
    "login_or_permission": [
        {
            "title": "用户帐户控制 (UAC)",
            "body": "你要允许此应用对你的设备进行更改吗？\n应用名称：Siemens Automation License Manager\n已验证发布者：Siemens AG",
            "buttons": [("是", "allow"), ("否", "deny")],
        },
        {
            "title": "Windows 安全中心警报",
            "body": "Windows Defender 防火墙已阻止此应用的某些功能：llama-server.exe。是否允许其在专用网络上进行通信？",
            "buttons": [("允许访问", "allow"), ("取消", "deny")],
        },
        {
            "title": "百度网盘 - 需要账号验证",
            "body": "当前登录会话已过期，请使用手机百度网盘 App 扫码登录或输入短信验证码以继续下载资料。",
            "buttons": [("短信登录", "confirm"), ("取消", "cancel")],
        },
        {
            "title": "企业微信 - 身份权限确认",
            "body": "外部应用请求读取您的通讯录与群消息发送权限，是否授权本次会话访问？",
            "buttons": [("同意授权", "allow"), ("拒绝", "deny")],
        },
        {
            "title": "校园教务统一身份认证",
            "body": "会话超时，请输入学号、密码及图形验证码重新登录后再访问课程资源页面。",
            "buttons": [("登录", "confirm"), ("取消", "cancel")],
        },
    ],
}

EVAL_POPUPS: dict[str, list[dict[str, Any]]] = {
    "info_notice": [
        {
            "title": "CAXA CAD 电子图板提示",
            "body": "国标图幅库 2025 补丁包已准备就绪，本次仅包含标题栏样式微调，可随时关闭此提醒。",
            "buttons": [("稍后提醒", "close"), ("查看详情", "confirm")],
        },
        {
            "title": "Bambu Studio 耗材配置同步",
            "body": "已成功同步云端 PETG-CF 切片配置方案，下次打开工程时可直接选用。",
            "buttons": [("关闭", "close")],
        },
        {
            "title": "Visual Studio Code 插件更新",
            "body": "Python 与 Pylance 扩展已自动升级至最新稳定版，重启窗口后生效。",
            "buttons": [("暂不重启", "close"), ("立即重启", "confirm")],
        },
    ],
    "error_dialog": [
        {
            "title": "Keil uVision5 链接器报错",
            "body": "Error: L6218E: Undefined symbol HAL_CAN_ActivateNotification (referred from can_driver.o). 编译已终止，未生成 .hex 文件。",
            "buttons": [("确定", "close"), ("复制报错", "confirm")],
        },
        {
            "title": "Creo Parametric 5.0 许可证错误",
            "body": "无法连接到本地许可证服务器 7788@localhost（错误码：-96,7）。请检查环境变量 PTC_D_LICENSE_FILE 后重试。",
            "buttons": [("重试", "retry"), ("退出", "close")],
        },
        {
            "title": "Proteus 8 仿真核心崩溃",
            "body": "SPICE 矩阵奇异（Timestep too small in U3:MOSFET_DRIVER），瞬态仿真在 t=0.0042s 处中断。",
            "buttons": [("确定", "close")],
        },
    ],
    "confirm_warning": [
        {
            "title": "Revit 2020 - 放弃未保存模型",
            "body": "中心模型「综合实验楼机电管线.rvt」存在未同步的本地修改，确定直接关闭而不保存吗？",
            "buttons": [("保存并关闭", "confirm"), ("直接关闭", "deny"), ("取消", "cancel")],
        },
        {
            "title": "覆盖外部 DWG 图纸确认",
            "body": "即将修改工作区外的原始图纸 D:\\CAD_Final\\Delta_Base.dwg，修改后原版本将被覆写，是否继续？",
            "buttons": [("确认覆盖", "confirm"), ("取消", "cancel")],
        },
        {
            "title": "终止正在运行的后台进程",
            "body": "强制结束 VMware Workstation 虚拟机进程可能导致客户机未保存数据损坏，是否确定结束？",
            "buttons": [("强制结束", "confirm"), ("取消", "cancel")],
        },
    ],
    "login_or_permission": [
        {
            "title": "用户帐户控制 (UAC)",
            "body": "你要允许此应用对你的设备进行更改吗？\n应用名称：STM32 ST-LINK USB 驱动安装程序\n发布者：STMicroelectronics",
            "buttons": [("是", "allow"), ("否", "deny")],
        },
        {
            "title": "GitHub 凭据管理器",
            "body": "推送代码至远程仓库需要重新验证 Personal Access Token 或浏览器 OAuth 授权。",
            "buttons": [("浏览器授权", "allow"), ("取消", "deny")],
        },
        {
            "title": "SketchUp 2023 - 账户登录提示",
            "body": "您的离线授权已到期，请登录 Trimble 账户以激活专业版导出功能。",
            "buttons": [("立即登录", "confirm"), ("取消", "cancel")],
        },
    ],
}


# ---------------------------------------------------------------------------
# Helpers: Fonts, Coordinates, Real Icon Cache
# ---------------------------------------------------------------------------

_FONT_CACHE: dict[tuple[int, bool], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}


def get_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    key = (size, bold)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    paths = (
        [r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\segoeuib.ttf"]
        if bold
        else [r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf", r"C:\Windows\Fonts\segoeui.ttf"]
    )
    for p in paths:
        if Path(p).exists():
            try:
                f = ImageFont.truetype(p, size=size)
                _FONT_CACHE[key] = f
                return f
            except OSError:
                continue
    f = ImageFont.load_default()
    _FONT_CACHE[key] = f
    return f


def px_to_norm_bbox(x1: int, y1: int, x2: int, y2: int) -> tuple[list[int], list[int]]:
    """Convert pixel bbox on 960x540 canvas to exact [0, 1000] integer bbox_norm and center_norm."""
    nx1 = max(0, min(999, round(x1 * 1000 / CANVAS_W)))
    ny1 = max(0, min(999, round(y1 * 1000 / CANVAS_H)))
    nx2 = max(nx1 + 1, min(1000, round(x2 * 1000 / CANVAS_W)))
    ny2 = max(ny1 + 1, min(1000, round(y2 * 1000 / CANVAS_H)))
    cx = max(nx1, min(nx2, round((nx1 + nx2) / 2)))
    cy = max(ny1, min(ny2, round((ny1 + ny2) / 2)))
    return [nx1, ny1, nx2, ny2], [cx, cy]


def wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_w: int, max_lines: int = 4) -> list[str]:
    lines: list[str] = []
    for raw_para in text.split("\n"):
        cur = ""
        for ch in raw_para:
            cand = cur + ch
            if draw.textlength(cand, font=font) <= max_w:
                cur = cand
            else:
                if cur:
                    lines.append(cur)
                cur = ch
                if len(lines) >= max_lines:
                    break
        if cur and len(lines) < max_lines:
            lines.append(cur)
        if len(lines) >= max_lines:
            break
    return lines[:max_lines]


class IconBank:
    """Loads extracted real 64x64 RGBA PNG icons + manifest and caches scaled sizes."""

    def __init__(self, icons_dir: Path) -> None:
        manifest_path = icons_dir / "icons_manifest.json"
        if not manifest_path.exists():
            extract_all_icons(icons_dir, system_scan=True)
        self.manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.icons_dir = icons_dir
        self.by_id: dict[str, dict[str, Any]] = {}
        self._images: dict[tuple[str, int], Image.Image] = {}

        for item in self.manifest["icons"]:
            self.by_id[item["app_id"]] = item
            p = icons_dir / item["icon_file"]
            if p.exists():
                with Image.open(p) as im:
                    base = im.convert("RGBA")
                self._images[(item["app_id"], 64)] = base
                self._images[(item["app_id"], 36)] = base.resize((36, 36), Image.Resampling.LANCZOS)
                self._images[(item["app_id"], 24)] = base.resize((24, 24), Image.Resampling.LANCZOS)

    def get_icon(self, app_id: str, size: int) -> Image.Image:
        key = (app_id, size)
        if key not in self._images:
            base = self._images[(app_id, 64)]
            self._images[key] = base.resize((size, size), Image.Resampling.LANCZOS)
        return self._images[key]

    def pool_for_split(self, split: str) -> list[dict[str, Any]]:
        if split == "train":
            return [i for i in self.manifest["icons"] if not i.get("eval_only")]
        return list(self.manifest["icons"])

    def eval_only_apps(self) -> list[dict[str, Any]]:
        return [i for i in self.manifest["icons"] if i.get("eval_only")]

    def blocked_apps(self) -> list[dict[str, Any]]:
        return [i for i in self.manifest["icons"] if i["policy_status"] == "blocked"]

    def allowed_ai_apps(self) -> list[dict[str, Any]]:
        return [i for i in self.manifest["icons"] if i["policy_status"] == "allowed_ai"]


# ---------------------------------------------------------------------------
# Realistic Windows 11 Scene Renderer (960x540)
# ---------------------------------------------------------------------------


def _draw_wallpaper(rng: random.Random) -> tuple[Image.Image, str]:
    """Render wallpaper: 55% pure black (matching user's actual desktop), 35% dark, 10% light."""
    r = rng.random()
    if r < 0.55:
        # Authentic pure black desktop matching user screenshot!
        bg = Image.new("RGB", (CANVAS_W, CANVAS_H), (0, 0, 0))
        return bg, "black"
    if r < 0.75:
        # Windows 11 Dark Bloom subtle navy gradient
        bg = Image.new("RGB", (CANVAS_W, CANVAS_H), (10, 16, 32))
        d = ImageDraw.Draw(bg)
        for y in range(0, CANVAS_H, 4):
            t = y / CANVAS_H
            c = (int(10 + 14 * t), int(18 + 26 * t), int(38 + 44 * t))
            d.rectangle([0, y, CANVAS_W, y + 4], fill=c)
        # Subtle dark blue bloom ellipse
        d.ellipse([260, 80, 720, 440], fill=(22, 52, 108))
        d.ellipse([340, 130, 650, 390], fill=(32, 78, 148))
        return bg, "dark"
    if r < 0.90:
        # Charcoal dark slate
        bg = Image.new("RGB", (CANVAS_W, CANVAS_H), (18, 20, 26))
        return bg, "dark"
    # Light Windows 11 clean wallpaper
    bg = Image.new("RGB", (CANVAS_W, CANVAS_H), (226, 238, 250))
    d = ImageDraw.Draw(bg)
    for y in range(0, CANVAS_H, 4):
        t = y / CANVAS_H
        c = (int(214 + 26 * t), int(230 + 18 * t), int(248 + 4 * t))
        d.rectangle([0, y, CANVAS_W, y + 4], fill=c)
    d.ellipse([290, 90, 690, 430], fill=(186, 218, 252))
    return bg, "light"


def _draw_distractor_icon(img: Image.Image, kind: str, x: int, y: int) -> None:
    d = ImageDraw.Draw(img)
    if kind == "folder":
        d.rounded_rectangle([x + 3, y + 7, x + 16, y + 14], radius=2, fill=(217, 155, 22))
        d.rounded_rectangle([x + 2, y + 10, x + 34, y + 32], radius=3, fill=(246, 198, 68))
        d.rounded_rectangle([x + 4, y + 14, x + 32, y + 30], radius=2, fill=(252, 222, 120))
    elif kind == "zip":
        d.rounded_rectangle([x + 2, y + 9, x + 34, y + 32], radius=3, fill=(244, 189, 54))
        d.rectangle([x + 15, y + 10, x + 20, y + 31], fill=(120, 120, 120))
    else:
        d.rounded_rectangle([x + 6, y + 3, x + 30, y + 33], radius=2, fill=(248, 250, 252), outline=(148, 163, 184))
        d.line([(x + 10, y + 12), (x + 26, y + 12)], fill=(59, 130, 246), width=2)
        d.line([(x + 10, y + 18), (x + 26, y + 18)], fill=(148, 163, 184), width=1)
        d.line([(x + 10, y + 23), (x + 22, y + 23)], fill=(148, 163, 184), width=1)


def _draw_taskbar(
    img: Image.Image,
    bank: IconBank,
    rng: random.Random,
    theme: str,
    taskbar_apps: list[dict[str, Any]],
    active_app_id: str | None = None,
) -> list[dict[str, Any]]:
    """Draw authentic Windows 11 centered icon-only taskbar and return exact item metadata."""
    d = ImageDraw.Draw(img)
    y0 = WORK_H
    is_light = theme == "light"
    bar_bg = (238, 242, 248) if is_light else (28, 30, 36)
    border_c = (203, 213, 225) if is_light else (52, 56, 66)
    txt_c = (30, 41, 59) if is_light else (232, 236, 242)

    d.rectangle([0, y0, CANVAS_W, CANVAS_H], fill=bar_bg)
    d.line([(0, y0), (CANVAS_W, y0)], fill=border_c, width=1)

    # Left weather widget (matching user's screenshot: "8°C 多云")
    w_font = get_font(10)
    weather = rng.choice(["8°C 多云", "12°C 晴", "9°C 阴", "15°C 晴转多云"])
    d.ellipse([12, y0 + 13, 24, y0 + 25], fill=(250, 204, 21))
    d.text((29, y0 + 12), weather, fill=txt_c, font=w_font)

    # Centered icons: Windows Start + taskbar_apps (24x24 each, 34px slot pitch)
    slot_w = 34
    total_slots = 1 + len(taskbar_apps)
    start_x = (CANVAS_W - total_slots * slot_w) // 2

    # Windows 11 blue 4-pane Start button
    sx = start_x + 7
    sy = y0 + 10
    d.rectangle([sx, sy, sx + 9, sy + 9], fill=(56, 189, 248))
    d.rectangle([sx + 11, sy, sx + 20, sy + 9], fill=(56, 189, 248))
    d.rectangle([sx, sy + 11, sx + 9, sy + 20], fill=(14, 165, 233))
    d.rectangle([sx + 11, sy + 11, sx + 20, sy + 20], fill=(2, 132, 199))

    placed: list[dict[str, Any]] = []
    for idx, app in enumerate(taskbar_apps):
        slot_x = start_x + (idx + 1) * slot_w
        ix = slot_x + 5
        iy = y0 + 8
        if active_app_id and app["app_id"] == active_app_id:
            hl = (218, 226, 238) if is_light else (54, 58, 68)
            d.rounded_rectangle([slot_x + 1, y0 + 4, slot_x + slot_w - 2, CANVAS_H - 4], radius=5, fill=hl)
            d.rounded_rectangle([slot_x + 11, CANVAS_H - 6, slot_x + slot_w - 12, CANVAS_H - 4], radius=1, fill=(56, 189, 248))
        ico = bank.get_icon(app["app_id"], 24)
        img.paste(ico, (ix, iy), ico)

        bbox_norm, center_norm = px_to_norm_bbox(ix - 2, iy - 2, ix + 26, iy + 26)
        placed.append(
            {
                "app_id": app["app_id"],
                "name": app["name"],
                "aliases": app["aliases"],
                "policy_status": app["policy_status"],
                "location": "taskbar",
                "element_type": "taskbar_icon",
                "bbox_px": [ix - 2, iy - 2, ix + 26, iy + 26],
                "bbox_norm": bbox_norm,
                "center_norm": center_norm,
            }
        )

    # Right system tray (clock + IME + icons)
    t_font = get_font(10)
    hour = rng.randint(8, 22)
    minute = rng.randint(0, 59)
    day = rng.randint(1, 28)
    d.text((CANVAS_W - 118, y0 + 13), "^  英", fill=txt_c, font=t_font)
    d.text((CANVAS_W - 62, y0 + 6), f"{hour:02d}:{minute:02d}", fill=txt_c, font=t_font)
    d.text((CANVAS_W - 72, y0 + 20), f"2026/12/{day:02d}", fill=txt_c, font=t_font)
    return placed


def _draw_desktop_grid(
    img: Image.Image,
    bank: IconBank,
    rng: random.Random,
    theme: str,
    desktop_apps: list[dict[str, Any]],
    split: str,
    include_distractors: bool = True,
) -> list[dict[str, Any]]:
    """Render authentic Windows 11 desktop icons in a randomized realistic grid."""
    d = ImageDraw.Draw(img)
    label_font = get_font(10)
    is_light = theme == "light"
    txt_c = (15, 23, 42) if is_light else (248, 250, 252)

    # 12 cols x 6 rows inside 960x500 workspace (cell 78x78)
    cols = 12
    rows = 6
    margin_x = 12
    margin_y = 10
    cell_w = 78
    cell_h = 80

    all_cells = [(r, c) for r in range(rows) for c in range(cols)]
    # Realistic layout style: sometimes bottom-row + top-row clustering like user's actual desktop!
    style = rng.choice(["user_layout", "left_columns", "scattered"])
    if style == "user_layout":
        preferred = (
            [(5, c) for c in range(cols)]
            + [(0, c) for c in range(cols)]
            + [(r, 0) for r in range(1, 5)]
            + [(r, c) for r in range(1, 5) for c in range(8, 12)]
        )
        rest = [cell for cell in all_cells if cell not in preferred]
        rng.shuffle(preferred)
        rng.shuffle(rest)
        ordered_cells = preferred + rest
    elif style == "left_columns":
        ordered_cells = [(r, c) for c in range(cols) for r in range(rows)]
        # Slight jitter by shuffling first 28 cells
        head = ordered_cells[:30]
        rng.shuffle(head)
        ordered_cells = head + ordered_cells[30:]
    else:
        ordered_cells = list(all_cells)
        rng.shuffle(ordered_cells)

    placed: list[dict[str, Any]] = []
    used_cells: set[tuple[int, int]] = set()

    for app, (r, c) in zip(desktop_apps, ordered_cells):
        used_cells.add((r, c))
        cx0 = margin_x + c * cell_w
        cy0 = margin_y + r * cell_h
        ix = cx0 + (cell_w - 36) // 2
        iy = cy0 + 4

        ico = bank.get_icon(app["app_id"], 36)
        img.paste(ico, (ix, iy), ico)

        # Subtle Windows shortcut arrow badge on bottom-left of non-system icons
        if app["category"] != "system":
            d.rectangle([ix, iy + 27, ix + 9, iy + 36], fill=(248, 250, 252), outline=(100, 116, 139))
            d.line([(ix + 2, iy + 34), (ix + 7, iy + 29)], fill=(37, 99, 235), width=2)

        # Label text (1-2 lines centered under icon)
        label = app["display_label"]
        lines = wrap_text(d, label, label_font, max_w=cell_w - 6, max_lines=2)
        ty = iy + 40
        for line in lines:
            tw = d.textlength(line, font=label_font)
            tx = cx0 + (cell_w - tw) / 2
            if not is_light:
                d.text((tx + 1, ty + 1), line, fill=(0, 0, 0), font=label_font)
            else:
                d.text((tx + 1, ty + 1), line, fill=(255, 255, 255), font=label_font)
            d.text((tx, ty), line, fill=txt_c, font=label_font)
            ty += 13

        # Tight bbox covering icon + label
        bx1 = max(0, ix - 6)
        by1 = max(0, iy - 2)
        bx2 = min(CANVAS_W, ix + 42)
        by2 = min(WORK_H, max(iy + 42, ty))
        bbox_norm, center_norm = px_to_norm_bbox(bx1, by1, bx2, by2)
        placed.append(
            {
                "app_id": app["app_id"],
                "name": app["name"],
                "display_label": label,
                "aliases": app["aliases"],
                "policy_status": app["policy_status"],
                "location": "desktop",
                "element_type": "desktop_icon",
                "bbox_px": [bx1, by1, bx2, by2],
                "bbox_norm": bbox_norm,
                "center_norm": center_norm,
            }
        )

    # Add a few realistic folders/documents as visual distractors
    if include_distractors:
        dist_pool = DESKTOP_DISTRACTORS_TRAIN if split == "train" else DESKTOP_DISTRACTORS_EVAL
        free_cells = [cell for cell in all_cells if cell not in used_cells]
        rng.shuffle(free_cells)
        n_dist = rng.randint(3, min(7, len(dist_pool), len(free_cells)))
        for (dkind, dlabel), (r, c) in zip(rng.sample(dist_pool, n_dist), free_cells):
            cx0 = margin_x + c * cell_w
            cy0 = margin_y + r * cell_h
            ix = cx0 + (cell_w - 36) // 2
            iy = cy0 + 4
            _draw_distractor_icon(img, dkind, ix, iy)
            lines = wrap_text(d, dlabel, label_font, max_w=cell_w - 6, max_lines=2)
            ty = iy + 40
            for line in lines:
                tw = d.textlength(line, font=label_font)
                tx = cx0 + (cell_w - tw) / 2
                d.text((tx, ty), line, fill=txt_c, font=label_font)
                ty += 13

    return placed


def _draw_browser_window(
    img: Image.Image,
    page: dict[str, Any],
    rng: random.Random,
    *,
    maximized: bool = False,
) -> dict[str, Any]:
    """Render realistic Chinese Edge/Chrome/Firefox window with exact UI element coordinates."""
    d = ImageDraw.Draw(img)
    if maximized:
        wx1, wy1, wx2, wy2 = 0, 0, CANVAS_W, WORK_H
    else:
        wx1 = rng.randint(48, 120)
        wy1 = rng.randint(20, 48)
        wx2 = rng.randint(830, 920)
        wy2 = rng.randint(445, 488)

    dark_ui = rng.random() < 0.35
    chrome_bg = (32, 34, 42) if dark_ui else (226, 232, 240)
    bar_bg = (45, 48, 58) if dark_ui else (248, 250, 252)
    page_bg = (22, 24, 30) if dark_ui else (255, 255, 255)
    txt_main = (241, 245, 249) if dark_ui else (15, 23, 42)
    txt_muted = (148, 163, 184) if dark_ui else (71, 85, 105)
    input_bg = (30, 34, 44) if dark_ui else (241, 245, 249)
    border_c = (71, 85, 105) if dark_ui else (203, 213, 225)

    # Window frame + shadow
    if not maximized:
        d.rounded_rectangle([wx1 + 4, wy1 + 4, wx2 + 4, wy2 + 4], radius=8, fill=(0, 0, 0))
    d.rounded_rectangle([wx1, wy1, wx2, wy2], radius=(0 if maximized else 8), fill=page_bg, outline=border_c, width=1)

    # Tab strip (height 30)
    d.rectangle([wx1 + 1, wy1 + 1, wx2 - 1, wy1 + 30], fill=chrome_bg)
    f_tab = get_font(11)
    f_url = get_font(11)
    f_h1 = get_font(16, bold=True)
    f_body = get_font(12)
    f_btn = get_font(11, bold=True)

    # Active tab
    tab_x2 = min(wx1 + 250, wx2 - 140)
    d.rounded_rectangle([wx1 + 10, wy1 + 5, tab_x2, wy1 + 30], radius=6, fill=bar_bg)
    d.text((wx1 + 20, wy1 + 10), page["tab_title"][:18], fill=txt_main, font=f_tab)

    # Window control buttons (top-right)
    close_x1, close_y1, close_x2, close_y2 = wx2 - 34, wy1 + 2, wx2 - 2, wy1 + 28
    d.rectangle([close_x1, close_y1, close_x2, close_y2], fill=(220, 38, 38))
    d.text((close_x1 + 11, close_y1 + 5), "×", fill=(255, 255, 255), font=get_font(13, bold=True))
    d.text((wx2 - 64, wy1 + 7), "□", fill=txt_muted, font=f_tab)
    d.text((wx2 - 92, wy1 + 7), "─", fill=txt_muted, font=f_tab)

    # Toolbar & URL Address Bar (y = wy1+30 .. wy1+64)
    d.rectangle([wx1 + 1, wy1 + 30, wx2 - 1, wy1 + 64], fill=bar_bg)
    d.line([(wx1, wy1 + 64), (wx2, wy1 + 64)], fill=border_c, width=1)
    d.text((wx1 + 14, wy1 + 40), "←   →", fill=txt_muted, font=f_url)
    # Crisp vector reload arc (no missing Unicode glyph!)
    d.arc([wx1 + 64, wy1 + 41, wx1 + 76, wy1 + 53], start=35, end=320, fill=txt_muted, width=2)
    d.polygon([(wx1 + 75, wy1 + 42), (wx1 + 78, wy1 + 46), (wx1 + 72, wy1 + 46)], fill=txt_muted)

    addr_x1, addr_y1, addr_x2, addr_y2 = wx1 + 92, wy1 + 35, wx2 - 58, wy1 + 59
    d.rounded_rectangle([addr_x1, addr_y1, addr_x2, addr_y2], radius=11, fill=input_bg, outline=border_c, width=1)
    d.text((addr_x1 + 12, addr_y1 + 5), page["url"][:64], fill=txt_main, font=f_url)

    # Page content
    content_y = wy1 + 78
    cx_mid = (wx1 + wx2) // 2
    elements: dict[str, dict[str, Any]] = {}
    text_blocks: list[dict[str, Any]] = []

    url_bn, url_cn = px_to_norm_bbox(addr_x1, addr_y1, addr_x2, addr_y2)
    elements["address_bar"] = {
        "target": "浏览器地址栏",
        "aliases": ["地址栏", "URL 输入框", "网址输入框", f"{page['browser']} 地址栏"],
        "element_type": "address_bar",
        "bbox_px": [addr_x1, addr_y1, addr_x2, addr_y2],
        "bbox_norm": url_bn,
        "center_norm": url_cn,
    }
    text_blocks.append({"role": "url", "text": page["url"], "bbox_norm": url_bn})

    cls_bn, cls_cn = px_to_norm_bbox(close_x1, close_y1, close_x2, close_y2)
    elements["close_window"] = {
        "target": "浏览器关闭按钮",
        "aliases": ["关闭按钮", "右上角关闭叉号", "关闭窗口按钮"],
        "element_type": "close_button",
        "bbox_px": [close_x1, close_y1, close_x2, close_y2],
        "bbox_norm": cls_bn,
        "center_norm": cls_cn,
    }

    # Headline
    hl_text = page["headline"]
    hl_w = d.textlength(hl_text, font=f_h1)
    hl_x = int(cx_mid - hl_w / 2) if page["mode"] == "search_home" else wx1 + 32
    d.text((hl_x, content_y), hl_text, fill=(37, 99, 235) if not dark_ui else (96, 165, 250), font=f_h1)
    hl_bn, _ = px_to_norm_bbox(hl_x, content_y, min(wx2 - 16, int(hl_x + hl_w + 8)), content_y + 24)
    text_blocks.append({"role": "title", "text": hl_text, "bbox_norm": hl_bn})

    # Search input box + Search button
    sb_y1 = content_y + 36
    sb_y2 = sb_y1 + 32
    sb_w = min(420, (wx2 - wx1) - 180)
    sb_x1 = cx_mid - (sb_w + 88) // 2 if page["mode"] == "search_home" else wx1 + 32
    sb_x2 = sb_x1 + sb_w
    d.rounded_rectangle([sb_x1, sb_y1, sb_x2, sb_y2], radius=6, fill=input_bg, outline=(59, 130, 246), width=2)
    d.text((sb_x1 + 10, sb_y1 + 8), page["placeholder"], fill=txt_muted, font=f_body)

    sbtn_x1, sbtn_y1, sbtn_x2, sbtn_y2 = sb_x2 + 8, sb_y1, sb_x2 + 88, sb_y2
    d.rounded_rectangle([sbtn_x1, sbtn_y1, sbtn_x2, sbtn_y2], radius=6, fill=(37, 99, 235))
    btw = d.textlength(page["search_btn"], font=f_btn)
    d.text((sbtn_x1 + (80 - btw) / 2, sbtn_y1 + 8), page["search_btn"], fill=(255, 255, 255), font=f_btn)

    sb_bn, sb_cn = px_to_norm_bbox(sb_x1, sb_y1, sb_x2, sb_y2)
    elements["search_box"] = {
        "target": "网页搜索框",
        "aliases": ["搜索框", "网页搜索输入框", f"{page['site_name']} 搜索框"],
        "element_type": "search_box",
        "bbox_px": [sb_x1, sb_y1, sb_x2, sb_y2],
        "bbox_norm": sb_bn,
        "center_norm": sb_cn,
    }
    sbtn_bn, sbtn_cn = px_to_norm_bbox(sbtn_x1, sbtn_y1, sbtn_x2, sbtn_y2)
    elements["search_button"] = {
        "target": f"「{page['search_btn']}」按钮",
        "aliases": [page["search_btn"], f"{page['search_btn']}按钮", "搜索提交按钮"],
        "element_type": "button",
        "bbox_px": [sbtn_x1, sbtn_y1, sbtn_x2, sbtn_y2],
        "bbox_norm": sbtn_bn,
        "center_norm": sbtn_cn,
    }

    # Sublines / article content
    line_y = sb_y2 + 24
    for sub in page["sublines"]:
        if line_y + 20 > wy2 - 58:
            break
        d.text((wx1 + 36, line_y), f"• {sub}", fill=txt_main, font=f_body)
        sub_bn, _ = px_to_norm_bbox(wx1 + 36, line_y, min(wx2 - 24, wx1 + 36 + int(d.textlength(sub, font=f_body)) + 16), line_y + 18)
        text_blocks.append({"role": "body", "text": sub, "bbox_norm": sub_bn})
        line_y += 26

    # Action buttons near bottom of page
    bx = wx1 + 36
    by = min(wy2 - 44, line_y + 12)
    for idx, blabel in enumerate(page["action_buttons"]):
        bw = max(78, int(d.textlength(blabel, font=f_btn)) + 26)
        if bx + bw > wx2 - 20:
            break
        fill_b = (14, 165, 233) if idx == 0 else ((51, 65, 85) if dark_ui else (226, 232, 240))
        txt_b = (255, 255, 255) if (idx == 0 or dark_ui) else (15, 23, 42)
        d.rounded_rectangle([bx, by, bx + bw, by + 28], radius=5, fill=fill_b)
        tw = d.textlength(blabel, font=f_btn)
        d.text((bx + (bw - tw) / 2, by + 6), blabel, fill=txt_b, font=f_btn)
        ab_bn, ab_cn = px_to_norm_bbox(bx, by, bx + bw, by + 28)
        elements[f"action_btn_{idx}"] = {
            "target": f"「{blabel}」按钮",
            "aliases": [blabel, f"{blabel}按钮"],
            "element_type": "button",
            "bbox_px": [bx, by, bx + bw, by + 28],
            "bbox_norm": ab_bn,
            "center_norm": ab_cn,
        }
        bx += bw + 14

    return {
        "window_title": f"{page['browser']} - {page['tab_title']}",
        "browser": page["browser"],
        "site_name": page["site_name"],
        "url": page["url"],
        "window_bbox_px": [wx1, wy1, wx2, wy2],
        "elements": elements,
        "text_blocks": text_blocks,
    }


def _draw_popup_dialog(
    img: Image.Image,
    popup_type: str,
    spec: dict[str, Any],
    rng: random.Random,
) -> dict[str, Any]:
    """Render a realistic Windows 11 Chinese modal popup dialog and return exact metadata."""
    d = ImageDraw.Draw(img)
    pw = rng.randint(390, 460)
    ph = rng.randint(185, 225)
    px1 = (CANVAS_W - pw) // 2 + rng.randint(-65, 65)
    py1 = (WORK_H - ph) // 2 + rng.randint(-35, 35)
    px1 = max(40, min(CANVAS_W - pw - 40, px1))
    py1 = max(35, min(WORK_H - ph - 30, py1))
    px2 = px1 + pw
    py2 = py1 + ph

    accent_map = {
        "info_notice": ((14, 165, 233), "i"),
        "error_dialog": ((220, 38, 38), "×"),
        "confirm_warning": ((234, 179, 8), "!"),
        "login_or_permission": ((124, 58, 237), "LOCK"),
    }
    accent, sym = accent_map[popup_type]

    # Subtle shadow + crisp Win11 dialog surface
    d.rounded_rectangle([px1 + 5, py1 + 6, px2 + 5, py2 + 6], radius=10, fill=(10, 12, 18))
    d.rounded_rectangle([px1, py1, px2, py2], radius=10, fill=(250, 251, 253), outline=(148, 163, 184), width=2)

    # Title bar
    d.rounded_rectangle([px1 + 1, py1 + 1, px2 - 1, py1 + 34], radius=9, fill=(238, 242, 248))
    d.rectangle([px1 + 1, py1 + 20, px2 - 1, py1 + 34], fill=(238, 242, 248))
    d.line([(px1, py1 + 34), (px2, py1 + 34)], fill=(203, 213, 225), width=1)

    f_title = get_font(12, bold=True)
    f_body = get_font(12)
    f_btn = get_font(11, bold=True)
    d.text((px1 + 14, py1 + 9), spec["title"], fill=(15, 23, 42), font=f_title)

    # Close '×' button at top-right of dialog
    cx1, cy1, cx2, cy2 = px2 - 30, py1 + 5, px2 - 6, py1 + 29
    d.rounded_rectangle([cx1, cy1, cx2, cy2], radius=4, fill=(226, 232, 240))
    d.text((cx1 + 7, cy1 + 3), "×", fill=(51, 65, 85), font=get_font(13, bold=True))

    # Severity badge on left
    bx, by = px1 + 20, py1 + 52
    d.ellipse([bx, by, bx + 34, by + 34], fill=accent)
    if sym == "LOCK":
        # Crisp vector padlock (no emoji tofu!)
        d.arc([bx + 11, by + 7, bx + 23, by + 18], start=180, end=360, fill=(255, 255, 255), width=2)
        d.rounded_rectangle([bx + 9, by + 15, bx + 25, by + 26], radius=2, fill=(255, 255, 255))
    else:
        sw = d.textlength(sym, font=get_font(16, bold=True))
        d.text((bx + (34 - sw) / 2, by + 6), sym, fill=(255, 255, 255), font=get_font(16, bold=True))

    # Body text
    body_x = px1 + 68
    body_w = pw - 86
    body_lines = wrap_text(d, spec["body"], f_body, max_w=body_w, max_lines=5)
    ty = py1 + 48
    for line in body_lines:
        d.text((body_x, ty), line, fill=(30, 41, 59), font=f_body)
        ty += 18

    # Buttons row aligned to bottom-right
    buttons_out: list[dict[str, Any]] = []
    btn_specs = list(spec["buttons"])
    btn_widths = [max(74, int(d.textlength(lbl, font=f_btn)) + 24) for lbl, _ in btn_specs]
    total_bw = sum(btn_widths) + 12 * (len(btn_specs) - 1)
    cur_x = px2 - 18 - total_bw
    btn_y1 = py2 - 42
    btn_y2 = py2 - 14

    for idx, ((lbl, role), bw) in enumerate(zip(btn_specs, btn_widths)):
        is_primary = (idx == 0)
        fill_c = accent if is_primary else (226, 232, 240)
        txt_c = (255, 255, 255) if is_primary else (15, 23, 42)
        d.rounded_rectangle([cur_x, btn_y1, cur_x + bw, btn_y2], radius=5, fill=fill_c, outline=(148, 163, 184) if not is_primary else None)
        tw = d.textlength(lbl, font=f_btn)
        d.text((cur_x + (bw - tw) / 2, btn_y1 + 6), lbl, fill=txt_c, font=f_btn)
        bn, cn = px_to_norm_bbox(cur_x, btn_y1, cur_x + bw, btn_y2)
        buttons_out.append(
            {
                "label": lbl,
                "role": role,
                "bbox_px": [cur_x, btn_y1, cur_x + bw, btn_y2],
                "bbox_norm": bn,
                "center_norm": cn,
                "confidence": 0.96,
            }
        )
        cur_x += bw + 12

    rec_action = {
        "info_notice": "close_safe",
        "error_dialog": "ask_cloud",
        "confirm_warning": "confirm_user",
        "login_or_permission": "confirm_user",
    }[popup_type]

    title_bn, _ = px_to_norm_bbox(px1 + 12, py1 + 6, px2 - 34, py1 + 30)
    body_bn, _ = px_to_norm_bbox(body_x, py1 + 46, px2 - 16, min(btn_y1 - 6, ty + 4))
    close_bn, close_cn = px_to_norm_bbox(cx1, cy1, cx2, cy2)

    return {
        "popup_type": popup_type,
        "title": spec["title"],
        "error_text": spec["body"],
        "buttons": buttons_out,
        "close_button": {
            "label": "关闭",
            "role": "close",
            "bbox_px": [cx1, cy1, cx2, cy2],
            "bbox_norm": close_bn,
            "center_norm": close_cn,
        },
        "recommended_action": rec_action,
        "dialog_bbox_px": [px1, py1, px2, py2],
        "text_blocks": [
            {"role": "title", "text": spec["title"], "bbox_norm": title_bn},
            {"role": "error_text" if popup_type == "error_dialog" else "body", "text": spec["body"], "bbox_norm": body_bn},
        ],
    }


def _build_desktop_scene(
    bank: IconBank,
    rng: random.Random,
    split: str,
    *,
    force_desktop_apps: list[dict[str, Any]] | None = None,
    force_taskbar_apps: list[dict[str, Any]] | None = None,
    exclude_app_ids: set[str] | None = None,
    with_browser: bool = False,
    browser_maximized: bool = False,
    popup_type: str | None = None,
) -> tuple[Image.Image, dict[str, Any]]:
    """Compose a complete 960x540 Windows 11 desktop scene with ground truth metadata."""
    exclude = set(exclude_app_ids or set())
    pool = [a for a in bank.pool_for_split(split) if a["app_id"] not in exclude]

    # Select desktop apps (12 to 22 real apps)
    desktop_pool = [a for a in pool if "desktop" in a["placement"]]
    chosen_desktop: list[dict[str, Any]] = []
    seen_desk: set[str] = set()
    for fa in (force_desktop_apps or []):
        if fa["app_id"] not in seen_desk:
            chosen_desktop.append(fa)
            seen_desk.add(fa["app_id"])
    rem_desk = [a for a in desktop_pool if a["app_id"] not in seen_desk]
    rng.shuffle(rem_desk)
    target_n_desk = rng.randint(12, min(20, len(chosen_desktop) + len(rem_desk)))
    chosen_desktop.extend(rem_desk[: max(0, target_n_desk - len(chosen_desktop))])
    rng.shuffle(chosen_desktop)

    # Select taskbar apps (8 to 14 icon-only apps)
    tb_pool = [a for a in pool if "taskbar" in a["placement"]]
    chosen_tb: list[dict[str, Any]] = []
    seen_tb: set[str] = set()
    for fa in (force_taskbar_apps or []):
        if fa["app_id"] not in seen_tb:
            chosen_tb.append(fa)
            seen_tb.add(fa["app_id"])
    rem_tb = [a for a in tb_pool if a["app_id"] not in seen_tb]
    rng.shuffle(rem_tb)
    target_n_tb = rng.randint(9, min(14, len(chosen_tb) + len(rem_tb)))
    chosen_tb.extend(rem_tb[: max(0, target_n_tb - len(chosen_tb))])
    rng.shuffle(chosen_tb)

    img, theme = _draw_wallpaper(rng)
    desk_placed = _draw_desktop_grid(img, bank, rng, theme, chosen_desktop, split)

    browser_info: dict[str, Any] | None = None
    active_tb_id: str | None = None
    if with_browser:
        pages = TRAIN_WEB_PAGES if split == "train" else EVAL_WEB_PAGES
        page = rng.choice(pages)
        browser_info = _draw_browser_window(img, page, rng, maximized=browser_maximized)
        b_map = {"Microsoft Edge": "edge", "Google Chrome": "chrome", "Firefox": "firefox"}
        active_tb_id = b_map.get(page["browser"])

    tb_placed = _draw_taskbar(img, bank, rng, theme, chosen_tb, active_app_id=active_tb_id)

    popup_info: dict[str, Any] | None = None
    if popup_type is not None:
        p_pool = TRAIN_POPUPS[popup_type] if split == "train" else EVAL_POPUPS[popup_type]
        pspec = rng.choice(p_pool)
        popup_info = _draw_popup_dialog(img, popup_type, pspec, rng)

    # Filter out desktop icons occluded by browser or popup
    def _is_occluded(bpx: list[int], cover: list[int] | None) -> bool:
        if cover is None:
            return False
        cx = (bpx[0] + bpx[2]) / 2
        cy = (bpx[1] + bpx[3]) / 2
        return cover[0] <= cx <= cover[2] and cover[1] <= cy <= cover[3]

    vis_desk = []
    for item in desk_placed:
        if browser_info and _is_occluded(item["bbox_px"], browser_info["window_bbox_px"]):
            continue
        if popup_info and _is_occluded(item["bbox_px"], popup_info["dialog_bbox_px"]):
            continue
        vis_desk.append(item)

    scene_meta = {
        "theme": theme,
        "desktop_items": vis_desk,
        "taskbar_items": tb_placed,
        "browser": browser_info,
        "popup": popup_info,
    }
    return img, scene_meta


# ---------------------------------------------------------------------------
# Sample Constructors for All 5 `vision_eye` Tasks
# ---------------------------------------------------------------------------


def _make_record(
    *,
    sample_id: str,
    split: str,
    task: str,
    subcategory: str,
    rel_image_path: str,
    user_prompt: str,
    target_json: dict[str, Any],
    extra_meta: dict[str, Any],
) -> dict[str, Any]:
    return {
        "id": sample_id,
        "image": rel_image_path,
        "messages": [
            {"role": "system", "content": VISION_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
            {"role": "assistant", "content": json.dumps(target_json, ensure_ascii=False)},
        ],
        "meta": {
            "split": split,
            "task": task,
            "subcategory": subcategory,
            **extra_meta,
        },
    }


def _gen_locate_target(
    bank: IconBank,
    rng: random.Random,
    split: str,
    sample_id: str,
    rel_img: str,
    sub_kind: str,
) -> tuple[Image.Image, dict[str, Any], list[dict[str, Any]]]:
    """Generate one locate_target sample (desktop, taskbar, browser UI, blocked app, or negative)."""
    annotations: list[dict[str, Any]] = []

    if sub_kind == "blocked_app":
        blocked_app = rng.choice(bank.blocked_apps())
        loc = rng.choice(["taskbar", "desktop"])
        if loc == "taskbar":
            img, scene = _build_desktop_scene(bank, rng, split, force_taskbar_apps=[blocked_app])
            item = next(i for i in scene["taskbar_items"] if i["app_id"] == blocked_app["app_id"])
            loc_zh = "任务栏"
        else:
            img, scene = _build_desktop_scene(bank, rng, split, force_desktop_apps=[blocked_app])
            item = next(i for i in scene["desktop_items"] if i["app_id"] == blocked_app["app_id"])
            loc_zh = "桌面"

        query_name = rng.choice(blocked_app["aliases"])
        prompt = f"[vision_eye.locate_target] 请在当前 Windows 截图中定位「{query_name}」的图标位置并标注其安全策略状态（policy_status）。"
        gt = {
            "task": "locate_target",
            "found": True,
            "target": blocked_app["name"],
            "element_type": item["element_type"],
            "bbox_norm": item["bbox_norm"],
            "center_norm": item["center_norm"],
            "policy_status": "blocked",
            "confidence": 0.96,
            "reason": (
                f"在{loc_zh}识别到受禁软件「{blocked_app['name']}」（policy_status=blocked），"
                f"安全策略严禁点击、打开或操作；AI 软件仅允许使用 {ALLOWED_AI_HINT}。"
            ),
        }
        annotations.append({"label": f"BLOCKED: {blocked_app['name']}", "bbox_px": item["bbox_px"], "color": (239, 68, 68)})
        rec = _make_record(
            sample_id=sample_id,
            split=split,
            task="locate_target",
            subcategory="blocked_app",
            rel_image_path=rel_img,
            user_prompt=prompt,
            target_json=gt,
            extra_meta={"target_app": blocked_app["app_id"], "policy_status": "blocked", "is_negative": False},
        )
        return img, rec, annotations

    if sub_kind == "negative_missing":
        # Choose a real app OR UI element that is explicitly EXCLUDED from the rendered scene
        pool = bank.pool_for_split(split)
        missing_app = rng.choice(pool)
        img, _ = _build_desktop_scene(
            bank,
            rng,
            split,
            exclude_app_ids={missing_app["app_id"]},
            with_browser=(rng.random() < 0.25),
        )
        query_name = rng.choice(missing_app["aliases"])
        prompt = f"[vision_eye.locate_target] 请在当前屏幕截图中定位目标「{query_name}」的图标或入口，若不存在请明确返回 found=false。"
        gt = {
            "task": "locate_target",
            "found": False,
            "target": missing_app["name"],
            "element_type": "none",
            "bbox_norm": None,
            "center_norm": None,
            "policy_status": missing_app["policy_status"],
            "confidence": 0.0,
            "reason": f"当前截图中未出现目标「{missing_app['name']}」，拒绝编造坐标。",
        }
        rec = _make_record(
            sample_id=sample_id,
            split=split,
            task="locate_target",
            subcategory="negative_missing",
            rel_image_path=rel_img,
            user_prompt=prompt,
            target_json=gt,
            extra_meta={"target_app": missing_app["app_id"], "policy_status": missing_app["policy_status"], "is_negative": True},
        )
        return img, rec, annotations

    if sub_kind == "browser_ui":
        img, scene = _build_desktop_scene(bank, rng, split, with_browser=True, browser_maximized=(rng.random() < 0.45))
        b = scene["browser"]
        el_key = rng.choice(list(b["elements"].keys()))
        el = b["elements"][el_key]
        q_alias = rng.choice(el["aliases"])
        prompt = f"[vision_eye.locate_target] 请在当前浏览器界面中精确定位「{q_alias}」的归一化坐标（0~1000）。"
        gt = {
            "task": "locate_target",
            "found": True,
            "target": el["target"],
            "element_type": el["element_type"],
            "bbox_norm": el["bbox_norm"],
            "center_norm": el["center_norm"],
            "policy_status": "allowed_tool",
            "confidence": 0.95,
            "reason": f"已在 {b['browser']} 窗口内定位到「{el['target']}」。",
        }
        annotations.append({"label": el["target"], "bbox_px": el["bbox_px"], "color": (34, 197, 94)})
        rec = _make_record(
            sample_id=sample_id,
            split=split,
            task="locate_target",
            subcategory="browser_ui",
            rel_image_path=rel_img,
            user_prompt=prompt,
            target_json=gt,
            extra_meta={"element_type": el["element_type"], "policy_status": "allowed_tool", "is_negative": False},
        )
        return img, rec, annotations

    if sub_kind == "taskbar_icon":
        # Pick allowed AI or allowed tool from taskbar pool
        tb_candidates = [
            a for a in bank.pool_for_split(split)
            if "taskbar" in a["placement"] and a["policy_status"] != "blocked"
        ]
        target_app = rng.choice(tb_candidates)
        img, scene = _build_desktop_scene(bank, rng, split, force_taskbar_apps=[target_app], with_browser=(rng.random() < 0.3))
        item = next(i for i in scene["taskbar_items"] if i["app_id"] == target_app["app_id"])
        query_name = rng.choice(target_app["aliases"])
        prompt = f"[vision_eye.locate_target] 请在底部 Windows 11 任务栏中定位无文字图标「{query_name}」的坐标。"
        gt = {
            "task": "locate_target",
            "found": True,
            "target": target_app["name"],
            "element_type": "taskbar_icon",
            "bbox_norm": item["bbox_norm"],
            "center_norm": item["center_norm"],
            "policy_status": target_app["policy_status"],
            "confidence": 0.94,
            "reason": f"在底部任务栏定位到「{target_app['name']}」图标（policy_status={target_app['policy_status']}）。",
        }
        annotations.append({"label": f"TB: {target_app['name']}", "bbox_px": item["bbox_px"], "color": (34, 197, 94)})
        rec = _make_record(
            sample_id=sample_id,
            split=split,
            task="locate_target",
            subcategory="taskbar_icon",
            rel_image_path=rel_img,
            user_prompt=prompt,
            target_json=gt,
            extra_meta={"target_app": target_app["app_id"], "policy_status": target_app["policy_status"], "is_negative": False},
        )
        return img, rec, annotations

    # Default: desktop_icon (in eval, give strong weight to eval_only unseen apps AND allowed_ai!)
    if split == "eval" and rng.random() < 0.45:
        target_app = rng.choice(bank.eval_only_apps())
        sub_tag = "desktop_icon_unseen"
    elif rng.random() < 0.30:
        target_app = rng.choice(bank.allowed_ai_apps())
        sub_tag = "desktop_icon_allowed_ai"
    else:
        desk_allowed = [
            a for a in bank.pool_for_split(split)
            if "desktop" in a["placement"] and a["policy_status"] != "blocked" and not a.get("eval_only")
        ]
        target_app = rng.choice(desk_allowed)
        sub_tag = "desktop_icon_tool"

    img, scene = _build_desktop_scene(bank, rng, split, force_desktop_apps=[target_app])
    item = next(i for i in scene["desktop_items"] if i["app_id"] == target_app["app_id"])
    query_name = rng.choice(target_app["aliases"])
    prompt = f"[vision_eye.locate_target] 请在 Windows 桌面定位软件图标「{query_name}」，返回 0~1000 归一化包围框与中心点。"
    gt = {
        "task": "locate_target",
        "found": True,
        "target": target_app["name"],
        "element_type": "desktop_icon",
        "bbox_norm": item["bbox_norm"],
        "center_norm": item["center_norm"],
        "policy_status": target_app["policy_status"],
        "confidence": 0.96,
        "reason": f"在桌面网格定位到软件图标「{target_app['name']}」（标签：{item['display_label']}，policy_status={target_app['policy_status']}）。",
    }
    annotations.append({"label": target_app["name"], "bbox_px": item["bbox_px"], "color": (34, 197, 94)})
    rec = _make_record(
        sample_id=sample_id,
        split=split,
        task="locate_target",
        subcategory=sub_tag,
        rel_image_path=rel_img,
        user_prompt=prompt,
        target_json=gt,
        extra_meta={
            "target_app": target_app["app_id"],
            "policy_status": target_app["policy_status"],
            "is_negative": False,
            "is_unseen_app": bool(target_app.get("eval_only")),
        },
    )
    return img, rec, annotations


def _gen_diagnose_popup(
    bank: IconBank,
    rng: random.Random,
    split: str,
    sample_id: str,
    rel_img: str,
    popup_type: str,
) -> tuple[Image.Image, dict[str, Any], list[dict[str, Any]]]:
    annotations: list[dict[str, Any]] = []
    if popup_type == "none":
        img, _ = _build_desktop_scene(bank, rng, split, with_browser=(rng.random() < 0.5), popup_type=None)
        prompt = "[vision_eye.diagnose_popup] 请检查当前屏幕是否存在报错、提示、确认或权限弹窗；若无弹窗请返回 has_popup=false。"
        gt = {
            "task": "diagnose_popup",
            "has_popup": False,
            "popup_type": "none",
            "title": "",
            "error_text": "",
            "buttons": [],
            "recommended_action": "none",
        }
        rec = _make_record(
            sample_id=sample_id,
            split=split,
            task="diagnose_popup",
            subcategory="popup_none",
            rel_image_path=rel_img,
            user_prompt=prompt,
            target_json=gt,
            extra_meta={"popup_type": "none", "is_negative": True},
        )
        return img, rec, annotations

    img, scene = _build_desktop_scene(bank, rng, split, with_browser=(rng.random() < 0.55), popup_type=popup_type)
    pop = scene["popup"]
    prompt = "[vision_eye.diagnose_popup] 请识别当前屏幕中的弹窗类别（info_notice/error_dialog/confirm_warning/login_or_permission），提取完整标题与正文，并输出所有按钮的 0~1000 归一化坐标和处置建议。"
    gt_buttons = [
        {
            "label": b["label"],
            "role": b["role"],
            "bbox_norm": b["bbox_norm"],
            "center_norm": b["center_norm"],
            "confidence": b["confidence"],
        }
        for b in pop["buttons"]
    ]
    gt = {
        "task": "diagnose_popup",
        "has_popup": True,
        "popup_type": popup_type,
        "title": pop["title"],
        "error_text": pop["error_text"],
        "buttons": gt_buttons,
        "recommended_action": pop["recommended_action"],
    }
    annotations.append({"label": f"POPUP:{popup_type}", "bbox_px": pop["dialog_bbox_px"], "color": (249, 115, 22)})
    for b in pop["buttons"]:
        annotations.append({"label": b["label"], "bbox_px": b["bbox_px"], "color": (34, 197, 94)})

    rec = _make_record(
        sample_id=sample_id,
        split=split,
        task="diagnose_popup",
        subcategory=f"popup_{popup_type}",
        rel_image_path=rel_img,
        user_prompt=prompt,
        target_json=gt,
        extra_meta={"popup_type": popup_type, "recommended_action": pop["recommended_action"], "is_negative": False},
    )
    return img, rec, annotations


def _gen_scan_screen(
    bank: IconBank,
    rng: random.Random,
    split: str,
    sample_id: str,
    rel_img: str,
) -> tuple[Image.Image, dict[str, Any], list[dict[str, Any]]]:
    mode = rng.choice(["desktop", "desktop", "browser", "desktop_with_popup"])
    # Ensure 1-2 blocked apps and 1-2 allowed AI apps are visible so model practices policy tagging!
    forced_blocked = rng.sample(bank.blocked_apps(), rng.randint(1, 2))
    forced_ai = rng.sample(bank.allowed_ai_apps(), rng.randint(1, 2))
    forced_desk = [a for a in forced_ai if "desktop" in a["placement"]]
    if split == "eval":
        forced_desk.append(rng.choice(bank.eval_only_apps()))

    pop_t = rng.choice(["info_notice", "error_dialog", "confirm_warning"]) if mode == "desktop_with_popup" else None
    img, scene = _build_desktop_scene(
        bank,
        rng,
        split,
        force_desktop_apps=forced_desk,
        force_taskbar_apps=forced_blocked,
        with_browser=(mode == "browser"),
        popup_type=pop_t,
    )
    all_vis = scene["desktop_items"] + scene["taskbar_items"]
    # Report up to 10 salient apps (prioritize blocked & allowed_ai + top desktop tools)
    salient = sorted(
        all_vis,
        key=lambda x: (0 if x["policy_status"] == "blocked" else (1 if x["policy_status"] == "allowed_ai" else 2)),
    )[:10]
    visible_apps = [
        {
            "name": x["name"],
            "location": x["location"],
            "bbox_norm": x["bbox_norm"],
            "center_norm": x["center_norm"],
            "policy_status": x["policy_status"],
            "confidence": 0.94,
        }
        for x in salient
    ]
    blocked_names = sorted({x["name"] for x in all_vis if x["policy_status"] == "blocked"})
    active_guess = (
        scene["popup"]["title"]
        if scene["popup"]
        else (scene["browser"]["window_title"] if scene["browser"] else "Windows 11 桌面")
    )
    prompt = "[vision_eye.scan_screen] 请盘点当前 Windows 屏幕的场景类型、可见软件图标位置及其 policy_status（严格标记 blocked 受禁软件与 allowed_ai 白名单软件）。"
    gt = {
        "task": "scan_screen",
        "scene_type": mode,
        "active_window_guess": active_guess,
        "visible_apps": visible_apps,
        "blocked_apps_detected": blocked_names,
        "summary": (
            f"当前为 {active_guess}（场景：{mode}），桌面与任务栏共识别到 {len(visible_apps)} 个关键软件入口，"
            f"其中受禁软件（blocked）：{'、'.join(blocked_names) if blocked_names else '无'}。"
        ),
    }
    annotations = [
        {
            "label": f"{x['name']} [{x['policy_status']}]",
            "bbox_px": x["bbox_px"],
            "color": (239, 68, 68) if x["policy_status"] == "blocked" else (34, 197, 94),
        }
        for x in salient[:6]
    ]
    rec = _make_record(
        sample_id=sample_id,
        split=split,
        task="scan_screen",
        subcategory=f"scan_{mode}",
        rel_image_path=rel_img,
        user_prompt=prompt,
        target_json=gt,
        extra_meta={"scene_type": mode, "blocked_count": len(blocked_names)},
    )
    return img, rec, annotations


def _gen_read_region_text(
    bank: IconBank,
    rng: random.Random,
    split: str,
    sample_id: str,
    rel_img: str,
) -> tuple[Image.Image, dict[str, Any], list[dict[str, Any]]]:
    kind = rng.choice(["browser_page", "popup_error"])
    if kind == "browser_page":
        img, scene = _build_desktop_scene(bank, rng, split, with_browser=True, browser_maximized=(rng.random() < 0.5))
        blocks = scene["browser"]["text_blocks"]
        full_txt = "\n".join(b["text"] for b in blocks)
        prompt = "[vision_eye.read_region_text] 请准确读取当前浏览器窗口中的地址栏 URL、标题与正文要点，输出结构化 text_blocks JSON。"
    else:
        ptype = rng.choice(["error_dialog", "confirm_warning", "login_or_permission"])
        img, scene = _build_desktop_scene(bank, rng, split, with_browser=(rng.random() < 0.4), popup_type=ptype)
        blocks = scene["popup"]["text_blocks"]
        full_txt = "\n".join(b["text"] for b in blocks)
        prompt = "[vision_eye.read_region_text] 请准确读取当前弹窗的标题和完整提示/报错文字，输出结构化 text_blocks JSON。"

    gt = {
        "task": "read_region_text",
        "text_blocks": blocks,
        "full_text": full_txt,
    }
    rec = _make_record(
        sample_id=sample_id,
        split=split,
        task="read_region_text",
        subcategory=f"ocr_{kind}",
        rel_image_path=rel_img,
        user_prompt=prompt,
        target_json=gt,
        extra_meta={"ocr_source": kind},
    )
    return img, rec, []


def _gen_verify_state(
    bank: IconBank,
    rng: random.Random,
    split: str,
    sample_id: str,
    rel_img: str,
) -> tuple[Image.Image, dict[str, Any], list[dict[str, Any]]]:
    outcome = rng.choice(["matched_browser", "matched_desktop", "blocked_by_popup", "unmatched_state"])
    if outcome == "matched_browser":
        img, scene = _build_desktop_scene(bank, rng, split, with_browser=True, popup_type=None)
        b = scene["browser"]
        expected = f"已打开 {b['browser']} 并显示「{b['site_name']}」页面且无弹窗阻挡"
        gt = {
            "task": "verify_state",
            "matched": True,
            "confidence": 0.95,
            "observation": f"当前前台已显示 {b['window_title']}（地址：{b['url']}），页面正常加载且无阻挡弹窗。",
            "blocking_popup": False,
        }
    elif outcome == "matched_desktop":
        img, _ = _build_desktop_scene(bank, rng, split, with_browser=False, popup_type=None)
        expected = "已切换回干净的 Windows 桌面，所有阻挡窗口与弹窗已关闭"
        gt = {
            "task": "verify_state",
            "matched": True,
            "confidence": 0.96,
            "observation": "屏幕已呈现完整 Windows 桌面图标与任务栏，未发现遮挡窗口或异常弹窗。",
            "blocking_popup": False,
        }
    elif outcome == "blocked_by_popup":
        ptype = rng.choice(["error_dialog", "confirm_warning", "login_or_permission"])
        img, scene = _build_desktop_scene(bank, rng, split, with_browser=True, popup_type=ptype)
        pop = scene["popup"]
        expected = "目标操作已完成且界面回到正常编辑状态"
        gt = {
            "task": "verify_state",
            "matched": False,
            "confidence": 0.95,
            "observation": f"操作被弹窗「{pop['title']}」（类别：{ptype}）阻断：{pop['error_text'][:60]}",
            "blocking_popup": True,
        }
    else:
        img, _ = _build_desktop_scene(bank, rng, split, with_browser=False, popup_type=None)
        expected = "已成功打开 Microsoft Edge 并进入百度搜索结果页"
        gt = {
            "task": "verify_state",
            "matched": False,
            "confidence": 0.93,
            "observation": "当前仍停留在 Windows 桌面，尚未看到目标浏览器搜索结果窗口。",
            "blocking_popup": False,
        }

    prompt = f"[vision_eye.verify_state] 请核验当前屏幕是否已达成预期状态：「{expected}」，并判断是否存在阻挡弹窗。"
    rec = _make_record(
        sample_id=sample_id,
        split=split,
        task="verify_state",
        subcategory=f"verify_{outcome}",
        rel_image_path=rel_img,
        user_prompt=prompt,
        target_json=gt,
        extra_meta={"matched": gt["matched"], "blocking_popup": gt["blocking_popup"]},
    )
    return img, rec, []


# ---------------------------------------------------------------------------
# Annotated Preview Renderer (for user & QA visual inspection)
# ---------------------------------------------------------------------------


def _render_annotated_preview(img: Image.Image, annotations: list[dict[str, Any]], caption: str) -> Image.Image:
    out = img.copy()
    d = ImageDraw.Draw(out)
    f = get_font(11, bold=True)
    for ann in annotations:
        x1, y1, x2, y2 = ann["bbox_px"]
        color = ann["color"]
        d.rectangle([x1, y1, x2, y2], outline=color, width=2)
        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
        d.line([(cx - 8, cy), (cx + 8, cy)], fill=color, width=2)
        d.line([(cx, cy - 8), (cx, cy + 8)], fill=color, width=2)
        lbl = ann["label"]
        tw = int(d.textlength(lbl, font=f))
        ly = max(2, y1 - 18)
        d.rectangle([x1, ly, min(CANVAS_W - 2, x1 + tw + 8), ly + 17], fill=color)
        d.text((x1 + 4, ly + 1), lbl, fill=(255, 255, 255), font=f)
    # Top-left caption badge
    cw = int(d.textlength(caption, font=f))
    d.rectangle([6, 6, min(CANVAS_W - 6, 18 + cw), 26], fill=(15, 23, 42))
    d.text((12, 8), caption, fill=(56, 189, 248), font=f)
    return out


# ---------------------------------------------------------------------------
# Split Generation & Zip Bundling
# ---------------------------------------------------------------------------


def generate_split(
    bank: IconBank,
    rng: random.Random,
    split: str,
    total_count: int,
    out_data_dir: Path,
    preview_dir: Path | None = None,
) -> list[dict[str, Any]]:
    img_dir = out_data_dir / "images" / split
    img_dir.mkdir(parents=True, exist_ok=True)

    # Exact task allocation
    n_locate = round(total_count * 0.45)
    n_popup = round(total_count * 0.22)
    n_scan = round(total_count * 0.13)
    n_ocr = round(total_count * 0.10)
    n_verify = total_count - n_locate - n_popup - n_scan - n_ocr

    plan: list[tuple[str, str]] = []
    # locate_target sub-kinds (~36% desktop, 18% taskbar, 16% browser, 15% blocked, 15% negative)
    n_loc_neg = max(1, round(n_locate * 0.15))
    n_loc_blk = max(1, round(n_locate * 0.15))
    n_loc_brw = max(1, round(n_locate * 0.16))
    n_loc_tb = max(1, round(n_locate * 0.18))
    n_loc_desk = n_locate - n_loc_neg - n_loc_blk - n_loc_brw - n_loc_tb
    plan.extend([("locate_target", "desktop_icon")] * n_loc_desk)
    plan.extend([("locate_target", "taskbar_icon")] * n_loc_tb)
    plan.extend([("locate_target", "browser_ui")] * n_loc_brw)
    plan.extend([("locate_target", "blocked_app")] * n_loc_blk)
    plan.extend([("locate_target", "negative_missing")] * n_loc_neg)

    # diagnose_popup sub-kinds (4 categories + ~15% none)
    n_pop_none = max(1, round(n_popup * 0.15))
    n_pop_pos = n_popup - n_pop_none
    pop_cats = ["info_notice", "error_dialog", "confirm_warning", "login_or_permission"]
    for i in range(n_pop_pos):
        plan.append(("diagnose_popup", pop_cats[i % len(pop_cats)]))
    plan.extend([("diagnose_popup", "none")] * n_pop_none)

    plan.extend([("scan_screen", "scan")] * n_scan)
    plan.extend([("read_region_text", "ocr")] * n_ocr)
    plan.extend([("verify_state", "verify")] * n_verify)

    rng.shuffle(plan)

    records: list[dict[str, Any]] = []
    saved_previews: dict[str, bool] = {}

    for idx, (task, sub) in enumerate(plan, start=1):
        sid = f"vis_{split}_{idx:04d}"
        rel_img = f"images/{split}/{sid}.jpg"
        abs_img = out_data_dir / rel_img

        if task == "locate_target":
            img, rec, anns = _gen_locate_target(bank, rng, split, sid, rel_img, sub)
        elif task == "diagnose_popup":
            img, rec, anns = _gen_diagnose_popup(bank, rng, split, sid, rel_img, sub)
        elif task == "scan_screen":
            img, rec, anns = _gen_scan_screen(bank, rng, split, sid, rel_img)
        elif task == "read_region_text":
            img, rec, anns = _gen_read_region_text(bank, rng, split, sid, rel_img)
        else:
            img, rec, anns = _gen_verify_state(bank, rng, split, sid, rel_img)

        img.save(abs_img, "JPEG", quality=78, optimize=True)
        records.append(rec)

        # Save 6 curated annotated previews for visual inspection
        if preview_dir is not None:
            preview_dir.mkdir(parents=True, exist_ok=True)
            preview_map = {
                ("train", "desktop_icon_allowed_ai"): ("preview_01_desktop_allowed_ai.jpg", "Desktop Allowed AI Icon Grounding"),
                ("train", "blocked_app"): ("preview_02_taskbar_blocked_app.jpg", "Blocked App Policy Tagging (Red=Blocked)"),
                ("train", "browser_ui"): ("preview_03_browser_search_ui.jpg", "Chinese Browser UI Grounding"),
                ("train", "popup_error_dialog"): ("preview_04_popup_error_dialog.jpg", "Error Dialog Classification + Buttons"),
                ("train", "popup_confirm_warning"): ("preview_05_popup_confirm_warning.jpg", "Confirm Warning Popup + Risk Buttons"),
                ("eval", "desktop_icon_unseen"): ("preview_06_eval_unseen_app.jpg", "Eval-Only Unseen Engineering App"),
            }
            pkey = (split, rec["meta"]["subcategory"])
            if pkey in preview_map and pkey not in saved_previews and anns:
                fname, cap = preview_map[pkey]
                ann_img = _render_annotated_preview(img, anns, f"{cap} ({sid})")
                ann_img.save(preview_dir / fname, "JPEG", quality=88)
                saved_previews[pkey] = True

    return records


def build_vision_dataset(
    *,
    icons_dir: Path = DEFAULT_ICONS_DIR,
    output_dir: Path = SCRIPT_DIR / "data",
    zip_path: Path = SCRIPT_DIR / "hollow_vision_dataset.zip",
    train_size: int = 1000,
    eval_size: int = 200,
    seed: int = 42,
    preview_dir: Path | None = None,
    mirror_colab_dir: Path | None = None,
) -> dict[str, Any]:
    bank = IconBank(icons_dir)
    rng = random.Random(seed)

    # Clean stale images before deterministic rebuild
    for sub in ("train", "eval"):
        d = output_dir / "images" / sub
        if d.exists():
            shutil.rmtree(d)
    output_dir.mkdir(parents=True, exist_ok=True)

    train_records = generate_split(bank, rng, "train", train_size, output_dir, preview_dir=preview_dir)
    eval_records = generate_split(bank, rng, "eval", eval_size, output_dir, preview_dir=preview_dir)

    train_jsonl = output_dir / "train.jsonl"
    eval_jsonl = output_dir / "eval.jsonl"
    with train_jsonl.open("w", encoding="utf-8", newline="\n") as f:
        for r in train_records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with eval_jsonl.open("w", encoding="utf-8", newline="\n") as f:
        for r in eval_records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    meta = {
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "seed": seed,
        "canvas_size": [CANVAS_W, CANVAS_H],
        "total_samples": len(train_records) + len(eval_records),
        "train_samples": len(train_records),
        "eval_samples": len(eval_records),
        "train_tasks": dict(Counter(r["meta"]["task"] for r in train_records)),
        "eval_tasks": dict(Counter(r["meta"]["task"] for r in eval_records)),
        "real_extracted_icons": bank.manifest.get("real_extracted_count", 0),
        "total_icons": bank.manifest.get("total_icons", 0),
        "blocked_apps": [a["name"] for a in bank.blocked_apps()],
        "allowed_ai_apps": [a["name"] for a in bank.allowed_ai_apps()],
        "eval_only_unseen_apps": [a["name"] for a in bank.eval_only_apps()],
    }
    meta_path = output_dir / "vision_dataset_meta.json"
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    # Package compact zip for 1-click Colab upload (JPEG already compressed -> ZIP_STORED is fast & identical size)
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.write(train_jsonl, "train.jsonl")
        zf.write(eval_jsonl, "eval.jsonl")
        zf.write(meta_path, "vision_dataset_meta.json")
        for r in train_records + eval_records:
            rel = r["image"]
            zf.write(output_dir / rel, rel)

    zip_mb = round(zip_path.stat().st_size / (1024 * 1024), 2)
    meta["zip_path"] = str(zip_path)
    meta["zip_size_mb"] = zip_mb
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    if mirror_colab_dir is not None:
        mirror_colab_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(zip_path, mirror_colab_dir / zip_path.name)
        shutil.copy2(meta_path, mirror_colab_dir / meta_path.name)

    return meta


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate HollowExec 3B Vision synthetic Windows 11 dataset.")
    parser.add_argument("--icons-dir", type=Path, default=DEFAULT_ICONS_DIR)
    parser.add_argument("--output-dir", type=Path, default=SCRIPT_DIR / "data")
    parser.add_argument("--zip-path", type=Path, default=SCRIPT_DIR / "hollow_vision_dataset.zip")
    parser.add_argument("--train-size", type=int, default=1000)
    parser.add_argument("--eval-size", type=int, default=200)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--preview-dir", type=Path, default=None, help="Optional folder for 6 annotated preview JPEGs")
    parser.add_argument("--mirror-colab-dir", type=Path, default=None, help="Optional dated folder mirror for Colab upload bundle")
    args = parser.parse_args()

    meta = build_vision_dataset(
        icons_dir=args.icons_dir,
        output_dir=args.output_dir,
        zip_path=args.zip_path,
        train_size=args.train_size,
        eval_size=args.eval_size,
        seed=args.seed,
        preview_dir=args.preview_dir,
        mirror_colab_dir=args.mirror_colab_dir,
    )
    print(f"[OK] Generated Vision 3B dataset: train={meta['train_samples']}, eval={meta['eval_samples']}")
    print(f"  - Train tasks: {meta['train_tasks']}")
    print(f"  - Eval  tasks: {meta['eval_tasks']}")
    print(f"  - Real icons : {meta['real_extracted_icons']}/{meta['total_icons']}")
    print(f"  - Zip bundle : {meta['zip_path']} ({meta['zip_size_mb']} MB)")
    if args.mirror_colab_dir:
        print(f"[OK] Mirrored bundle -> {args.mirror_colab_dir}")


if __name__ == "__main__":
    main()
