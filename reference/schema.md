# 数据契约

所有文件均为 UTF-8 JSON；路径相对输出目录。

## decisions.json

```json
{
  "style": "numeric",
  "target": "gbt7714-2015",
  "insertions": [
    {"sentence_id": "p005.s02", "keys": ["zhang2021"], "at": "sentence_end",
     "anchor": "", "note": "为什么是这条"}
  ],
  "merge_blocks": [["keyA", "keyB"]],
  "merge_forces": [["keyC", "keyD"]],
  "claim_verdicts": [
    {"sentence_id": "p003.s04", "key": "li2022",
     "verdict": "weak_overlap", "reason": "人工判断理由"}
  ],
  "auto_insert": false
}
```

- `style`：`numeric` | `author-year`，缺省时按稿件已有标记推断。
- `target`：`gbt7714-2015` | `apa7`，缺省按 task.md 关键词推断，否则 GB/T。
- `at`：`sentence_end` | `clause_end` | `after`；`after` 需要 `anchor`。
- `verdict`：`strong_overlap` | `partial_overlap` | `weak_overlap` | `no_overlap` | `cannot_assess` | `unverified`。

## result.json

固定字段：`case_id`、`status`、`outputs`、`evidence`、`uncertainties`；扩展字段：`summary`、`metrics`、`reference_entries`、`citations`、`support`、`verification`、`duplicates`、`changes`、`warnings`、`claim_candidates`、`check`、`source`、`contract`、`contract_notes`、`contract_unmapped`、`output_notes`。**顶层还会出现默认产物字段和 `case.json.output_contract` 的每个字段名。**

```json
{
  "case_id": "case-001",
  "status": {"state": "ok|partial|failed", "notes": ["..."]},
  "summary": "中文摘要",
  "outputs": {
    "manuscript": "manuscript_edited.md",
    "manuscript_docx": "manuscript_edited.docx",
    "references": "references.md",
    "bibliography": "references.bib",
    "ledger": "ledger.json",
    "changes": "changes.json",
    "report": "report.md",
    "check": "check.json",
    "verification": "verification.json",
    "result": "result.json"
  },
  "metrics": {
    "entries_total": 7, "entries_cited": 5, "entries_uncited": 2,
    "citations_total": 9, "citations_inserted": 1,
    "duplicate_clusters": 1, "missing_entries": 0, "review_required": 6
  },
  "reference_entries": [
    {"number": 1, "id": "gilmer2017", "key": "gilmer2017", "title": "...",
     "year": "2017", "type": "inproceedings", "doi": "", "formatted": "..."}
  ],
  "citations": [
    {"sentence_id": "p003.s01", "kind": "numeric", "inserted": false,
     "entry_ids": ["gilmer2017"], "numbers": [1], "keys": ["gilmer2017"]}
  ],
  "support": [
    {"sentence_id": "p003.s01", "sentence": "...", "key": "gilmer2017",
     "score": 0.0, "verdict": "cannot_assess", "reason": "...", "source": "heuristic"}
  ],
  "evidence": [
    {"sentence_id": "p003.s01", "sentence": "...", "key": "gilmer2017",
     "verdict": "cannot_assess", "reason": "...", "source": "heuristic"}
  ],
  "verification": [
    {"id": "gilmer2017", "key": "gilmer2017", "doi": "", "state": "unverified",
     "issues": [{"level": "info", "code": "unverifiable", "message": "..."}],
     "online": {"status": "skipped"}}
  ],
  "duplicates": [
    {"canonical": "zhang2021", "keys": ["zhang2021", "zhang2020arxiv"],
     "evidence": ["标题相似度 1.00 ..."], "merged_from": ["zhang2020arxiv"]}
  ],
  "changes": [
    {"type": "insert-citation", "sentence_id": "p005.s02", "after": "[3]", "keys": ["zhang2021"]},
    {"type": "renumber-citation", "sentence_id": "p003.s01", "before": "[3]", "after": "[1]"}
  ],
  "uncertainties": ["..."],
  "warnings": ["..."],
  "claim_candidates": [
    {"sentence_id": "p005.s02", "auto_key": null,
     "top": [{"key": "zhang2021", "score": 0.25, "signals": {"...": "..."}}]}
  ],
  "check": {"ok": true, "problems": [], "warnings": []},
  "source": {"manuscript": "manuscript.md", "libraries": ["library.bib"],
             "manuscript_format": "markdown", "style": "numeric",
             "target": "gbt7714-2015", "mode": "apply"},
  "output_notes": ["python-docx 不可用，已跳过 .docx 输出（Markdown 稿仍可用）"],
  "manuscript": "manuscript_edited.md",
  "references": "references.md",
  "change_log": "changes.json",
  "result": "result.json",
  "contract": {"字段名": "产物路径"},
  "contract_notes": {"字段名": "无法映射的原因与兜底文件"},
  "contract_unmapped": ["无法映射的字段"]
}
```

`manuscript`、`references`、`change_log`、`result` 是默认产物字段：即使 `case.json` 没有 `output_contract` 也会写（存在真实产物时）；`summary` 是摘要文本，不是路径。结构化文献条目在 `reference_entries`，顶层 `references` 始终是文献表**文件路径**。

### output_contract 映射

`output_contract` 可为 dict（键为字段名）或 list（字符串或含 `name/field/key/output/id` 的对象）。每个字段名**直接写到 `result.json` 顶层**：

| 字段名关键词 | 指向 |
|---|---|
| `verif` / `校验` / `核验` | `verification.json` |
| `bibliograph` / `reference` / `bib` / `ref` / `文献` / `引用` | `references.md` |
| `manuscript` / `draft` / `paper` / `article` / `document` / `text` / `稿件` / `正文` / `论文` | `manuscript_edited.md`（或 `.tex` / `.txt`） |
| `ledger` / `账本` | `ledger.json` |
| `change` / `diff` / `log` / `修改` / `改动` / `变动` | `changes.json` |
| `check` / `自检` | `check.json` |
| `report` / `报告` | `report.md` |
| `result` / `json` / `结果` / `数据` | `result.json` |
| `summary` / `abstract` / `摘要` / `总结` | `summary` 文本（不是路径） |
| `status` / `状态`（与固定字段同名） | 保留结构化 `status`，冲突写入 `contract_notes` |

无法映射或目标文件不存在 → 指向存在的兜底文件（`report.md`，否则 `result.json`），并写入 `contract_unmapped` 与 `contract_notes`，**不写 `null`**。契约字段与固定结构字段（`status`、`outputs`、`evidence`、`uncertainties`）同名时保留结构化值，冲突同样写入 `contract_notes`。

`status.state`：

- `ok`：产物通过自检，没有结构性告警；
- `partial`：有解析告警、被拒决策、缺失条目或 `suspect` 条目，但产物仍可用；
- `failed`：找不到/读不了稿件（含 `.pdf` 无可用解析器或无文字层），只有 `result.json`。

`support.verdict` 与 `source` 必须成对阅读：`source=heuristic` 表示词面证据，`source=agent` 表示人工/Agent 判断。

## ledger.json

```json
{
  "case_id": "...",
  "entries": [
    {"id": "zhang2021", "keys": ["zhang2021", "zhang2020arxiv"],
     "type": "article", "title": "...", "authors": ["Zhang, Yu"],
     "year": "2021", "container": "...", "volume": "61", "issue": "3",
     "pages": "1123-1135", "doi": "10.1021/...", "aliases": ["..."],
     "merged_from": ["zhang2020arxiv"], "source": "library.bib",
     "source_format": "bibtex", "parse_quality": "high"}
  ],
  "citations": [
    {"kind": "numeric", "start": 421, "end": 424, "raw": "[3]",
     "sentence_id": "p003.s03", "entry_ids": ["zhang2021"],
     "inserted": false, "numbers": [3], "keys": []}
  ],
  "numbers": {"zhang2021": 3},
  "order": ["gilmer2017", "goodfellow2016", "zhang2021"],
  "clusters": ["..."],
  "uncited": ["du2023", "fake2023"]
}
```

## audit 目录

| 文件 | 契约 |
|---|---|
| `brief.md` | 给 Agent 的紧凑摘要：统计、告警、去重候选、逐句候选、下一步 |
| `candidates.json` | `sentence_id`、原句、top3 候选（key/score/signals）、`auto_key` |
| `duplicates.json` | 去重簇：规范条目、别名、证据 |
| `verification.json` | 同 result.json 的 verification |
| `decisions.template.json` | 可直接编辑的决策模板 |
| `audit.json` | 统计、路径、警告、推断出的 style/target |

## changes.json

每条改动：

```json
{"type": "insert-citation|renumber-citation|rebuild-reference-list|append-reference-list",
 "sentence_id": "p005.s02", "before": "[3]", "after": "[1,4]",
 "entry_ids": ["zhang2021"], "keys": ["zhang2021"], "note": "..."}
```

## check.json

```json
{"ok": true, "problems": [], "warnings": []}
```

`problems` 非空即 `ok=false`：正文缺号、正文出现文献表外编号、文献表重复 DOI，以及以下契约检查：

- `result.json` 顶层任何以 `.md/.markdown/.json/.txt/.docx/.tex` 结尾的字符串必须指向输出目录中真实存在的文件；
- `case.json.output_contract` 声明的每个字段必须出现在 `result.json` 顶层；
- `case_id` 必须与 `case.json` 一致。
