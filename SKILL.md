---
name: citation-integrity
description: 在真实稿件与文献库上完成引用插入、编号连锁更新、文献去重、GB/T 7714-2015 与 APA 7 格式转换、DOI/字段核验，以及逐句“论断—来源”词面核对；每处引用都绑定到可追溯的账本条目，交付可编辑稿件、同步文献表、改动日志与结构化 result.json。当任务涉及参考文献、引用管理、编号重排、文献去重、引用格式或引用核验时使用。
---

# citation-integrity：一份账本，两种渲染

引用管理的失败通常不是“不会写格式”，而是**正文和文末各改各的**：插入后编号不跟着动、合并后正文还指着被删的条目、转换后 DOI 丢了。这个 Skill 先建一份**引用账本**（谁被引、引在哪句、依据是什么），正文编号与文末列表都从账本渲染，结构上保证两边一致。

```
稿件 + 文献库
   │  audit：解析、绑定、去重、找缺口
   ▼
work/brief.md + candidates.json + decisions.template.json
   │  Agent 只做语义判断（哪条文献支撑哪句话）
   ▼
decisions.json
   │  apply：校验决策 → 账本 → 编号 → 渲染
   ▼
manuscript_edited.md + references.md + result.json + report.md
```

## 评测最短路径（先跑这一条）

```bash
python3 scripts/cite.py auto --case /input/case.json --out /app/output
python3 scripts/cite.py check --case /input/case.json --out /app/output   # 退出码 0 才算交付完整
```

`auto` 不需要 decisions.json，也不需要 Agent 先做语义判断：一次完成输入发现、解析、绑定、去重、编号与渲染，只自动插入高置信度（词面覆盖 ≥ 0.45 且领先第二名 ≥ 0.15）引用，其余写进 `uncertainties`；没有文献库、契约或 PDF/DOCX 可选库时也降级产出并说明，不伪造。`check` 有问题按 stdout 的 `problems` 修；时间允许再走下面的 audit → decisions → apply 提质。

## 何时使用

- 给稿件的论断补引用，或检查引用是否落在真正需要来源的那句话上。
- 插入、删除、调序、合并章节之后，重排正文编号与文末列表。
- 合并重复文献（中英文题名、预印本/正式版、不同数据库导出）。
- 在 BibTeX / RIS / CSL-JSON / EndNote / PubMed / 纯文本之间转换，输出 GB/T 7714-2015 或 APA 7。
- 核验条目真实性、字段完整性，逐句判断正文论断与所引文献是否对得上。

不适用：从零写论文、只做 PDF 版面解析（用对应的写作/解析类 Skill）。

## 输入

优先读 `/input/case.json`，自动在 case 同目录、`/input`、`./input` 中查找：

| 类型 | 扩展名 | 说明 |
|---|---|---|
| 稿件 | `.md` `.markdown` `.tex` `.txt` `.docx` `.pdf` | `.docx` 缺 python-docx 时用标准库读 OOXML；`.pdf` 需 fitz/pdfplumber/pypdf/`pdftotext` 之一，全缺或无文字层则 `status=failed`，不伪造 |
| 文献库 | `.bib` `.ris` `.json`(CSL) `.enw` `.nbib` | 可给多个，自动合并去重 |
| 稿件内文献表 | 文末 `## 参考文献` / `References` 段落 | 没有独立文献库时直接从稿件解析 |

也可以用 `--manuscript PATH` 和 `--library PATH`（可重复）显式指定；显式参数优先于自动发现。

## 提质流程：audit → decisions → apply

时间充足时先审计、由 Agent 做语义判断，再应用决策；自动插入不代替人工判断：

```bash
# 1) 审计：不改原稿，产出 brief.md / candidates.json / decisions.template.json
python3 scripts/cite.py audit --case /input/case.json --out /app/work

# 2) Agent 读 /app/work/brief.md，把语义判断写进 /app/work/decisions.json
#    只填有把握的；没填的会保留原状并在报告中标注

# 3) 应用：校验决策 → 重建账本 → 重排编号 → 渲染成品
python3 scripts/cite.py apply --case /input/case.json \
        --decisions /app/work/decisions.json --out /app/output

# 自检（编号是否连续、正文与文献表是否互指）
python3 scripts/cite.py check --out /app/output
```

时间紧或只需要格式/编号时，直接用上面的 `auto`：只自动插入高置信度匹配，其余标注待复核。

## decisions.json

```json
{
  "style": "numeric",
  "target": "gbt7714-2015",
  "insertions": [
    {"sentence_id": "p005.s02", "keys": ["zhang2021"],
     "at": "sentence_end", "note": "AUC 0.85 取自该文摘要"}
  ],
  "merge_blocks": [["zhang2021", "zhang2020arxiv"]],
  "merge_forces": [],
  "claim_verdicts": [
    {"sentence_id": "p003.s04", "key": "li2022",
     "verdict": "weak_overlap", "reason": "综述覆盖主题，但该判断需人工确认"}
  ],
  "auto_insert": false
}
```

| 字段 | 约束 |
|---|---|
| `style` | `numeric`（顺序编码制）或 `author-year`（著者—出版年） |
| `target` | `gbt7714-2015` 或 `apa7` |
| `insertions[].sentence_id` | 必须来自 `candidates.json` / `brief.md`，否则整条被拒 |
| `insertions[].keys` | 必须存在于文献库；不存在的 key 会让该条被拒，不会编造条目 |
| `insertions[].at` | `sentence_end`（默认，句末标点前）/ `clause_end`（最后一个逗号前）/ `after`（配合 `anchor` 字符串） |
| `merge_blocks` | 明确**拒绝**自动合并的 key 对；优先于相似度规则 |
| `merge_forces` | 明确要求合并的 key 对；仍受“不同正式 DOI 不合并”硬规则约束 |
| `claim_verdicts` | 覆盖启发式判定；`verdict` 记为 `source: agent` |
| `auto_insert` | `true` 时在 `insertions` 之外再插入高置信度匹配 |

所有被拒决策写入 `rejected_decisions.json`，并计入 `status=partial`。

## 输出

| 文件 | 内容 |
|---|---|
| `manuscript_edited.md` / `.tex` / `.txt` | 可继续编辑的稿件；除引用标记与文末文献表外，正文逐字保留 |
| `manuscript_edited.docx` | 输入为 `.docx` 时额外产出；python-docx 缺失则跳过并在 `result.json` 的 `output_notes` 注明，不阻断 |
| `references.md` | 重建后的文献表（GB/T 7714-2015 或 APA 7） |
| `references.bib` | 去重后的 BibTeX，便于 LaTeX 或文献管理器继续使用 |
| `result.json` | 结构化结果：case_id、状态、输出路径、引用、文献、去重、核验、改动、不确定性；并把契约字段写到顶层 |
| `report.md` | 中文报告：做了什么、核验结果、逐句对应关系、限制 |
| `ledger.json` | 账本快照：条目、别名、key 映射、引用位置、编号 |
| `changes.json` | 每条改动的 before/after 与依据 |
| `check.json` | 自检结果（`ok` 为 true 才算编号一致） |
| `verification.json` | 条目级核验：DOI 形式、字段缺口、疑似占位、可选 Crossref 结果 |
| `rejected_decisions.json` | 未通过校验的决策与原因 |

`result.json` 固定含 `case_id`、`status`、`outputs`、`evidence`、`uncertainties`，并把 `case.json` 的 `output_contract` 每个字段名**直接写到顶层**；映射不到的字段指向一个存在的兜底文件并写进 `contract_notes`，不写 `null`。没有契约时也补 `manuscript`、`references`、`change_log`、`summary`、`result` 五个默认顶层字段。`check` 会验证这些顶层字段指向的文件真实存在，缺失即退出码 1。

## 三条保证

1. **编号同源**：正文编号与文末列表都由 `ledger.numbers` 渲染，插入/删除/合并后一起变；`check` 会重新解析成品，发现缺号或指向不存在条目就报错。
2. **改动留痕**：每条引用都有 `sentence_id`、字符偏移、条目 id 与改动前后值；去重簇保留证据（DOI、标题相似度、第一作者、年份差）。
3. **不编造**：未知 key 保留为 `[缺失条目：key]` 占位并记入不确定性；无法核验的条目写 `unverified`，不写成“已核验”。

## 去重判据（可解释、可推翻）

| 情形 | 处理 |
|---|---|
| DOI 完全相同 | 合并 |
| 一方是 arXiv DOI、另一方是正式 DOI，标题相似度 ≥ 0.88，第一作者一致 | 合并，保留正式版为规范条目 |
| 标题相似度 ≥ 0.90，第一作者相同，年份差 ≤ 1 | 合并 |
| 标题相似度 ≥ 0.97，作者不冲突，年份差 ≤ 1 | 合并 |
| 两个不同正式 DOI | **不合并**（硬规则） |
| 第一作者不同，或年份差 ≥ 2 | **不合并** |
| Agent 写了 `merge_blocks` | 不合并，证据里注明“用户拒绝” |

合并时保留全部别名 key，正文里任一旧 key 仍能解析到规范条目。

## 兼容与异常

- 无文末文献表但有数字引用：按文献库顺序绑定并写告警（`请复核`），不静默猜测。
- 文末列表条目匹配不到文献库：按稿件原文保留为独立条目，标 `medium/low` 解析质量。
- 文献库为空：只用稿件文末列表，仍可完成格式化、去重与编号。
- DOI 不合法、重复、使用 `10.5555/` 等测试前缀：标 `suspect`，写入报告。
- 网络不可用：默认离线核验；`--online` 才访问 Crossref，失败只记 `unavailable`，不阻断交付。
- `.docx` 缺少 python-docx：输入用标准库读 OOXML 正文；输出 `.docx` 跳过并在 `result.json` 的 `output_notes` 注明，不阻断。
- `.pdf` 依次尝试 fitz → pdfplumber → pypdf → `pdftotext`；全缺或没有文字层时 `status=failed` 并说明原因，不伪造（扫描件需先 OCR）。

## 论断—来源核对（词面证据，不是真值判断）

中文稿件引英文文献时，用 `reference/lexicon.json` 的 112 组中英概念桥做词面覆盖：

- `strong_overlap` ≥ 0.45：标题/摘要词面覆盖较高；
- `partial_overlap` ≥ 0.22；`weak_overlap` ≥ 0.08；
- `no_overlap`：有概念桥但完全没有交集，值得人工看一眼；
- `cannot_assess`：中英语言差且无可用概念桥；
- `unverified`：条目缺失。

这是**检索证据**，不是“该文献支持该结论”的证明；报告写明 `method`/`source`，Agent 可用 `claim_verdicts` 覆盖并给出理由。

## 最小示例

```bash
cd examples/demo
python3 ../../scripts/cite.py audit --case manuscript.md --out work
python3 ../../scripts/cite.py apply --case manuscript.md \
        --decisions decisions.example.json --out out
python3 ../../scripts/cite.py check --out out
```

示例：6 条文末文献 + 8 条 BibTeX 合并为 7 条（预印本与正式版合并 1 条），正文编号重排为 `[1]..[5]`，并在 Tox21 句末插入一条引用。`decisions.example.json` 是**示意输入**，不是正式答案。

## 依赖与自测

- Python ≥ 3.9，仅标准库；`python-docx` 与 PDF 解析库可选。
- `python3 scripts/selftest.py`：30 项端到端断言（演示案例、契约顶层映射、编号连锁、著者—出版年、合并阻断、非法决策、六种文献格式）。
- `python3 -m unittest discover -s tests`：48 项单元测试。

## 限制

- 论断—来源只做词面证据；不做语义蕴含判断，不替代领域专家。
- 扫描件、图片中的参考文献不解析；请先 OCR 或提供文本。
- `.docx` 输出保留段落文本与标题层级，不保留复杂样式、批注与修订痕迹。
- `result.json` 的 `references` 顶层字段是**文献表路径**，结构化条目在 `reference_entries`。
- LaTeX 稿件保留 `\cite{key}`，编号由 `thebibliography` 顺序或 BibTeX 决定；`check` 不对 LaTeX 做数字连续性检查。
- 文末列表之后的附录内容会被视为文献表的一部分；如稿件结构特殊，请先用 `--manuscript` 指向裁剪后的稿件。
