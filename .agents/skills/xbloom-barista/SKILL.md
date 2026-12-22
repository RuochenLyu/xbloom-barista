---
name: xbloom-barista
description: >-
  面向 xBloom Studio 手冲咖啡机的 AI 咖啡师技能：识别豆袋照片、推理并四层校验手冲配方、
  通过蓝牙（仅上膛）安全加载配方、同步 A/B/C 三槽预设，并基于品鉴反馈做单变量迭代微调。
  Design, hardware-validate, and safely load custom pour-over coffee recipes onto an
  xBloom Studio coffee machine via Bluetooth LE, and run a tasting-feedback refinement loop.
  Activate when the user shares a coffee bean bag photo, asks to brew or dial in beans on
  xBloom Studio, asks to sync A/B/C presets, or shares tasting notes after a cup.
---

# xBloom Studio AI 咖啡师工作流

使用本技能将用户的咖啡豆袋照片或豆款描述转化为经过四层硬件校验的 **xBloom Studio** 配方，通过 `xbar` 安全地仅上膛推送到机器，并在喝完后根据品鉴反馈单变量微调下一杯。

## 语言规则（中英文双语，默认中文）

- **默认使用简体中文**与用户沟通、展示确认卡、解释萃取逻辑与单变量微调原因。
- 若用户使用英文提问或明确要求英文，则切换为英文回复，并在调用 `xbar` 时传入 `--lang en`。

## 硬性安全与诚实红线（绝不可违反）

1. **绝不绕过 `xbar recipe validate` + `xbar recipe compile`。** 所有推送至机器的配方必须通过 L1–L4 确定性校验（含固件 `float32` 研磨提交门）。
2. **绝不尝试自动启动热水冲煮。** `xbar brew load` 严格为仅上膛模式（arm-only），必须由用户在 xBloom Studio 机身上物理确认启动。
3. **绝不把模拟运行（`transport: sim`）说成真机推送。** 每次必须核对 CLI JSON 信封里的 `transport` 和 `simulated` 字段，如在模拟器上运行须明确告知用户。
4. **当 `ok: false` 时绝不宣称成功。** 直接报告结构化错误码并按 `hint` 修正（连续校验修正最多 3 次，仍失败则询问用户）。
5. **绝不编造看不清的豆袋信息。** 为烘焙度、处理法、烘焙日期标注置信度（`high`/`medium`/`low`），仅对显著影响萃取的缺失关键项向用户追问。

## 端到端标准作业流程（SOP）

### 1. 识别咖啡豆
处理豆袋照片时先阅读 [bean-identification.md](./references/bean-identification.md)。
- 提取烘焙商、豆名、产区、品种、处理法、烘焙度、烘焙日期与风味描述，并标注置信度（`high`/`medium`/`low`）。
- 若 `roast_level`、`process` 或 `roast_date` 缺失/模糊，最多提出 2 个简短澄清问题（如果用户明确说“先直接出方案”，则写明默认假设）。
- 将豆子档案存入仓库外的 `XBAR_HOME`：
  ```bash
  xbar bean add - --json <<'EOF'
  ...
  EOF
  ```

### 2. 聚合上下文（历史日志 + 双语知识库 + 可选社区）
一次调用即可拿到该豆历史记录、相似高分杯、推荐通用原型/精选方案及硬件边界：
```bash
xbar context --bean <bean_id> --json
```
按需查阅内置双语知识库、按条件筛选 41 套本地方案，或实时检索/导入 xBloom 公开配方库（2,000+ 官方与社区配方，需安装 `[community]` 扩展）：
```bash
xbar kb show extraction/cot-framework
xbar kb recipes --ratio 17 --pours 5
xbar kb show recipe-1-17-five-pour-balanced
xbar kb export recipe-1-17-five-pour-balanced -o candidate.yaml
xbar community search "<产区或烘焙商>" --source official --lang zh --json
xbar community import <recipe_id> --json
```

### 3. 萃取推理并编写候选配方
阅读 [recipe-design.md](./references/recipe-design.md) 获取 CoT 萃取清单与 YAML Schema。
- 综合烘焙溶解度、处理法、`days_off_roast`、滤杯（`omni` / `other` / `xpod`）、研磨度/转速、温度阶梯与注水段数（推荐 3–5 段）进行推理。
- 展示给用户前必须先完成校验与编译：
  ```bash
  xbar recipe validate - --json < candidate.yaml
  xbar recipe compile - --show-packets --json < candidate.yaml
  ```
- 若触发 `float32` 研磨提交门不匹配，运行 `xbar recipe normalize candidate.yaml --json` 并核对调整 diff。

### 4. 展示精简确认卡
在触碰蓝牙前，向用户展示清晰的确认卡：
- 豆子信息与目标风味逻辑
- 粉量、粉水比、总水量、研磨度、转速、滤杯与预估总时长
- 分段注水表（水量、水温、注水方式、流速、停顿时长）
- 物理准备提醒（称豆、滤杯/滤纸、检查水箱，冰手冲提示预置冰量）
- 等待用户明确同意后再推送给机器（除非用户一开始已明确要求直接上膛）。

### 5. 蓝牙仅上膛或同步 A/B/C 三槽预设
操作前阅读 [ble-safety.md](./references/ble-safety.md) 与 [cli-contract.md](./references/cli-contract.md)。
- 推送仅上膛配方等待机身物理确认：
  ```bash
  xbar brew load candidate.yaml --transport ble --json
  ```
  核对返回中 `data.state == "ARMED"`、`data.start_sent == false` 且 `simulated == false`（如返回 `warnings`，须向用户如实转达），然后提醒用户在 xBloom Studio 机身上物理确认启动。
- 同步全部 A/B/C 三槽预设（严禁单槽写入）：
  ```bash
  xbar preset plan slots.yaml --json
  xbar preset sync slots.yaml --confirm <plan_hash> --transport ble --json
  ```
  核对返回中 `data.synced_slots == ["A", "B", "C"]` 且 `simulated == false`；若出现 `E_PRESET_PARTIAL_SYNC` 说明仅部分槽位写入成功，必须提醒用户重新全量同步以防机器卡在 `RETRY`。

### 6. 品鉴反馈与下一杯单变量迭代
用户分享喝后感受时阅读 [tasting-loop.md](./references/tasting-loop.md)。
- 将自然语言反馈映射为结构化方向评价（`-2..+2`）+ 缺陷标签，并保留原始表述：
  ```bash
  xbar journal feedback <brew_id> --notes "..." --acidity 1 --defect sour --json
  ```
- 运行确定性单变量微调引擎并清晰解释单一调整原因：
  ```bash
  xbar refine <brew_id> --json
  ```
