#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""End-to-end self test for citation-integrity.

Runs the real CLI as a subprocess (the same way the evaluation agent will),
on a fixed demo and on six synthetic cases.  It checks behaviour, not prose:

* the rendered manuscript and the rebuilt list agree (check.json ok);
* inserting a citation cascades the numbering of later citations;
* author-year manuscripts keep their markers and sort the list;
* an explicit merge block splits a duplicate cluster;
* invalid decisions are rejected visibly, never silently applied;
* an `output_contract` is copied to result.json top level (with a fallback for
  unmapped fields) and `check` accepts it;
* every supported bibliography format parses into the same fields.

Exit code 0 means every assertion passed.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
CLI = os.path.join(HERE, "cite.py")
DEMO = os.path.abspath(os.path.join(HERE, "..", "examples", "demo"))

FAILURES = []
PASSES = []


def check(name, condition, detail=""):
    if condition:
        PASSES.append(name)
        print("PASS  " + name)
    else:
        FAILURES.append(name + ((" :: " + detail) if detail else ""))
        print("FAIL  " + name + ((" :: " + detail) if detail else ""))


def run_cli(args):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, CLI] + args,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env, cwd=HERE,
    )


def read(path):
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


def load(path):
    return json.loads(read(path))


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def case_demo(root):
    out = os.path.join(root, "demo")
    proc = run_cli(["apply",
                    "--case", os.path.join(DEMO, "manuscript.md"),
                    "--manuscript", os.path.join(DEMO, "manuscript.md"),
                    "--library", os.path.join(DEMO, "library.bib"),
                    "--decisions", os.path.join(DEMO, "decisions.example.json"),
                    "--out", out])
    check("demo: exit code 0 or 1", proc.returncode in (0, 1), proc.stderr[-300:])
    result = load(os.path.join(out, "result.json"))
    check("demo: metrics", result["metrics"]["entries_total"] == 7
          and result["metrics"]["duplicate_clusters"] == 1
          and result["metrics"]["citations_inserted"] == 1,
          json.dumps(result["metrics"]))
    check("demo: check passes", load(os.path.join(out, "check.json"))["ok"] is True)
    text = read(os.path.join(out, "manuscript_edited.md"))
    check("demo: inserted marker sits before the period",
          re.search(r"6\.2 个百分点\[\d+\]。", text) is not None, text[:400])
    check("demo: reference list has five entries",
          read(os.path.join(out, "references.md")).count("[") >= 5)
    return result


def case_contract(root):
    """auto with a real case.json contract: fields at top level, check passes."""
    base = os.path.join(root, "contract")
    out = os.path.join(base, "out")
    case = os.path.join(base, "case.json")
    write(case, json.dumps({
        "case_id": "demo-contract",
        "output_contract": {
            "manuscript": "主稿件",
            "references": "文献表",
            "change_log": "改动记录",
            "figure_list": "图像清单（本 Skill 不产出）",
        },
    }, ensure_ascii=False))
    proc = run_cli(["auto", "--case", case,
                    "--manuscript", os.path.join(DEMO, "manuscript.md"),
                    "--library", os.path.join(DEMO, "library.bib"),
                    "--out", out])
    check("contract: auto runs without decisions",
          proc.returncode in (0, 1), proc.stderr[-300:])
    path = os.path.join(out, "result.json")
    if not os.path.isfile(path):
        check("contract: result.json exists", False, proc.stdout[-300:])
        return
    result = load(path)
    check("contract: fields are at the top level",
          result.get("manuscript") == "manuscript_edited.md"
          and result.get("references") == "references.md"
          and result.get("change_log") == "changes.json"
          and result.get("result") == "result.json",
          json.dumps({k: result.get(k) for k in ("manuscript", "references",
                                                 "change_log", "result", "summary")},
                     ensure_ascii=False))
    fallback = result.get("figure_list")
    check("contract: unmapped field points at an existing file",
          bool(fallback) and os.path.isfile(os.path.join(out, fallback)),
          str(fallback))
    check("contract: fallback is explained in contract_notes",
          "figure_list" in (result.get("contract_notes") or {}),
          json.dumps(result.get("contract_notes"), ensure_ascii=False))
    proc = run_cli(["check", "--case", case, "--out", out])
    check("contract: check exits 0", proc.returncode == 0, proc.stdout[-400:])


def case_cascade(root):
    base = os.path.join(root, "cascade")
    write(os.path.join(base, "paper.md"),
          "第二句有来源[2]。接下来这一句需要补引用。第四句有来源[1]。\n")
    write(os.path.join(base, "lib.bib"), """
@article{a, title={Alpha study}, author={Alpha, Ann}, journal={J1}, year={2020}, volume={1}, pages={1--2}}
@article{b, title={Beta study}, author={Beta, Bob}, journal={J2}, year={2021}, volume={2}, pages={3--4}}
@article{c, title={Gamma study}, author={Gamma, Carl}, journal={J3}, year={2022}, volume={3}, pages={5--6}}
""")
    write(os.path.join(base, "decisions.json"), json.dumps({
        "insertions": [{"sentence_id": "p001.s02", "keys": ["c"], "at": "sentence_end"}]
    }, ensure_ascii=False))
    out = os.path.join(base, "out")
    proc = run_cli(["apply", "--case", os.path.join(base, "paper.md"),
                    "--manuscript", os.path.join(base, "paper.md"),
                    "--library", os.path.join(base, "lib.bib"),
                    "--decisions", os.path.join(base, "decisions.json"),
                    "--out", out])
    result = load(os.path.join(out, "result.json"))
    text = read(os.path.join(out, "manuscript_edited.md"))
    check("cascade: run produced output", os.path.isfile(os.path.join(out, "result.json")),
          proc.stderr[-300:])
    check("cascade: numbering follows appearance",
          "第二句有来源[1]" in text and "补引用[2]" in text and "第四句有来源[3]" in text, text)
    check("cascade: check passes", load(os.path.join(out, "check.json"))["ok"] is True)
    check("cascade: insertion recorded", result["metrics"]["citations_inserted"] == 1)


def case_author_year(root):
    base = os.path.join(root, "ay")
    write(os.path.join(base, "paper.md"),
          "已有研究给出这一结论(Smith, 2020)。另一项工作验证了该机制(Lee & Park, 2021)。\n\n## References\n")
    write(os.path.join(base, "refs.json"), json.dumps([
        {"id": "smith2020", "type": "article-journal", "title": "A study of citation integrity",
         "author": [{"family": "Smith", "given": "John"}],
         "issued": {"date-parts": [[2020]]}, "container-title": "Journal of Tests",
         "volume": "12", "issue": "3", "page": "45-67", "DOI": "10.1000/abc"},
        {"id": "lee2021", "type": "article-journal", "title": "Verifying references at scale",
         "author": [{"family": "Lee", "given": "Anna"}, {"family": "Park", "given": "Min"}],
         "issued": {"date-parts": [[2021]]}, "container-title": "Research Methods",
         "volume": "8", "issue": "1", "page": "1-15", "DOI": "10.1000/def"},
    ], ensure_ascii=False))
    out = os.path.join(base, "out")
    proc = run_cli(["apply", "--case", os.path.join(base, "paper.md"),
                    "--manuscript", os.path.join(base, "paper.md"),
                    "--library", os.path.join(base, "refs.json"),
                    "--style", "author-year", "--out", out])
    text = read(os.path.join(out, "manuscript_edited.md"))
    refs = read(os.path.join(out, "references.md"))
    check("author-year: markers preserved",
          "(Smith, 2020)" in text and "(Lee & Park, 2021)" in text, text)
    check("author-year: list sorted by family",
          refs.index("LEE A") < refs.index("SMITH J"), refs[:300])
    check("author-year: check passes", load(os.path.join(out, "check.json"))["ok"] is True)


def case_merge_block(root):
    out = os.path.join(root, "block")
    decisions = os.path.join(root, "block.json")
    write(decisions, json.dumps({"merge_blocks": [["zhang2021", "zhang2020arxiv"]]}))
    run_cli(["apply", "--case", os.path.join(DEMO, "manuscript.md"),
             "--manuscript", os.path.join(DEMO, "manuscript.md"),
             "--library", os.path.join(DEMO, "library.bib"),
             "--decisions", decisions, "--out", out])
    result = load(os.path.join(out, "result.json"))
    check("merge block: entries split", result["metrics"]["entries_total"] == 8,
          json.dumps(result["metrics"]))
    check("merge block: no cluster remains", result["metrics"]["duplicate_clusters"] == 0)
    check("merge block: list keeps six cited entries",
          read(os.path.join(out, "references.md")).count("] ") == 6)


def case_bad_decisions(root):
    out = os.path.join(root, "bad")
    decisions = os.path.join(root, "bad.json")
    write(decisions, json.dumps({
        "insertions": [
            {"sentence_id": "p999.s99", "keys": ["zhang2021"]},
            {"sentence_id": "p003.s01", "keys": ["does-not-exist"]},
        ]
    }))
    proc = run_cli(["apply", "--case", os.path.join(DEMO, "manuscript.md"),
                    "--manuscript", os.path.join(DEMO, "manuscript.md"),
                    "--library", os.path.join(DEMO, "library.bib"),
                    "--decisions", decisions, "--out", out])
    rejected = load(os.path.join(out, "rejected_decisions.json"))
    result = load(os.path.join(out, "result.json"))
    check("bad decisions: both rejected", len(rejected) == 2, json.dumps(rejected, ensure_ascii=False))
    check("bad decisions: run is still complete", os.path.isfile(os.path.join(out, "manuscript_edited.md")))
    check("bad decisions: status is partial", result["status"]["state"] == "partial",
          str(result["status"]))
    check("bad decisions: nothing invented", result["metrics"]["citations_inserted"] == 0)


def case_formats(root):
    sys.path.insert(0, HERE)
    import cite_core as C
    ris = ("TY  - JOUR\nAU  - Smith, John\nAU  - Lee, Anna\nTI  - A RIS paper\n"
           "JO  - Journal of Tests\nPY  - 2020\nVL  - 3\nIS  - 1\nSP  - 10\nEP  - 20\n"
           "DO  - 10.1000/ris\nER  - \n")
    entries, _ = C.parse_library_text(ris, "x.ris")
    check("ris: two authors", len(entries[0]["authors"]) == 2, str(entries[0]["authors"]))
    check("ris: fields", entries[0]["year"] == "2020" and entries[0]["pages"] == "10-20"
          and entries[0]["doi"] == "10.1000/ris", json.dumps(entries[0], ensure_ascii=False))

    csl = json.dumps([{"id": "x", "type": "article-journal", "title": "A CSL paper",
                       "author": [{"family": "Doe", "given": "Jane"}],
                       "issued": {"date-parts": [[2019]]}, "DOI": "10.1000/csl"}])
    entries, _ = C.parse_library_text(csl, "x.json")
    check("csl: parsed", entries[0]["title"] == "A CSL paper" and entries[0]["year"] == "2019")

    enw = "%0 Journal Article\n%A Doe, Jane\n%T An EndNote paper\n%J Journal\n%D 2018\n%R 10.1000/enw\n"
    entries, _ = C.parse_library_text(enw, "x.enw")
    check("endnote: parsed", entries[0]["doi"] == "10.1000/enw" and entries[0]["year"] == "2018")

    nbib = "PMID- 123\nTI  - A PubMed paper\nAU  - Doe J\nDP  - 2017\nTA  - Journal\nLID - 10.1000/nbib [doi]\n"
    entries, _ = C.parse_library_text(nbib, "x.nbib")
    check("pubmed: parsed", entries[0]["title"] == "A PubMed paper" and entries[0]["doi"] == "10.1000/nbib")

    plain = "[1] SMITH J, LEE A. A plain reference[J]. Journal of Tests, 2016, 5(2): 1-9. DOI: 10.1000/plain.\n"
    entries, _ = C.parse_library_text(plain, "x.txt")
    check("plain gb/t: parsed", entries[0]["title"] == "A plain reference"
          and entries[0]["doi"] == "10.1000/plain" and entries[0]["year"] == "2016",
          json.dumps(entries[0], ensure_ascii=False))


def main():
    print("citation-integrity selftest")
    print("python", sys.version.split()[0], "| cli", CLI)
    root = os.path.join(os.path.abspath(os.path.join(HERE, "..")),
                        ".selftest-" + uuid.uuid4().hex[:8])
    os.makedirs(root, mode=0o755, exist_ok=True)
    try:
        if not os.path.isdir(DEMO):
            check("demo files exist", False, DEMO)
        else:
            case_demo(root)
            case_contract(root)
            case_merge_block(root)
            case_bad_decisions(root)
        case_cascade(root)
        case_author_year(root)
        case_formats(root)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print("")
    print("%d passed, %d failed" % (len(PASSES), len(FAILURES)))
    for failure in FAILURES:
        print(" - " + failure)
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    sys.exit(main())
