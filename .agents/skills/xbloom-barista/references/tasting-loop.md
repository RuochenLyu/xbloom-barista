# 品鉴反馈与下杯调参闭环 (`tasting-loop.md`)

## 随口记录喝感（不打断、不强迫打分）
用户喝完随口分享感受（或在下一杯开冲前顺带提到上一杯）时：
1. 先按 `context.recent_brews` / `cups` 锁定明确的 `brew_id`（仅在两支不同豆子真有歧义时简短确认一句）。
2. 调用 `xbar journal feedback <brew_id> --notes "<用户原话>" ... --json`（数据保存在仓外 `XBAR_HOME`，绝不改动仓库内任何文件）：
   - 合法缺陷枚举（可重复传 `--defect`）：`sour`、`under_extracted`、`bitter`、`astringent`、`hollow`、`muddy`、`watery`、`too_strong`、`channeling`。
   - 仅当原话明确表达风味缺陷或明确喜好时，顺手一并传入 `--defect` 和/或 `--overall 1..5`（切勿凭空编造分数）；中性补充说明只传 `--notes` 即可幂等追加，不会覆盖已有评分或缺陷。

## 下一杯调参原则（由咖啡师结合记录自主决策）
- 下次冲同一支豆子时，`xbar context` 会完整呈现前几杯的参数串 `p`、实测/预计时长 `t`、原话 `said`、缺陷与评分。
- **克制调参**：上一杯无不满且用户没提新需求时，直接以 `base: <baseline.brew>` 稳定复现（`intent: repeat`）；需要调整时，从对应历史杯出发做单变量或双变量微调（`intent: adjust`，如研磨 `±2–4` 格、单段水温 `±1–2 °C`、转速 `±10 RPM` 或调整粉水比），方便继续归因。
- **酸涩并存警示**：若同时反馈酸与干涩，优先判断为萃取不均/通道效应，通常应略微调粗研磨或放缓尾段注水，切勿盲目调细。
- **严禁根据个人单次品鉴反馈修改开源仓库 `knowledge/` 下的精选基准配方。**
