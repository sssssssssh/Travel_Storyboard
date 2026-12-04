# PAI-EAS 原生视频部署诊断（GATE-02-A）

- 诊断状态：`DEPLOYMENT_DIAGNOSIS_CAUSE_IDENTIFIED`
- 主要阻塞原因：`server_video_quota`
- 能力状态：`unverified`（诊断不授予视频能力）
- 模型：`GLM-5.3-Flash`

## 1. 观察依据

| 项 | 值 |
| --- | --- |
| 是否发起视频请求 | True |
| 视频请求状态 | 400 |
| 纯文字对照状态 | 200 |
| 时序信号 | False |
| 错误码 | `(none)` |

## 2. 八类成因判定

| 成因 | 判定 | remedy_class | 依据 |
| --- | --- | --- | --- |
| `server_video_quota` | ✅ CONFIRMED | `server_side_serving_flag` | server body states at most 0 video(s) per prompt (parameter=video, --limit-mm-per-prompt) while the text control succeeded |
| `model_lacks_video` | ❌ RULED_OUT | `none` | the server recognises the video content part and refuses only on a configurable per-prompt count; this is a serving limit, not a model gap |
| `api_protocol` | ❌ RULED_OUT | `none` | the video content part was parsed (acceptance or a limit message about that same part), so the shape is understood |
| `request_format` | ❌ RULED_OUT | `none` | the rejection is already explained by another cause; a field problem would not change the remedy |
| `codec_container` | ❌ RULED_OUT | `none` | no codec complaint was raised for the sent MP4 |
| `payload_too_large` | ❌ RULED_OUT | `none` | the server read the body and answered on its content, not its size |
| `frame_sampling` | — NOT_APPLICABLE | `none` | sampling limits can only be observed once a video request succeeds |
| `auth_or_routing` | ❌ RULED_OUT | `none` | the endpoint answered the probe, so auth and routing worked |

## 3. 配置核验清单

| 配置项 | 观测值 | 状态 | 来源 |
| --- | --- | --- | --- |
| 每 prompt 允许的视频数（--limit-mm-per-prompt video=N） | `0` | OBSERVED | server rejection body |
| 服务栈是否识别 video_url content part | `True` | OBSERVED | the server answered about the video part rather than the part type |
| 服务端抽帧 fps / 帧数上限 | `unknown` | UNKNOWN | 服务器从不披露；不得由成功调用推断 |
| 请求体字节上限 | `unknown` | UNKNOWN | 未做边界压测 |
| 视频时长上限 | `unknown` | UNKNOWN | 未做边界压测 |
| 接受的容器/编码 | `unknown` | UNKNOWN | 只验证过 MP4/H.264 被读取到，未验证其他编码 |

## 4. 整改建议

**S1.** 在 EAS 服务配置中添加或修改多模态限额参数 --limit-mm-per-prompt video=1（保留 image 的既有上限）（需授权改动生产部署）
   - 负责人：PAI-EAS 管理员
   - 前置检查：确认模型的 vLLM 版本支持 video content part
   - 前置检查：记录当前完整启动参数，作为回滚基线
   - 前置检查：确认 image 限额未被覆盖

**S2.** 同一协议、同一模型 ID 复跑合成多轮探测（3 轮随机顺序 + 纯文字/静帧对照）
   - 负责人：验收机
   - 前置检查：预算账本剩余额度足够 5 次调用

**S3.** 只有在 S2 得到 verified_native_video 后，才讨论是否进入真实素材对比
   - 负责人：验收负责人
   - 前置检查：真人脱敏与逐片授权已就绪

### 回滚方案

- 还原：恢复 S1 前的启动参数（video 限额回到原值，通常为 0）
- 验证：回滚后复跑纯文字对照应为 200，视频请求应重新返回同样的限额错误

## 5. 未证明事项

- 本次诊断只判断阻塞原因，不证明视频能被理解；能力状态保持 unverified
- 服务端抽帧 fps/帧数上限未披露，保持 unknown
- 未做边界压测，max_bytes / max_duration_sec 仍为 unknown
- 诊断结论只覆盖该端点该模型该协议，不推断其他部署
