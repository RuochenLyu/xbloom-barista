# `xbar` CLI 契约参考 (`cli-contract.md`)

Agent 调用 `xbar` 时务必传入 `--json`，标准输出会返回唯一的 JSON 信封：

```json
{
  "schema_version": "1.0",
  "ok": true,
  "command": "brew.load",
  "request_id": "req_a1b2c3d4",
  "transport": "ble",
  "simulated": false,
  "data": {},
  "warnings": [],
  "errors": []
}
```

## 常用语言参数
- 默认简体中文（`zh`）；若用户使用英文，可传入 `--lang en` 或设置 `XBAR_LANG=en`。
- JSON 键名、枚举与错误码在所有语言下保持英文稳定契约。

## 关键退出码（Exit Codes）
- `0`：成功
- `2`：校验或 Schema 错误（阅读 `errors[].hint` 修正）
- `3`：安全策略拦截（例如禁令操作码或缺少三槽预设确认哈希）
- `4`：设备不可用 / 蓝牙权限未开 / 互斥锁被占用（提醒用户关闭手机端官方 App）
- `5`：设备拒绝执行 / 非 Pro 模式 / 研磨度回读不一致（`E_GRIND_NOT_COMMITTED`）
- `6`：超时或蓝牙链路断开

## Stdin 管道直传模式
传入 `-` 即可直接通过 stdin 校验或加载 YAML，无需创建临时文件：
```bash
xbar recipe validate - --json < candidate.yaml
xbar brew load - --transport ble --json < candidate.yaml
```
