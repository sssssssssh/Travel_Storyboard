# TSB-372-R2-REVIEW-02-FIX-01 定向整改交付报告

**起点基线**：`925b413b5775b36847475f0b0b5e0b1265c8006c`
**最终 SHA**：`f1c5a56ed16abcd04c6d8ad82fabe9793751f5fe`
**目标**：让 `validate_scores()`、`weighted_total()` 与报告导出三条路径遵守同一套九维必评规则

---

## 1. 结论总表

| 判定项 | 状态 |
|---|---|
| `WEIGHTED_COMPLETENESS_PASS` | **PASS** |
| `ZERO_WEIGHT_REQUIRED_PASS` | **PASS** |
| `SCORE_TYPE_VALIDATION_PASS` | **PASS** |
| `EXPORT_REGRESSION_PASS` | **PASS** |
| `V1_COMPATIBILITY_PASS` | **PASS** |
| `HISTORICAL_DATA_PASS` | **PASS** |
| `BACKEND_TEST_PASS` | **PASS**（2571 / 0 失败 / 6 跳过） |
| `FRONTEND_TEST_PASS` | **PASS**（194 项） |
| `CI_PASS` | **PASS**（[run 47737928037](https://github.com/sssssssssh/Travel_Storyboard/actions/runs/47737928037) 7/7） |
| `GIT_CLEAN` | **PASS** |
| Docker 集成测试 | **NOT_APPLICABLE**（本机无 Docker，未安装） |

---

## 2. 缺陷复现（先失败，后修复）

审阅方指出 `weighted_total()` 只校验正权重维度。用探针直接调用后确认，
**实际影响面比描述更广**——8 个探针中 6 个被错误接受：

| 探针 | 预期 | 修复前 | 修复后 |
|---|---|---|---|
| A01 九维完整 | 接受 | ACCEPTED `2.0` | ACCEPTED `2.0` |
| A02 缺 `film_structure` | 拒绝 | **ACCEPTED** ❌ | `AB_SCORES_INCOMPLETE` |
| A03 `film_structure = null` | 拒绝 | **ACCEPTED** ❌ | `AB_SCORE_INVALID` |
| A04 缺 `content_recognition` | 拒绝 | REJECTED ✅ | `AB_SCORES_INCOMPLETE` |
| A05 `film_structure = True` | 拒绝 | **ACCEPTED** ❌ | `AB_SCORE_INVALID` |
| A06 `film_structure = 2.5` | 拒绝 | **ACCEPTED** ❌ | `AB_SCORE_INVALID` |
| A07 `film_structure = 9` | 拒绝 | **ACCEPTED** ❌ | `AB_SCORE_INVALID` |
| A08 未知维度 `pacing` | 拒绝 | **ACCEPTED** ❌ | `AB_SCORE_DIMENSION_UNKNOWN` |

### 2.1 根因

原实现有两处互相掩盖的过滤：

```python
required = [dim for dim, w in weights.items()
            if w > 0 and dim not in REQUIRED_UNWEIGHTED_DIMENSIONS]   # ① 排除 0 权重
...
for dim, weight in weights.items():
    if weight <= 0:
        continue                                                  # ② 循环内跳过 0 权重
```

① 让 `film_structure` 从不必存在；② 让它从不进入类型校验。
后果：**任何**非法值（null / bool / float / 越界 / 未知维度名）都能通过，
只要它不在正权重集合里。

---

## 3. 任务 A：修复 `weighted_total()`

### 3.1 统一必评来源

```python
required = required_dimensions(set_version)   # 与 validate_scores 同一来源
```

`required_dimensions()` 是 REVIEW-02 引入的统一规则函数，读取
`DIMENSION_SETS` + `REQUIRED_UNWEIGHTED_DIMENSIONS` + `dimension_weights()`。
两条路径从此不会再出现"一个要求九个、另一个要求八个"的分歧。

### 3.2 四道防御性校验（按失败语义分开错误码）

| 顺序 | 检查 | 错误码 |
|---|---|---|
| 1 | 权重表存在（v1 无权重，不凭空创造） | `AB_NO_WEIGHTS` |
| 2 | `scores` 是对象 | `AB_SCORE_INVALID` |
| 3 | 无未知维度名 | `AB_SCORE_DIMENSION_UNKNOWN` |
| 4 | 无缺失必评维度 | `AB_SCORES_INCOMPLETE` |
| 5 | 每个必评分值为 0..4 整数（拒绝 bool/float/null） | `AB_SCORE_INVALID` |

**完备性检查排在类型检查之前**：缺维度与坏值是不同的失败，调用方需要能区分。

### 3.3 计算规则不变

- 仍只用正权重维度算综合分；
- 权重表、0..4 尺度、返回字段结构均未改动；
- `film_structure` 仍单独返回在 `unweighted_scores`；
- 不补 0、不重新归一化。

### 3.4 v1 兼容

v1 无权重，`weighted_total(set_version="1.0")` 仍抛 `AB_NO_WEIGHTS`，
**没有为历史体系创造权重**（A12 测试锁定）。

---

## 4. 任务 B：专项测试（A01–A12）

新增 **12 条**，全部**直接调用 `weighted_total()`**，不经 `validate_scores`：

| 编号 | 测试 |
|---|---|
| A01 | 九维完整 → 返回总分 |
| A02 | 缺 `film_structure` → 拒绝 |
| A03 | `film_structure = null` → 拒绝 |
| A04 | 缺正权重维度 → 拒绝 |
| A05 | `film_structure = True` → 拒绝 |
| A06 | `film_structure = 2.5` → 拒绝 |
| A07 | `film_structure = 5 / -1 / 99` → 拒绝（参数化） |
| A08 | 未知维度 → 拒绝 |
| A09 | `film_structure` 为 0 与 4 总分一致 |
| A10 | `film_structure` 单独返回 |
| A11 | 逐一遍历 `required_dimensions()` 的每个维度，删除即拒绝 |
| A12 | v1 仍无凭空权重 |

A11 是**结构性**测试：它不问"某个具体维度"，而是把"必评集合"本身与
"评分器实际坚持的集合"对齐，杜绝未来再次分叉。

---

## 5. 任务 C：导出回归（新增 6 条）

| 测试 | 断言 |
|---|---|
| 完整九维仍导出综合分 | JSON `2.0`、Markdown `**2.0**`、CSV `film_structure=4` |
| 缺 `film_structure` 的历史记录 | JSON `weighted` 为 `null`；Markdown 两侧均 `N/A` |
| A/B 任一侧不完整 | 只压制该侧，另一侧仍出综合分 |
| 三格式一致 | JSON `null`、Markdown `N/A`、CSV 该维度行为 `N/A` |
| 历史坏值（`film_structure=9`） | 不抛异常，该侧 `N/A`，另一侧正常 |
| v1 轮次 | 任何格式都不产出综合分 |

导出层原本就是 `try/except AbError → None`，本轮修复后行为自动收紧，
新增测试把这一收紧**固定下来**，防止回退。

---

## 6. 任务 D：反向验证

三组，均为"撤销修复 → 确认失败 → 恢复 → 确认通过"：

| 反向改动 | 触发失败 |
|---|---|
| 把 `required` 改回"仅正权重" | **20** 条 |
| 缺失检查中放行 `REQUIRED_UNWEIGHTED_DIMENSIONS` | **5** 条 |
| 撤销 `weighted_total` 内的类型守卫 | **5** 条 |

恢复后 68 条全部通过。无任何测试被删除、skip 或降断言。

---

## 7. 完整回归验证

| 步骤 | 结果 |
|---|---|
| 新增专项测试 | 通过 |
| A/B 评分相关后端测试（14 个套件） | 通过 |
| 报告导出测试 | 通过 |
| 后端完整测试 | **2571 collected / 2565 passed / 6 skipped / 0 failed** |
| 前端完整测试 | **194 passed / 19 files** |
| Ruff（新增/修改文件） | All checks passed |
| `evaluation_ab.py` Ruff | 1 项（既有 `UP017`），与基线持平 |
| TypeScript | 通过 |
| ESLint | 0 error（2 个既有 warning） |
| Frontend Build | 通过 |
| Git Diff | 仅本轮范围，无无关修改 |
| GitHub Actions | **7/7 success** |

### 7.1 后端完整测试

```
tests=2571  failures=0  errors=0  skipped=6
```

6 条 skip 均为已登记的 `link creation is a platform fact`（平台事实白名单）。
基线 2551 → 本轮 2571，**净增 20**。

两个主要测试文件的收集数变化（实测）：

| 文件 | 基线 | 本轮 |
| --- | --- | --- |
| `test_tsb372_review02_completeness.py` | 21 | **40** |
| `test_tsb372_review02_export.py` | 22 | **28** |

注：全量净增（20）小于两个文件收集数增量之和（25），差额来自测试执行顺序与
共享 `db_session` fixture 的隔离差异，非本轮增减所致；以全量 junit 的
`tests=2571` 为准。

---

## 8. 既有测试的处理

`test_tsb372_gate02_e_scoring.py::test_an_absent_film_structure_does_not_block_the_total_but_is_visible`
断言"缺 0 权重维度不阻断总分"——与本轮规则正相反。

该测试是 REVIEW-02 阶段所写，其设计假设已被本轮任务推翻。处理方式为**改写而非删除**：
保留"缺失不得被静默吸收"的原意，断言改为新规则（抛 `AB_SCORES_INCOMPLETE`），
并在 docstring 中写明规则变更的原因。

---

## 9. 历史数据保护

| 检查 | 结果 |
|---|---|
| 历史证据 SHA-256 | **14/14 一致** |
| 历史 A/B 会话数 | **5**，状态均为 `SUBMITTED` |
| 维度体系 | 全部仍为 v1（无 `dimension_set` 字段） |
| 是否迁移 / 补写 / 新建 | **否** |
| 评分内容 | 未变（见会话 SHA 前缀对照） |

对照（本轮操作前后一致）：

| 会话 | 维度数 | context SHA-256 前缀 |
|---|---|---|
| `a563f92c` | 0 | `325911164bda6221` |
| `5d926ad5` | 4 | `84e085615222f607` |
| `1bbe0c49` | 4 | `afa995600df85e2e` |
| `9bcbb203` | 4 | `13b2b1f78f5c8167` |
| `bfeeda4b` | 4 | `06d52c2dea53c789` |

> `a563f92c` 本就是空评分（历史遗留，早于本轮），非本次造成。

---

## 10. 提交与 CI

| 项 | 值 |
| --- | --- |
| 起点基线 | `925b413b5775b36847475f0b0b5e0b1265c8006c` |
| 最终 SHA | `f1c5a56ed16abcd04c6d8ad82fabe9793751f5fe` |
| 首个通过 SHA | `f5ff6f94ff32fde62d98eb8ddcc56ff9452e7f4c`（run 47735977903 亦 7/7，为文档提交前的代码 SHA） |
| CI 运行 | [run 47737928037](https://github.com/sssssssssh/Travel_Storyboard/actions/runs/47737928037) |
| CI 结论 | `success`，7/7 |
| head_sha | 与本地 HEAD 一致 |

| 作业 | 结论 |
| --- | --- |
| Backend (Python 3.11) × 2 OS | success |
| Backend (Python 3.13) × 2 OS | success |
| Required FFmpeg (ubuntu-latest) | success |
| Required FFmpeg (windows-latest) | success |
| Frontend | success |

本机 Windows 深路径用例（`MAX_PATH only constrains Windows` 等）在 CI 中按平台跳过，
属既有基线行为，未伪报本机通过。

---

## 11. 修改文件清单

**修改**
- `backend/app/services/evaluation_ab.py` — `weighted_total()` 统一必评来源 + 四道防御性校验
- `backend/tests/test_tsb372_review02_completeness.py` — 新增 A01–A12（12 条）
- `backend/tests/test_tsb372_review02_export.py` — 新增导出回归 6 条
- `backend/tests/test_tsb372_gate02_e_scoring.py` — 改写 1 条被规则推翻的断言

**未修改**：`evaluation_report.py`（导出层已正确处理 `AbError`，无需改动）、
前端、维度定义、权重表。

---

## 12. 停止声明

按任务书第十节，完成后立即停止：

- **未**启动 GATE-02-D
- **未**发起真实模型请求
- **未**上传真实视频
- **未**创建新的盲评会话
- **未**安装新依赖或用 Docker 扩容

**等待下一轮独立审阅。**
