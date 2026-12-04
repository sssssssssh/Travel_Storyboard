# TSB-372-R2-GATE-02-REVIEW-01 独立代码审阅与整改

**审阅基线**：`605d84d2ac87885efd7843bfec34449169b0756d`
**原始基线**：`80f6133bae2449891e16c596076bfd498d7f8632`
**最终提交**：`58cd8fb9a9048bb0d4c1df8be8f9dae0230a8158`

本轮**未**开发 GATE-02-D，**未**发起真实模型调用，**未**修改生产 PAI-EAS 配置，
**未**上传任何真实视频。

---

## 1. 状态总表

| 判定项 | 状态 | 依据 |
| --- | --- | --- |
| `REVIEW_A_PASS` | **PASS** | 5 项缺陷复现并修复，16 条新测试，反向验证有效 |
| `REVIEW_B_PASS` | **PASS** | 2 项判定不一致复现并修复，双路径一致性表固定 |
| `REVIEW_C_PASS` | **PASS** | 2 项缺陷（并发覆盖、导出缺评分）复现并修复 |
| `CROSS_MODULE_PASS` | **PASS** | 12 条契约测试固定三套词表映射 |
| `HISTORICAL_DATA_PASS` | **PASS** | 14/14 证据哈希一致；5 个 A/B 会话仍为 v1、原样未动 |
| `BACKEND_TEST_PASS` | **PASS** | 2485 collected / 2479 passed / 6 skipped / 0 failed |
| `FRONTEND_TEST_PASS` | **PASS** | 193 passed / 19 files；typecheck、lint、build 均通过 |
| `CI_PASS` | **PASS** | 最终 SHA [run 47275262162](https://github.com/sssssssssh/Travel_Storyboard/actions/runs/47275262162) 7/7 success |
| `GIT_CLEAN` | **PASS** | 工作区无未提交改动（见 §10） |
| **Docker 集成测试** | **NOT_APPLICABLE** | 本机无 Docker（见 §11） |

> 局部 NOT_APPLICABLE 不掩盖：Docker 一项无法执行，原因与替代验证写在 §11。

---

## 2. 审阅方法

不采信既有验收报告，直接从代码与实际行为出发：

1. 对每个可疑分支构造**最小观测输入**，直接调用被测函数打印真实输出；
2. 确认缺陷后先写测试并运行，**确认失败**；
3. 再改代码转绿；
4. 每次修复后做**反向验证**：临时删掉修复，确认测试失败，再恢复。

三项任务各有一条独立提交，提交信息含缺陷复现方式与验证方式。

---

## 3. A 阶段：部署诊断

### 3.1 缺陷

| # | 缺陷 | 位置 | 复现的观测输入 | 后果 |
| --- | --- | --- | --- | --- |
| A-1 | 未跑文字对照仍 CONFIRMED 限额 | `_classify` 第 1 类分支 | `control_http_status=None` + 限额 0 报文 | 端点健康未被证明，网关缓存同一个错误也会被读成"配额为 0" |
| A-2 | 一次观测同时确认两个互斥成因 | 第 4 类 `request_format` | `"This model does not support video input (parameter=video)"` | 同时 CONFIRMED `model_lacks_video` 与 `request_format`，两个处方互相矛盾 |
| A-3 | 关键词命中即判编码问题 | 第 5 类 `codec_container` | `"internal codec service timeout"` | 基础设施故障被开成转码处方 |
| A-4 | 带 UTF-8 BOM 的观测文件被拒 | `load_observation` | 记事本保存的 JSON | Windows 上常规文件被当成格式错误 |

### 3.2 修复

- **A-1**：区分"对照未运行"与"对照失败"，两者都让配额结论停在 `UNVERIFIED`；
- **A-2**：先判定其他能力成因，已确认时 `request_format` 只能 `RULED_OUT`；
  新增 `_names_format_rejection()` 做整句匹配，不再只看 `parameter=`；
- **A-3**：改为短语表 `_CODEC_REJECTION_PHRASES` 整句匹配；HTTP 415 仍确认；
- **A-4**：改用 `utf-8-sig`（无 BOM 文件行为不变）。

### 3.3 其它检查结论

| 检查项 | 结论 |
| --- | --- |
| 八类成因是否有证据支持 | 全部八类有判定；`UNVERIFIED` / `NOT_APPLICABLE` 为默认，不臆测 |
| 是否可能误改生产配置 | **否**：无网络调用、无子进程，仅写指定的报告文件 |
| 四类判定词是否区分 | `CONFIRMED` / `RULED_OUT` / `UNVERIFIED` / `NOT_APPLICABLE` 齐全 |
| 脱敏是否覆盖各输出渠道 | 终端、JSON、Markdown 三渠道均无泄漏（新增测试守护） |
| 死代码 | 删除未使用的 `CHECK_NOT_APPLICABLE` 与 `control_proven_healthy` |

### 3.4 修复后回归

对 R2 真实现场回执复算，结论**不变**仍为 `server_video_quota`——
收紧判定没有推翻正确结论。证据：[A_DIAGNOSIS_AFTER.json](validation/tsb372-r2-review-01/A_DIAGNOSIS_AFTER.json)。

---

## 4. B 阶段：多轮探测工具

### 4.1 缺陷

| # | 缺陷 | 复现 | 后果 |
| --- | --- | --- | --- |
| B-1 | 二态分类器单次 2xx 即 `verified_native_video` | 单次观测 + `temporal_signal=True`，无电池 | CLI 在 `main` 里事后清零掩盖了它；**任何直接调用分类器的代码**都会误授验证 |
| B-2 | 限额 0 判为 `unsupported` | vLLM `At most 0 video(s)` | 读作"模型不会视频"，实际处方是一个服务端开关 |

### 4.2 两套判定的一致性

缺陷根因是同一模块里两条可达判定路径各自为政。修复后：

```
capability_state                    -> probe_status
verified_native_video               -> TEMPORAL_UNDERSTANDING_VERIFIED
video_accepted_sampling_unknown     -> REQUEST_ACCEPTED
unsupported                         -> VIDEO_UNSUPPORTED
unverified                          -> UNVERIFIED
```

`test_the_two_classifiers_never_disagree` 用 **10 组观测**（含超时、限流、鉴权、
5xx、空 body）参数化验证一一对应。

### 4.3 既有用例的处理（加强，未放宽）

`test_native_video_probe.py` 有 6 条基于旧假设的断言。**没有删除、没有 skip**：

- 4 条改为提供完整电池，并**额外断言**"无电池时不得 verified"；
- 限额 0 的状态断言改为 `unverified`，但**保留** `--limit-mm-per-prompt video=1`
  与 `server-side` 两条真正起作用的断言，并加强为检查 scope 前缀。

安全性质未被削弱：`SENDABLE_STATES` 只含 `verified`，两种状态都不可发送。

### 4.4 其它检查结论

| 检查项 | 结论 |
| --- | --- |
| 四态状态机完整性 | 封闭集合 4 个状态，优先级明确 |
| 部分轮次成功 | 3 轮缺一轮即 `UNVERIFIED`，不按多数表决 |
| 视频成功但时序失败 | `REQUEST_ACCEPTED`，不升级 |
| 对照是否真正参与判定 | 纯文字答对、静帧答对、对照缺失，三者都阻断验证 |
| 预算与实际请求一致 | `expected_attempts = 轮数 + 2`；模块内无重试循环 |
| 失败重试是否超额 | 探测自身无重试；每 POST 发送前扣账 |
| 异常是否会误判 | 超时/限流/鉴权/5xx 全部 `UNVERIFIED` |
| dry-run 是否误触发请求 | 无 `--execute` 时不构造 clip、不建授权上下文 |
| 能力状态是否被单次结果错误更新 | 已由 B-1 修复；`build_report` 现已接入电池 |

---

## 5. C 阶段：盲评与九维评分

### 5.1 缺陷

| # | 缺陷 | 复现 | 后果 |
| --- | --- | --- | --- |
| C-1 | 并发提交可覆盖已提交评审 | 两个独立 `Session` 各持一份行，A 先提交，B 用陈旧副本再提交 | B 静默获胜，A 的判断丢失，无任何报错 |
| C-2 | 导出报告不含任何 A/B 评分 | 提交一轮后读报告 | `ab_rows` 只用于判断非空；评分、维度版本、模型/Prompt 溯源全部丢失 |
| C-3 | 缺陷 A-7 衍生 | 报告无法分辨九维与四维结果 | 恰好是版本化要防止的混淆 |

### 5.2 修复

- **C-1**：在调用方的 `BEGIN IMMEDIATE` 写事务内重新读取权威行状态
  （`_authoritative_context` / `_row_is_currently_unsubmitted`），
  使并发的第二个提交得到 409 而不是覆盖；
- **C-2**：新增 `_ab_block()`，输出**已提交**轮次，每轮含
  `dimension_set`、维度列表、偏好、分数、模型 ID、Prompt 版本、`input_digest`；
  跨维度集并列显示并显式标注"不可直接比较"；未提交会话不出现（保护盲态）。

### 5.3 其它检查结论

| 检查项 | 结论 |
| --- | --- |
| v1 四维历史评分保持原意 | 冻结，`test_legacy_dimension_set_is_frozen` |
| v2 九维正确创建 | 新会话写 `dimension_set=2.0` |
| 未知版本拒绝处理 | `AB_DIMENSION_SET_UNKNOWN`，不猜测 |
| 历史会话能否正常查看 / 导出 | 能；只读，含 v1 维度列表 |
| 是否存在覆盖历史评分的路径 | 修复前**有**（C-1），修复后无 |
| 完整性检查是否遗漏记录 | 覆盖全部 `kind='ab'`，空历史返回 `NO_DATA` |
| 时间戳缺失是否正确报告 | 5 条 `SUBMISSION_TIMESTAMP_MISSING` warning |
| 加权总分计算 | 缺加权维度即拒绝；不补 0、不重新归一化 |
| 0 权重维度是否仍要求评分 | `REQUIRED_UNWEIGHTED_DIMENSIONS`，前端标记 `required: true` |
| 缺失分数是否被默认 0 | **否**，拒绝计算 |
| 前后端是否同一份定义 | 是，后端下发 `rating` |
| 不同版本是否可能混合计算 | 报告并列并标注不可合并 |
| 盲评是否真正隐藏来源 | 提交前无 mapping / model_id / prompt 版本 / 指纹 |
| 是否存在间接泄露 | `_neutral_variant` 由切点重新生成展示字段，不沿用原 `selection_reason` 或 `claims` |
| 揭盲前后权限 | 提交后才揭盲；刷新保持已揭盲 |
| 并发状态竞争 | 已由 C-1 修复 |

---

## 6. 跨模块审阅

| # | 检查项 | 结论 |
| --- | --- | --- |
| 1 | A 的诊断结果是否被 B 正确使用 | **无直接耦合**（B 不读 A 的报告）。两者独立判定同一现象，结论已一致 |
| 2 | B 四态是否与三态能力模型冲突 | 修复前**冲突**（B-1/B-2），修复后一一对应并有测试固定 |
| 3 | `UNVERIFIED` 是否被误当 `VERIFIED` | **否**：所有消费方用 `caps.sendable`，仅 `verified` 为真；`build_record` 强制 scope+digest |
| 4 | 评分能否关联模型策划结果 | 能：`model_id`、`prompt_version`、`input_digest`、方案指纹均在创建时记录，现已进入导出 |
| 5 | 评分能否关联 Prompt / 模型 / 方案版本 | 能，同上 |
| 6 | 新旧数据混合计算风险 | 报告并列标注不可合并；`weighted_total` 只接受单一维度集 |
| 7 | 各报告状态命名是否统一 | **分层而非冲突**：能力模型小写（既有接口契约，前端依赖）、探测与诊断大写（报告层）。已加契约测试固定映射 |
| 8 | 重复实现 / 无效代码 | 删除 `CHECK_NOT_APPLICABLE`、`control_proven_healthy`；`ab_rows` 死查询已改为真实使用 |

---

## 7. 发现与修复汇总

### 7.1 修复（7 项）

| 编号 | 阶段 | 缺陷 |
| --- | --- | --- |
| A-1 | A | 未跑文字对照仍确认配额成因 |
| A-2 | A | 一次观测同时确认互斥成因 |
| A-3 | A | 关键词命中即判编码问题 |
| A-4 | A | 带 BOM 的观测文件被拒 |
| B-1 | B | 单次 2xx 即授予 verified |
| B-2 | B | 限额 0 被判为 unsupported |
| C-1 | C | 并发提交覆盖已提交评审 |
| C-2 | C | 导出报告不含评分与维度版本 |

### 7.2 尚未解决

| 项 | 状态 | 说明 |
| --- | --- | --- |
| Docker 集成测试 | **NOT_APPLICABLE** | 本机未安装 Docker，见 §11 |
| `UP017` ruff 提示（`evaluation_ab.py`） | 既有 | 基线即存在，与本轮无关，未改动 |
| 评审者间信度 | **PENDING** | 需多名真人评审，尚未发生 |
| 历史会话缺评审时间 | 既有数据 | 已报告为 warning，**按要求不补写** |
| 盲评 API 层真正并发压测 | 未覆盖 | C-1 用两个独立 Session 复现，未做多线程真实并发请求 |

---

## 8. 测试结果

### 8.1 后端

```
tests=2485  failures=0  errors=0  skipped=6
```

6 条跳过全部为 `link creation is a platform fact`（已登记的平台事实白名单）。

本轮新增 **44** 条用例：

| 文件 | 数量 | 守护 |
| --- | --- | --- |
| `test_tsb372_review01_a_diagnosis.py` | 16 | 诊断不过度判定、BOM、脱敏 |
| `test_tsb372_review01_b_probe.py` | 7 | 双分类器一致性、预算 |
| `test_tsb372_review01_c_concurrency.py` | 5 | 并发覆盖防护 |
| `test_tsb372_review01_c_report.py` | 7 | 导出含维度版本与溯源 |
| `test_tsb372_review01_cross_module.py` | 9 | 三模块契约 |

### 8.2 前端

| 项 | 结果 |
| --- | --- |
| TypeScript | 通过 |
| ESLint | 0 error（2 个既有 warning） |
| 测试 | **193 passed / 19 files** |
| Build | 通过 |

### 8.3 反向验证

每项修复都临时移除后确认测试失败：

| 反向改动 | 触发失败 |
| --- | --- |
| A-4 改回 `utf-8` | 1 条 |
| B-1 允许单次 verified | 2 条 |
| B-2 限额判 unsupported | 5 条 |
| C-1 移除权威重读（两处） | 1 条 |
| C-2 停用 `_ab_block` | 7 条 |
| A-2/A-3（修复前即失败） | 3 条 |

---

## 9. GitHub Actions

**最终 SHA**：`58cd8fb9a9048bb0d4c1df8be8f9dae0230a8158`

[run 47275262162](https://github.com/sssssssssh/Travel_Storyboard/actions/runs/47275262162) — 结论 `success`，
其 `head_sha` 经复核与本地 HEAD 完全一致（未拼接其它 SHA 的结果）。

| 作业 | 结论 |
| --- | --- |
| Backend (Python 3.11) × 2 OS | success |
| Backend (Python 3.13) × 2 OS | success |
| Required FFmpeg (ubuntu-latest) | success |
| Required FFmpeg (windows-latest) | success |
| Frontend | success |

运行页仍有 5 条注解（`SOURCE_CHANGED`、`real media failure` 等），经核对为
**既有噪声**：相关文件自 2026-10-14 未改动，且在上一轮基线 CI 中同样出现。

---

## 10. 历史数据与工作区

| 项 | 结果 |
| --- | --- |
| 历史证据哈希 | **14/14 一致** |
| 历史 A/B 会话 | 5 个，`INTEGRITY_PASS`，全部仍为 `1.0` 维度集 |
| 是否自动迁移/补写 | **否** |
| 调用账本 | 未变（零真实调用） |
| 工作区 | 提交后无未提交改动（`git status --porcelain` 为空） |

---

## 11. 环境限制说明

任务书要求「Docker 环境下完成必要的集成测试」。本机**未安装 Docker**：

```
docker : 无法将"docker"项识别为 cmdlet...
```

按任务书第八节「不在 Windows 物理机安装新的开发环境」「不新增不必要的 Docker 镜像」，
**未安装 Docker**。该项标记 `NOT_APPLICABLE`，替代验证为：

- Windows 与 Ubuntu 的 FFmpeg 集成测试由 CI 的 `Required FFmpeg` 两项作业覆盖；
- 数据库兼容性由 5 个真实历史会话的只读审计覆盖。

如后续需要 Docker 集成，需先提供 Docker 环境或明确授权安装。

---

## 12. 提交记录

| SHA | 内容 |
| --- | --- |
| `0b1eb6f` | A：诊断四类过度判定与 BOM 兼容 |
| `802ec2a` | B：四态与三态不一致、限额 0 误判 |
| `01dfc56` | C：并发覆盖与导出缺失评分维度 |
| `4c3809c` | 跨模块契约测试与本文档 |
| `58cd8fb` | 记录最终 CI 结论 |

---

## 13. 范围声明

**本轮的边界**：只审阅与修复 A/B/C，不代表 GATE-02 整体完成。

以下仍需**单独验收**，本轮一律未触碰：

- `PAI_EAS_NATIVE_VIDEO_PASS` — 当前无可用视频模型，BLOCKED
- `HUMAN_BLIND_REVIEW_PASS` — 需真人实际评分，BLOCKED
- `THREE_WAY_REAL_MEDIA_PASS` — C 路依赖原生视频，BLOCKED

**下一步**：按任务书要求，执行完成后停止，**不自动开始 GATE-02-D**，等待下一轮独立审阅。
