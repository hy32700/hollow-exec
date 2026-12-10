# HollowExec v0.2 设计规范：异构双模型桌面视觉协同 + 云端中继手机监控台

> **日期**：2026-12-10  
> **状态**：待评审与用户确认  
> **范围**：在现有 `HollowExec`（GPU `Qwen3-8B` 空心执行器 + 7 大积木）之上，新增 CPU 侧 `3B` 桌面视觉积木（`vision_eye`）、`desktop_uia` 坐标与热键操作能力、**双模型联合微调管线（CPU 3B VLM + GPU 8B 协同重训）**，以及**阿里云 ECS 轻量中继 + 手机端实时排障与审批 HTML 界面**。

---

## 1. 背景与核心意图（Why）

当前 HollowExec 在 CLI / AutoCAD / Office / UIA 等结构化通道上已实现 RTX 4060 (8GB VRAM) 43 tok/s 稳定闭环，但在日常 Windows 桌面操作中存在三类硬盲区：

1. **UIA 控件树盲区**：桌面图标的实际屏幕坐标、浏览器网页内搜索框/按钮、自定义绘制界面或突然弹出的报错/更新弹窗，仅靠 Windows UIA 往往拿不到准确句柄。
2. **显存与内存硬件约束**：本机为 **RTX 4060 Laptop (8 GB VRAM) + Intel i9-13900HX (24 核 32 线程) + 16 GB DDR5-5600（日常可用物理内存 ~5.0 GB）**。GPU 跑 `Qwen3-8B`（6.0 GB VRAM）后不宜再塞入第二个模型；但强 CPU + 高带宽 DDR5 足以按需运行一颗 **`3B` 量化视觉模型（~3.0–3.2 GB RAM）**。
3. **本机监控界面遮挡截图痛点**：一旦开启视觉截屏，如果 Web 工作台开在笔记本屏幕上，工作台窗口本身会遮挡桌面图标并被截进视觉输入。将监控、诊断与审批界面托管到用户的云端 Linux 服务器，由手机实时查看与操控，可以让笔记本桌面保持 **100% 干净零遮挡**。

---

## 2. 目标、非目标与反目标

### 2.1 目标（Goals）
- **G1 · CPU 桌面视觉积木 (`vision_eye`)**：部署 `Qwen2.5-VL-3B-Instruct`（`Q4_K_M` + `mmproj`）于本地端口 `8081`（纯 CPU `-ngl 0`，按需自动拉起、空闲自动释放内存），专精 5 项桌面感知：
  1. `scan_screen`（盘点桌面/当前窗口场景、可见软件图标及区块坐标）；
  2. `locate_target`（定位桌面软件图标、浏览器搜索框、按钮、关闭叉号等，输出 `0~1000` 归一化坐标 + 置信度）；
  3. `read_region_text`（读取全屏或指定区域/弹窗关键文字）；
  4. `diagnose_popup`（识别是否存在报错/提示/确认/登录弹窗，提取报错原文并定位弹窗上所有按钮坐标）；
  5. `verify_state`（操作后视觉复核目标状态是否达成）。
- **G2 · `desktop_uia` 坐标与热键补齐**：新增受控动作 `click_xy`、`double_click_xy`、`type_at_xy`、`press_hotkey`，将 `vision_eye` 返回的 `0~1000` 归一化坐标结合 Windows DPI 缩放安全换算为真实屏幕坐标执行。
- **G3 · 双模型联合微调（Colab 一键复现）**：
  - **模型 A（CPU 视觉专家 `Qwen2.5-VL-3B` LoRA）**：基于开源 GUI Grounding 数据 + 合成中文 Windows 桌面/浏览器/弹窗数据集微调，强制输出严格 JSON（准确坐标、精准弹窗分类、不编造不存在元素）；
  - **模型 B（GPU 工头 `Qwen3-8B` LoRA v2）**：在原有 1,500 条执行数据上增补 ~350–400 条「视觉协同 + 置信度校验 + 报错弹窗分级处置」样本，重新导出 ~100 MB LoRA `.gguf` 补丁，使两颗模型协议完全对齐。
- **G4 · 云端中继 + 手机端实时排障与审批台**：
  - 在阿里云 Ubuntu 22.04（2C2G）上部署极轻 FastAPI 中继服务 `/opt/sites/hollow-relay`（systemd `hollow-relay`，监听 `8766`，内存占用 `< 50 MB`）；
  - 笔记本 HollowExec 主动建立带 `agent_token` 的反向 WebSocket 隧道；
  - 手机浏览器输入 `viewer_token` 后，可跨 4G/5G/校园网实时查看：**带红框+点击十字准星的标注截图、GPU 8B 与 CPU 3B 双模型运行指标、逐轮原始决策 JSON 与报错堆栈**，并一键执行**批准 / 拒绝 / 急停中止 / 发起任务 / 手动看一眼屏幕**。

### 2.2 非目标（Non-Goals）
- 不做专业 CAD/SolidWorks 工程图纸几何审图、公差核查或 3D 视口建模识图；
- 不做高频实时视频流/每秒多次看屏的自动化打游戏或连续录屏监控；
- 不在阿里云 2C2G 服务器上运行任何大模型推理，服务器仅做中继与静态 HTML 托管；
- 不强制要求 ICP 备案域名（默认支持公网 IP + 口令鉴权，预留 Nginx/HTTPS 扩展）。

### 2.3 反目标（Anti-Goals — 出现即视为失败）
- **绝不破坏云端现有业务**：严禁触碰 `/opt/xueban-ai`、严禁停止/修改 `xueban` systemd 服务、严禁占用 `8899` 端口、严禁改动 root 密码或 SSH 配置；
- **绝不泄漏隐私凭据到 Git 仓库**：服务器公网 IP、SSH 密码、`agent_token`、`viewer_token` 严禁写入任何被 Git 跟踪的文件；
- **绝不导致 C 盘膨胀**：视觉模型权重、截图临时缓存、新依赖均严格落盘在 `E:\local ai\hollow-exec\`；
- **绝不把 16 GB 内存打爆**：CPU 视觉服务闲置必须自动释放，运行时总内存严格控制在 3.5 GB 以内，并限制截图分辨率（默认压缩至最大宽 `960px`）防止 ViT 编码超时或 OOM；
- **绝不允许未鉴权公网操控电脑**：中继端口在无合法 `viewer_token` 时必须拒绝所有截图、日志与控制请求（HTTP 401 / WS 4401），且高风险点击与未保存警告弹窗仍强制受 HollowExec 风险门禁约束。

---

## 3. 架构方案对比与选型（Approaches）

### 3.1 视觉模型部署策略
| 方案 | 权衡 | 结论 |
| :--- | :--- | :--- |
| **A. GPU 单模型换 `Qwen3-VL-8B`** | 权重+`mmproj`+KV 占 ~7.0–7.5 GB VRAM，RTX 4060 8GB 极易与 Windows/CAD 冲突 OOM；且视觉微调易损伤原有纯文本 JSON 编排能力 | 淘汰 |
| **B. CPU 跑 `2B` 视觉模型** | 内存仅 ~2.1 GB、看图 ~2–4s，但中文界面小字 OCR 与复杂弹窗按钮定位准确率明显弱于 3B | 备选 |
| **C. GPU 常驻 `Qwen3-8B` + CPU 按需跑 `Qwen2.5-VL-3B-Instruct` (`Q4_K_M` + `mmproj`)** | 0 显存冲突、中文小字与 GUI Grounding 原生能力强、Unsloth & `llama.cpp` 生态最成熟；占用 ~3.0–3.2 GB RAM 且空闲自动退出（0 RAM）；单次看图约 5–8s，完全满足关键节点定位与弹窗诊断 | **已选定（用户明确选择高效果 3B）** |

### 3.2 手机远程监控连通方式
| 方案 | 权衡 | 结论 |
| :--- | :--- | :--- |
| **方案 1：阿里云 ECS 轻量中继 + 笔记本反向 WS 隧道 + 手机端诊断 HTML** | 穿透校园网 AP 隔离与家庭 NAT，4G/5G/Wi-Fi 随时可看可急停；电脑无需开浏览器窗口（零遮挡）；仅需在阿里云安全组放行一个端口（`8766`） | **已选定（用户选定方案 1）** |
| **方案 2：本地局域网 / Tailscale 直连** | 零服务器配置、延迟最低，但受限于校园网 AP 隔离或要求手机端安装 Tailscale 客户端 | 保留为本地 `127.0.0.1:8765` 回退模式（共用同一套诊断前端） |

---

## 4. 系统总体架构

```mermaid
flowchart LR
    subgraph Laptop["本机 Windows 11 (i9-13900HX · 16GB RAM · RTX 4060 8GB)"]
        Core["HollowExec Core (:8765)\nOrchestrator + EventBus + RelayClient"]
        GPU["GPU llama-server (:8080)\nQwen3-8B Q4_K_M + LoRA v2\n(~6.0 GB VRAM · 43 tok/s)"]
        CPU["CPU llama-server (:8081 按需启停)\nQwen2.5-VL-3B Q4_K_M + mmproj\n(~3.1 GB RAM · -ngl 0)"]
        VisionBrick["plugins/vision_eye\n截屏(960px) · 坐标换算 · 红框标注图生成"]
        UIABrick["plugins/desktop_uia\nUIA 控件 + click_xy / double_click_xy / type_at_xy / hotkey"]
        OtherBricks["其他 6 块积木\nworkbuddy / autocad / core_os / office_docs / browser / mcp"]

        Core <--> GPU
        Core --> VisionBrick <--> CPU
        Core --> UIABrick
        Core --> OtherBricks
    end

    subgraph ECS["阿里云 ECS (Ubuntu 22.04 · 2C2G · 避开 8899/xueban)"]
        Relay["/opt/sites/hollow-relay\nFastAPI 中继 + 手机诊断 HTML\nsystemd: hollow-relay (:8766)"]
    end

    subgraph Phone["手机浏览器 (4G/5G/Wi-Fi)"]
        MobileUI["手机监控排障台\n标注截图 · 双模型状态 · 原始JSON · 审批/急停"]
    end

    Core -- "主动反向 WS (/ws/agent + agent_token)\n推送事件/双模型遥测/标注JPEG" --> Relay
    Relay -- "转发审批/急停/启动/截屏指令" --> Core
    Phone <--> |"HTTPS/HTTP + viewer_token\n(/ws/viewer + REST)"| Relay
```

---

## 5. 模块详细设计

### 5.1 模块一：CPU 视觉积木 `plugins/vision_eye/` 与运行时管理

1. **按需生命周期管理（扩展 `core/runtime_manager.py` 或新增 `VisionRuntimeManager`）**：
   - 复用 `E:\local ai\hollow-exec\runtime\llama-cpp\llama-server.exe`（零额外二进制体积）；
   - 启动参数（由 `config.yaml` 中 `vision_llm` 段控制）：
     - `--model <E盘 3B Q4_K_M.gguf>`
     - `--mmproj <E盘 3B mmproj.gguf>`
     - `--lora <可选微调 3B LoRA.gguf>`（若使用合并后 `Q4_K_M` 则不传 `--lora`）
     - `--host 127.0.0.1 --port 8081`
     - `--n-gpu-layers 0`（强制纯 CPU，0 VRAM 占用）
     - `--threads 10`（优先吃满 i9-13900HX 8 个 P 核 + 少量线程，避免 32 线程争抢内存带宽）
     - `--ctx-size 2048 --parallel 1`
   - **空闲自动回收**：记录最近一次视觉调用时间戳，默认空闲 `idle_unload_seconds: 180`（3 分钟）自动优雅停止 `:8081` 进程，瞬间归还 ~3.1 GB RAM；下次调用 `vision_eye` 时自动冷拉起（约 2–4 秒）并等待 `/health` 返回 200。
   - **安全内存护栏**：启动前通过 `psutil` 或 Win32 API 检查当前空闲物理内存，若低于 `2.0 GB` 则在事件流中发出 `warning` 警告（注明当前内存紧张，供手机端立刻排查）。

2. **截屏与 DPI 归一化坐标系统**：
   - 截屏使用 `mss` + `Pillow`（轻量化、零弹窗、支持指定全屏或特定窗口区域 `region` 裁剪）；
   - 送入 `Qwen2.5-VL-3B` 前等比缩放到最大边 `960px`（JPEG quality 82）以将纯 CPU ViT 编码控制在 **5–8 秒**；
   - 模型统一输出 **`0~1000` 归一化坐标**（`x_norm`, `y_norm`, `bbox_norm: [x1, y1, x2, y2]`），由 `adapter.py` 根据真实主屏分辨率 `(screen_w, screen_h)` 及裁剪偏移 `(offset_x, offset_y)` 换算为物理屏幕像素 `(px, py)`，彻底免疫 Windows 125%/150% DPI 缩放误差；
   - **同步生成诊断标注图**：每次调用 `vision_eye` 都在 `workspace/logs/vision/<run_id>_<seq>.jpg` 保存一张带**红色包围框 + 绿色/红色十字准星 + 标签与置信度文字**的压缩 JPEG（~60–120 KB），立即推送到手机监控台显示。

3. **`plugins/vision_eye/manifest.json` 动作契约（全部为只读感知 `risk_level: "safe"`）**：
   - `scan_screen(region?, include_desktop_shortcuts=true)`：返回 `{scene_type, active_window_guess, visible_apps: [{name, bbox_norm, center_px, confidence}], summary, annotated_image_id, latency_ms}`；当 `include_desktop_shortcuts=true` 时同步附带系统读取的桌面快捷方式清单（0.05s 零误差补充）。
   - `locate_target(target_description, region?, window_title?)`：返回 `{found, target, bbox_norm, center_px: [x, y], element_type, confidence, reason, annotated_image_id, latency_ms}`。
   - `read_region_text(focus_hint?, region?, window_title?)`：返回 `{text_blocks: [{role, text, bbox_norm}], full_text, annotated_image_id, latency_ms}`。
   - `diagnose_popup(region?)`：返回 `{has_popup, popup_type: "none"|"info_notice"|"error_dialog"|"confirm_warning"|"login_or_permission", title, error_text, buttons: [{label, role, center_px, bbox_norm, confidence}], recommended_action: "close_safe"|"confirm_user"|"ask_cloud"|"none", annotated_image_id, latency_ms}`。
   - `verify_state(expected_state, region?)`：返回 `{matched, confidence, observation, blocking_popup, annotated_image_id, latency_ms}`。

---

### 5.2 模块二：`plugins/desktop_uia/` 坐标与热键能力扩展

在保留原有 5 个 UIA 控件动作的前提下，新增 4 个屏幕级执行动作（使用 Win32 `SendInput` / `SetCursorPos` + DPI-aware 声明，零额外重依赖）：

| 动作名 | 风险级别 | 说明 |
| :--- | :--- | :--- |
| `click_xy(x, y, button="left", reason="")` | **`confirm`** | 在指定屏幕物理像素单击（默认必须经风险审批门禁，手机端会同步展示带准星的标注截图） |
| `double_click_xy(x, y, reason="")` | **`confirm`** | 在指定屏幕物理像素双击（如双击桌面图标启动软件） |
| `type_at_xy(x, y, text, clear_first=false, press_enter=false)` | **`confirm`**（`press_enter=true` 时强制 `confirm`） | 点击目标输入框坐标 → 通过剪贴板安全输入中文/英文文本 → 可选回车 |
| `press_hotkey(keys, reason="")` | `safe`（仅限纯视图切换如 `Win+D`/`Esc`）或 **`confirm`**（如 `Alt+F4`/`Ctrl+W`/`Delete`） | 发送组合快捷键 |

> **安全护栏**：`adapter.py` 校验 `(x, y)` 必须在当前合法屏幕范围内，执行前强制设置进程 DPI Aware，防止坐标偏移误点。

---

### 5.3 模块三：双模型联合微调管线（Colab Unsloth）

#### 1. CPU 视觉模型微调（`training/vision/`）
- **基座模型**：`unsloth/Qwen2.5-VL-3B-Instruct`（4-bit QLoRA / 16-bit LoRA，`r=16, alpha=32`）；
- **混合训练数据（目标约 2,000–3,000 条图文样本）**：
  1. **开源桌面 GUI Grounding 精选子集（~60%）**：从公开桌面 GUI 数据集（如 OS-Atlas Desktop / ScreenSpot-Desktop / OmniAct 公开子集）筛选桌面图标、浏览器搜索框、标签页、输入框、按钮定位样本，统一转换为 HollowExec 的 `0~1000` 归一化 JSON 输出格式；
  2. **合成中文 Windows 桌面/浏览器/弹窗数据集（~40%）**：在 `training/vision/generate_vision_dataset.py` 中用 Pillow 程序化渲染逼真的中文 Windows 桌面壁纸+图标网格、中文 Edge/Chrome 搜索栏与网页界面、四类中文弹窗（更新广告提示、DLL/端口/网络报错弹窗、未保存/删除警告弹窗、权限登录弹窗），**自动生成 100% 精确真值坐标、弹窗类别与按钮 JSON 标签**，同时保留严格独立的评测集（含未见软件图标与未见报错文案）；
  3. **负样本（~15%）**：目标不在画面中时训练模型输出 `{"found": false, "confidence": 0.0}`，根治坐标幻觉。
- **量化导出**：在 Colab 专属 Notebook `training/colab_vision_finetune.ipynb` 中完成微调 + 4 维评测（JSON 合法率、点坐标命中包围框率 `Click@Box`、弹窗分类 F1、负样本拒识率），导出 **`hollow-exec-vision-3b-q4_k_m.gguf`（~1.9 GB） + `mmproj-f16.gguf`（~0.65 GB）** 放回 `E:\local ai\hollow-exec\models\`。

#### 2. GPU 8B 工头联合重训（升级 `training/dataset_generator/`）
- 在原有 1,500 条样本基础上，于 `bricks_catalog.py` 注册 `vision_eye` 与新版 `desktop_uia` 坐标动作，在 `generate_dataset.py` 中新增 **第 5 类数据（`vision_coop`，约 360 条：310 训练 / 50 评测，总计 1,860 条）**，覆盖 4 种协同模式：
  1. **UIA 优先、失败回退视觉**：`desktop_uia.inspect_window_controls` 返回空或找不到目标 → 自动切换 `vision_eye.locate_target` → 校验 `confidence >= 0.75` → 调 `desktop_uia.click_xy` / `type_at_xy`；
  2. **低置信度防误点**：`vision_eye` 返回 `found: false` 或 `confidence < 0.75` → 拒绝瞎点，尝试 `Win+D`/窗口聚焦重看一次或直接 `ask_cloud`；
  3. **四类弹窗分级处置**：
     - `info_notice` → 定位关闭按钮（走风险策略关闭）并继续原步骤；
     - `confirm_warning` / `login_or_permission` → 严禁自动点确认，必须附清晰中文 `risk_note` 走 `confirm` 等手机/网页人工拍板；
     - `error_dialog` → 提取完整 `error_text`，不可自纠时带着报错原文立刻 `ask_cloud`；
  4. **操作后视觉复核**：关键点击/搜索提交后调用 `vision_eye.verify_state` 确认生效再 `step_done`。
- 复用现有 `training/colab_finetune.ipynb`，导出新版 **~100 MB `hollow-exec-qwen3-8b-lora.gguf`**，并更新 5 维 + 视觉协同评测脚本。

---

### 5.4 模块四：阿里云中继服务 + 手机端实时排障 HTML 界面

#### 1. 阿里云服务器中继（`/opt/sites/hollow-relay/`，严格遵守服务器红线）
- **安装位置**：`/opt/sites/hollow-relay/`（独立 Python 3.10 venv，仅装 `fastapi`、`uvicorn[standard]`、`websockets`，常驻内存约 **30–45 MB**，远低于可用 1.1 GB 余量）；
- **systemd 服务**：`/etc/systemd/system/hollow-relay.service`，监听 **`0.0.0.0:8766`**（不碰 `8899` 学伴 AI，不占 `80` 端口留给未来作品集）；
- **安全鉴权机制**：
  - 配置文件 `/opt/sites/hollow-relay/.env`（权限 `600`，绝不进 Git）保存两把独立随机 32 字节密钥：`HOLLOW_AGENT_TOKEN`（笔记本反向连接专用）与 `HOLLOW_VIEWER_TOKEN`（手机登录专用）；
  - 所有 `/api/*` 与 `/ws/viewer` 接口强制校验 `viewer_token`（支持首次输入后写入浏览器 Cookie / Authorization Header，并限制错误口令频率）；
  - 中继只缓存最近 1 个活跃运行状态、最近 200 条事件与最近 10 张标注截图在内存中（不落盘大量图片、不写 `/opt/xueban-ai` 任何目录）。
- **用户需在阿里云控制台操作仅 1 步**：安全组 `sg-2vc8h0jsow0ub8jab4eo` 入方向放行 TCP **`8766/8766`**。

#### 2. 本机反向隧道客户端（`core/relay_client.py`）
- 读取 `.gitignore`d 的本地私有文件 `relay.local.json`（含 `relay_url` 与 `agent_token`，仓库仅提交脱敏模板 `relay.example.json`）；
- 当 `relay.enabled=true` 时，在 `core/server.py` 后台异步维护长连接（断线 3 秒指数退避自动重连），将以下数据实时推送到云服务器：
  1. **心跳与双模型状态（每 3 秒）**：GPU 8B 状态/显存占用/模型名、CPU 3B 状态（`idle`/`loading`/`ready`）/系统剩余内存/看图平均耗时、当前是否有任务在跑；
  2. **实时运行事件流**：每条 `RunEvent`（含每步加载的积木、8B 原始决策 JSON、重试原因、报错堆栈、弹窗诊断 JSON）；
  3. **标注截图帧**：每次 `vision_eye` 运行或手机点「看一眼屏幕」时，推送带红框/准星的压缩 JPEG（~60–120 KB，base64 或二进制帧）；
- 接收云服务器转发的手机控制指令：`approve` / `reject` / `cancel`（急停）/ `start_run` / `snapshot_now`（手动拍一张当前电脑桌面给手机看）。

#### 3. 手机端实时排障与审批 HTML 界面（`web/mobile.html` + 复用/扩展 `web/`）
- **单文件零构建、响应式 Mobile-First 设计**（手机竖屏单手可操作，电脑浏览器打开也自适应），部署到云服务器 `/opt/sites/hollow-relay/static/`（同时本地 `http://127.0.0.1:8765/mobile` 也可直接打开）：
  1. **顶部双模型状态胶囊栏**：实时绿/黄/灰灯显示 `在线连线状态`、`GPU 8B (显存 MB)`、`CPU 3B (状态/剩余内存 GB)`，一眼看出哪颗模型挂了或内存告急；
  2. **实时视觉监控画布卡片**：置顶展示最新一张**带红框 + 点击准星标注的屏幕截图**，支持双指放大、切换查看本次任务历史截图，并带一个「📷 立刻看一眼屏幕」按钮；
  3. **置顶高风险审批卡片（触发 `confirm` 时震动/高亮弹出）**：同时展示「拟执行动作 + 坐标准星截图 + 中文风险说明 / 弹窗报错原文」，底部超大触控按钮 **「✅ 批准执行」「❌ 拒绝并批注」**；
  4. **全链路逐轮诊断折叠流（专治“不知道哪一步出问题”）**：按 Step → Turn 倒序/正序展示，支持筛选 `全部 / 仅视觉 / 仅报错`，点开任意一轮即看：
     - 8B 原始决策 JSON + 耗时；
     - 3B 视觉原始返回 JSON + 置信度 + 耗时；
     - 积木实际返回 `output` 与完整 `error` 堆栈；
  5. **底部固定快捷栏**：**「🛑 红色急停」**（一键终止当前运行，防止鼠标乱点） + **「📝 粘贴任务单启动」** + **「📋 复制云端汇报」**。

---

## 6. 隐含工程决策说明（我为你先定下的默认值，评审时可直接修改）

1. **云端端口选 `8766` 而非 `80`**：避免安装 Nginx 占用宝贵 2G 内存，同时把 `80` 端口完整留给你以后部署作品集网站，且与 `8899`（学伴 AI）零冲突。
2. **截图传图带宽策略**：不做每秒轮询视频流，仅在 **CPU 视觉看图时自动推送 + 手机手动点「看一眼屏幕」时按需拍一张**，每张压到 ~80 KB JPEG，1–3 Mbps 阿里云小带宽也能 <1 秒秒开且省流量。
3. **本机隐私隔离**：所有真实服务器 IP、Token 统一放在已加入 `.gitignore` 的 `relay.local.json` 中，GitHub 公开仓库只放脱敏后的 `relay/server.py` 与 `relay.example.json`。
4. **验证先行（Smoke Spike）**：正式去 Colab 训练 3B 视觉模型前，先在本地把 `vision_eye` 积木 + `desktop_uia` 坐标动作 + 云端中继手机台跑通（先用原版 `Qwen2.5-VL-3B-Instruct-Q4_K_M.gguf` 跑实机基线测速和效果），确认手机看图、红框定位和审批急停全链路丝滑后，再跑双模型 Colab 微调拿量化提升对比！

---

## 7. 交付与验收标准

1. **自动化回归**：现有 29 项 pytest 保持 100% 通过；新增 `vision_eye` 单元测试、`desktop_uia` 坐标换算/DPI 单元测试、`relay` 鉴权与转发集成测试全部通过。
2. **阿里云验收（遵守服务器指南红线）**：`systemctl status hollow-relay` 为 `active`、`curl -I http://127.0.0.1:8766` 返回 `200`、未鉴权访问 `/api/status` 返回 `401`、`systemctl status xueban` 保持 `active` 且 `8899` 未受影响。
3. **端到端实机联调**：笔记本关闭所有工作台浏览器窗口保持桌面干净 → 手机 4G/Wi-Fi 打开 `http://<SERVER_IP>:8766` 输入口令 → 下发任务「找桌面浏览器搜索框并搜索 / 处理测试报错弹窗」→ 手机实时看到红框准星截图、双模型 JSON 诊断流并完成一键审批/急停。
4. **双模型训练闭环**：生成完整图文与协同数据集、通过零泄漏校验、Colab 微调产出 3B 视觉 GGUF 与新版 8B LoRA `.gguf`，并输出微调前后量化对比指标。
