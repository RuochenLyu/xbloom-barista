# 品鉴反馈与单变量微调闭环 (`tasting-loop.md`)

## 收集品鉴反馈
冲煮饮用后，最多提出 2–3 个轻量引导问题（或直接接收用户的自然语言描述）：
- 酸感 / 苦感 / 甜感平衡如何？
- 是否有干涩锁喉、中段空洞或浑浊发闷？
- 是否愿意给一个 `1–5` 分总评？（若用户未给分数则省略 `--overall`，切勿编造分数）

## 记录与单变量微调
1. 将用户自然语言映射为结构化方向评分（`-2..+2`）与缺陷标签（`sour`、`under_extracted`、`bitter`、`astringent`、`hollow`、`muddy`、`watery`、`too_strong`、`channeling`），并在 `--notes` 中原样保留用户原话。
2. 调用 `xbar journal feedback <brew_id> ... --json`。
3. 调用 `xbar refine <brew_id> --json`（英文用户加 `--lang en`）。
4. 基于建议创建子配方（`parent_id: <old_recipe_id>`），仅变更**一个核心变量**且严格控制在安全步长内（研磨 `±2–4` 格、水温 `±1–2 °C`、转速 `±10 RPM`、粉水比 `±1.0`），再执行 `xbar recipe validate`。
5. 若**酸与涩同时出现**，务必遵循 `caution` 提示：判断为通道效应/萃取不均，应略微调粗研磨或放缓尾段注水，**切勿盲目调细**。
