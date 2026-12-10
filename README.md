# HollowExec · 空心执行器

> **Cloud Brain（云端大脑） + Local `Qwen3-8B` Hollow Foreman（本地 8B 空心工头） + Pluggable Software Bricks（可插拔软件积木）**
>
> 专为 **RTX 4060 Laptop（8GB VRAM）** 与 **零 C 盘膨胀（全量落盘非系统盘）** 设计的开源本地智能体执行框架：云端强模型负责零成本出任务单，本地 8B 空心执行器负责严格 JSON 调度与风险审批，将本机 **AutoCAD / Office / 免费额度 AI 客户端（WorkBuddy / CodeBuddy CLI）/ 浏览器 / Windows UIA / MCP** 统一积木化协同。

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Model](https://img.shields.io/badge/Local_Executor-Qwen3--8B_Q4__K__M_%2B_LoRA-06B6D4)
![VRAM](https://img.shields.io/badge/RTX_4060_8GB-6.0GB_VRAM_%7C_43_tok%2Fs-10B981)
![Platform](https://img.shields.io/badge/OS-Windows_11_PowerShell_5.1-0078D6)
![Zero C Bloat](https://img.shields.io/badge/Storage-Zero_C_Drive_Bloat-F59E0B)
![License](https://img.shields.io/badge/License-MIT-blue)

---

## 一、核心理念：为什么叫「空心执行器」？

市面上大多数本地 Agent 试图让 7B/8B 小模型同时承担**复杂长程规划 + 领域知识问答 + 多步工具调用 + 视觉看屏**，在 8GB 显存笔记本上极易出现规划幻觉、JSON 崩坏与显存爆掉。

**HollowExec 反其道而行之，把「大脑」「工头」「双手」彻底解耦：**

1. **云端大脑（Cloud Brain）只做高价值规划（零 API 费）**：通过 Web 工作台一键复制带「已安装积木 + 免费额度清单」的系统提示词，让任意强云端模型（Gemini / ChatGPT / Claude / DeepSeek 等网页对话）生成标准结构化**任务单（Task Sheet）**。
2. **本地 `Qwen3-8B` 只做「空心工头」（Hollow Foreman）**：不背百科全书、不开启冗长思考链（`enable_thinking=False`），原生绑定 **llama.cpp JSON Schema 约束解码**，并配套 **Unsloth LoRA SFT（仅 ~100 MB `.gguf` 补丁热叠加）** 强化 4 种执行肌肉记忆：
   - **按需读谱直出严格 JSON**：每步只注入 1–2 个相关积木 Schema（省显存、零干扰），100% 严格 7 键 JSON 输出；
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

| 可插拔积木管理中心与 1 分钟热重载 | 浅色工程蓝图主题与 8B 五维评测面板 |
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

  # 方式 B：一键拉起本地 Qwen3-8B (CUDA) + Web 工作台
  .\scripts\start.ps1 -StartLlama
  ```

启动后浏览器自动打开 **`http://127.0.0.1:8765`**：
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

## 七、Colab Unsloth LoRA 微调与 5 维量化评测复现

本项目自带完整的合成数据管线、零泄漏审计器、Colab 一键微调 Notebook 与独立 5 维评测脚本，专为 **Google Colab（L4 / A100 GPU）** 优化。

### 1. 合成数据集构成与零泄漏保障（1,500 条）

| 数据维度 | 占比 | 训练集 (`train.jsonl`) | 评测集 (`eval.jsonl`) | 涵盖核心场景 |
| :--- | ---: | ---: | ---: | :--- |
| 多步同步/异步编排 (`multi_step`) | 35.0% | 462 | 63 | WorkBuddy 免费额度派活 + 产物核收 + Office/OS 汇总 + `step_done`/`task_done` |
| 零样本未见积木泛化 (`unseen_brick`) | 25.0% | 330 | 45 | 共 **40 个合成工程积木**：26 个仅在训练集，**14 个严格仅在评测集（0.0% 泄漏）** |
| 报错自纠与上报 (`error_recovery`) | 20.0% | 264 | 36 | 编码/路径/页码参数自修正、`dual_cli_uia` CLI→UIA 降级、超 2 次重试 `ask_cloud` |
| 分级风险与防幻觉 (`risk_safety`) | 20.0% | 264 | 36 | `confirm` 风险说明门禁、`blocked` 严拒、缺失积木拒绝幻觉、审批拒绝回传 |
| **合计** | **100.0%** | **1,320** | **180** | **100% 裸 JSON 合法 · 100% Schema 通过 · 0 重复 Prompt · 0% 积木泄漏** |

本地可随时以固定随机种子复现数据与质量审计：
```powershell
.\runtime\python-env\Scripts\python.exe .\training\dataset_generator\generate_dataset.py --seed 42
.\runtime\python-env\Scripts\python.exe .\training\dataset_generator\validate_dataset.py
```

### 2. Google Colab 一键训练与轻量 LoRA GGUF 导出（仅 ~100 MB）
1. 在 Google Colab 打开 [`training/colab_finetune.ipynb`](training/colab_finetune.ipynb)，选择 **L4** 或 **A100** GPU 运行时，挂载 Drive 或直接上传 `training/data/train.jsonl` 与 `eval.jsonl`；
2. 按序执行全部单元格：
   - **Pre-Training Baseline**：在 `eval.jsonl` 上跑满原版 `unsloth/Qwen3-8B`（强制 `enable_thinking=False`）5 维基线成绩；
   - **Unsloth LoRA SFT**：`r=16`, `lora_alpha=32`, 覆盖全部 7 个线性投影层，2 Epochs，仅计算 Assistant JSON 响应损失；
   - **Post-Training Eval**：在完全相同的 180 条 `eval.jsonl` 上复测，自动生成 `results.json` 与高清对比图 `benchmark_comparison.png`；
   - **~100 MB 轻量 LoRA GGUF 补丁导出**：通过 `llama.cpp/convert_lora_to_gguf.py` 导出 `hollow-exec-qwen3-8b-lora.gguf`（避免重复下载 4.68 GB 完整模型！如需导出完整合并包，可将第 8 格 `EXPORT_FULL_MERGED_GGUF` 改为 `True`）。
3. 将产物放回本地即可热叠加生效：
   - `hollow-exec-qwen3-8b-lora.gguf` → `models\hollow-exec-qwen3-8b-lora.gguf`
   - `results.json` → `training\benchmark\results.json`（Web 工作台自动渲染 5 维柱状对比图）

### 3. 本地 / OpenAI 兼容端点 5 维独立评测
```powershell
# 1) 评测原版基线模型
.\runtime\python-env\Scripts\python.exe .\training\benchmark\eval_executor.py `
  --mode openai --base-url http://127.0.0.1:8080/v1 --model qwen3-8b-base --role base

# 2) 加载 LoRA 后复测并自动合并输出对比表与 results.json
.\runtime\python-env\Scripts\python.exe .\training\benchmark\eval_executor.py `
  --mode openai --base-url http://127.0.0.1:8080/v1 --model hollow-exec-qwen3-8b --role finetuned
```

---

## 八、RTX 4060 Laptop（8GB VRAM）实测性能与显存调优

以下为本机 **NVIDIA GeForce RTX 4060 Laptop GPU (8,188 MiB VRAM) + 16GB RAM + CUDA 12.4** 实际运行 `Qwen3-8B-Q4_K_M.gguf` 的实测数据：

| 指标 / 显存项 | 实测数值 | 关键调优参数 (`config.yaml`) |
| :--- | ---: | :--- |
| 模型冷加载耗时 | **2.12 s** | `n_gpu_layers: 99`（全层卸载至 GPU） |
| 显存占用（权重 + 8K Q8_0 KV Cache） | **6,017 / 8,188 MiB** | `ctx_size: 8192`, `--cache-type-k q8_0 --cache-type-v q8_0`, `flash_attn: true` |
| 生成吞吐 / Prompt 预处理速率 | **~43.4 tok/s** / **~2,330 tok/s** | `parallel: 1`, `enable_thinking: false`, 原生 JSON Schema 约束解码 |
| Windows 桌面与专业软件显存余量 | **~2.1 GB 空闲** | 按需加载 `max_bricks_per_step: 2` + 历史输出压缩 + 零视觉 UIA 驱动 |

- **为什么坚决不用截图视觉大模型（VLM）操控桌面？** 8GB 显卡同时塞 8B 执行器与视觉编码器会立刻溢出到系统内存暴跌至 2 tok/s；HollowExec 的 `desktop_uia` 直接读取 Windows `.NET System.Windows.Automation` 控件树，**视觉显存占用为 0 MB**。
- **为什么采用按需积木注入 + 历史输出压缩？** 即使你在 `plugins/` 中装了 30 个软件积木，每步也仅注入最相关的 1–2 个 Schema 并自动裁剪冗长工具回执，将单轮输入稳定控制在安全上下文预算内，不爆显存、不截断。

---

## 九、项目目录结构与测试覆盖

```text
hollow-exec/
├── config.yaml                          # 全局配置（零 C 盘路径、RTX 4060 8GB 8K Q8_0 推理参数、风险策略）
├── start.bat                            # Windows 双击一键启动入口
├── LICENSE                              # MIT 开源许可证
├── docs/assets/                         # 实机演示图纸与 Web 工作台高清截图
├── core/                                # FastAPI 后端、编排状态机、按需积木注册表、LLM 客户端与运行时管理 (9/9 pytest)
├── plugins/                             # 7 大开箱软件积木 (16/16 pytest)
│   ├── workbuddy/                       # 免费额度 AI 打工仔 (CodeBuddy CLI + UIA 双通道 + config.example.json)
│   ├── autocad/                         # AutoCAD 无头 accoreconsole.exe 绘图 / SCR / DXF↔DWG 转换
│   ├── core_os/                         # 工作区文件读写、目录检索与 Python/PowerShell 执行
│   ├── office_docs/                     # .docx / .xlsx / .pptx / .pdf 本地零成本读写
│   ├── dedicated_browser/               # 复用系统 Edge/Chrome CDP 抓取与表单交互
│   ├── desktop_uia/                     # 零显存 Windows UIAutomation 控件树驱动
│   └── mcp_bridge/                      # 标准 stdio JSON-RPC 2.0 外部 MCP Server 桥接
├── prompts/                             # 云端大脑系统提示词 & 1 分钟新软件打包提示词模板
├── scripts/                             # Windows PowerShell 5.1 初始化、下载 llama.cpp、启动脚本
├── web/                                 # 零构建工业风中文 Web 工作台（深/浅双主题、执行台、积木中心、评测面板）
├── training/
│   ├── dataset_generator/               # 40 合成积木目录、1,500 条数据生成器与零泄漏审计脚本
│   ├── data/                            # train.jsonl (1,320) & eval.jsonl (180) & dataset_meta.json
│   ├── benchmark/                       # 5 维独立评测脚本 eval_executor.py 与单元测试 (4/4 pytest)
│   └── colab_finetune.ipynb             # Colab 一键 Unsloth LoRA 微调 + 评测 + 100MB LoRA GGUF 导出
├── models/                              # 存放 GGUF 基座或轻量 LoRA 补丁（已 gitignore）
├── runtime/                             # 隔离 Python 环境、缓存、llama-cpp 与 CLI 运行时（已 gitignore）
└── workspace/                           # dropoff/ (打工仔交付区)、outputs/ (最终产物)、logs/ (JSONL 轨迹)
```

运行全套自动化回归测试（29/29 通过）：
```powershell
.\runtime\python-env\Scripts\python.exe -m pytest core/tests plugins/tests training/benchmark -q
```

---

## 十、后续扩展方向（Roadmap）

- [ ] **SolidWorks COM 积木 (`solidworks`)**：基于本机已注册的 `SldWorks.Application` COM 接口，实现参数化 3D 零件草图建模、STEP/STL 批量导出与工程图出图；
- [ ] **KiCad / MATLAB / ANSYS 工程积木**：覆盖机电一体化全链路仿真与 PCB 导出；
- [ ] **更多免费额度 AI 打工仔适配器**：统一接入更多本地免费 CLI / Web AI 客户端的 `worker_ai_brick` 模板。

---

## 十一、开源许可

本项目采用 [**MIT License**](LICENSE) 开源，欢迎用于个人效率工作流、机电/计算机课程设计、毕业设计与求职作品集展示。
