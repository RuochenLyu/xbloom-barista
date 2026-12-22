# xBloom Studio 咖啡知识库 (`knowledge/`)

简体中文 | [English](en/README.md)

本目录存放随 Git 维护的 **xBloom Studio (J15)** 社区验证硬件事实、萃取方法论、滤杯校准档案，以及经过 CI 四层校验与 `float32` 提交门验证的通用原型与精选冲煮方案。

## 目录结构

```text
knowledge/
├── README.md              # 知识库总览（中文默认）
├── CATALOG.md             # 全量 41 套冲煮方案总览表
├── SCHEMA.md              # 冲煮方案 YAML 数据规范与贡献指南
├── schemas/
│   └── recipe.schema.json # 由 Pydantic 模型自动导出的 JSON Schema（CI 防漂移校验）
├── devices/               # 机型硬件边界与已知固件/协议特性
├── drippers/              # Omni Dripper 2、xPod 与第三方滤杯（V60/Origami/Kalita）参数档案
├── extraction/            # CoT 萃取框架、48mm 锥刀研磨与转速指南、感官微调矩阵
├── archetypes/            # 10 套通用起点原型配方（按处理法、烘焙度、滤杯与冷热分类）
├── recipes/               # 31 套精选冲煮方案（按 methods / origins / iced / drippers 组织）
└── en/                    # 英文镜像文档（`xbar kb show --lang en` 自动读取）
```

## 常用检索命令

```bash
# 查看全部知识条目（默认中文）
xbar kb list

# 查看通用原型与按条件筛选精选冲煮方案
xbar kb archetypes
xbar kb recipes --ratio 17 --pours 5
xbar kb recipes --group iced

# 中英文关键词均可检索（如 "水洗" / "washed" / "4:6" / "瑰夏"）
xbar kb search "水洗 浅烘"
xbar kb show extraction/cot-framework
xbar kb show extraction/cot-framework --lang en
```

> **个人数据分离原则**：你个人的豆子档案、冲煮记录、遥测日志与品鉴反馈**绝不**存放在本目录，而是保存在仓库外的 `XBAR_HOME`（默认 `~/.xbloom-barista`）。
