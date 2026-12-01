# TSB-372-R2-GATE-02-C 阶段验收：真人盲评流程完善

**基线**：`main@676811456ccd21a967a30f1cf3a03d13b0b1e17e`
**范围**：仅 GATE-02-C。A/B 已完成（见 [前一阶段](RELEASE_TSB-372-R2-GATE-02.md)），D/E 未开始。

## 提交

| 提交 | 内容 |
| --- | --- |
| [`97be1f6`](https://github.com/sssssssssh/Travel_Storyboard/commit/97be1f6) | 维度版本化、完整性检查、加权评分 |
| [`2685e04`](https://github.com/sssssssssh/Travel_Storyboard/commit/2685e04) | 前端维度改为服务端下发 |
| [`935f61f`](https://github.com/sssssssssh/Travel_Storyboard/commit/935f61f) | 验收记录、证据与回归清单 |

**CI**：HEAD `935f61f` → [run 46632416247](https://github.com/sssssssssh/Travel_Storyboard/actions/runs/46632416247)，**7/7 全部通过**。

---

## 1. 状态汇总

| 判定项 | 状态 |
| --- | --- |
| `BLIND_REVIEW_TOOL_PASS` | ✅ **PASS**（工具） |
| `HUMAN_BLIND_REVIEW_PASS` | 🚫 **BLOCKED** |
| `CI_PASS` | ✅ **PASS**（[run 46632416247](https://github.com/sssssssssh/Travel_Storyboard/actions/runs/46632416247) 7/7） |

**结论措辞（C8）**：盲评工具就绪，**真人盲评未完成**。工具存在不等于评审发生过。

---

## 2. 盘点结论：核心机制早已存在

任务书按"需要开发"编写，实际盘点发现 R2 的盲评机制已实现：

| 要求 | 现状 |
| --- | --- |
| 隐藏模型来源 | ✅ 已实现（`blind_view` 不含来源） |
| 方案并列比较 | ✅ A/B 双栏 |
| 历史不可覆盖 | ✅ 409 `AB_ALREADY_SUBMITTED` |
| 数据导出 | ✅ JSON / CSV / MD |
| 记录评审时间与版本 | ❌ **历史 5 个会话全部缺失** |
| 九维评分 | ⚠️ 原为 4 维 |

本轮因此**只补真实缺口**，不从零重写。

---

## 3. 核心决策：维度版本化（经用户确认）

现有 4 维 vs 任务书 9 维。直接替换会**改写 5 个已提交会话的含义**。

采用版本化：

| 版本 | 维度 | 使用方 |
| --- | --- | --- |
| `1.0` | 四维（coherence 等） | 历史会话，**冻结** |
| `2.0` | 九维（内容/主体/动作/时间/镜头/理由/定位/连贯/结构） | 所有新会话 |

- 缺 `dimension_set` 字段 → 必为 v1（早于本任务）；
- 未知版本 → **拒绝**，不猜测刻度。

### 3.1 权重冲突的处理（经用户确认）

任务书 **GATE-02-C 列 9 维**，但 **GATE-02-E 权重表只有 8 项**（不含成片结构）且合计
正好 100%。确定处理方式：**`film_structure` 权重 0%，但必须评分并单独报告**。

代码写成数据：`REQUIRED_UNWEIGHTED_DIMENSIONS = ("film_structure",)`。
`weighted_total()` 缺加权维度即拒绝（不按 0 填充、不重新归一化），
`film_structure` 单列在 `unweighted_scores`，跳过者在输出中可见。

---

## 4. 修复的问题

| # | 问题 | 修复前 | 修复后 |
| --- | --- | --- | --- |
| P1 | 无九维评分 | 只有 4 维 | 版本化维度集，新会话用 9 维 |
| P2 | 历史会话无评审时间 | 5/5 缺失，轮次顺序不可还原 | 新提交记录 ISO-8601 带时区 |
| P3 | **前端硬编码维度** | 后端切 v2 后新会话**无法提交** | 维度由后端下发，前端不再硬编码 |
| P4 | 无法核验历史完整性 | 无 | `blind_review_audit.py` + 测试 |

**P3 是盘点时发现的连锁缺陷**：若只改后端，前端仍发 `coherence`，新会话会被 422 拒绝。
因此前后端契约一并修改，并加前端测试守护。

---

## 5. 历史数据完整性检查（真实库，只读）

```
verdict   : INTEGRITY_PASS
checked   : 5 (submitted 5)
by set    : {'1.0': 5}
problems  : []
warnings  : 5 × SUBMISSION_TIMESTAMP_MISSING
```

- 5 个会话**结构完整、仍为 v1 四维、含义未被改写**；
- 5 条 warning 是**同一个真实缺陷**：历史会话未记录评审时间；
- 历史会话**保持原样**，未做任何修补或迁移。

证据：[BLIND_REVIEW_INTEGRITY.md](validation/tsb372-r2-gate-02/BLIND_REVIEW_INTEGRITY.md)

---

## 6. 验证结果

| 检查 | 结果 |
| --- | --- |
| 后端全套 pytest | **2429 collected / 2423 passed / 6 skipped / 0 failed** |
| 本轮新增用例 | **58**（后端 57 + 前端 1） |
| 跳过的 6 条 | 全部为 `link creation is a platform fact` |
| 前端 typecheck | 通过 |
| 前端 lint | 通过（0 error，2 个既有 warning） |
| 前端 test | **193 passed / 19 files** |
| 前端 build | 通过 |
| Ruff（新增文件） | All checks passed |
| 历史证据完整性 | **14/14 SHA-256 一致** |
| 调用账本 | **未变**（本轮零真实调用） |

---

## 7. 反向验证

| 临时改动 | 触发失败 |
| --- | --- |
| 无版本字段时默认九维 | 2 条 ✅ |
| 移除「不可二次提交」守卫 | 1 条 ✅ |
| 允许跨维度集评分 | 1 条 ✅ |
| 缺失加权维度按 0 填充 | 1 条 ✅ |
| `film_structure` 权重改为 5% | 10 条 ✅ |
| 前端改回硬编码维度 | 1 条前端 ✅ |

---

## 8. 改动清单

**新增**
- `backend/app/services/review_integrity.py` — 完整性检查与评分表
- `backend/tools/blind_review_audit.py` — CLI（只读 SQLite）
- `backend/tests/test_tsb372_gate02_c_blind_review.py`（24）
- `backend/tests/test_tsb372_gate02_c_integrity.py`（18）
- `backend/tests/test_tsb372_gate02_e_scoring.py`（15）
- `docs/tasks/TSB-372-R2-GATE-02-C.md`
- `docs/validation/tsb372-r2-gate-02/BLIND_REVIEW_INTEGRITY.{json,md}`

**修改**
- `backend/app/services/evaluation_ab.py` — 维度版本化、加权总分、评审时间、维度下发
- `frontend/src/pages/StorylineAB.tsx` — 维度改为服务端下发
- `frontend/src/lib/types.ts` — 新增 `AbRating` 类型
- `frontend/src/pages/Evaluation.test.tsx` — 新增 1 条用例
- `backend/tests/test_tsb371_ab.py`、`test_tsb371r1_ab_resume.py` — 维度名更新（断言意图不变）
- `docs/REGRESSION.md`、`docs/validation/tsb372-r2-gate-02/README.md`

---

## 9. 范围声明

**没做**（刻意）：
- ❌ 未修改任何历史会话（5 个 v1 会话原样保留）
- ❌ 未自动"升级"旧分数为九维
- ❌ 未收集任何真人评分，未把模型判断当人工结论
- ❌ 未计算评审者间信度（需多名真人）
- ❌ 未改动 `docs/validation/tsb372*` 下任何历史证据（14/14 哈希一致）

---

## 10. 尚未完成

| 项 | 状态 | 原因 |
| --- | --- | --- |
| 真人实际盲评 | 🚫 BLOCKED | 需要真人完成九维评分 |
| 评审者间信度 | ⏸ PENDING | 缺少多名评审者 |
| GATE-02-D 三路对比 | ⏸ 未开始 | 原生视频无可用模型，C 路保持 BLOCKED |
| GATE-02-E 完整分析 | ⏸ 部分 | 加权评分核心已实现（15 条测试），结果分析待真实数据 |
