# 演示案例（示意，不是正式案例答案）

这是一份**合成**的中文小型综述，用来演示 Skill 的完整流程；文献条目也是合成的，用于覆盖去重、格式转换与核验分支。它不是赛事正式案例，也不冒充正式结果。

| 文件 | 用途 |
|---|---|
| `manuscript.md` | 6 条文末 GB/T 列表 + 8 处数字引用（顺序故意打乱），含 2 条无引用的强论断 |
| `library.bib` | 8 条 BibTeX，含 1 组“正式版 + arXiv 预印本”重复、1 条测试 DOI、1 条未被引用 |
| `decisions.example.json` | 示意决策：在 Tox21 句末插入 `zhang2021`，并覆盖一条论断判定 |

## 复现

```bash
cd examples/demo
python3 ../../scripts/cite.py audit --case manuscript.md --out work
python3 ../../scripts/cite.py apply --case manuscript.md \
        --decisions decisions.example.json --out out
python3 ../../scripts/cite.py check --out out
```

预期（当前实现）：

- 8 条 BibTeX + 6 条文末条目 → 去重为 **7 条**，其中 `zhang2021` 与 `zhang2020arxiv` 合并为 1 条；
- 正文 `[3][4][1][2][5][6][1,5]` → 按首次出现重排为 `[1]..[5]`（Gilmer=1、Goodfellow=2、Zhang=3、Li=4、Chen=5）；
- Tox21 句末插入 1 条引用；
- 文献表重建为 5 条；`fake2023`、`du2023` 未被引用，不进入成品文献表，但在 `report.md` 中标注；
- `check.json` 的 `ok` 为 true。

## 说明

- `expected/` 是当前版本跑出来的示意产物（`manuscript_edited.md`、`references.md`、`result.json`、`report.md`、`check.json`），用于快速查看输出形态；以实际运行为准。
- 示例中的 DOI 多为真实格式但指向示例记录（`10.5555/` 为测试前缀），`verification.json` 会标 `suspect` 或 `unverified`，这是预期行为。
- `decisions.example.json` 的 `sentence_id` 绑定当前 `manuscript.md` 的切分结果；改动稿件后请重新 `audit` 获取新的 id。
