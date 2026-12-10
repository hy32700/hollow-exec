# WorkBuddy 打工仔 AI 积木 (`plugins/workbuddy/`)

`workbuddy` 是 HollowExec 的一等 **Worker-AI 积木**（`brick_type: "worker_ai_brick"`, `cost_tier: "free_quota"`），用于把耗时的资料调研、文稿起草、代码生成与整理子任务派发给腾讯 **WorkBuddy / CodeBuddy**，优先消耗其每月免费积分，减轻云端大脑 Token 成本。

## 双通道驱动机制 (`dual_cli_uia`)

1. **Channel 1 — CLI 优先通道 (`cli`)**
   - 自动检测 `WORKBUDDY_CLI_PATH` / `CODEBUDDY_CLI_PATH`、`plugins/workbuddy/config.json`，以及 `PATH` 中的 `codebuddy` / `codebuddy-code` / `cbc` / `workbuddy`。
   - 非交互式在隔离目录 `workspace/dropoff/workbuddy/<job_id>/` 中执行，实时捕获标准输出（保存为 `cli_output.txt`）并自动收集新生成的产物文件。
2. **Channel 2 — 桌面端 UIA 自动降级通道 (`uia`)**
   - 当未安装独立 CLI 或 CLI 调用失败时，自动降级调用同级积木 `desktop_uia`（零视觉显存）。
   - 通过 Windows 注册表（`Uninstall`）及常见安装目录自动识别本地安装的 `WorkBuddy.exe`（例如 `E:\WB\WorkBuddy\WorkBuddy.exe`）。
   - 定位运行中的 WorkBuddy 窗口 -> 聚焦并注入带 dropoff 输出路径约束的任务提示词 -> 轮询 `workspace/dropoff/workbuddy/<job_id>/` 直到出现 `_DONE.json` 或产物稳定写入后回收。

## 配置指南

### 1. 启用 CLI 优先通道（推荐）

安装官方 CodeBuddy CLI（保持缓存和全局目录尽量不占 C 盘）：

```powershell
npm install -g @tencent-ai/codebuddy-code
codebuddy --version
```

如果 CLI 不在系统 `PATH` 中，可设置环境变量或创建 `plugins/workbuddy/config.json`：

```powershell
$env:WORKBUDDY_CLI_PATH = "D:\tools\codebuddy\codebuddy.cmd"
```

### 2. 使用自定义 `plugins/workbuddy/config.json`（可选）

可在 `plugins/workbuddy/config.json`（或 `config.local.json`）中覆盖默认路径与 CLI 参数模板：

```json
{
  "cli_command": ["codebuddy"],
  "cli_args_template": ["-p", "{prompt}"],
  "desktop_exe_path": "E:\\WB\\WorkBuddy\\WorkBuddy.exe"
}
```

支持的模板占位符：`{prompt}`、`{prompt_file}`、`{job_dir}`、`{target_dir}`。

### 3. 仅使用 WorkBuddy 桌面端（无需额外安装 CLI）

- 确保 WorkBuddy 桌面端已登录并打开窗口（`health_check` 会自动从注册表发现安装位置与运行状态）。
- 如需自定义可执行文件路径，可设置环境变量 `$env:WORKBUDDY_EXE_PATH = "E:\WB\WorkBuddy\WorkBuddy.exe"`。

## Dropoff 交付目录协议

每次调用 `dispatch_task` / `dispatch_system_task` 都会创建独立目录：

```text
workspace/dropoff/workbuddy/<job_id>/
├── PROMPT.md         # 实际派发给 WorkBuddy 的完整任务单
├── job_meta.json     # 任务状态、通道、产物清单与时间戳
├── cli_output.txt    # CLI 通道的标准输出记录（若使用 CLI）
├── _DONE.json        # WorkBuddy 写出的完成标记（UIA 通道检测到后立刻结束轮询）
└── <产物文件...>     # 可直接交给 office_docs / core_os 进行二次加工汇总
```

随时可调用 `check_job_artifacts` 查看指定 `job_id` 或全部历史任务的产物列表与文本预览。
