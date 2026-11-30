# TSB-372-R2-GATE-02-A：PAI-EAS 部署能力诊断

**基线**：`main@80f6133bae2449891e16c596076bfd498d7f8632`
**性质**：只读诊断。本任务**未**修改任何生产部署、**未**发送任何真实模型的视频请求、**未**消耗模型调用额度。

---

## 1. 结论（先说结果）

| 项 | 结论 |
| --- | --- |
| 诊断状态 | `DEPLOYMENT_DIAGNOSIS_CAUSE_IDENTIFIED` |
| 主要阻塞原因 | `server_video_quota`：服务端每 prompt 允许的视频数为 **0** |
| 模型是否不支持视频 | **否**（`RULED_OUT`）：服务端**识别** `video_url` content part，只在配额上拒绝 |
| 能力状态 | `unverified`（诊断不授予视频能力） |
| 所需整改 | **服务端启动参数**变更，不是客户端改动、也不是换模型 |

一句话：**这不是"模型不支持视频"，而是这个部署的多模态限额把视频数设成了 0。**

---

## 2. 证据依据

诊断完全由已归档的现场回执推导，不依赖任何猜测：

- 现场记录：[`docs/validation/tsb372-r2/NATIVE_VIDEO_PROBE.json`](../tsb372-r2/NATIVE_VIDEO_PROBE.json)（TASK `TSB-372-R2`，SHA-256 `e8ca2cd790fc047a…`，见 `BASELINE_EVIDENCE_HASHES.json`）
- 机器可读诊断：[`DEPLOYMENT_DIAGNOSIS.json`](DEPLOYMENT_DIAGNOSIS.json)
- 人工可读诊断：[`DEPLOYMENT_DIAGNOSIS.md`](DEPLOYMENT_DIAGNOSIS.md)

原始观测：

| 项 | 值 |
| --- | --- |
| 视频请求 | HTTP **400** |
| 纯文字对照 | HTTP **200**（端点健康，排除"端点故障"） |
| 时序信号 | `false` |
| 服务端回执 | `At most 0 video(s) may be provided in one prompt. Set --limit-mm-per-prompt to increase this limit. (parameter=video)` |

**关键推理**：视频 400 而文字 200，说明端点在正常工作，并且**解析**了视频 content part——否则报错应是"未知 content part 类型"，而不是"视频数量超限"。因此问题收敛到一个可配置的**计数上限**。

---

## 3. 八类成因逐项判定

| # | 成因 | 判定 | 依据 |
| --- | --- | --- | --- |
| 1 | 服务端视频额度配置 | ✅ **CONFIRMED** | 回执明确 `at most 0 video(s)` + `parameter=video` |
| 2 | 模型本身不支持视频 | ❌ RULED_OUT | 服务端识别该 content part，仅在计数上拒绝 |
| 3 | API 协议不兼容 | ❌ RULED_OUT | `video_url` part 被解析（报错针对该 part 而非 part 类型） |
| 4 | 请求格式不符合要求 | ❌ RULED_OUT | 请求已解析到字段级 |
| 5 | 视频编码/容器不兼容 | ❌ RULED_OUT | 未出现 codec/媒体类型投诉 |
| 6 | 请求体过大 | ❌ RULED_OUT | 无 413；服务端按内容而非大小作答 |
| 7 | 服务端抽帧/时间采样限制 | — NOT_APPLICABLE | 视频请求尚未被接受，采样上限无从观测 |
| 8 | 鉴权/网络/路由异常 | ❌ RULED_OUT | 端点应答了探测；文字对照 200 |

> 判定规则写死在 [`backend/tools/diagnose_video_deployment.py`](../../../backend/tools/diagnose_video_deployment.py)，由 17 条测试守护，可重复复算。

---

## 4. PAI-EAS 配置核验清单

给管理员逐项核对用。"观测值"只写探测**真正看到**的，未测的保持 `unknown`。

| 配置项 | 观测值 | 状态 | 来源 |
| --- | --- | --- | --- |
| `--limit-mm-per-prompt` 的 video 数 | **0** | OBSERVED | 服务端拒绝体 |
| 服务栈是否识别 `video_url` | **是** | OBSERVED | 服务端针对该 part 作答 |
| 抽帧 fps / 帧数上限 | unknown | UNKNOWN | 服务端从不披露；**不得**由成功调用推断 |
| 请求体字节上限 | unknown | UNKNOWN | 未做边界压测 |
| 视频时长上限 | unknown | UNKNOWN | 未做边界压测 |
| 接受的容器/编码 | unknown | UNKNOWN | 仅确认 MP4 被读到，未验证其他编码 |

### 4.1 `--limit-mm-per-prompt video=1` 的适用条件

该参数属于 **vLLM 的多模态限额开关**，适用前提是：

1. 后端是 vLLM（或兼容其参数名的服务栈）——本回执的报错文案即 vLLM 的原文，**成立**；
2. 模型与推理栈**具备**视频编码器能力——报错只谈计数，说明 part 已被路由到多模态处理路径，**成立**；
3. 改的是**服务启动参数**（环境变量或启动脚本），影响整个部署，**需要变更流程**。

**不适用**的情形：若报错变成"未知 content part 类型"，则改限额无效，应改协议（成因 3）。

---

## 5. 视频输入协议与请求体构造

| 项 | 当前实现 |
| --- | --- |
| 协议 | `video_url_data_uri`（注册于 `video_capabilities.py`） |
| 形态 | `{"type":"video_url","video_url":{"url":"data:video/mp4;base64,..."}}` |
| 是否让服务端拉取 URL | 否（`fetches_remote=False`），规避 SSRF |
| MIME 白名单 | `video/mp4` |
| 合成片规格 | 320×240、10fps、3s、无音轨、H.264、`+faststart` |
| 请求体规模 | 合成探测片约 6,030 字节（含 base64 膨胀） |

请求体本身**没有**被服务端拒绝，因此协议层不是阻塞点。

---

## 6. FFmpeg / 媒体约束检查

| 约束 | 现状 | 结论 |
| --- | --- | --- |
| 编码 | H.264（`libx264`, `yuv420p`） | 兼容性最好，无需调整 |
| 帧率 | 10fps | 探测用足够；真实对比建议 24–30fps |
| 时长 | 3s | 探测用；真实镜头 3–8s |
| 音频 | 无音轨 | 与"静音派生"产品策略一致 |
| 文件大小 | 本地护栏 12MB | 未触发 413 |
| 服务端抽帧 | **未披露** | 保持 `temporal_sampling_disclosed=false` |

---

## 7. 部署整改建议（**未执行**）

> 生产变更必须另行走变更流程并获得明确授权。本工具**不会**执行任何步骤，代码中 `production_change_authorized` 恒为 `false`。

| 步骤 | 动作 | 负责人 | 改生产？ |
| --- | --- | --- | --- |
| S1 | 在服务启动参数中加入/修改 `--limit-mm-per-prompt video=1`，**保留** image 的原有限额 | PAI-EAS 管理员 | **是（需授权）** |
| S2 | 同协议、同模型 ID 复跑合成多轮探测（3 轮 + 纯文字/静帧对照，共 5 次调用） | 验收机 | 否 |
| S3 | 仅当 S2 得到 `TEMPORAL_UNDERSTANDING_VERIFIED` 后，再讨论真实素材三路对比 | 验收负责人 | 否 |

S1 前置检查：

1. 确认 vLLM 版本支持 `video` content part；
2. **完整记录当前启动参数**作为回滚基线；
3. 确认 image 的既有上限未被 `--limit-mm-per-prompt` 覆盖丢失；
4. 确认改动只作用于该测试部署，不影响其他服务。

### 7.1 回滚方案

| 项 | 内容 |
| --- | --- |
| 还原 | 恢复 S1 前的启动参数（video 限额回到原值，即 0） |
| 验证 | 纯文字对照应仍为 200；视频请求应重新返回同样的限额错误 |
| 影响面 | 仅该部署；能力记录存于仓库外本地库，回滚后需复跑探测更新 |

---

## 8. 范围声明与未完成项

**本任务做了**：只读诊断工具、八类成因判定、配置核验清单、整改与回滚方案、17 条守护测试。

**本任务没有做**：

- ❌ 未修改生产 PAI-EAS 配置
- ❌ 未发送任何视频请求
- ❌ 未消耗模型调用额度（调用账本未变）
- ❌ 未改动任何历史验收证据（14 份 SHA-256 全部一致）

**仍未完成**：

- `PAI_EAS_NATIVE_VIDEO_PASS` — **BLOCKED**，等 S1 授权与执行
- 抽帧 fps/上限、字节上限、时长上限 — **UNVERIFIED**，需在视频被接受后专门压测
- 真实素材下的视频理解质量 — **PENDING**，依赖 GATE-02-D
