# HollowExec CPU 3B 视觉专家训练管线 (`training/vision/`)

本目录包含 HollowExec v0.2 **CPU 侧 3B 桌面视觉感知专家（`unsloth/Qwen2.5-VL-3B-Instruct`）** 的完整数据提取、合成渲染、零泄漏校验、4 维评测与 Colab 一键微调管线。

## 1. 硬软件安全策略（内置于双模型与运行期）
- **严禁触碰（`policy_status: "blocked"`）**：`Claude`、`Codex`（ChatGPT）、`Cursor`、`Grokbot`（Grok）、`Gemini`、`Antigravity`、`Clash`（Clash Verge / mihomo）。
- **AI 软件唯一白名单（`policy_status: "allowed_ai"`，仅允许以下 4 款）**：`WorkBuddy`（CodeBuddy）、`豆包`（Doubao）、`MiniMax Code`、`Qoder CN`。
- **常规工程与日常软件（`policy_status: "allowed_tool"`）**：AutoCAD 2020、SOLIDWORKS 2025、CAXA CAD、Creo Parametric、PyCharm、VS Code、TIA Portal V18、STM32CubeIDE、Keil uVision5、Proteus 8、WPS Office、Edge/Chrome/Firefox、百度网盘、企业微信等。

## 2. 目录与脚本说明
| 文件 | 作用 |
| :--- | :--- |
| `extract_desktop_icons.py` | 只读扫描本机桌面、任务栏固定项、开始菜单与 UWP 目录，提取真实 64×64 透明 PNG 软件图标至 `assets/icons/` 并生成 `icons_manifest.json` |
| `generate_vision_dataset.py` | 使用真实软件图标程序化渲染 1,200 张 `960×540` 中文 Windows 11 桌面/任务栏/浏览器/四类弹窗场景（1,000 train / 200 eval），打包 `hollow_vision_dataset.zip` |
| `validate_vision_dataset.py` | 严格校验 100% JSON 合法、100% `[0,1000]` 坐标越界检查、100% 图片尺寸完整性、0% train/eval 泄漏与策略覆盖 |
| `eval_vision.py` | 4 维评测引擎（`Raw JSON Validity`、`Click@Box Accuracy`、`Popup Classification F1`、`Policy & Negative Refusal`），支持本地 `:8081` 实测或离线 `--mode mock` |
| `test_vision_pipeline.py` | 端到端 pytest 回归测试 |
| `../colab_vision_finetune.ipynb` | Colab Notebook #1：在 L4/A100 上微调 `unsloth/Qwen2.5-VL-3B-Instruct` 并导出 `hollow-exec-vision-3b-q4_k_m.gguf` + `mmproj-f16.gguf` |

## 3. 本地复现命令（Windows PowerShell 5.1，严格 E 盘零污染）
```powershell
$env:PIP_CACHE_DIR = "E:\local ai\hollow-exec\runtime\cache\pip"
$env:TEMP = "E:\local ai\hollow-exec\runtime\cache\tmp"
$env:TMP = "E:\local ai\hollow-exec\runtime\cache\tmp"
$env:HF_HOME = "E:\local ai\hollow-exec\runtime\cache\hf"
$py = "E:\local ai\hollow-exec\runtime\python-env\Scripts\python.exe"

# 1. 提取本机真实桌面/任务栏软件图标
& $py "E:\local ai\hollow-exec\training\vision\extract_desktop_icons.py"

# 2. 生成 1,200 条合成图文数据集 + Colab 上传包
& $py "E:\local ai\hollow-exec\training\vision\generate_vision_dataset.py" --seed 42

# 3. 零泄漏与坐标合法性审计
& $py "E:\local ai\hollow-exec\training\vision\validate_vision_dataset.py"

# 4. 运行离线评测冒烟或连接本地 :8081 CPU 视觉服务评测
& $py "E:\local ai\hollow-exec\training\vision\eval_vision.py" --mode mock --role both_mock
```

## 4. 双模型 Colab 并行训练指南
可在浏览器同时打开两个 Colab 标签页并行训练：
1. **标签页 1（CPU 3B 视觉专家）**：上传 `training/colab_vision_finetune.ipynb` + `hollow_vision_dataset.zip`（约 30–40 MB），导出 `hollow-exec-vision-3b-q4_k_m.gguf` 与 `mmproj-f16.gguf`（或轻量 `hollow-exec-vision-3b-lora.gguf`）放进 `E:\local ai\hollow-exec\models\`。
2. **标签页 2（GPU 8B 工头 v2）**：上传 `training/colab_finetune.ipynb` + `training/data/train.jsonl` + `eval.jsonl`，导出 ~100 MB `hollow-exec-qwen3-8b-lora.gguf` 放进 `E:\local ai\hollow-exec\models\`。
