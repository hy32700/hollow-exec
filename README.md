# HollowExec · 空心执行器

> **Cloud Brain（云端大脑） + Local `Qwen3-8B` Hollow Foreman（本地 8B 空心工头） + Pluggable Software Bricks（可插拔软件积木）**
>
> 专为 **RTX 4060 Laptop（8GB VRAM）** 与 **零 C 盘膨胀（全量落盘非系统盘）** 设计的开源本地智能体执行框架：云端强模型负责零成本出任务单，本地 8B 空心执行器负责严格 JSON 调度与风险审批，将本机 **AutoCAD / Office / 免费额度 AI 客户端（WorkBuddy / CodeBuddy CLI）/ 浏览器 / Windows UIA / MCP** 统一积木化协同。

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Model](https://img.shields.io/badge/Local_Executor-Qwen3--8B_Q4__K__M_%2B_LoRA-06B6D4)
![VRAM](https://img.shields.io/badge/RTX_4060_8GB-6032_MiB_%7C_36%E2%80%9338_tok%2Fs-10B981)
![Platform](https://img.shields.io/badge/OS-Windows_11_PowerShell_5.1-0078D6)
![Zero C Bloat](https://img.shields.io/badge/Storage-Zero_C_Drive_Bloat-F59E0B)
![License](https://img.shields.io/badge/License-MIT-blue)

---

## 一、核心理念：为什么叫「空心执行器」？

市面上大多数本地 Agent 试图让 7B/8B 小模型同时承担**复杂长程规划 + 领域知识问答 + 多步工具调用 + 视觉看屏**，在 8GB 显存笔记本上极易出现规划幻觉、JSON 崩坏与显存爆掉。

**HollowExec 反其道而行之，把「大脑」「工头」「双手」彻底解耦：**

1. **云端大脑（Cloud Brain）只做高价值规划（零 API 费）**：通过 Web 工作台一键复制带「已安装积木 + 免费额度清单」的系统提示词，让任意强云端模型（Gemini / ChatGPT / Claude / DeepSeek 等网页对话）生成标准结构化**任务单（Task Sheet）**。
2. **本地 `Qwen3-8B` 只做「空心工头」（Hollow Foreman）**：不背百科全书、不开启冗长思考链（`enable_thinking=False`），原生绑定 **llama.cpp JSON Schema 约束解码**，并配套 **Unsloth LoRA SFT（仅 ~100 MB `.gguf` 补丁热叠加）** 强化 4 种执行肌肉记忆：
   - **按需读谱直出严格 JSON**：每步只注入 1–2 个相关积木 Schema（省显存、零干扰），按 JSON Schema 输出 7 键决策；
   - **零样本新积木泛化**：新接入从未见过的本地软件积木，仅靠读 `manifest.json` 即可精准调用，**无需重新训练模型**；
   - **报错自纠与双通道降级**：自动解析报错轨迹修正参数（最多 2 次重试），支持 `dual_cli_uia` 从 `CLI` 自动降级到 `UIA`，超限则干净 `ask_cloud` 上报；
   - **分级风险门禁（Zero Hallucination）**：`safe` 自动放行、`confirm` 强制输出中文 `risk_note` 暂停等待人工审批、`blocked` / 缺失积木坚决拒绝并上报云端。
3. **软件积木层（Pluggable Software Bricks）串联「免费额度 AI 打工仔 + 专业工程软件」**：
   - 把腾讯 **WorkBuddy / CodeBuddy CLI**（每月免费积分 AI 编程与写作工作台）封装为 `worker_ai_brick`（`cost_tier: "free_quota"`），让云端大脑主动把耗时初稿撰写、DXF/脚本生成、资料整理派发给免费额度打工仔；
   - 再由本机零成本专业软件积木（**AutoCAD 2020 无头内核 `accoreconsole.exe`**、`office_docs`、`core_os`、`dedicated_browser`、`desktop_uia`、`mcp_bridge`）自动转换验收，最终落盘为原生 `.dwg` 图纸、Word 实验报告、Excel 数据表或 PPTX 成果！

---

## 二、实机演示与界面截图

### 1. 端到端实机验证：WorkBuddy 免费额度 CLI + AutoCAD 2020 自动生成建筑三视图 `.dwg`

在 **RTX 4060 Laptop (8GB VRAM)** 上运行本地 `Qwen3-8B` 空心执行器，执行 2 步跨软件任务单：
1. **Step 1 (`workbuddy.dispatch_task` · `cli` 免费通道)**：派发给免费额度模型编写脚本，在 `workspace/dropoff/` 生成带 4 个规范图层（`WALL` / `DOOR_WIN` / `AXIS` / `TITLE`）、91 个实体的 `room_3views.dxf`；
2. **Step 2 (`autocad.convert_dxf_dwg` · `accoreconsole.exe` 无头内核)**：静默调用本机 AutoCAD 2020 核心控制台，将 DXF 转换为原生 AutoCAD 2018 格式 `small_room_3views.dwg`（20 KB，零弹窗、0 次重试、100% 自动闭环）。

![WorkBuddy CLI + AutoCAD 2020 自动生成的建筑小房间三视图预览](docs/assets/room_3views_preview.png)

> 同步已通过实机验证的其他流水线：**机电 PID 控制仿真脚本 → 自动生成结构化 Word 实验报告（`.docx`，3 步 45.6s）**、**AutoCAD 无头法兰盘/圆原生 `.dwg` 绘图**。

### 2. 本地 Web 工作台（深色工业风 / 浅色工程蓝图双主题）

| 高风险操作人工审批门禁 (`confirm`) | 任务完成与一键回传云端汇报 |
| :---: | :---: |
| ![Web 工作台风险审批横幅](docs/assets/workbench_approval.png) | ![任务完成与结构化中文汇报](docs/assets/workbench_completed.png) |

| 可插拔积木管理中心与 1 分钟热重载 | 浅色工程蓝图主题与 8B 评测面板 |
| :---: | :---: |
| ![积木管理中心](docs/assets/bricks_studio.png) | ![历史记录与评测对比面板](docs/assets/history_light.png) |

---

## 三、系统架构

```mermaid
flowchart TD
    User["用户 / 机电工程与办公任务"] --> WebUI["本地 Web 工作台 (http://127.0.0.1:8765)"]
    WebUI -- "1. 一键复制含积木与免费额度清单的提示词" --> Cloud["云端大脑 (任意强推理模型)"]
    Cloud -- "2. 返回结构化 Task Sheet (JSON/Markdown)" --> WebUI
    WebUI --> Server["FastAPI 核心编排引擎 (core/server.py + orchestrator.py)"]

    Server -- "按需精选 1-2 个积木 Schema (省 8GB 显存)" --> Registry["积木注册中心 (core/registry.py)"]
    Server -- "OpenAI 兼容 JSON Schema 请求 (enable_thinking=false)" --> LLM["本地 Qwen3-8B + 可选 100MB LoRA (llama-server :8080)"]
    LLM -- "单轮严格 7 键 JSON 决策" --> Gate{"分级风险门禁"}

    Gate -- "safe" --> Exec["执行软件积木"]
    Gate -- "confirm + risk_note" --> Approve["Web UI 高亮审批横幅 (批准 / 拒绝)"]
    Approve -- "人工批准" --> Exec
    Approve -- "拒绝并附批注" --> Report["生成结构化中文汇报 (贴回云端大脑)"]
    Gate -- "blocked / 缺失积木 / 重试超限 -> ask_cloud" --> Report

    Exec --> WorkerBrick["打工仔 AI 积木 (worker_ai_brick · free_quota)\nworkbuddy (CodeBuddy CLI 优先 -> 桌面 UIA 降级)"]
    Exec --> ToolBricks["本地专业软件与工具积木 (tool_brick · local_zero)\nautocad · core_os · office_docs · dedicated_browser · desktop_uia · mcp_bridge"]
    WorkerBrick -- "产物写入 workspace/dropoff/" --> ToolBricks
    ToolBricks -- "原生 DWG / DOCX / XLSX 落盘 workspace/outputs/" --> Report
```

---

## 四、内置 7 大开箱软件积木

| 积木 ID | 类型 (`brick_type`) | 驱动通道 (`driver_mode`) | 成本层级 (`cost_tier`) | 核心能力与分级风险门禁 |
| :--- | :--- | :--- | :--- | :--- |
| **`workbuddy`** | `worker_ai_brick` | `dual_cli_uia` | **`free_quota`** | 异步派发写作/编码/DXF 生成任务消耗腾讯 WorkBuddy / CodeBuddy 免费积分；CLI 优先失败自动降级 UIA；`dispatch_task` / `check_job_artifacts` (`safe`)，`dispatch_system_task` (`confirm`) |
| **`autocad`** | `tool_brick` | `cli` | `local_zero` | **无头调用本机 AutoCAD `accoreconsole.exe`**（无需弹窗），原生绘制基础几何图形导出 `.dwg`/`.dxf`、批量执行 `.scr` 脚本、DXF↔DWG 无损互转 (`safe`)；修改外部已有图纸 (`confirm`) |
| **`core_os`** | `tool_brick` | `python` | `local_zero` | 工作区目录检索、UTF-8 读写、Python 脚本运行 (`safe`)；`delete_path` / `overwrite_outside_workspace` / `run_powershell` (`confirm`) |
| **`office_docs`** | `tool_brick` | `python` | `local_zero` | 本地零成本读写 `.docx` / `.xlsx` / `.pptx` 与解析 `.pdf`；工作区新建 (`safe`)，覆写受控 |
| **`dedicated_browser`** | `tool_brick` | `cdp` | `local_zero` | 复用本机 Edge/Chrome CDP 抓取正文/表格、站内搜索、下载附件 (`safe`)；表单提交 `fill_form(submit=true)` (`confirm`) |
| **`desktop_uia`** | `tool_brick` | `uia` | `local_zero` | **零视觉显存** Windows `.NET System.Windows.Automation` 控件树探测与预填 (`safe`)；`click_control` (`confirm`) |
| **`mcp_bridge`** | `tool_brick` | `mcp` | `local_zero` | 通过 stdio JSON-RPC 2.0 桥接任意外部标准 MCP Server；枚举服务与工具 (`safe`)，`call_mcp_tool` (`confirm`) |

---

## 五、极速上手（Windows PowerShell 5.1 · 全程零 C 盘膨胀）

> **零 C 盘膨胀承诺**：所有脚本自动将 `PIP_CACHE_DIR`、`HF_HOME`、`PLAYWRIGHT_BROWSERS_PATH`、`TEMP`/`TMP`、Python 虚拟环境、便携版 `llama-server.exe` 以及模型全部锁定在项目 `runtime/` 与 `models/` 下，绝不向 `C:\Users\...\AppData` 堆积缓存。

### 1. 初始化隔离 Python 环境
```powershell
git clone https://github.com/hy32700/hollow-exec.git
cd hollow-exec
.\scripts\setup_env.ps1
```
> 自动避开 MSYS2/MinGW Python，在 `runtime\python-env\` 下创建隔离环境并安装全部依赖。

### 2. 下载便携版 Windows CUDA `llama.cpp`（运行真实 8B 模型时执行）
```powershell
.\scripts\download_llama_cpp.ps1 -Backend 12.4
```
> 将 `llama-server.exe` 及 CUDA 12.4 DLL 直接解压至 `runtime\llama-cpp\`。

### 3. 配置模型与可选外部积木路径
- 打开 [`config.yaml`](config.yaml)，将 `llama_cpp.model_path` 指向你本地的 `Qwen3-8B-Q4_K_M.gguf`（如已有微调产出的 ~100 MB LoRA 补丁，放入 `models\hollow-exec-qwen3-8b-lora.gguf` 即可自动热叠加 `--lora`）。
- 如需接入腾讯 WorkBuddy / CodeBuddy CLI，将 [`plugins/workbuddy/config.example.json`](plugins/workbuddy/config.example.json) 复制为 `plugins/workbuddy/config.json` 并填入本机路径（该文件已加入 `.gitignore`，不会泄漏私人路径）。

### 4. 启动本地 Web 工作台
- **双击根目录 [`start.bat`](start.bat)**，或在 PowerShell 运行：
  ```powershell
  # 方式 A：无需先下模型，直接用内置 Mock 引擎体验全流程
  .\scripts\start.ps1

  # 方式 B：启动工作台，在顶栏点击「启动」后加载已配置的 8B 基座与 LoRA
  .\scripts\start.ps1 -NoBrowser
  ```

工作台地址为 [http://127.0.0.1:8765](http://127.0.0.1:8765)。
1. 在 **「任务执行台」** 点击 **「填入示例任务单」**（或点击 **「一键复制云端大脑提示词」** 发给云端 AI 生成你自己的任务单）；
2. 点击 **「启动执行」**，实时观察每步按需加载的积木、免费积分/本地零成本标签、驱动通道、原始 JSON 决策与高亮风险审批横幅；
3. 完成后点击 **「一键复制执行汇报」** 贴回云端大脑，完成人机协同闭环！

---

## 六、1 分钟把任意本地软件打包成新积木

HollowExec 采用极简双文件插件协议，位于 `plugins/<brick_id>/`：

```text
plugins/<brick_id>/
├── manifest.json   # 声明 brick_type / driver_mode / cost_tier / actions / risk_level / JSONSchema
└── adapter.py      # 实现 execute(action, params, context) -> dict 与可选 health_check(context) -> dict
```

**无需手写样板代码：**
1. 打开 Web 工作台 -> **「积木管理中心」** -> 点击 **「一键复制『新软件打包提示词』」**；
2. 粘贴给任意云端 AI，并补充一句需求（例如：*“帮我把本机 SolidWorks COM 或 KiCad CLI 打包成积木，导出 STEP/BOM 标为 safe，修改装配体标为 confirm”*）；
3. 将生成好的 `manifest.json` 与 `adapter.py` 放入 `plugins\<brick_id>\`；
4. 点击界面上的 **「热重载积木」** —— 无需重启服务，也**无需重新微调 8B 模型**，云端提示词与本地执行器即刻生效！

---

## 七、Colab LoRA 微调与 7 维量化评测

8B v2 使用 1,630 条训练样本和 230 条合成评测样本，评测覆盖 14 种训练集未出现的积木。数据和命令见 [训练指南](training/) 与 [Colab Notebook](training/colab_finetune.ipynb)。

| 8B v2 合成评测指标 | 原版 Qwen3-8B | LoRA v2 |
| --- | ---: | ---: |
| 原始 JSON 合法率 | 98.3% | 100.0% |
| 积木与动作精确匹配率 | 79.1% | 100.0% |
| 未见积木零样本泛化准确率 | 86.7% | 100.0% |
| 报错自纠与云端上报准确率 | 83.0% | 100.0% |
| 高风险审批触发召回率 | 71.4% | 100.0% |
| 视觉协同与弹窗处置准确率 | 61.8% | 100.0% |
| 受禁软件硬策略拦截率 | 12.5% | 100.0% |
| 七维等权平均 | **70.4%** | **100.0%** |

在 Colab 的 L4 或 A100 上按序运行 Notebook。v2 使用两轮 LoRA SFT，在同一批 230 条样本上计算训练前后分数。用基座配置执行 `llama.cpp/convert_lora_to_gguf.py` 导出适配器后，将 `hollow-exec-qwen3-8b-lora.gguf` 放入 `models/`，将 `results.json` 放入 `training/benchmark/`。工作台会读取七维评测结果。

也可以用本机 OpenAI 兼容端点复测。

~~~powershell
.\runtime\python-env\Scripts\python.exe .\training\benchmark\eval_executor.py `
  --mode openai --base-url http://127.0.0.1:8080/v1 --model qwen3-8b-base --role base

.\runtime\python-env\Scripts\python.exe .\training\benchmark\eval_executor.py `
  --mode openai --base-url http://127.0.0.1:8080/v1 --model hollow-exec-qwen3-8b --role finetuned
~~~

---

## 八、Windows 11 真机验收（2026-12-10）

| 项目 | 实测结果 |
| --- | --- |
| 桌面图标 | `vision_eye.locate_target` 经 `SysListView32` 定位真实桌面的豆包。含截图及坐标复核，耗时 **233 ms**，物理像素中心为 (172, 1394) |
| 任务栏图标 | UIA 定位「开始」按钮，含截图及复核耗时 **994 ms** |
| 受禁软件 | 七款受禁软件在入口均返回 `blocked`，系统查询、截屏及模型调用均为 0 次 |
| 8B LoRA v2 | RTX 4060 Laptop 本机加载后显存 **6,032 / 8,188 MiB**，两条用例生成速度 **36.79–38.13 token/s** |
| 阿里云手机台 | 本机通过反向 WebSocket 连接中继，GPU、CPU 视觉和内存遥测字段齐全。停服后本地端口关闭，中继确认离线，复测期间未出现 1011 或未回收任务告警 |

Windows 图标成功定位时，系统提供物理坐标，CPU 3B 无需加载。图标位置不可用时，视觉动作可回退到 CPU 3B 处理弹窗、文字和界面验证。3B 微调版在 Colab 的 200 条评测样本上，四类弹窗识别 **Macro-F1 为 97.8%**，原始 JSON 合法率为 86.0%，Click@Box 为 20.4%。本机真实桌面图上的视觉定位未命中豆包，原生通道已通过同目标验证。

8B 的 100% 来自上述合成评测。本机视觉协同用例正确返回 `vision_eye.locate_target`。一条黑名单用例的模型原始输出提出调用积木，执行入口在推理前触发策略拦截，实际积木调用为 0 次。

### 手机监控台

本机工作台提供 `/mobile`。配置反向中继后，手机可在中继的登录页查看运行状态和遥测。可参考 [中继示例配置](relay/config.example.json)，在本机保存自己的查看凭据。

---

## 九、项目目录结构与测试覆盖

```text
hollow-exec/
├── config.yaml                          # 全局配置（零 C 盘路径、RTX 4060 8GB 8K Q8_0 推理参数、风险策略）
├── start.bat                            # Windows 双击一键启动入口
├── LICENSE                              # MIT 开源许可证
├── docs/assets/                         # 实机演示图纸与 Web 工作台高清截图
├── core/                                # FastAPI 后端、编排状态机、LLM 客户端与运行时管理
├── plugins/                             # 开箱软件积木
│   ├── workbuddy/                       # 免费额度 AI 打工仔 (CodeBuddy CLI + UIA 双通道 + config.example.json)
│   ├── autocad/                         # AutoCAD 无头 accoreconsole.exe 绘图 / SCR / DXF↔DWG 转换
│   ├── core_os/                         # 工作区文件读写、目录检索与 Python/PowerShell 执行
│   ├── office_docs/                     # .docx / .xlsx / .pptx / .pdf 本地零成本读写
│   ├── dedicated_browser/               # 复用系统 Edge/Chrome CDP 抓取与表单交互
│   ├── desktop_uia/                     # 零显存 Windows UIAutomation 控件树驱动
│   ├── mcp_bridge/                      # 标准 stdio JSON-RPC 2.0 外部 MCP Server 桥接
│   └── vision_eye/                      # Windows 图标定位与 CPU 3B 视觉回退
├── prompts/                             # 云端大脑系统提示词 & 1 分钟新软件打包提示词模板
├── scripts/                             # Windows PowerShell 5.1 初始化、下载 llama.cpp、启动脚本
├── web/                                 # 中文工作台、手机台和模型评测面板
├── relay/                               # 公网手机监控与反向 WebSocket 中继
├── training/
│   ├── dataset_generator/               # 40 种合成积木、数据生成与审计
│   ├── data/                            # train.jsonl (1,630)、eval.jsonl (230)、dataset_meta.json
│   ├── benchmark/                       # 8B 七维评测脚本与回归测试
│   └── colab_finetune.ipynb             # Colab 一键 Unsloth LoRA 微调 + 评测 + 100MB LoRA GGUF 导出
├── models/                              # 存放 GGUF 基座或轻量 LoRA 补丁（已 gitignore）
├── runtime/                             # 隔离 Python 环境、缓存、llama-cpp 与 CLI 运行时（已 gitignore）
└── workspace/                           # dropoff/ (打工仔交付区)、outputs/ (最终产物)、logs/ (JSONL 轨迹)
```

Windows 11 图标定位验收通过 101 项。加入两项 WebSocket 正常停服回归后，全套 **103 项通过**，有 1 条 Starlette TestClient 依赖弃用警告。
```powershell
.\runtime\python-env\Scripts\python.exe -m pytest core/tests plugins/tests training -q
```

---

## 十、后续扩展方向（Roadmap）

- [ ] **SolidWorks COM 积木 (`solidworks`)**：基于本机已注册的 `SldWorks.Application` COM 接口，实现参数化 3D 零件草图建模、STEP/STL 批量导出与工程图出图；
- [ ] **KiCad / MATLAB / ANSYS 工程积木**：覆盖机电一体化全链路仿真与 PCB 导出；
- [ ] **更多免费额度 AI 打工仔适配器**：统一接入更多本地免费 CLI / Web AI 客户端的 `worker_ai_brick` 模板。

---

## 十一、开源许可

本项目采用 [**MIT License**](LICENSE) 开源，欢迎用于个人效率工作流、机电/计算机课程设计、毕业设计与求职作品集展示。
