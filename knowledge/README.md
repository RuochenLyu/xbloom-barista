# xBloom Studio 双语咖啡知识库与精选冲煮方案 (`knowledge/`)

简体中文 | [English](en/README.md)

本目录是 `xbloom-barista` 的**核心共享咖啡资产**，随仓库持续沉淀与开源维护，涵盖 **xBloom Studio (J15)** 的硬件协议边界、萃取方法论、滤杯档案，以及 **41 套** 经过 CI 四层校验与固件 `float32` 研磨提交门验证的通用原型与精选冲煮方案。

> **无需安装 Python 也能直接使用**：你可以直接在 GitHub 点开下方表格中的任意 YAML 配方或萃取指南，查看分段水量、水温、流速、注水方式、停顿秒数与萃取逻辑，直接用于调参或录入官方 App。

---

## 一、按你想冲的咖啡快速选型

| 你手上的豆子 / 场景 | 推荐首选方案 | 备选方案 / 对应指南 |
|---|---|---|
| **日常最稳的 1:17 五段式** | [1:17 经典五段式 · 高香均衡版](recipes/methods/ratio-1-17-five-pour-balanced.yaml) | [1:17 粗磨长闷蒸甜感版](recipes/methods/ratio-1-17-five-pour-sweet-coarse.yaml) · [1:17 120 RPM 花果版](recipes/methods/ratio-1-17-five-pour-clarity-120rpm.yaml) |
| **浅烘水洗（耶加 / 肯尼亚 / 瑰夏）** | [埃塞耶加雪菲水洗 · 茉莉白桃](recipes/origins/ethiopia-yirgacheffe-floral.yaml) | [巴拿马水洗瑰夏 120 RPM](recipes/origins/panama-geisha-tea-clarity.yaml) · [肯尼亚 SL28](recipes/origins/kenya-sl28-juicy-berry.yaml) |
| **日晒果香（古吉 / 花魁 / 日晒瑰夏）** | [埃塞古吉日晒 · 草莓蓝莓 1:17 五段](recipes/origins/ethiopia-guji-natural-berry.yaml) | [巴拿马日晒瑰夏 1:17 波浪五段](recipes/origins/panama-geisha-natural-1-17-wave.yaml) · [云南精品日晒](recipes/origins/yunnan-specialty-natural-sweet.yaml) |
| **蜜处理 / 中浅烘平衡甜感** | [哥斯达黎加红/黑蜜 · 焦糖四段](recipes/origins/costa-rica-honey-caramel.yaml) | [4:6 改良甜感五段](recipes/methods/four-six-sweet-5pour.yaml) · [哥伦比亚粉红波旁](recipes/origins/colombia-pink-bourbon-juicy.yaml) |
| **厌氧 / 碳酸浸渍 / 增味豆（防酒感过萃）** | [哥伦比亚厌氧 / CM · 18g 五段果糖](recipes/origins/colombia-anaerobic-coferment-18g.yaml) | [厌氧控萃原型](archetypes/anaerobic-controlled.yaml) |
| **中深 / 深烘 / 曼特宁（零焦苦）** | [渗透流 Osmotic Flow · 深烘焦糖三段](recipes/methods/osmotic-flow-dark-sweet.yaml) | [印尼曼特宁湿刨三段](recipes/origins/indonesia-mandheling-wet-hulled.yaml) · [深烘低苦原型](archetypes/dark-low-bitterness.yaml) |
| **冰手冲 / 冰美式 / 冰奶咖基底** | [Omni 1:12 冰咖啡五段式](recipes/iced/omni-iced-1-12-five-pour.yaml) | [Omni 1:10 花果急冷三段](recipes/iced/omni-iced-1-10-bright-three-pour.yaml) · [Omni 1:9 高浓奶咖基底](recipes/iced/omni-iced-1-9-intense-milk-ready.yaml) · [xPod 1:10 冰五段](recipes/iced/xpod-iced-1-10-five-pour.yaml) |
| **极新鲜高排气浅烘（烘焙 0–5 天）** | [1:17 双闷蒸大水柱三段](recipes/methods/ratio-1-17-double-bloom-single-main.yaml) | [Samo Bloom 65°C 低温闷蒸](recipes/methods/samo-bloom-low-temp-aroma.yaml) |
| **第三方滤杯（V60 / Kalita / 双人壶）** | [V60 1:17 五段通透式](recipes/drippers/v60-1-17-five-pour-clarity.yaml) | [Kalita 蛋糕滤杯四段](recipes/drippers/kalita-wave-sweet-four-pour.yaml) · [24g 双人分享壶](recipes/drippers/share-carafe-two-cups-24g.yaml) · [V60 日式冰手冲](recipes/iced/japanese-iced-v60-flash.yaml) |
| **官方 xPod 胶囊 / 外置磨豆机 / 低因豆** | [xPod 1:14 快速二段](recipes/drippers/xpod-fast-two-pour-1-14.yaml) | [外置磨豆机免研磨 (`8004`)](archetypes/external-grinder-no-grind.yaml) · [低因豆柔和原型](archetypes/decaf-gentle-sweet.yaml) |

查看全部 **41 套**完整参数对照表：👉 **[`CATALOG.md`](CATALOG.md)**。

---

## 二、目录结构与品质保证

```text
knowledge/
├── README.md              # 知识库总览与按场景速查（当前页）
├── CATALOG.md             # 全量 41 套冲煮方案总览表
├── SCHEMA.md              # 冲煮方案 YAML 数据规范与投稿标准
├── schemas/
│   └── recipe.schema.json # 由 Pydantic 模型自动导出的 JSON Schema（CI 防漂移校验）
├── devices/               # J15 硬件参数边界与已知固件/协议避坑清单
├── drippers/              # Omni Dripper 2、xPod 与第三方滤杯（V60/Origami/Kalita）档案
├── extraction/            # CoT 6 维萃取框架、48mm 锥刀研磨/转速指南、感官微调矩阵
├── archetypes/            # 10 套通用起点原型配方
├── recipes/               # 31 套精选冲煮方案（methods / origins / iced / drippers）
└── en/                    # 英文镜像文档（`--lang en` 自动切换）
```

### 每份入库方案的 4 项硬性门禁
1. **L1–L4 四层硬件校验**：合法离散温域（`RT` / `40..95 °C` / `BP`，杜绝 `96`/`97`）、合法流速（`3.0..3.5 mL/s`）、水箱 500 mL 硬限、单段 `>127 mL` 自动分块检查。
2. **固件 `float32` 研磨提交门验证**：严格满足 `trunc(f32(ratio_byte/10) * dose_g) == sum(pours)`，杜绝机器静默沿用上一杯研磨度。
3. **双语与检索完整性**：包含结构化 `tags`、`provenance`（含诚实标注 `verified_on_hardware`）、冰手冲 `ice_g` 以及完整 `i18n.en` 英文对照。
4. **独立打包随 Wheel 发布**：即使通过 `pip install` 脱离源码仓库安装，`xbar kb` 仍完整离线可用。

---

## 三、CLI 检索、导出与社区扩展命令

```bash
# 查看全部知识条目（默认中文，可加 --lang en）
xbar kb list

# 浏览通用原型与按条件筛选 31 套精选方案
xbar kb archetypes
xbar kb recipes --ratio 17 --pours 5
xbar kb recipes --group iced
xbar kb recipes --dripper other

# 支持中文连续词与中英双语检索
xbar kb search "埃塞水洗浅烘"
xbar kb search "samo bloom"

# 按条目路径或 YAML id 直接查阅完整内容，或导出为本地配方文件进行微调
xbar kb show extraction/cot-framework
xbar kb show recipe-1-17-five-pour-balanced
xbar kb export recipe-1-17-five-pour-balanced -o my-1-17.yaml

# 联网免登录检索并导入 2,000+ xBloom 官方/社区公开配方（需安装 [community]）
xbar community search "1:17" --source official --json
xbar community import 1065 -o hub-1065.yaml --json
```

> **个人数据分离原则**：你个人的豆子档案、冲煮记录、遥测日志与品鉴反馈**绝不**存放在本目录，而是保存在仓库外的 `XBAR_HOME`（默认 `~/.xbloom-barista`）。欢迎参考 [SCHEMA.md](SCHEMA.md) 与 [CONTRIBUTING.md](../CONTRIBUTING.md) 向社区贡献你的精选方案！
