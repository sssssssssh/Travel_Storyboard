# TSB-372-R2-GATE-02 阶段验收（A + B）

**基线**：`main@80f6133bae2449891e16c596076bfd498d7f8632`
**本轮范围**：仅 GATE-02-A（部署诊断）与 GATE-02-B（多轮探测工具）。C/D/E 按任务书
"每个子任务完成后暂停等待独立审阅"，未开始。

## 提交

| 提交 | 内容 |
| --- | --- |
| [`82a17fd`](https://github.com/sssssssssh/Travel_Storyboard/commit/82a17fd82306daae496439683986eb6da27167b1) | GATE-02-A：只读部署诊断 |
| [`f6548f2`](https://github.com/sssssssssh/Travel_Storyboard/commit/f6548f28ec52099655293cf25fc0702a2bb757a5) | GATE-02-B：四态探测工具与四处缺陷修复 |
| [`9f82e15`](https://github.com/sssssssssh/Travel_Storyboard/commit/9f82e1585360d4a7be248c1b852176d5e471a55e) | 阶段验收记录与回归清单 |

**CI**：HEAD `975d0f2` → [run 46396385691](https://github.com/sssssssssh/Travel_Storyboard/actions/runs/46396385691)，**7/7 全部通过**（首个 run 46384724844 有失败，原因与修复见 §7）

---

## 1. 状态汇总（按任务书 §8 的口径）

| 判定项 | 状态 | 说明 |
| --- | --- | --- |
| `DEPLOYMENT_DIAGNOSIS_PASS` | ✅ **PASS** | 八类成因逐项判定，主因 `server_video_quota` 有现场回执支撑 |
| `PROBE_TOOL_PASS` | ✅ **PASS（工具）** | 四态区分、逐轮证据、前后对照、JSON+MD 全部就绪并有 46 条测试 |
| `BLIND_REVIEW_TOOL_PASS` | ⏸ 未开始 | GATE-02-C，本轮不做 |
| `THREE_WAY_FRAMEWORK_PASS` | ⏸ 未开始 | GATE-02-D，本轮不做 |
| `SCORING_FRAMEWORK_PASS` | ⏸ 未开始 | GATE-02-E，本轮不做 |
| `CI_PASS` | ✅ **PASS** | [run 46396385691](https://github.com/sssssssssh/Travel_Storyboard/actions/runs/46396385691) 7/7 通过 |
| `PAI_EAS_NATIVE_VIDEO_PASS` | 🚫 **BLOCKED** | 等服务端 `--limit-mm-per-prompt video=1` 授权与执行 |
| `HUMAN_BLIND_REVIEW_PASS` | 🚫 **BLOCKED** | 需真人评分，不得由模型代替 |
| `THREE_WAY_REAL_MEDIA_PASS` | 🚫 **BLOCKED** | C 路依赖原生视频，A/B 可先行但未授权真实素材 |

**结论措辞（遵循 C8）**：本轮为**代码级整改通过，真实效果验收未完成**。

---

## 2. GATE-02-A：部署诊断

### 问题
R2 遗留：原生视频始终 400，无法判断是"模型不支持"还是"配置问题"。

### 修复
新增只读诊断工具，从现场回执推导八类成因判定。

### 验收
- 主因 `server_video_quota`（CONFIRMED）：回执 `At most 0 video(s)` + `parameter=video`
- `model_lacks_video` **RULED_OUT**：服务端识别该 part，仅计数拒绝
- 输出 `DEPLOYMENT_DIAGNOSIS.json` / `.md`，含配置核验清单、整改步骤与回滚方案
- 17 条测试守护；实测未知端点故障不会被误判为"不支持视频"

---

## 3. GATE-02-B：多轮探测工具

### 问题（先复现，均有测试）
| # | 缺陷 | 修复前 | 影响 |
| --- | --- | --- | --- |
| F1 | 无四态概念 | 只有 capability 三态 | HTTP 200 与"真正理解"无法区分 |
| F2 | 账本虚报 | `rounds + 3` = 6，实际 5 | 预算够的跑被拒 |
| F3 | **电池未接线** | 调用点未传 `evidence` | 四态在生产路径永不生效 |
| F4 | `--redact` 只清文件 | 控制台打印完整端点 | 终端/CI 日志泄漏实例 ID |

### 修复
- 引入 `PROBE_STATUSES` 封闭四态，`classify_battery()` 唯一判定
- `expected_attempts_for_invocation()` 按真实调用形状计数
- 把 `evidence` 接入 `build_report`，并加**接线测试**
- 控制台同样使用脱敏后的 plan
- 新增 `--markdown`、`--compare-json`（前后对照，换模型/协议标记为不可比）

### 验收
46 条测试（17 A + 29 B），全部离线。反向验证见 §6。

---

## 4. 验证结果表

| 检查 | 结果 | 环境 |
| --- | --- | --- |
| 后端全套 pytest | **2371 collected / 2365 passed / 6 skipped / 0 failed** | Windows 本机，媒体测试全跑 |
| 跳过的 6 条 | 全部为 `link creation is a platform fact`，属已登记平台事实 | — |
| 前端 typecheck | 通过 | Node 18.19.0 |
| 前端 lint | 通过（0 error，2 个既有 warning） | 同上 |
| 前端 test | **192 passed / 19 files** | 同上 |
| 前端 build | 通过 | 同上 |
| Ruff（本轮新增文件） | **All checks passed** | ruff 0.17.6（临时装入 venv，未改依赖声明） |
| Ruff（`probe_video_capability.py`） | 13 项，**与基线持平，无新增** | 同上 |
| 历史证据完整性 | **14/14 SHA-256 一致** | — |
| 调用账本 | **未变**（本轮零真实调用） | — |
| Git Diff | 无无关修改，历史证据目录零改动 | — |

> **前端 192 与基线一致**：本轮未改前端代码。
> 后端 2371 中，本轮新增 **46** 条（GATE-02-A 18 + GATE-02-B 28）；
> 相对本轮首次全量（2369 collected）净增 2，来源是测试迭代中新增的用例。

---

## 5. 附：期间发现并修复的既有偶发竞态（TSB-372-R2-GATE-02 附带）

全量回归首轮出现 **1 个失败**，不在本轮任何改动路径上：

```
tests/test_job_cancel_kills_process.py::test_cancelling_one_run_does_not_kill_a_concurrent_run
ValueError: invalid literal for int() with base 10: ''
```

### 根因
测试用子进程发布自己的 PID：`open(pid_file,'w').write(str(os.getpid()))`。
`open(...,'w')` 会**先创建空文件**再写入，父进程若在两者之间看到文件存在并立即读取，
就读到空串。这是**测试自身的竞态**，不是产品缺陷（`_terminate_tree` 的作用域未被触及）。

### 为什么此前难以发现
测试的等待循环用 `time.sleep(0.02)`，20ms 的大轮询间隔恰好**大幅缩小了**撞击窗口，
所以单独反复跑很难复现；全量混跑时线程调度被打乱，才会偶发命中。
该文件自 `2026-10-14`（`b71dbca`）起未改动。

### 修复
子进程改为**原子发布**：先写 `<pid_file>.tmp`，再 `os.replace()` 到目标名。
文件一旦可见，内容必然完整。两处相同写法一并修正。

### 验证（直接压测竞态窗口，各 60 次）

| 写法 | 读到空文件次数 |
| --- | --- |
| 旧：`open(...,'w').write(...)` | **54 / 60** |
| 新：写 tmp + `os.replace` | **0 / 60** |

单例重复 10 次：0 失败；整文件 22 条通过。

> 按 AGENTS.md 5.11，此类"偶发失败、单独复跑即通过"的用例**不得**用 xfail/skip 压下去；
> 本轮采用真实修复，且修复的是**测试代码**，未削弱任何断言、未改动产品逻辑。

---

## 6. 反向验证（证明测试不是空断言）

| 反向改动 | 预期失败用例 | 实测 |
| --- | --- | --- |
| 去掉 `evidence` 接线 | 接线测试 | ❌ 1 失败 ✅ |
| 允许部分轮次通过 | 2 条四态测试 | ❌ 2 失败 ✅ |
| 限额 0 判为模型不支持 | 2 条诊断测试 | ❌ 2 失败 ✅ |
| 诊断擅自授予能力 | 1 条 | ❌ 1 失败 ✅ |
| 关闭脱敏 | 2 条 | ❌ 2 失败 ✅ |

**并发现一个空断言**：最初只禁用 URL 正则时脱敏测试仍全绿——说明它断言在未脱敏对象上、
从未调用 `redact_report`。已重写为驱动真实脱敏路径 + CLI 接线测试，重做反向验证后
正确失败。

---

## 7. GitHub Actions

首轮 CI：**4 个 Backend 作业全部失败**（Frontend 与 2 个 Required FFmpeg 通过）。

### 7.1 失败根因（我引入的缺陷）

```
tests.test_tsb372_gate02_b_probe_states::test_compare_writes_the_diff_into_the_report
assert False is True
```

四个 Backend 矩阵全挂在这**一条**用例上。

**原因**：该测试把 `before` 报告的 `model_id` 写死成 `GLM-5.3-Flash`。本机
`backend/.env` 提供了 `TRAVELSB_MODEL_NAME`，所以本地两边一致、测试通过；CI
**没有 `.env`**，本次运行的 model id 是 `(unconfigured)`，于是前后对照正确地判定
"模型变了 → 不可比较"，断言 `comparable is True` 失败。

**这是测试的环境依赖缺陷，不是产品缺陷**——`compare_reports` 的判定是对的，
是测试写错了前提。

### 7.2 修复
- `before` 报告的 model/protocol 改为**在测试运行时读取当前 settings**，不再写死；
- 新增反向用例 `test_compare_marks_a_different_model_as_not_comparable`，
  确保"真的换了模型"仍会被判为不可比，修复没有削弱判定。

### 7.3 验证
本地分别在**有 `.env`** 与**临时移走 `.env`（模拟 CI）** 两种条件下运行，均通过。

> **教训**：涉及"可比性"的测试不能依赖操作者本地配置。已记入回归清单。

### 7.4 CI 注解中的其它条目（非本轮引入）

| 注解 | 判定 |
| --- | --- |
| `test_analysis_cancel_commit.py#L126` `SOURCE_CHANGED` | 既有。该文件自 2026-10-14 未改；**基线 CI #163（7/7 通过）也含同类注解** |
| `test_terminal_races.py#L34` `real media failure` | 既有。同上 |
| `checkpoints.py#L195` 源文件已变化 | 既有。作业本身 success，属断言注入产生的噪声 |
| Frontend 2 个 warning | 既有（`FootageRating.tsx`、`DirectorPlans.tsx`） |
| Node.js 20 弃用提示 | GitHub 平台提示，非本项目问题 |

修复后重新推送（`975d0f2`），最终 CI：[run 46396385691](https://github.com/sssssssssh/Travel_Storyboard/actions/runs/46396385691) — **7/7 全部通过**。

| 作业 | 结果 |
| --- | --- |
| Backend (Python 3.11) × 2 OS | ✅ success |
| Backend (Python 3.13) × 2 OS | ✅ success |
| Required FFmpeg (ubuntu-latest) | ✅ success |
| Required FFmpeg (windows-latest) | ✅ success |
| Frontend | ✅ success |

---

## 8. 范围声明

**本轮改了**：
- 新增 `backend/tools/diagnose_video_deployment.py`
- 修改 `backend/tools/probe_video_capability.py`（四态、计数、接线、脱敏、CLI）
- 新增 `backend/tests/test_tsb372_gate02_a_diagnosis.py`、`test_tsb372_gate02_b_probe_states.py`
- 新增 `docs/tasks/TSB-372-R2-GATE-02-A.md`、`-B.md`
- 新增 `docs/validation/tsb372-r2-gate-02/`

**本轮没改**：
- ❌ `app/services/vision/video_capabilities.py`（三态能力模型仍是权威来源，四态只在报告层）
- ❌ 任何业务约束、Validator、评分逻辑
- ❌ 任何前端代码
- ❌ 任何历史验收证据（14/14 哈希一致）
- ❌ 生产 PAI-EAS 配置
- ❌ 任何依赖声明（ruff 仅临时装入 venv 做检查，未写入 requirements）

---

## 9. 尚未完成（诚实列出）

| 项 | 状态 | 阻塞原因 |
| --- | --- | --- |
| 真实原生视频多轮探测 | BLOCKED | 等服务端 video 限额调整授权 |
| 真实时序理解结论 | UNVERIFIED | 证据尚未产生 |
| 抽帧 fps / 字节 / 时长上限 | UNVERIFIED | 需视频被接受后专门压测 |
| GATE-02-C 盲评工具 | 未开始 | 按任务书暂停等审阅 |
| GATE-02-D 三路对比 | 未开始 | 同上；C 路依赖原生视频 |
| GATE-02-E 评分工具 | 未开始 | 同上 |
| 真人盲评 | BLOCKED | 需真人，不得模型代评 |

---

## 10. 下一步（需明确授权）

1. **提交部署整改方案**（已写入 `docs/tasks/TSB-372-R2-GATE-02-A.md` §7），等待授权 S1；
2. 授权后可执行一次受限的**合成视频**多轮探测（5 次调用，不涉及用户素材）；
3. 独立代码审阅无误后，再进入 GATE-02-C。
