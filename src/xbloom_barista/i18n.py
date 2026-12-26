"""Lightweight bilingual (Chinese default / English) localization helpers for `xbloom-barista`.

Design rule:
  - Machine-readable identifiers, JSON keys, enums, and error codes remain canonical English
    so agents, scripts, and CI contracts stay stable.
  - Human-facing summaries, refinement explanations, knowledge display, and CLI help default
    to Simplified Chinese (`zh`) and support switching to English (`en`) via `--lang`,
    `XBAR_LANG`, or `language = "en"` in `~/.xbloom-barista/config.toml`.
"""

from __future__ import annotations

import os
from typing import Any, Literal

Language = Literal["zh", "en"]
DEFAULT_LANGUAGE: Language = "zh"


def normalize_lang(value: str | None) -> Language:
    """Normalize a locale token to `'zh'` (default) or `'en'`."""
    if not value:
        return DEFAULT_LANGUAGE
    token = value.strip().lower().replace("_", "-")
    if token == "en" or token.startswith("en-"):
        return "en"
    if token in ("zh", "cn") or token.startswith("zh-"):
        return "zh"
    return DEFAULT_LANGUAGE


def resolve_lang(
    cli_lang: str | None = None,
    config_lang: str | None = None,
) -> Language:
    """Resolve effective language with precedence: CLI flag > env > config > default (`zh`)."""
    if cli_lang:
        return normalize_lang(cli_lang)
    env_lang = os.environ.get("XBAR_LANG") or os.environ.get("XB_LANG")
    if env_lang:
        return normalize_lang(env_lang)
    if config_lang:
        return normalize_lang(config_lang)
    return DEFAULT_LANGUAGE


MESSAGES: dict[str, dict[Language, str]] = {
    "doctor.note_default_sim": {
        "zh": "默认传输层为 'sim'（离线模拟器）；传入 '--transport ble' 或在配置中设为 'ble' 即可连接真机。",
        "en": "Default transport is 'sim' (offline simulator); pass '--transport ble' or configure default_transport = 'ble' to connect over BLE.",
    },
    "doctor.note_no_remote_start": {
        "zh": "远程软件启动热水冲煮默认已禁用（仅上膛模式）；如需启用，请在 XBAR_HOME/config.toml 设置 allow_remote_start = true。",
        "en": "Remote software brew start is disabled by default (arm-only mode); set allow_remote_start = true in XBAR_HOME/config.toml to opt in.",
    },
    "doctor.note_remote_start_enabled": {
        "zh": "已显式开启 allow_remote_start = true：`brew start` 可在用户当轮明确要求时发送 8002（`brew load` 与 `preset sync` 仍严格仅上膛）。",
        "en": "Opt-in allow_remote_start = true is active: `brew start` may emit 8002 on explicit user request (`brew load` and `preset sync` remain arm-only).",
    },
    "doctor.summary": {
        "zh": (
            "[bold]xbar 环境体检[/bold]\n"
            "  Python:   {python_version}\n"
            "  数据目录: {home_dir} (可写={home_writable})\n"
            "  默认传输: [cyan]{default_transport}[/cyan] | 水源: {water_source} | 语言: {language}\n"
            "  可选依赖: bleak={bleak}, aiohttp={aiohttp}, mcp={mcp}\n"
            "  待真机验收项: {unverified_hardware_count}"
        ),
        "en": (
            "[bold]xbar doctor[/bold]\n"
            "  Python:   {python_version}\n"
            "  Home:     {home_dir} (writable={home_writable})\n"
            "  Default transport: [cyan]{default_transport}[/cyan] | Water source: {water_source} | Language: {language}\n"
            "  Extras:   bleak={bleak}, aiohttp={aiohttp}, mcp={mcp}\n"
            "  Unverified hardware capabilities: {unverified_hardware_count}"
        ),
    },
    "device.mode.switched": {
        "zh": "已将 xBloom Studio 模式从 {previous_mode} 切换为 [green]{mode}[/green]（ui_state={ui_state}）。",
        "en": "Switched xBloom Studio mode from {previous_mode} to [green]{mode}[/green] (ui_state={ui_state}).",
    },
    "device.mode.unchanged": {
        "zh": "xBloom Studio 当前已处于 [cyan]{mode}[/cyan] 模式，无需切换（ui_state={ui_state}）。",
        "en": "xBloom Studio is already in [cyan]{mode}[/cyan] mode (ui_state={ui_state}).",
    },
    "brew.load.next_step": {
        "zh": "配方已上膛（未发送启动指令），请在 xBloom Studio 机身上物理确认开始冲煮。",
        "en": "Recipe armed (no start command sent). Confirm physically on xBloom Studio to start brewing.",
    },
    "brew.load.next_step_screen_verify": {
        "zh": "配方已上膛（未发送启动指令）。机身屏幕应显示「{grind_size} | {ratio} | ▶」；若屏幕研磨度不符请勿按旋钮，先运行 `xbar brew cancel`。核对无误后按机身右侧 ▶ 开始冲煮。",
        "en": "Recipe armed (no start command sent). Screen should display '{grind_size} | {ratio} | ▶'; if grind does not match, do NOT press start — run `xbar brew cancel`. Press ▶ on xBloom Studio to brew.",
    },
    "brew.load.next_step_sim": {
        "zh": "模拟器上膛演练完成（未连接真实设备）；真机推送请传入 --transport ble。",
        "en": "Simulator dry-run armed (no physical machine touched); pass --transport ble for real hardware.",
    },
    "brew.load.next_step_completed": {
        "zh": "已监听到本杯冲煮完成（40512）；品尝后可用 `xbar journal feedback` 记录风味并微调下一杯。",
        "en": "Observed brew completion (40512). Record tasting notes via `xbar journal feedback` to refine the next cup.",
    },
    "brew.load.next_step_aborted": {
        "zh": "监听到本杯冲煮已中止，请检查机身屏幕状态。",
        "en": "Observed brew aborted; check the xBloom Studio physical display.",
    },
    "brew.load.next_step_brewing": {
        "zh": "监测到机器正在冲煮或暂停中，请留意机身进度。",
        "en": "Machine is currently brewing or paused; monitor progress on xBloom Studio.",
    },
    "brew.load.next_step_unknown": {
        "zh": "当前蓝牙状态不明，请先核对 xBloom Studio 机身屏幕确认后再操作。",
        "en": "Machine state is currently unknown; verify the xBloom Studio display before acting.",
    },
    "brew.load.summary": {
        "zh": (
            "{tag} 状态={state} `{recipe_id}` | "
            "{dose_g}g / {water_ml}mL | "
            "研磨={grind_size} (回读={readback_grind}) | "
            "start_sent=False -> {next_step}"
        ),
        "en": (
            "{tag} state={state} `{recipe_id}` | "
            "{dose_g}g / {water_ml}mL | "
            "grind={grind_size} (readback={readback_grind}) | "
            "start_sent=False -> {next_step}"
        ),
    },
    "brew.load.tag_sim": {
        "zh": "[yellow]模拟运行 (SIM)[/yellow]",
        "en": "[yellow]SIMULATED[/yellow]",
    },
    "brew.load.tag_ble": {
        "zh": "[green]真机蓝牙 (LIVE BLE)[/green]",
        "en": "[green]LIVE BLE[/green]",
    },
    "brew.start.summary": {
        "zh": (
            "{tag} 状态={state} `{recipe_id}` | brew_id={brew_id} | "
            "{dose_g}g / {water_ml}mL | 研磨={grind_size} | "
            "预计约 {estimated_s}s -> {next_step}"
        ),
        "en": (
            "{tag} state={state} `{recipe_id}` | brew_id={brew_id} | "
            "{dose_g}g / {water_ml}mL | grind={grind_size} | "
            "est ~{estimated_s}s -> {next_step}"
        ),
    },
    "brew.start.next_step_running": {
        "zh": "已发送 8002 启动冲煮，后台监听进行中；可用 `xbar brew result {brew_id}` 查看进度与结果卡，或用 `xbar brew stop` 立即停止。",
        "en": "Sent 8002 to start brewing; background watch active. Check progress/card with `xbar brew result {brew_id}` or stop with `xbar brew stop`.",
    },
    "brew.start.next_step_completed": {
        "zh": "冲煮已完成并生成结果卡；品尝后可用 `xbar journal feedback {brew_id}` 记录风味并微调下一杯。",
        "en": "Brew completed and result card generated; record tasting notes via `xbar journal feedback {brew_id}` to refine the next cup.",
    },
    "brew.start.next_step_dedup": {
        "zh": "这款「{bean_name}」15 分钟内刚冲过一杯（brew_id={brew_id}）；如确认要再来一杯，请传入 --again。",
        "en": "A cup of '{bean_name}' was already brewed within 15 minutes (brew_id={brew_id}); pass --again to brew another cup.",
    },
    "brew.start.next_step_dedup_active": {
        "zh": "「{bean_name}」还在冲煮中（brew_id={brew_id}），请等待完成，不要重复开冲。",
        "en": "'{bean_name}' is still brewing (brew_id={brew_id}); wait for completion instead of starting another brew.",
    },
    "brew.start.next_step_dedup_unknown": {
        "zh": "上一杯「{bean_name}」的记录中断、状态不明（brew_id={brew_id}）；请先看一眼机器确认是否已冲完并回到主页，确认后运行 `xbar brew result {brew_id} --confirm-finished` 结单再开始下一杯。",
        "en": "Previous brew '{bean_name}' was interrupted with unknown state (brew_id={brew_id}); check the xBloom Studio screen first, then run `xbar brew result {brew_id} --confirm-finished` to close it before starting the next cup.",
    },
    "brew.start.next_step_sim": {
        "zh": "模拟器开冲演练完成（未连接真实设备）；真机冲煮请使用 --transport ble。",
        "en": "Simulator brew-start dry-run completed (no physical machine touched); use --transport ble for real hardware.",
    },
    "recipe.validate.summary": {
        "zh": (
            "[green]校验通过[/green] {recipe_id} ({name}) | "
            "{dose_g}g 1:{ratio} ({total_water_ml}mL) | "
            "float32 提交门=通过 (ratio_byte={ratio_byte})"
        ),
        "en": (
            "[green]VALID[/green] {recipe_id} ({name}) | "
            "{dose_g}g 1:{ratio} ({total_water_ml}mL) | "
            "commit_gate=PASSED (ratio_byte={ratio_byte})"
        ),
    },
    "recipe.normalize.summary": {
        "zh": "[green]已对齐规范化[/green] 调整项={adjustments}\n\n{yaml_text}",
        "en": "[green]NORMALIZED[/green] adjustments={adjustments}\n\n{yaml_text}",
    },
    "preset.note_three_slot": {
        "zh": "A/B/C 三槽全量清单同步可避免 xBloom Studio 单槽写入后卡在 'RETRY' 状态。",
        "en": "Full 3-slot (A/B/C) manifest sync prevents xBloom Studio single-slot 'RETRY' state.",
    },
    "preset.note_overwrite": {
        "zh": "机身已有预设槽位无法可靠回读，本次同步将覆盖 A/B/C 全部三槽。",
        "en": "Existing slots on the machine cannot be read back reliably and will be overwritten.",
    },
    "preset.list.note": {
        "zh": "显示最近一次本地确认的同步快照；xBloom Studio 固件不支持可靠回读机身槽位。",
        "en": "Reflects last confirmed local sync; xBloom Studio does not provide reliable slot readback.",
    },
    "refine.summary": {
        "zh": (
            "[bold]{brew_id} 下一杯单变量微调建议[/bold]\n"
            "  诊断:     {diagnosis}\n"
            "  首选调整: [green]{parameter}[/green] ({current} -> {proposed}, {delta_desc})\n"
            "  原因:     {reason}"
        ),
        "en": (
            "[bold]Refinement for {brew_id}[/bold]\n"
            "  Diagnosis: {diagnosis}\n"
            "  Primary:   [green]{parameter}[/green] ({current} -> {proposed}, {delta_desc})\n"
            "  Reason:    {reason}"
        ),
    },
    "refine.caution_line": {
        "zh": "\n  [yellow]注意:[/yellow]     {caution}",
        "en": "\n  [yellow]Caution:[/yellow]   {caution}",
    },
    "refine.mixed.diagnosis": {
        "zh": "同时出现尖酸与苦涩，说明萃取不均或存在通道效应，而非单纯萃取不足。",
        "en": "Mixed sourness and bitterness/astringency points to uneven extraction or channeling rather than simple under-extraction.",
    },
    "refine.mixed.grind_delta": {
        "zh": "调粗 +{delta} 格",
        "en": "+{delta} steps coarser",
    },
    "refine.mixed.grind_reason": {
        "zh": "先略微调粗研磨以缓解通道效应和细粉涩感，再观察风味平衡。",
        "en": "Coarsen slightly to reduce channeling and fines-driven astringency before chasing higher extraction.",
    },
    "refine.mixed.pattern_delta": {
        "zh": "尾段改为中心注水 (center)",
        "en": "switch final pour to center",
    },
    "refine.mixed.pattern_reason": {
        "zh": "降低后段搅动，减少萃取不均与干涩感。",
        "en": "Reduce late-stage agitation to calm uneven extraction/astringency.",
    },
    "refine.mixed.temp_delta": {
        "zh": "尾段降温 -2 °C",
        "en": "-2 °C on final pour",
    },
    "refine.mixed.temp_reason": {
        "zh": "降低尾段水温，抑制收尾干涩与杂味。",
        "en": "Lower late-extraction temperature to curb dry astringent finish.",
    },
    "refine.mixed.caution": {
        "zh": "酸与涩并存时切勿盲目调细研磨或整体升温，否则会加重通道效应。",
        "en": "Do NOT blindly grind finer or raise overall water temperature when sourness and astringency coexist.",
    },
    "refine.over.diagnosis": {
        "zh": "过度萃取或后段单宁/涩感偏重。",
        "en": "Over-extraction or late-stage astringency.",
    },
    "refine.over.grind_delta": {
        "zh": "调粗 +{delta} 格",
        "en": "+{delta} steps coarser",
    },
    "refine.over.grind_reason": {
        "zh": "减少咖啡粉表面积并加快流速，消除后段苦涩。",
        "en": "Reduce surface area and contact time to eliminate dry bitterness/astringency.",
    },
    "refine.over.temp_delta": {
        "zh": "尾段降温 -2 °C",
        "en": "-2 °C on final pour",
    },
    "refine.over.temp_reason": {
        "zh": "保留前段花果香气的同时降低尾段过萃风险。",
        "en": "Taper late-stage water temperature while preserving early aroma.",
    },
    "refine.over.temp_no_grind_reason": {
        "zh": "外置固定研磨条件下，优先通过降低尾段水温抑制苦涩。",
        "en": "Lower extraction temperature when external grind is fixed.",
    },
    "refine.over.ratio_delta": {
        "zh": "缩短粉水比 1:{old} -> 1:{new}",
        "en": "1:{old} -> 1:{new}",
    },
    "refine.over.ratio_reason": {
        "zh": "减少总注水量，避免尾段过度萃出苦杂物质。",
        "en": "Shorten total water volume to avoid tail over-extraction.",
    },
    "refine.under.diagnosis": {
        "zh": "萃取不足（尖酸明显或甜感单薄）。",
        "en": "Under-extraction (sharp acidity or underdeveloped sweetness).",
    },
    "refine.under.grind_delta": {
        "zh": "调细 -{delta} 格",
        "en": "-{delta} steps finer",
    },
    "refine.under.grind_reason": {
        "zh": "提高萃取率，柔化尖酸并拉升中后段甜感。",
        "en": "Increase extraction yield to round out sharp acidity and lift sweetness.",
    },
    "refine.under.temp_delta": {
        "zh": "闷蒸与第二段升温 +2 °C",
        "en": "+2 °C on bloom & second pour",
    },
    "refine.under.temp_reason": {
        "zh": "提升前段热能以增加甜感，同时不引入额外细粉。",
        "en": "Raise early thermal energy to boost sweetness without extending grind fines.",
    },
    "refine.under.temp_no_grind_delta": {
        "zh": "升温 +2 °C",
        "en": "+2 °C",
    },
    "refine.under.temp_no_grind_reason": {
        "zh": "免研磨模式下，优先通过提高水温拉升萃取率。",
        "en": "Raise extraction temperature when grinder is disabled.",
    },
    "refine.muddy.diagnosis": {
        "zh": "清晰度不足、风味偏浑浊（搅动偏多或细粉迁移）。",
        "en": "Clarity muted by excessive agitation or fines.",
    },
    "refine.muddy.rpm_delta": {
        "zh": "提升转速 +{delta} RPM",
        "en": "+{delta} RPM",
    },
    "refine.muddy.rpm_reason": {
        "zh": "提高 xBloom Studio 48mm 锥刀转速有助于减少慢速研磨带来的细粉、提升干净度。",
        "en": "Higher RPM on xBloom Studio's 48mm conical burrs tends to improve cup clarity.",
    },
    "refine.muddy.pattern_delta": {
        "zh": "尾段改为柔和中心注水 (center)",
        "en": "calm final pour to center",
    },
    "refine.muddy.pattern_reason": {
        "zh": "降低粉床搅动，减少细粉下沉堵塞与浑浊感。",
        "en": "Reduce slurry agitation to minimize fines migration.",
    },
    "refine.watery.diagnosis": {
        "zh": "风味平衡但口感偏薄/水感重。",
        "en": "Cup tastes thin/watery with acceptable flavor balance.",
    },
    "refine.watery.ratio_delta": {
        "zh": "收紧粉水比 1:{old} -> 1:{new}",
        "en": "tighten ratio 1:{old} -> 1:{new}",
    },
    "refine.watery.ratio_reason": {
        "zh": "提高杯中浓度 (TDS) 与醇厚度（调整后请执行 `xbar recipe scale` 以保持 float32 提交门一致）。",
        "en": "Increase beverage strength (TDS) while keeping extraction profile intact (remember to run `xbar recipe scale`).",
    },
    "refine.strong.diagnosis": {
        "zh": "风味过于浓重/压迫感偏强。",
        "en": "Cup tastes overly concentrated/intense.",
    },
    "refine.strong.ratio_delta": {
        "zh": "拉长粉水比 1:{old} -> 1:{new}",
        "en": "lengthen ratio 1:{old} -> 1:{new}",
    },
    "refine.strong.ratio_reason": {
        "zh": "打开香气层次并降低浓度 (TDS)（请执行 `xbar recipe scale` 重新对齐提交门）。",
        "en": "Open up clarity and lower TDS (run `xbar recipe scale` to re-align commit gate).",
    },
    "refine.channeling.diagnosis": {
        "zh": "检测到通道效应/萃取不均（channeling），需优先稳定粉床与降低后段搅动。",
        "en": "Channeling / uneven extraction reported; stabilize the coffee bed and calm late agitation.",
    },
    "refine.temp_already_max_reason": {
        "zh": "首段水温已处于硬件允许上限（95 °C / BP），改为拉长粉水比以提高萃取率。",
        "en": "Initial water temperature is already at hardware maximum (95 °C / BP); lengthen ratio to raise extraction.",
    },
    "refine.temp_rt_reason": {
        "zh": "首段当前为室温水（RT），免研磨模式下建议先改用热闷蒸（90 °C）提升萃取率。",
        "en": "Initial pour is room temperature (RT); switch to a 90 °C hot bloom to lift extraction in no-grind mode.",
    },
    "refine.balanced_high_score.diagnosis": {
        "zh": "综合评分高且无萃取缺陷，建议锁定当前配方作为该豆基准方案。",
        "en": "High overall rating with no defects; lock this recipe as your baseline for this bean.",
    },
    "refine.balanced.diagnosis": {
        "zh": "这杯风味已相当平衡，建议将该配方锁定为这支豆子的基准方案。",
        "en": "Cup is well-balanced; consider locking this recipe as your baseline for this bean.",
    },
    "refine.balanced.delta": {
        "zh": "保持当前配方",
        "en": "keep current recipe",
    },
    "refine.balanced.reason": {
        "zh": "未发现明显萃取缺陷；若想微调口感，可尝试 ±10 RPM 对比干净度与醇厚度。",
        "en": "No strong extraction defects reported; optionally test +/-10 RPM to compare clarity vs body.",
    },
}


def t(key: str, lang: Language = DEFAULT_LANGUAGE, **kwargs: Any) -> str:
    """Lookup localized message and format template variables."""
    entry = MESSAGES.get(key)
    if entry is None:
        return key
    template = entry.get(lang) or entry[DEFAULT_LANGUAGE]
    return template.format(**kwargs) if kwargs else template
