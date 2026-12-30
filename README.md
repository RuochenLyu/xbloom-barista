# xbloom-barista

简体中文 | [English](README.en.md)

[![CI](https://github.com/RuochenLyu/xbloom-barista/actions/workflows/ci.yml/badge.svg)](https://github.com/RuochenLyu/xbloom-barista/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

给 xBloom Studio 用的 AI 咖啡师。拍一张豆袋，说说今天想喝什么，它来挑方案，再通过蓝牙发到咖啡机。

> **你**：［豆袋照片］今天想喝甜一点。
>
> **AI**：柠檬树庄园黄帕卡马拉，尼加拉瓜红蜜，养豆 21 天。你平时喝 1:17、五段，这支就用「粗研长闷五段」：15 g 粉，255 mL 水，研磨 66，水温从 95°C 降到 89°C。豆子和滤杯放好后，回我「开始」。
>
> **你**：放好了，开始。
>
> **AI**：开冲了，大约 4 分钟。

<p align="center">
  <img src="docs/assets/brew-card-zh.png" alt="柠檬树庄园黄帕卡马拉的冲煮结果卡：15 g 粉，255 mL 水，五段注水，用时 3 分 11 秒" width="400" />
</p>

> **你**：稍微有点酸。
>
> **AI**：记下了。下一杯把研磨从 66 调到 63，其他先不动。

<sub>对话是示例，卡片来自一次真实冲煮。示例里开启了「一键开冲」；默认情况下，方案发到机器后要由你按开始。</sub>

## 可以怎么跟它说

- 「清爽一点」「醇厚一点」「今天做冰的」「冲 18 克」「换个没试过的冲法」
- 「为什么这支要磨这么粗？」
- 「上一杯放凉有点酸，下一杯怎么调？」

它不只是套固定模板：能看到当前滤杯兼容的全部流派，也会记住你对不同豆子和老批次的随口评价，按豆性自由微调任意一段的水温、研磨、转速甚至自创分段；程序在离线层把关硬件边界和蓝牙校验。常喝的粉水比和注水段数可以写进配置给 AI 参考。豆子、冲煮记录和口味反馈都存在你电脑上的 `~/.xbloom-barista/`；豆袋照片和对话由你使用的 AI 工具处理。

## 开始使用

需要一台 xBloom Studio、一台带蓝牙的 Mac 或 Linux 电脑、Python 3.12+，以及一个能看图片、能运行命令的 AI 工具。暂不支持 Windows。

**1. 安装**

```bash
git clone https://github.com/RuochenLyu/xbloom-barista.git
cd xbloom-barista
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[ble,community,mcp]"
```

**2. 连接咖啡机**

新建 `~/.xbloom-barista/config.toml`。第一行必须写，否则只会连到模拟器：

```toml
default_transport = "ble"
preferred_ratio = 17.0   # 可选：常用粉水比
preferred_pours = 5      # 可选：常用注水段数
```

彻底关掉手机上的 xBloom App（咖啡机同一时间只接受一个蓝牙连接），然后看看能不能找到机器：

```bash
xbar device scan
```

**3. 发豆袋照片**

在刚才的终端里，从项目目录启动 AI 工具：

- **Antigravity、Claude Code、Codex**：会自动加载项目自带的 [咖啡师 Skill](.agents/skills/xbloom-barista/SKILL.md)，直接发照片就行。
- **其他支持 MCP 的工具**：按 [MCP 配置](docs/cli-and-mcp.md) 接入 `xbar-mcp`。

## 让它直接开冲

默认情况下，AI 只把方案发到咖啡机，不会出水，由你在机器上按开始。

如果想回一句「开始」就开冲，顺便让机器自动切换 Pro / 预制模式（不用再手动连按三下中间旋钮），在 `config.toml` 里加上：

```toml
allow_remote_start = true
auto_switch_pro = true     # 可选：冲前若在预制模式，自动切到 Pro
post_brew_mode = "auto"    # 可选：冲完自动切回预制模式（也可填 "restore" 或 "keep"）
```

冲完会自动生成结果卡（支持内联 HTML 展示与单 PNG 缓存）。手动开始也想要卡片的话，用 `xbar brew load <配方文件> --watch 300` 推送，冲完再运行 `xbar brew result <brew_id>`。

软件看不到杯子和滤纸有没有放好。开冲时请守在机器旁，不要定时或无人值守使用；出水时若需紧急停止，请直接断电。

## 只想找配方

不用安装，也不用接 AI。仓库内置 60 套涵盖经典流派、冠军思路、产区与冰手冲的起点方案（[按豆子和场景挑](knowledge/README.md) · [完整目录](knowledge/CATALOG.md)），也支持用 `xbar community` 联网检索和导入 xBloom 官方与社区的 2,000+ 公开配方。

## 更多

[首次连接指南](docs/hardware-verification.md) · [命令与配置](docs/cli-and-mcp.md) · [安全说明](SECURITY.md) · [参与贡献](CONTRIBUTING.md) · [架构](docs/architecture.md) · [更新日志](CHANGELOG.md)

很欢迎提交你冲过、觉得好喝的方案。

## 致谢

蓝牙通信基于 `Alshekhi/xbloom-py`。也感谢 `brAzzi64/xbloom-ble`、`Janczykkkko/xbloom-ble`、`ryunana/xbloom-studio-recipe-skill`、`Saievo/xbloom-CoT-Brew` 和 `sevenhu20250927-dot/xbloom-brewflow` 的探索与分享。

这是社区项目，与 xBloom 官方无关。代码以 [MIT](LICENSE) 许可发布。
