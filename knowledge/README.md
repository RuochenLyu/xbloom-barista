# xBloom Studio 冲煮方案库 (`knowledge/`)

简体中文 | [English](en/README.md)

按手上的豆子和想喝的风格直接挑一套方案吧。本目录收录 **60 套**通过参数校验的 xBloom Studio 冲煮起点（10 套通用原型 + 50 套精选方案，完整对照表见 [CATALOG.md](CATALOG.md)），尚未逐套实机冲过，欢迎当作起点按口味微调。

## 按场景速查

| 豆型 / 场景 | 推荐首选 | 备选方案 |
|---|---|---|
| 日常经典（三段 / 五段） | [1:17 经典五段均衡](recipes/methods/ratio-1-17-five-pour-balanced.yaml) | [1:16 经典三段](recipes/methods/ratio-1-16-three-pour-classic.yaml) · [1:16 经典五段](recipes/methods/ratio-1-16-five-pour-balanced.yaml) · [1:15 醇甜三段](recipes/methods/ratio-1-15-three-pour-sweet.yaml) |
| 浅烘水洗（耶加 / 肯尼亚 / 瑰夏） | [埃塞耶加雪菲水洗](recipes/origins/ethiopia-yirgacheffe-floral.yaml) | [巴拿马水洗瑰夏 120 RPM](recipes/origins/panama-geisha-tea-clarity.yaml) · [肯尼亚 SL28](recipes/origins/kenya-sl28-juicy-berry.yaml) · [中美洲水洗四段](recipes/origins/central-america-washed-balanced.yaml) |
| 日晒果香（古吉 / 日晒瑰夏 / 云南） | [埃塞古吉日晒 1:17 五段](recipes/origins/ethiopia-guji-natural-berry.yaml) | [巴拿马日晒瑰夏波浪五段](recipes/origins/panama-geisha-natural-1-17-wave.yaml) · [云南精品日晒](recipes/origins/yunnan-specialty-natural-sweet.yaml) |
| 蜜处理 / 甜感优先 | [哥斯达黎加红/黑蜜四段](recipes/origins/costa-rica-honey-caramel.yaml) | [1:17 粗研长闷甜感](recipes/methods/ratio-1-17-five-pour-sweet-coarse.yaml) · [4:6 改良甜感五段](recipes/methods/four-six-sweet-5pour.yaml) · [哥伦比亚粉红波旁](recipes/origins/colombia-pink-bourbon-juicy.yaml) |
| 厌氧 / 热冲击 / 轻发酵 | [厌氧水洗控温四段](recipes/methods/anaerobic-washed-clean-four-pour.yaml) | [哥伦比亚厌氧 18g 五段](recipes/origins/colombia-anaerobic-coferment-18g.yaml) · [厌氧控萃原型](archetypes/anaerobic-controlled.yaml) |
| 中深烘 / 深烘（低苦） | [巴西中深烘坚果可可三段](recipes/origins/brazil-medium-dark-nutty-chocolate.yaml) | [渗透流深烘三段](recipes/methods/osmotic-flow-dark-sweet.yaml) · [印尼曼特宁湿刨三段](recipes/origins/indonesia-mandheling-wet-hulled.yaml) |
| 经典名派 & 冠军思路（适配） | [彭近洋 2025 高低温三段](recipes/methods/peng-2025-hot-to-cool.yaml) | [Wölfl 2024 后重四段](recipes/methods/wolfl-2024-back-loaded-17g.yaml) · [Hoffmann 五脉冲](recipes/methods/hoffmann-one-cup-five-pulse.yaml) · [Hedrick 1-2-1](recipes/methods/hedrick-1-2-1-long-bloom.yaml) · [杜嘉宁免闷蒸](recipes/methods/du-2019-no-bloom-fast.yaml) |
| 小杯 / 大杯 / 手动兑水 | [April 12g 小杯](recipes/methods/april-two-stage-12g.yaml) | [Rao 22g 大杯](recipes/methods/rao-two-pour-22g.yaml) · [轻旁路手兑](recipes/methods/disuanco-2022-light-bypass-17g.yaml) · [松屋式浓缩手兑](recipes/methods/matsuya-dark-concentrate-dilute.yaml) |
| 冰手冲 / 奶咖基底 | [Omni 1:12 冰咖啡五段](recipes/iced/omni-iced-1-12-five-pour.yaml) | [Omni 1:11 冰四段](recipes/iced/omni-iced-1-11-sweet-four-pour.yaml) · [深烘低苦冰三段](recipes/iced/dark-iced-low-bitter-18g.yaml) · [Hoffmann 20g 大杯冰](recipes/iced/hoffmann-iced-large-20g.yaml) |
| 极新鲜高排气（0–5 天） | [1:17 双闷蒸三段](recipes/methods/ratio-1-17-double-bloom-single-main.yaml) | [Samo Bloom 65°C 低温闷蒸](recipes/methods/samo-bloom-low-temp-aroma.yaml) |
| 第三方滤杯 / 分享壶 / xPod | [V60 1:17 五段通透](recipes/drippers/v60-1-17-five-pour-clarity.yaml) | [Kalita 四段](recipes/drippers/kalita-wave-sweet-four-pour.yaml) · [24g 分享壶](recipes/drippers/share-carafe-two-cups-24g.yaml) · [xPod 快速二段](recipes/drippers/xpod-fast-two-pour-1-14.yaml) |
| 外置磨豆机 / 低因豆 | [外置磨豆机免研磨 (`8004`)](archetypes/external-grinder-no-grind.yaml) | [低因豆柔和原型](archetypes/decaf-gentle-sweet.yaml) |

## 参考文档

- 萃取与调参：[CoT 萃取框架](extraction/cot-framework.md) · [研磨与转速指南](extraction/grind-and-rpm.md) · [感官微调矩阵](extraction/sensory-refinement.md)
- 硬件与滤杯：[J15 已知避坑](devices/known-issues.md) · [滤杯档案](drippers/) · [方案 Schema 规范](SCHEMA.md)

## 常用检索命令

```bash
xbar kb recipes --ratio 17 --pours 5
xbar kb search "埃塞水洗浅烘"
xbar kb export recipe-1-17-five-pour-balanced -o my-recipe.yaml
xbar community search "1:17" --source official   # 需安装 [community]
```

> 个人豆档与冲煮记录存放在仓外 `XBAR_HOME`（`~/.xbloom-barista`），不提交至本目录。投稿新方案请参考 [SCHEMA.md](SCHEMA.md) 与 [CONTRIBUTING.md](../CONTRIBUTING.md)。
