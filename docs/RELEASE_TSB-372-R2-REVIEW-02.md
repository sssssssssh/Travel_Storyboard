# TSB-372-R2-REVIEW-02 定向整改交付报告

**起点基线**：`7467a5ce276739b7ecbf8331672b7d019d22bb6e`（REVIEW-01 最终提交）
**最终 SHA**：`d13c8efc5a40cf7d2aa2c8a97313f5442f17a01c`
**触发**：ChatGPT 独立审阅 `7467a5c` 时发现的两个真实缺陷

---

## 1. 结论总表

| 项目 | 结果 |
|---|---|
| 最终 SHA | `d13c8efc5a40cf7d2aa2c8a97313f5442f17a01c` |
| 九维后端校验 | **PASS** |
| 加权评分完整性 | **PASS** |
| JSON 导出 | **PASS** |
| Markdown 导出 | **PASS** |
| CSV 导出 | **PASS** |
| API 绕过验证 | **PASS** |
| 历史数据保护 | **PASS** |
| 后端测试 | **2551 collected / 2545 passed / 6 skipped / 0 failed** |
| 前端测试 | **194 passed / 19 files** |
| CI | **7/7 success**（[run 47296656276](https://github.com/sssssssssh/Travel_Storyboard/actions/runs/47296656276)） |
| Git 工作区 | **CLEAN** |
| Docker 集成测试 | **NOT_APPLICABLE**（本机无 Docker，未安装，见 §10） |

---

## 2. 缺陷复现（先失败，后修复）

两处缺陷都先经探针确认，再写测试，确认失败后才改代码。

### 2.1 缺陷 A：完整性校验不充分

修复前 `validate_scores` 只校验"给了什么"，从不校验"该有的都给了"：

```
A侧只给1维          ACCEPTED -> 1 dims      ← 9 维中只交 1 维也过
缺 film_structure   ACCEPTED -> 8 dims      ← 0 权重维度可省略
传 null             ACCEPTED -> 8 dims      ← null 被跳过，等于漏交
```

后果：一条声明为 v2 的评审记录可能只含 8 个数据点，而下游 `weighted_total`
要么事后拒绝（数据库里留下半条记录），要么被调用方补 0 —— 得到一个评审者从未给过的分数。

### 2.2 缺陷 B：导出缺 A/B 评分

- `to_csv()` 只输出 claim 行，**完全没有 A/B 数据**；
- `to_markdown()` 的「故事线 A/B」只有一行状态，**没有任何评分明细**。

后果：只有 JSON 能看到盲评结果，Markdown/CSV 消费者看不到任何分数。

---

## 3. 任务 A：九维评分完整性

### 3.1 规则单一来源

新增 `required_dimensions(set_version)`，以
`DIMENSION_SETS` + `REQUIRED_UNWEIGHTED_DIMENSIONS` + `dimension_weights()`
为唯一依据。若某维度"既无权重也未登记为 required-unweighted"，直接报
`AB_DIMENSION_UNCLASSIFIED`（500），让规则自相矛盾时**响亮失败**而不是静默降级。

### 3.2 三条强制规则

| 规则 | 修复前 | 修复后 |
|---|---|---|
| 完整性 | 缺维度静默接受 | `AB_SCORES_INCOMPLETE`，列出缺失项 |
| null | 跳过，等于漏交 | `AB_SCORE_INVALID` |
| 类型 | 已拒绝 bool/float/越界 | 保持，并有测试固定 |

`submit_preference` 在任何一侧不完整时**不写入任何数据**（`context_json` 保持不变）。

### 3.3 加权总分

`weighted_total()` 已要求完整；本轮补齐其与 `required_dimensions()` 的一致性，
并有测试断言"缺失维度不得被当作 0、不得重新归一化"。

### 3.4 API 层验证（真实 HTTP 请求）

18 条 API 测试全部经由 FastAPI `client` fixture，断言状态码与稳定错误码：

| 场景 | 状态码 | 错误码 |
|---|---|---|
| 完整九维提交 | 200 | — |
| A 侧缺一维 / B 侧缺一维 / 双侧缺 | 422 | `AB_SCORES_INCOMPLETE` |
| 缺 `film_structure` | 422 | `AB_SCORES_INCOMPLETE` |
| 传 null | 422 | `AB_SCORE_INVALID` |
| 传 true/false | 422 | `AB_SCORE_INVALID` |
| 传 4.5 / 2.0 | 422 | `AB_SCORE_INVALID` |
| 传 5 / -1 | 422 | `AB_SCORE_INVALID` |
| 未知维度 | 422 | `AB_SCORE_DIMENSION_UNKNOWN` |
| 二次提交 | 409 | `AB_ALREADY_SUBMITTED` |

无任何 500。

---

## 4. 任务 B：全格式导出

### 4.1 JSON

保持不变，字段齐全：`session_id / dimension_set / dimensions / weights / preference /
scores / weighted / note / at / reviewer / model_id / prompt_version /
input_digest / mapping`。既有 JSON 导出测试全部通过。

新增 `weighted` 字段：仅在九维完整时给出综合分，否则为 `null`。

### 4.2 Markdown

新增独立章节 **「故事线 A/B 盲评结果」**，每轮包含：

- **评审基本信息**：轮次、会话、维度版本、模型版本、Prompt 版本、输入指纹、评审时间、评审者
- **评分详情**：九维逐行表格（维度 / A 评分 / B 评分 / 权重），维度名读自真实配置
- **评审结论**：偏好、加权综合评分（不完整时为 N/A）、0 权重维度单独报告、版本说明、备注

关键约束：

- 空评分显示 `N/A`，**不伪造 0**；
- 多维度集并存时显著提示「不可直接比较」，**不合并平均**；
- 明写「仅有 1 位评价者时……不是人群胜率」。

### 4.3 CSV

- 保留原 9 个 claim 列**顺序与名称不变**；
- 追加 `record_type` 等 13 列，A/B 行标 `ab_score`，claim 行标 `claim`；
- 每轮每维度一行；
- `lineterminator="\r\n"`，RFC 4180 引号转义（中文、逗号、引号、换行均已测）；
- 空评分写 `N/A`，不写 0；
- 新旧评分体系按 `dimension_set` 列区分，不混算。

---

## 5. 任务 C：测试补齐

### 5.1 新增用例

| 文件 | 数量 | 覆盖 |
|---|---|---|
| `test_tsb372_review02_completeness.py` | 21 | 完整性、null、bool、float、越界、未知维度、加权、v1 兼容 |
| `test_tsb372_review02_api.py` | 18 | 真实 HTTP 请求的状态码与错误码 |
| `test_tsb372_review02_export.py` | 22 | JSON/Markdown/CSV 三格式、多轮、多版本、转义、不泄露 |
| 前端 `Evaluation.test.tsx` | +1 | 不完整评分阻断提交并提示缺失维度 |

后端合计新增 **61** 条；总数 2485 → **2551**（净增 66，含既有用例的参数化扩充）。

### 5.2 既有用例的处理（未删除、未跳过、未降断言）

新规则要求"提交必须九维齐全"，11 个既有用例原先只提交偏好或部分分数。
处理方式是**补齐数据**，不动断言：

| 文件 | 改动 |
|---|---|
| `test_tsb371_ab.py` | `_submit` 辅助补默认九维；显示揭盲用例改为完整且两侧不同的分数，并**新增**两条断言 |
| `test_tsb371r1_ab_resume.py` | 新增 `_body()` 辅助；`legacy` 会话按其 **v1 四维**评分（验证了跨版本拒绝） |
| `test_tsb371_g4_roundtrip.py` | 补齐九维 |
| `test_tsb372_gate02_c_blind_review.py` | 补齐九维 |
| `test_tsb372_review01_c_concurrency.py` | 补齐两侧 |
| `Evaluation.test.tsx` | 新增 `scoreAll()` 辅助 |

**无一条测试被删除或 skip。**

---

## 6. 反向验证

每项修复都临时撤销后确认测试失败，再恢复：

| 撤销的修复 | 触发失败 |
|---|---|
| 完整性检查（`missing = []`） | **14** |
| null 守卫 + 类型守卫 | **16** |
| Markdown A/B 章节 | **6** |
| CSV A/B 行 | **7** |
| 前端必评阻断 | **1** |

---

## 7. 历史数据保护

| 检查 | 结果 |
|---|---|
| 历史证据 SHA-256 | **14/14 一致** |
| 历史 A/B 会话数 | **5**，`INTEGRITY_PASS` |
| 是否迁移/补写 | **否** |
| 维度集 | 全部仍为 `1.0`（v1 四维） |

5 个会话中有 1 个（`a563f92c`）原本就是空评分 `{"A": {}, "B": {}}`。
经核对该状态**早于本轮**（`submission` 里就有空的 scores 键），非本次改动造成。
导出时它被渲染为 `N/A`，如实反映"该轮没有评分"。

---

## 8. 新增及修改文件清单

**新增**
- `backend/tests/test_tsb372_review02_completeness.py`
- `backend/tests/test_tsb372_review02_api.py`
- `backend/tests/test_tsb372_review02_export.py`
- `docs/RELEASE_TSB-372-R2-REVIEW-02.md`（本文件）

**修改**
- `backend/app/services/evaluation_ab.py` — `required_dimensions()`、`validate_scores()` 三规则、`experiment_results()` 按维度集隔离聚合
- `backend/app/services/evaluation_report.py` — `_ab_block()` 增权重/综合分、`_ab_markdown()`、`_ab_csv_rows()`、`to_csv()` 新表头
- `backend/tests/test_tsb371_ab.py`、`test_tsb371r1_ab_resume.py`、`test_tsb371_g4_roundtrip.py`、`test_tsb372_gate02_c_blind_review.py`、`test_tsb372_review01_c_concurrency.py`
- `frontend/src/pages/StorylineAB.tsx` — 必评阻断 + 缺失维度提示
- `frontend/src/pages/Evaluation.test.tsx` — `scoreAll()` 辅助 + 新用例

---

## 9. 尚未解决

| 项 | 状态 | 说明 |
|---|---|---|
| Docker 集成测试 | **NOT_APPLICABLE** | 本机无 Docker；按要求未安装 |
| `UP017` ruff 提示 | 既有 | `evaluation_ab.py` 基线即存在，未改动 |
| `experiment_results()` 多维度集混合 | 部分 | 现按 `dimension_sets` 隔离并给出 `dimension_scores_by_set`；但同一 group 内若真有两套维度集，`dimension_scores` 置空以免混算 |
| 历史空评分会话 | 既有数据 | 不补写，导出显示 `N/A` |
| 真人盲评 | **BLOCKED** | 需真人实际评分，非本轮范围 |
| 原生视频真实验证 | **BLOCKED** | 当前无可用视频模型 |

---

## 10. 环境说明

**Docker**：本机未安装（`docker` 命令不存在）。按任务书"不安装新环境、不伪造 PASS"，
标为 `NOT_APPLICABLE`。替代证据：CI 的 `Required FFmpeg` 两项（Windows + Ubuntu）+
5 个真实历史会话的只读审计。

---

## 11. 提交与 CI

| 项 | 值 |
| --- | --- |
| 起点基线 | `7467a5ce276739b7ecbf8331672b7d019d22bb6e` |
| 最终 SHA | `d13c8efc5a40cf7d2aa2c8a97313f5442f17a01c` |
| CI 运行 | [run 47296656276](https://github.com/sssssssssh/Travel_Storyboard/actions/runs/47296656276) |
| CI 结论 | `success`，7/7 |

| 作业 | 结论 |
| --- | --- |
| Backend (Python 3.11) × 2 OS | success |
| Backend (Python 3.13) × 2 OS | success |
| Required FFmpeg (ubuntu-latest) | success |
| Required FFmpeg (windows-latest) | success |
| Frontend | success |

该 run 的 `head_sha` 经复核与本地 HEAD 一致，未拼接其它 SHA 的结果。

---

## 12. 停止声明

按任务书第九节：

- **未**启动 GATE-02-D
- **未**开展新的真实视频模型实验
- **未**创建新的 A/B 盲评会话
- **未**修改任何已有历史评审
- 未扩大整改范围

**等待 ChatGPT 对最终 SHA 的独立代码审阅。**
