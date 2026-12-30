# xbloom-barista

[简体中文](README.md) | English

[![CI](https://github.com/RuochenLyu/xbloom-barista/actions/workflows/ci.yml/badge.svg)](https://github.com/RuochenLyu/xbloom-barista/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

An AI barista for the xBloom Studio. Send it a photo of your coffee bag, say what you're in the mood for, and it picks a recipe and sends it to the machine over Bluetooth.

> **You:** *[photo of the bag]* Something on the sweeter side today.
>
> **AI:** Limoncillo Yellow Pacamara, a red honey from Nicaragua, 21 days off roast. You usually like 1:17 in five pours, so I'd go with the Coarse Long-Bloom: 15 g coffee, 255 mL water, grind 66, starting at 95°C and easing down to 89°C. Say "go" once the beans and dripper are in.
>
> **You:** Go.
>
> **AI:** Brewing. About four minutes.

<p align="center">
  <img src="docs/assets/brew-card-en.png" alt="Brew card for Limoncillo Yellow Pacamara: 15 g coffee, 255 mL water, five pours, 3m 11s" width="400" />
</p>

> **You:** Nice, but a little sour.
>
> **AI:** Noted. Next time, take the grind from 66 to 63 and leave everything else alone.

<sub>The chat is an example; the card is from a real brew. This example has remote start turned on. By default, you press start on the machine yourself.</sub>

## Things you can ask

- "Make it brighter." "More body." "Iced today." "Use 18 grams." "Try a different method."
- "Why so coarse for this one?"
- "That last cup turned sour as it cooled. What should I change?"

It isn't locked to fixed templates: the AI sees every method compatible with your dripper, remembers casual tasting notes across beans and earlier roast batches, and can tune any pour's temperature, pause, grind, or RPM—or compose a custom profile—while deterministic offline checks guard hardware limits. Put your usual ratio or pour count in `config.toml` as a hint. Your beans, brew history, and tasting notes stay locally in `~/.xbloom-barista/`; photos and chat go through whichever AI tool you use.

## Setup

You'll need an xBloom Studio, a Mac or Linux computer with Bluetooth, Python 3.12+, and an AI tool that can read images and run commands. Windows isn't supported yet.

**1. Install**

```bash
git clone https://github.com/RuochenLyu/xbloom-barista.git
cd xbloom-barista
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[ble,community,mcp]"
```

**2. Connect the machine**

Create `~/.xbloom-barista/config.toml`. Don't skip the first line, or you'll be talking to the simulator:

```toml
default_transport = "ble"
language = "en"
preferred_ratio = 17.0   # optional: your usual ratio
preferred_pours = 5      # optional: your usual number of pours
```

Quit the xBloom app on your phone, since the machine only takes one Bluetooth connection at a time. Then check that your computer can find it:

```bash
xbar device scan
```

**3. Send a photo**

From the same terminal, start your AI tool in the project folder.

- **Antigravity, Claude Code, and Codex** pick up the included [barista skill](.agents/skills/xbloom-barista/SKILL.md) automatically. Just send a photo.
- **Other MCP clients** can use `xbar-mcp`. See the [MCP setup](docs/en/cli-and-mcp.md).

## Starting a brew from chat

Out of the box, the AI only loads the recipe. No water flows until you press start on the machine.

To start brews by saying "go"—and let it handle Pro/Preset mode switching so you don't have to triple-press the middle dial—add these lines to `config.toml`:

```toml
allow_remote_start = true
auto_switch_pro = true     # optional: switch from Preset (auto) to Pro before brewing
post_brew_mode = "auto"    # optional: switch back to Preset after brewing ("restore" | "keep")
```

You'll get a brew card when the cup is done (inline HTML or cached PNG). To get one when you start by hand, load the recipe with `xbar brew load <recipe-file> --watch 300`, then run `xbar brew result <brew_id>` after the brew.

The software can't see whether your cup and filter are in place. Stay with the machine while it brews, don't put it on a timer, and cut the power if you ever need an emergency stop while water is flowing.

## Just here for recipes?

You don't need to install anything. Browse 60 starting recipes covering classic methods, champion-inspired ideas, origins, and iced brews right here ([pick by coffee or style](knowledge/en/README.md) · [full catalog](knowledge/en/CATALOG.md)), or use `xbar community` to search and import from 2,000+ public official and community xBloom recipes.

## More

[First connection](docs/en/hardware-verification.md) · [Commands and config](docs/en/cli-and-mcp.md) · [Safety](docs/en/security.md) · [Contributing](docs/en/contributing.md) · [Architecture](docs/en/architecture.md) · [Changelog (Chinese)](CHANGELOG.md)

Brewed something you loved? Recipe contributions are very welcome.

## Thanks

Bluetooth support builds on `Alshekhi/xbloom-py`. Thanks also to `brAzzi64/xbloom-ble`, `Janczykkkko/xbloom-ble`, `ryunana/xbloom-studio-recipe-skill`, `Saievo/xbloom-CoT-Brew`, and `sevenhu20250927-dot/xbloom-brewflow` for sharing their work.

This is a community project and isn't affiliated with xBloom. [MIT](LICENSE) licensed.
