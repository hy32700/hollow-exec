# `vision_eye` — CPU 桌面视觉感知积木

`vision_eye` 是 HollowExec v0.2 新增的纯 CPU 视觉感知积木（`cost_tier: local_zero`，全部 5 个动作均为只读 `risk_level: safe`）：

- **0 MiB 显存占用**：复用 `runtime/llama-cpp/llama-server.exe` 监听 `127.0.0.1:8081`，强制 `--n-gpu-layers 0 --no-mmproj-offload --device none --threads 10 --ctx-size 2048 --parallel 1`，按需冷启动、空闲 180 秒自动卸载释放 ~3.1 GB RAM。
- **双坐标契约**：模型输出 `0~1000` 归一化坐标，适配器自动结合 Windows Per-Monitor DPI 缩放与裁剪偏移同时返回：
  - `center_norm: [x_norm, y_norm]`（全屏 `0~1000`）
  - `center_px: [px, py]`（物理屏幕像素，可直接传入 `desktop_uia.click_xy` / `double_click_xy` / `type_at_xy`）
- **实时标注图推送**：每次视觉调用均生成带红框、点击十字准星、置信度标签（以及受禁软件红底 `[BLOCKED]` 徽标）的压缩 JPEG（最大边 960px），保存到 `workspace/logs/vision/`，并同步镜像到 `E:\local ai\<YYYY-MM-DD>\vision_snapshots\` 与手机诊断台。
- **硬安全策略**：严禁定位或操作受禁软件（`Claude`、`Codex`、`Cursor`、`Grokbot`、`Gemini`、`Antigravity`、`Clash`）；AI 软件白名单仅允许 `WorkBuddy`、`豆包`、`MiniMax Code`、`Qoder CN`。

## 动作列表

| 动作 | 风险等级 | 说明 |
| :--- | :---: | :--- |
| `scan_screen` | `safe` | 盘点屏幕场景、可见软件图标及桌面快捷方式清单（含 `policy_status`） |
| `locate_target` | `safe` | 定位桌面图标、搜索框、按钮，返回 `bbox_norm`、`center_norm`、`center_px` 与 `confidence` |
| `read_region_text` | `safe` | 读取全屏或裁剪区域文字 / 报错原文 |
| `diagnose_popup` | `safe` | 识别四类弹窗（`info_notice`/`error_dialog`/`confirm_warning`/`login_or_permission`）与按钮坐标 |
| `verify_state` | `safe` | 操作后视觉复核状态是否达成及是否存在阻断性弹窗 |
