# 受限合成视频探测 —— 执行计划与授权申请

**状态**：⏸ **等待明确授权**（尚未发送任何请求）
**提出时间**：2026-11-30
**对应任务**：TSB-372-R2-GATE-02-B 的真实验证环节

---

## 1. 申请做什么

在 PAI-EAS 部署完成 GATE-02-A 的 **S1**（`--limit-mm-per-prompt video=1`）后，
运行一次**合成视频**多轮能力探测，判断该部署是否真正具备原生视频时序理解能力。

> 若 S1 尚未执行，本探测仍可运行，但按诊断结论会重新得到 `UNVERIFIED`（限额仍为 0）。
> 因此**建议在 S1 之后执行**，否则会白白消耗配额。

---

## 2. 数据范围（关键：不涉及任何用户素材）

| 项 | 内容 |
| --- | --- |
| 输入 | **本地合成的测试图样**：320×240、10fps、3s、纯色分三段 + 一个移动方块 |
| 用户原片 | **零**（`real_travel_clips_sent = 0`） |
| 拍摄素材、静帧、代理 | **零** |
| 去向 | 仅发送到 `.env` 中配置的自有 PAI-EAS 端点 |
| 单个请求体 | 约 6–8 KB（3s 合成片 base64 后） |

合成图样不含人脸、车牌、地理位置或任何可识别信息。

---

## 3. 调用次数与费用

### 3.1 次数

| 项 | 次数 |
| --- | --- |
| 视频多轮（3 轮，每轮随机隐藏顺序） | 3 |
| 纯文字对照（无视频） | 1 |
| 静帧对照（单帧 JPEG） | 1 |
| **合计** | **5** |

### 3.2 预算约束（**当前会直接失败**）

```
capability_probe  channel cap = 2   ← 默认
本次需要          = 5
```

**默认配额不足**。执行前必须在**仓库外**的账本上新增一次显式授权（`grant`），例如：

```python
ModelCallLedger(ledger_path).grant(
    "gate02-synthetic-probe-2026",
    note="用户授权：S1 后一次合成视频多轮探测，合计 5 次调用，不含用户素材",
    caps={"capability_probe": 5},
)
```

账本位于仓库外，不会提交；历史账本**不会被删除或截断**。新增 grant 会留下
`grant_id` 与说明，可追溯。

### 3.3 费用

| 项 | 估计 |
| --- | --- |
| Token 费用 | 用户自述自部署**无按 Token 计费** |
| 实例/GPU | 本次**不扩容、不改实例、不重启服务**；仅产生推理负载 |
| 出向流量 | 约 5 × 8 KB ≈ **40 KB** |

---

## 4. 执行命令（经授权后）

```powershell
cd backend
# TRAVELSB_MODEL_MODE 必须为 on；凭据只从 .env 读取，不写入命令
.\.venv\Scripts\python.exe tools\probe_video_capability.py `
    --execute --i-authorize-real-upload `
    --rounds 3 `
    --ledger <仓库外账本路径> `
    --json  ..\docs\validation\tsb372-r2-gate-02\PROBE_REAL_SYNTHETIC.json `
    --markdown ..\docs\validation\tsb372-r2-gate-02\PROBE_REAL_SYNTHETIC.md `
    --compare-json ..\docs\validation\tsb372-r2\NATIVE_VIDEO_PROBE.json `
    --redact
```

工具会先打印 `ABOUT TO SEND: <字节数> bytes ... to <host>` 再发送。

---

## 5. 会得到什么、不会得到什么

| 可能结果 | 含义 |
| --- | --- |
| `TEMPORAL_UNDERSTANDING_VERIFIED` | 3 轮随机顺序全对 + 两类对照未答对 → 可进入真实素材对比准备 |
| `REQUEST_ACCEPTED` | 视频被接受但未证明理解时序 → **仍不得**用于成片判断 |
| `VIDEO_UNSUPPORTED` | 端点明确拒收视频 → 回到模型选型讨论 |
| `UNVERIFIED` | 限额仍为 0、端点故障或轮次未全过 → 保留原状，不升级 |

**本探测只证明"合成片上的时序理解"，不等于真实旅行素材的剪辑质量。**
后者属 GATE-02-D，需另行授权并做脱敏预审。

---

## 6. 风险与回滚

| 风险 | 处置 |
| --- | --- |
| 限额未改，5 次额度白耗 | 建议 S1 完成后再跑；也可先用 1 次确认不再 400 |
| 端点不稳定导致中途失败 | 每轮独立记录，失败即标 `UNVERIFIED`，不做重试掩盖 |
| 意外发送用户素材 | 工具拒绝 `--clip` 指向工程工作区；本计划不传 `--clip`，只用合成片 |
| 端点信息泄漏 | `--redact` 同时清洗文件与控制台 |

**回滚**：无生产变更需要回滚；探测只读不写，能力记录仅在加 `--record-capability`
时才落本地库，本计划**不加**该参数。

---

## 7. 需要你确认的三件事

1. ✅/❌ **是否授权**执行上述 5 次合成视频调用？
2. ✅/❌ S1（服务端 video 限额）**是否已经/将要**执行？（若未执行，建议暂缓）
3. ✅/❌ 是否同意在仓库外账本上新增 `capability_probe: 5` 的 grant？

在你答复前，我不会发送任何请求。
