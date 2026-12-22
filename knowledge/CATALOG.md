# xBloom Studio 冲煮方案总览目录 (`CATALOG.md`)

简体中文 | [English](en/CATALOG.md)

本目录汇总仓库内全部 **41 套** 经过 CI L1–L4 校验与 `float32` 研磨提交门验证的本地冲煮方案（10 套通用原型 + 31 套精选方案），同时可通过 `xbar community search / show / import` 免登录实时检索并导入 xBloom 公开配方库中的 **2,000+ 官方与社区配方**。

> 快速筛选命令示例：
> ```bash
> xbar kb recipes --ratio 17 --pours 5        # 查看全部 1:17 五段式方案
> xbar kb recipes --group iced                # 查看全部冰手冲方案
> xbar kb recipes --dripper other             # 查看 V60 / Kalita / 双人分享壶方案
> xbar community search "1:17" --source official --json
> ```

---

## 一、经典技法与粉水比体系 (`knowledge/recipes/methods/` — 12 套)

| ID | 方案名称 | 滤杯 | 粉量 / 比例 / 水量 | 段数 | 研磨 / 转速 | 风格定位 |
|---|---|---|---|---|---|---|
| `recipe-1-17-five-pour-balanced` | [1:17 经典五段式 · 高香均衡标准版](recipes/methods/ratio-1-17-five-pour-balanced.yaml) | omni | 15g · 1:17 · 255mL | 5段 | 56 / 100RPM | 香气舒展通透、酸甜层次清晰的全能 1:17 基准 |
| `recipe-1-17-five-pour-sweet-coarse` | [1:17 五段式 · 粗研磨长闷蒸甜感版](recipes/methods/ratio-1-17-five-pour-sweet-coarse.yaml) | omni | 15g · 1:17 · 255mL | 5段 | 66 / 60RPM | 95→89°C 大温差降温 + 50s 长闷蒸，防细粉堵水高甜 |
| `recipe-1-17-five-pour-clarity-120rpm` | [1:17 五段式 · 120 RPM 明亮花果版](recipes/methods/ratio-1-17-five-pour-clarity-120rpm.yaml) | omni | 15g · 1:17 · 255mL | 5段 | 54 / 120RPM | 高温 94→92°C + 120 RPM，极致花果透明度 |
| `recipe-1-17-four-pour-standard` | [1:17 经典四段式 · 柔顺甜感标准版](recipes/methods/ratio-1-17-four-pour-standard.yaml) | omni | 15g · 1:17 · 255mL | 4段 | 55 / 80RPM | 更少搅动、口感更圆润连贯的 1:17 备选 |
| `recipe-1-17-double-bloom-single-main` | [1:17 双闷蒸大水柱三段式](recipes/methods/ratio-1-17-double-bloom-single-main.yaml) | omni | 15g · 1:17 · 255mL | 3段 | 48 / 110RPM | 50+50+155mL，专治极新鲜高排气浅烘豆 |
| `recipe-1-15-five-pour-equal-pulse` | [1:15 等量五段式 · 饱满均质甜感版](recipes/methods/ratio-1-15-five-pour-equal-pulse.yaml) | omni | 15g · 1:15 · 225mL | 5段 | 64 / 120RPM | 5×45mL 均匀脉冲，比 1:17 更浓郁饱满 |
| `recipe-four-six-sweet-5pour` | [4:6 改良法 · 甜感优先五段式](recipes/methods/four-six-sweet-5pour.yaml) | omni | 15g · 1:15 · 225mL | 5段 | 58 / 80RPM | 前 40% 采用 35+55mL 偏甜配比 |
| `recipe-four-six-bright-5pour` | [4:6 改良法 · 酸质明亮五段式](recipes/methods/four-six-bright-5pour.yaml) | omni | 15g · 1:15 · 225mL | 5段 | 58 / 90RPM | 前 40% 采用 55+35mL 突出活泼果酸 |
| `recipe-samo-bloom-low-temp-aroma` | [低温闷蒸 Samo Bloom · 锁香四段式](recipes/methods/samo-bloom-low-temp-aroma.yaml) | omni | 15g · 1:16 · 240mL | 4段 | 54 / 100RPM | 65°C 低温闷蒸 + 92°C 主萃，发挥即时变温锁香优势 |
| `recipe-osmotic-flow-dark-sweet` | [渗透流 Osmotic Flow · 深烘焦糖三段式](recipes/methods/osmotic-flow-dark-sweet.yaml) | omni | 16g · 1:14 · 224mL | 3段 | 68 / 60RPM | 全程中心注水 + 85→83°C，零焦苦日式深烘 |
| `recipe-fast-two-pour-sweet-1-14` | [1:14 快速二段式 · 浓郁顺滑日常版](recipes/methods/fast-two-pour-sweet-1-14.yaml) | omni | 15g · 1:14 · 210mL | 2段 | 56 / 90RPM | 约 2 分钟极速出杯，浓郁顺滑低苦涩 |
| `recipe-nordic-ultra-light-1-18-six-pour` | [1:18 北欧极浅烘 · 高萃六段花茶式](recipes/methods/nordic-ultra-light-1-18-six-pour.yaml) | omni | 15g · 1:18 · 270mL | 6段 | 52 / 120RPM | 专攻极浅烘高硬豆，6×45mL 高温高萃 |

---

## 二、产区、品种与处理法专项 (`knowledge/recipes/origins/` — 10 套)

| ID | 方案名称 | 滤杯 | 粉量 / 比例 / 水量 | 段数 | 研磨 / 转速 | 适用豆型 |
|---|---|---|---|---|---|---|
| `recipe-ethiopia-yirgacheffe-floral` | [埃塞耶加雪菲水洗 · 茉莉白桃四段式](recipes/origins/ethiopia-yirgacheffe-floral.yaml) | omni | 15g · 1:16 · 240mL | 4段 | 54 / 100RPM | 浅烘水洗耶加/沃卡/科契尔 |
| `recipe-ethiopia-guji-natural-berry` | [埃塞古吉日晒 · 草莓蓝莓 1:17 五段式](recipes/origins/ethiopia-guji-natural-berry.yaml) | omni | 15g · 1:17 · 255mL | 5段 | 58 / 90RPM | 埃塞古吉/西达摩/花魁日晒 |
| `recipe-kenya-sl28-juicy-berry` | [肯尼亚 SL28 水洗 · 饱满黑加仑酸甜型](recipes/origins/kenya-sl28-juicy-berry.yaml) | omni | 15g · 1:16 · 240mL | 4段 | 53 / 90RPM | 肯尼亚 AA/AB、卢旺达高密度东非水洗 |
| `recipe-panama-geisha-tea-clarity` | [巴拿马水洗瑰夏 · 120 RPM 清澈茶感型](recipes/origins/panama-geisha-tea-clarity.yaml) | omni | 15g · 1:16 · 240mL | 4段 | 55 / 120RPM | 浅/极浅烘水洗瑰夏 |
| `recipe-panama-geisha-natural-1-17-wave` | [巴拿马日晒瑰夏 · 1:17 五段波浪花果型](recipes/origins/panama-geisha-natural-1-17-wave.yaml) | omni | 15g · 1:17 · 255mL | 5段 | 57 / 120RPM | 日晒/蜜处理瑰夏 |
| `recipe-colombia-pink-bourbon-juicy` | [哥伦比亚粉红波旁 · 柑橘焦糖平衡型](recipes/origins/colombia-pink-bourbon-juicy.yaml) | omni | 16g · 1:15 · 240mL | 4段 | 56 / 90RPM | 哥伦比亚水洗/蜜处理粉红波旁 |
| `recipe-colombia-anaerobic-coferment-18g` | [哥伦比亚厌氧 / 碳酸浸渍 · 18g 五段果糖型](recipes/origins/colombia-anaerobic-coferment-18g.yaml) | omni | 18g · 1:15 · 270mL | 5段 | 56 / 120RPM | 碳酸浸渍、热冲击、果味增味发酵豆 |
| `recipe-costa-rica-honey-caramel` | [哥斯达黎加红/黑蜜 · 焦糖坚果四段式](recipes/origins/costa-rica-honey-caramel.yaml) | omni | 15g · 1:15 · 225mL | 4段 | 58 / 80RPM | 红/黑蜜处理中浅烘豆 |
| `recipe-yunnan-specialty-natural-sweet` | [云南精品日晒/厌氧 · 热带果甜干净四段式](recipes/origins/yunnan-specialty-natural-sweet.yaml) | omni | 15g · 1:16 · 240mL | 4段 | 59 / 90RPM | 云南保山/普洱/孟连精品日晒与厌氧 |
| `recipe-indonesia-mandheling-wet-hulled` | [印尼曼特宁湿刨深烘 · 奶油可可低苦三段式](recipes/origins/indonesia-mandheling-wet-hulled.yaml) | omni | 16g · 1:14 · 224mL | 3段 | 67 / 60RPM | 黄金/林东曼特宁与黑巧深烘 |

---

## 三、冰手冲与急冷系列 (`knowledge/recipes/iced/` — 5 套)

| ID | 方案名称 | 滤杯 | 粉量 / 比例 / 热水量 | 段数 | 研磨 / 转速 | 推荐预置冰量 |
|---|---|---|---|---|---|---|
| `recipe-omni-iced-1-12-five-pour` | [Omni 1:12 冰咖啡五段式](recipes/iced/omni-iced-1-12-five-pour.yaml) | omni | 15g · 1:12 · 180mL | 5段 | 50 / 100RPM | 90–110g 冰块（热门五段冰手冲） |
| `recipe-xpod-iced-1-10-five-pour` | [xPod 1:10 冰咖啡五段式](recipes/iced/xpod-iced-1-10-five-pour.yaml) | xpod | 15g · 1:10 · 150mL | 5段 | 48 / 100RPM | 100g 冰块（xPod 热门五段冰萃） |
| `recipe-omni-iced-1-10-bright-three-pour` | [Omni 1:10 冰手冲三段式 · 浅烘花果急冷](recipes/iced/omni-iced-1-10-bright-three-pour.yaml) | omni | 15g · 1:10 · 150mL | 3段 | 48 / 110RPM | 100g 冰块 |
| `recipe-omni-iced-1-9-intense-milk-ready` | [Omni 1:9 高浓冰萃三段式（冰美式/奶咖基底）](recipes/iced/omni-iced-1-9-intense-milk-ready.yaml) | omni | 15g · 1:9 · 135mL | 3段 | 44 / 100RPM | 60–100g 冰（可兑冰牛奶/生椰乳） |
| `recipe-japanese-iced-v60-flash` | [V60 日式急冷冰手冲 · 柑橘清爽型](recipes/iced/japanese-iced-v60-flash.yaml) | other | 16g · 1:10 · 160mL | 3段 | 47 / 100RPM | 100g 冰块 |

---

## 四、特色滤杯与大粉量分享 (`knowledge/recipes/drippers/` — 4 套)

| ID | 方案名称 | 滤杯 | 粉量 / 比例 / 水量 | 段数 | 研磨 / 转速 | 说明 |
|---|---|---|---|---|---|---|
| `recipe-v60-1-17-five-pour-clarity` | [V60 锥形滤杯 · 1:17 五段通透高香式](recipes/drippers/v60-1-17-five-pour-clarity.yaml) | other | 15g · 1:17 · 255mL | 5段 | 51 / 100RPM | 适配 Hario V60 / 折纸锥形滤纸 |
| `recipe-kalita-wave-sweet-four-pour` | [Kalita 蛋糕滤杯 · 柔和圆润甜感四段式](recipes/drippers/kalita-wave-sweet-four-pour.yaml) | other | 15g · 1:16 · 240mL | 4段 | 57 / 80RPM | 适配 Kalita Wave 155/185 平底滤纸 |
| `recipe-share-carafe-two-cups-24g` | [双人分享壶大粉量 · 24g / 384mL 四段式](recipes/drippers/share-carafe-two-cups-24g.yaml) | other | 24g · 1:16 · 384mL | 4段 | 64 / 90RPM | 需 02 号以上第三方大滤杯（水箱安全线内） |
| `recipe-xpod-fast-two-pour-1-14` | [xPod 1:14 快速二段饱满型](recipes/drippers/xpod-fast-two-pour-1-14.yaml) | xpod | 15g · 1:14 · 210mL | 2段 | 55 / 110RPM | 官方 15g xPod 胶囊快速浓甜配方 |

---

## 五、通用起点原型 (`knowledge/archetypes/` — 10 套)

用于按处理法、烘焙度、滤杯与研磨模式快速匹配默认起点的 10 套通用原型：`washed-light-bright`、`natural-fruity-sweet`、`honey-balanced-medium`、`anaerobic-controlled`、`dark-low-bitterness`、`iced-pour-over`、`v60-washed-light`、`decaf-gentle-sweet`、`external-grinder-no-grind`、`xpod-balanced-15g`（运行 `xbar kb archetypes` 查看详情）。
