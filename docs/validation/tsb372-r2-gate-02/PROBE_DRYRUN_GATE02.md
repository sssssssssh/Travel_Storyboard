# 原生视频能力探测报告（GATE-02-B）

- 四态状态：`UNVERIFIED`
- 含义：其余情况：未执行、部分通过、端点故障或限额为 0
- capability state：`unverified`
- 模式：`dry_run`
- 模型：`GLM-5.3-Flash`
- 协议：`video_url_data_uri`
- 输入：synthetic_testsrc，0 字节

## 1. 单次观测

| 项 | 值 |
| --- | --- |
| 视频请求状态 | None |
| 纯文字对照状态 | None |
| 时序信号 | False |
| 错误码 | `(none)` |
| 延迟(ms) | 0 |

## 2. 多轮证据（逐轮保留）

本次未执行多轮电池（dry-run 或单次探测），故无逐轮证据。

## 5. 未证明事项

- 不得由本报告推断其他模型/部署的视频能力
- 服务端抽帧 fps/上限未确认时保持 <redacted>false
- 未做边界压测，故 max_bytes / max_duration_sec 保持 unknown
