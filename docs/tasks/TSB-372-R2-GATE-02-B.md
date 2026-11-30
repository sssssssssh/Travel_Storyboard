# TSB-372-R2-GATE-02-B：原生视频多轮验证工具完善

**基线**：`main@80f6133bae2449891e16c596076bfd498d7f8632`
**工具**：[`backend/tools/probe_video_capability.py`](../../../backend/tools/probe_video_capability.py)
**性质**：工具完善 + 离线测试。本任务**未**发起任何真实模型调用。

---

## 1. 任务书要求的四态 —— 现已真正区分

任务书要求区分以下四个状态，且**不得混为一谈**：

| 状态 | 含义 | 判定条件（代码中唯一来源） |
| --- | --- | --- |
| `REQUEST_ACCEPTED` | 端点接受了请求，但未证明理解时间结构 | 单次观测 HTTP 2xx，无时序信号 |
| `TEMPORAL_UNDERSTANDING_VERIFIED` | 多轮随机顺序全部通过，且两类负对照均未通过 | `evidence_supports_verification()` 全部条件成立 |
| `VIDEO_UNSUPPORTED` | 在文字对照健康的前提下，端点明确拒收视频（**不是**限额 0） | 400/415/422 + 对照 200 + 报错非"限额"类 |
| `UNVERIFIED` | 其余全部：未执行、部分通过、端点故障、限额为 0 | 兜底 |

### 1.1 修复前的问题（实测复现）

三处缺陷，均已先写测试复现、再修绿：

| # | 问题 | 修复前表现 | 后果 |
| --- | --- | --- | --- |
| F1 | 没有四态概念 | 只有 `capabilities.state` 三态 | HTTP 200 与"真正理解"在报告里无法区分 |
| F2 | 账本虚报尝试次数 | `rounds + 3` = **6**，实际只发 **5** | 预算够的跑被拒；报告写了一个用不到的数字 |
| F3 | 电池未接入报告 | `build_report()` 调用点**没传** `evidence` | 四态状态在生产路径上**永远不可达**（TSB-253 同类缺陷） |
| F4 | `--redact` 只清洗文件 | 控制台仍打印完整端点（含实例 ID） | 终端、工单、CI 日志泄漏端点 |

**F3 是本次最关键的发现**：单元测试可以全部通过，而生产调用点根本没接线。因此除单元测试外另加接线测试，并做了反向验证。

---

## 2. 交付内容

### 2.1 四态分类

```python
REQUEST_ACCEPTED = "REQUEST_ACCEPTED"
TEMPORAL_UNDERSTANDING_VERIFIED = "TEMPORAL_UNDERSTANDING_VERIFIED"
VIDEO_UNSUPPORTED = "VIDEO_UNSUPPORTED"
UNVERIFIED = "UNVERIFIED"
PROBE_STATUSES = frozenset({...})       # 封闭集合，新状态必须显式添加
```

`classify_battery(evidence, outcome=...)` 给出唯一判定；优先级见函数文档。

### 2.2 严格验证条件

`evidence_supports_verification()` 要求**全部**成立：

- ≥3 轮，且**每一轮**都通过；
- 各轮使用**不同排列**（三轮回合相同顺序 = 一轮重复，猜也能过）；
- 纯文字对照**已执行**且**未**答对；
- 静帧对照若执行则**未**答对。

### 2.3 逐轮证据保留

- **本地**记录（`ProbeEvidence.to_dict()`）保留每轮的隐藏顺序，供人工复核；
- **提交**记录（`public_summary()`）**不含**顺序，避免把答案写进证据文件。

### 2.4 前后对照

```powershell
python tools/probe_video_capability.py --compare-json before.json --json after.json --markdown after.md
```

对比 `probe_status / state / http_status / control_http_status / protocol / model_id`。
**换模型或换协议会被标记为 `comparable: false`**，防止把两次不同的实验当成一次改进。

### 2.5 报告输出

- 机器可读：`--json`（新增顶层 `probe_status` 与四态图例）
- 人工可读：`--markdown`（新增）
- 控制台单独打印 `probe status`，与 `state` 分行显示

### 2.6 脱敏覆盖控制台（F4 的修复）

`--redact` 的用途是**采集可提交的证据**，而终端同样是被复制的证据来源。
修复后，控制台的 `endpoint` 与 `risks` 均使用脱敏后的内容；不加 `--redact` 时行为不变。

### 2.7 超时/限流/异常分类（沿用并核对既有行为）
| 情况 | 错误码 / 处理 |
| --- | --- |
| 超时 | `MODEL_TIMEOUT` |
| 网络异常 | `MODEL_NETWORK_ERROR` |
| 限流 429 | 归入 `UNVERIFIED`，提示稍后重试 |
| 预算耗尽 | `BUDGET_EXHAUSTED` |
| 预算守卫拦截 | `BUDGET_GUARD_BLOCKED` |
| 5xx | `UNVERIFIED`（绝不判为不支持） |

---

## 3. 验收矩阵

| 任务书验收标准 | 如何被测试守护 |
| --- | --- |
| 不能因 HTTP 200 判定通过 | `test_http_200_without_temporal_content_is_accepted_not_verified` |
| 不能因一次正确回答判定时序理解 | `test_one_correct_round_is_never_verification` |
| 不能把普通请求错误标为不支持视频 | `test_a_limit_zero_rejection_is_not_video_unsupported`、`test_an_outage_is_unverified_not_unsupported` |
| 未完成测试保留 UNVERIFIED | `test_partial_rounds_are_unverified_not_verified`、`test_a_never_run_control_cannot_be_treated_as_passing` |
| 多轮测试保留逐轮证据 | `test_every_round_keeps_its_own_record` |

共 27 条测试，全部离线，不触网。

---

## 4. 反向验证（证明测试不是空断言）

按 AGENTS.md 3.2，逐条临时删掉实现、确认测试**失败**，再恢复：

| 反向验证 | 临时改动 | 结果 |
| --- | --- | --- |
| 去掉电池接线 | `evidence=evidence` → `evidence=None` | ❌ `test_main_passes_the_battery_into_the_report` 失败 ✅ |
| 允许部分轮次通过 | `if any(not r.passed …)` → `if False` | ❌ 2 条测试失败 ✅ |
| 诊断把限额判为模型不支持 | 改 verdict | ❌ 2 条测试失败 ✅ |
| 诊断擅自授予能力 | `state` → `verified_native_video` | ❌ 1 条测试失败 ✅ |
| 关闭脱敏 | `scrub()` 跳过 | ❌ 2 条测试失败 ✅ |
| 首次尝试（只禁 URL 规则） | 禁用单条正则 | ✅ 仍全绿 — **说明该测试当时是空断言**，已重写 |

> 最后一行是重要发现：最初的脱敏测试断言在**未脱敏**的 report 上，从未调用 `redact_report`，属于空断言。已改为驱动真正的脱敏路径，并新增 CLI 接线测试。

---

## 5. 范围声明

**做了**：四态分类、尝试次数修正、接线修复与接线测试、逐轮证据、前后对照、Markdown 报告、27 条测试。

**没做**：

- ❌ 未发起真实模型调用（任务书：授权前只允许离线测试）
- ❌ 未改动 `video_capabilities.py` 的三态能力模型（四态是**报告层**，能力状态仍是权威来源）
- ❌ 未改动历史探测证据

**未完成**：

- `PROBE_TOOL_PASS` 的**工具部分**已完成并通过离线测试
- 真实多轮探测（部署调整后 5 次调用）— **BLOCKED**，等 GATE-02-A 的 S1 授权
- 真实视频时序理解结论 — **UNVERIFIED**（工具就绪，证据未产生）
