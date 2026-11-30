# citation-integrity

[![ci](https://github.com/jyy2450879182/citation-integrity-skill/actions/workflows/ci.yml/badge.svg)](https://github.com/jyy2450879182/citation-integrity-skill/actions/workflows/ci.yml)

**Auditable citation management for agents.** A small, deterministic Skill that treats every citation as a ledger entry, so in-text numbering and the reference list are rendered from the same source of truth — and every change can be traced back to a sentence, a bibliography record and a reason.

> 面向 Agent 的可审计引用管理 Skill：一份账本，两种渲染。给论断补引用、插入/删除后连锁重排编号、合并重复文献、转换 GB/T 7714-2015 与 APA 7、核验 DOI 与字段，并逐句留下“论断—来源”证据。正文编号与文末列表从同一份账本渲染，结构上不允许不同步。

---

## 为什么不是“让模型重写一遍引用”

引用管理的典型失败不是格式不会写，而是**状态不同步**：

| 常见失败 | 这个 Skill 的处理 |
|---|---|
| 插入一条文献后，后面所有编号没变 | 编号是账本条目的属性，插入后整体重排，正文与列表同时渲染 |
| 合并两条重复条目后，正文还指着被删的 key | 合并保留全部别名，旧 key 仍解析到规范条目 |
| 转成 GB/T 7714 后 DOI、卷期页丢了 | 字段映射表 + 缺失字段告警，不静默丢字段 |
| 编造一条“看起来很像”的文献 | 未知 key 只能变成可见占位符，不能凭空生成条目 |
| 说“已核验”但其实没查 | 只有 Crossref 返回匹配才写 `verified-online`，否则 `unverified` |
| 引用挂在整段末尾，而不是论断句 | 插入点是句末标点前的字符偏移，决策必须给出 `sentence_id` |

## 六个动作，一个流水线

| 挑战要求的动作 | 对应能力 |
|---|---|
| 引用插入与定位 | `audit` 找无引用的强论断，`decisions.insertions` 指定句末/从句末/锚点后 |
| 编号更新与交叉引用 | 账本重排 + 区间压缩（`[1-3,6]`）+ `check` 重新解析成品验证 |
| 文献去重与条目归并 | DOI / arXiv / 标题相似度 / 第一作者 / 年份差，证据可读、可被 `merge_blocks` 推翻 |
| 格式转换与字段补齐 | BibTeX、RIS、CSL-JSON、EndNote、PubMed、纯文本 → GB/T 7714-2015 / APA 7 |
| 来源核验与一致性 | DOI 形式、重复、测试前缀、字段完整性；可选 Crossref；条目级状态 |
| 正文—文献表一致 | 单一账本渲染，`check.json` 必须 `ok` 才判定通过 |

## 安装

无需安装，也没有第三方运行依赖：

```bash
git clone https://github.com/jyy2450879182/citation-integrity-skill.git
cd citation-integrity-skill
python3 scripts/selftest.py
```

要求 Python ≥ 3.9。`.docx` 读写需要 `python-docx`（可选；缺失时输入用标准库读 OOXML、输出跳过并注明）；`.pdf` 需要 fitz / pdfplumber / pypdf / `pdftotext` 之一（可选；全缺或无文字层则明确报 `failed`）。

## 快速开始

```bash
# 零决策兜底（评测最短路径）：不需要 decisions.json，产出全套文件
python3 scripts/cite.py auto --case /input/case.json --out /app/output
python3 scripts/cite.py check --case /input/case.json --out /app/output

# 提质路径：先审计，再让 Agent 写决策
python3 scripts/cite.py audit --case examples/demo/manuscript.md --out work
# 看 work/brief.md，把判断写进 work/decisions.json（示例见 examples/demo/decisions.example.json）
python3 scripts/cite.py apply --case examples/demo/manuscript.md \
        --decisions examples/demo/decisions.example.json --out out
python3 scripts/cite.py check --out out
```

没有决策文件也能跑：`apply` 会保留原有引用、只做绑定/去重/编号/格式化；`auto` 会额外插入高置信度匹配。

## 工作原理

```
manuscript.md ─┐
library.bib   ─┼─▶ parse ─▶ entries + citations + offsets
               │              │
               │              ├─ dedupe（并查集 + 证据）
               │              ├─ bind（数字/ key / 著者—年）
               │              └─ audit（缺口、候选、核验）
               ▼
        decisions.json ─▶ validate ─▶ ledger
                                     │  numbers = 首次出现顺序
                                     ├─▶ render manuscript（只改标记与文献表）
                                     └─▶ render references（GB/T 或 APA）
                                              │
                                         check（重新解析成品）
```

### 账本长什么样

```json
{
  "entries": [{"id": "zhang2021", "keys": ["zhang2021", "zhang2020arxiv"],
               "title": "Graph Neural Networks for Molecular Property Prediction",
               "doi": "10.1021/acs.jcim.0c01234", "aliases": ["..."],
               "merged_from": ["zhang2020arxiv"]}],
  "citations": [{"sentence_id": "p003.s03", "entry_ids": ["zhang2021"],
                 "start": 421, "end": 424, "kind": "numeric"}],
  "numbers": {"gilmer2017": 1, "goodfellow2016": 2, "zhang2021": 3},
  "clusters": [{"keys": ["zhang2021", "zhang2020arxiv"],
                "evidence": ["标题相似度 1.00 ≥ 0.90，第一作者同为 zhang，年份相差 ≤ 1"]}]
}
```

### 去重不是“相似就合并”

- 两个不同正式 DOI → 永不自动合并；
- 第一作者不同或年份差 ≥ 2 → 不合并；
- arXiv DOI 与正式 DOI 共存、标题 ≥ 0.88、第一作者一致 → 合并并保留正式版；
- 每个合并都写入证据；`merge_blocks` 可以推翻任何自动合并。

## 支持的格式

| 输入 | 说明 |
|---|---|
| 稿件 | Markdown、LaTeX、纯文本、DOCX（可选 python-docx，缺失时标准库读 OOXML）、PDF（可选 fitz/pdfplumber/pypdf/pdftotext） |
| 引用标记 | `[1]`、`[1,3-5]`、`[@key]`、`\cite{a,b}`、`(Smith, 2020)` |
| 文献库 | BibTeX、RIS、CSL-JSON、EndNote、PubMed NBIB、GB/T 纯文本列表 |
| 输出 | GB/T 7714-2015（顺序编码制）、APA 7、BibTeX；输入为 DOCX 时额外产出 DOCX |

## 质量保证

```bash
python3 -m unittest discover -s tests -v   # 48 unit tests
python3 scripts/selftest.py               # 30 end-to-end assertions
```

自测覆盖：演示案例全流程、`output_contract` 顶层映射、插入后编号连锁、著者—出版年样式、合并阻断、非法决策被拒、六种文献格式解析。CI 在 Python 3.9 / 3.11 / 3.12 上跑同一套测试。

`check` 会重新解析渲染后的成品，验证：

- 每个正文编号都能在文献表中找到；
- 文献表里每条被引条目都在正文出现；
- 编号从 1 开始连续；
- 文献表没有重复 DOI；
- `result.json` 顶层契约字段指向的文件真实存在，且 `case.json.output_contract` 的字段都在顶层。

## 目录

```
SKILL.md                  Agent 调用说明（frontmatter + 流程 + schema）
scripts/cite.py           CLI：audit / apply / auto / check / selftest
scripts/cite_core.py      解析层：稿件偏移、六种文献格式、规范化
scripts/cite_ops.py       账本：去重、绑定、插入、编号、核验、词面证据
scripts/cite_render.py    GB/T 7714-2015、APA 7、成品与 result.json
scripts/selftest.py       端到端断言
tests/                    单元测试
reference/lexicon.json     112 组中英概念桥（可审计、可扩展）
examples/demo/            可复现的最小案例（非正式答案）
```

## 已知限制

- 论断—来源判断是**词面证据**（含中英概念桥），不是语义蕴含；报告会标注 `method` 与 `source`，可用 `claim_verdicts` 覆盖。
- 扫描件与图片中的文献不解析；需先 OCR。`.pdf` 只取文字层，公式与版面结构不还原。
- DOCX 输出保留段落文本与标题层级，不保留复杂样式、批注与修订；`python-docx` 缺失时跳过 DOCX 输出并写入 `result.json` 的 `output_notes`。
- `result.json` 顶层 `references` 是文献表路径，结构化条目在 `reference_entries`。
- LaTeX 的编号由编译器决定，`check` 不做数字连续性检查。
- 文末列表之后的附录会被视为文献表的一部分；结构特殊时请显式指定裁剪后的稿件。

## 许可

MIT，见 [LICENSE](LICENSE)。
