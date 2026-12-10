# AutoCAD 无头绘图积木 (`plugins/autocad/`)

基于本机 Autodesk AutoCAD 官方无头命令行内核 **`accoreconsole.exe`**（自动识别 `D:\专业\AutoCAD 2020\accoreconsole.exe`），全程后台静默执行，不弹软件界面、不抢焦点、所有临时文件锁定在 E 盘 `runtime\cache\tmp\`。

## 支持动作
1. **`draw_geometry` (`safe`)**：声明式绘制圆（`circle`）、直线（`line`）、矩形（`rectangle`）、文字（`text`），可选自动为圆生成红色 `CENTER` 十字中心线，直接输出原生 `.dwg` 或 `.dxf`。
2. **`run_script` (`safe`)**：运行任意 `.scr` 命令脚本（可直接消费 WorkBuddy 生成的 `.scr` 脚本）并自动落盘原生 `.dwg`。
3. **`convert_dxf_dwg` (`safe`)**：原生 `.dxf` ↔ `.dwg` 双向转换（可把 WorkBuddy 产出的 DXF 直接编译为正式 AutoCAD 2018 `.dwg`）。
4. **`modify_external_dwg` (`confirm`)**：修改工作区外现有 `.dwg` 图纸（触发 Web 端人工审批，默认自动先生成 `.bak` 备份）。
