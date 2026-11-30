# TSB-372-R2-GATE-02 验收证据（A + B）

基线 `main@80f6133bae2449891e16c596076bfd498d7f8632`。

| 文件 | 内容 | 生成方式 |
| --- | --- | --- |
| [BASELINE_EVIDENCE_HASHES.json](BASELINE_EVIDENCE_HASHES.json) | 14 份历史 R2 证据的 SHA-256 基线 | 本轮开工时快照 |
| [DEPLOYMENT_DIAGNOSIS.json](DEPLOYMENT_DIAGNOSIS.json) | GATE-02-A 机器可读诊断 | `diagnose_video_deployment.py --redact` |
| [DEPLOYMENT_DIAGNOSIS.md](DEPLOYMENT_DIAGNOSIS.md) | GATE-02-A 人工可读诊断 | 同上（`--markdown`） |
| [PROBE_DRYRUN_GATE02.json](PROBE_DRYRUN_GATE02.json) | GATE-02-B 探测工具 dry-run（四态报告结构） | `probe_video_capability.py --redact` |
| [PROBE_DRYRUN_GATE02.md](PROBE_DRYRUN_GATE02.md) | 同上，人工可读 | 同上（`--markdown`） |

---

## 1. 本目录**没有**什么（重要）

这两份报告是**离线产物**：

- **没有**发起任何真实模型调用，`real_travel_clips_sent = 0`；
- **没有**消耗模型额度，调用账本未变；
- probe 报告的 `probe_status` 为 `UNVERIFIED`、`mode` 为 `dry_run`，这是**正确**的：
  未执行就没有证据，绝不能写成 `TEMPORAL_UNDERSTANDING_VERIFIED`。

因此本目录**不构成** `PAI_EAS_NATIVE_VIDEO_PASS`。该项仍为 **BLOCKED**，等待 GATE-02-A
的 S1（服务端 `--limit-mm-per-prompt video=1`）获得授权并执行后，再跑真实多轮探测。

---

## 2. 历史证据完整性核验

开工时对 14 份历史 R2 证据取 SHA-256 并归档。收尾时逐份复算：

```
checked: 14
RESULT: historical evidence intact (all SHA-256 match)
```

`git status --porcelain docs/validation/tsb372*` 亦为空——历史目录**零改动**。

---

## 3. 脱敏终检

四份报告逐份扫描真实端点特征串（host 后缀与实例 ID）：

| 文件 | 端点泄漏 | 实例 ID 泄漏 |
| --- | --- | --- |
| DEPLOYMENT_DIAGNOSIS.json | 否 | 否 |
| DEPLOYMENT_DIAGNOSIS.md | 否 | 否 |
| PROBE_DRYRUN_GATE02.json | 否 | 否 |
| PROBE_DRYRUN_GATE02.md | 否 | 否 |

> 过程中发现并修复了一个真实缺陷：`--redact` 原先只清洗写入文件的内容，
> **控制台仍打印完整端点**。已修复为控制台同样使用脱敏后的 plan，并有测试守护
> （`test_redacted_console_does_not_echo_the_endpoint`，修复前实测失败）。
