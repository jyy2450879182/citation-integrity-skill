#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Engineering hardening tests (stdlib unittest, no network).

Covers the failure modes that break an evaluation run even when the citation
logic itself is correct:

* ``case.json.output_contract`` fields must be readable at result.json top level;
* a run without any contract / decisions must still expose default fields;
* an unmapped contract field must point at an existing file, never ``null``;
* PDF input needs one of fitz / pdfplumber / pypdf / pdftotext and must fail
  honestly when none is installed or no text layer exists;
* DOCX input/output degrade gracefully without python-docx;
* ``check`` notices a top-level field that points at a missing file;
* ``auto`` with zero decisions produces every promised artifact;
* SKILL.md keeps the one-command evaluation path at the top and stays small.
"""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from xml.sax.saxutils import escape

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import cite
import cite_render as R  # noqa: E402

DEMO_MANUSCRIPT = os.path.join(ROOT, "examples", "demo", "manuscript.md")
OUTPUTS = {
    "manuscript": "manuscript_edited.md",
    "references": "references.md",
    "bibliography": "references.bib",
    "ledger": "ledger.json",
    "changes": "changes.json",
    "verification": "verification.json",
    "report": "report.md",
    "result": "result.json",
    "check": "check.json",
}
_MISSING = object()


def tmpdir(test):
    base = tempfile.mkdtemp(prefix="cite-harden-")
    test.addCleanup(shutil.rmtree, base, True)
    return base


def write(path, text):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def read(path):
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


def load(path):
    return json.loads(read(path))


def touch_outputs(base, names=("manuscript_edited.md", "references.md",
                               "changes.json", "verification.json", "report.md")):
    for name in names:
        write(os.path.join(base, name), "placeholder\n")


def base_result():
    return {
        "case_id": "case-001",
        "status": {"state": "ok", "notes": []},
        "summary": "中文摘要文本",
        "outputs": dict(OUTPUTS),
        "uncertainties": ["一条不确定性"],
        "evidence": [{"sentence_id": "p001.s01", "key": "k"}],
    }


# ---------------------------------------------------------------------------
# output_contract
# ---------------------------------------------------------------------------

class ContractTopLevelTests(unittest.TestCase):
    def test_contract_fields_are_written_at_top_level(self):
        base = tmpdir(self)
        touch_outputs(base)
        result = base_result()
        case = {"output_contract": {
            "manuscript": "主稿件",
            "references": "文献表",
            "change_log": "改动日志",
            "result": "结构化结果",
        }}
        R.apply_contract(result, case, OUTPUTS, base)
        self.assertEqual(result["manuscript"], "manuscript_edited.md")
        self.assertEqual(result["references"], "references.md")
        self.assertEqual(result["change_log"], "changes.json")
        self.assertEqual(result["result"], "result.json")
        self.assertNotIn(None, [result[field] for field in case["output_contract"]])
        self.assertEqual(result["contract"]["manuscript"], "manuscript_edited.md")

    def test_contract_accepts_a_list_and_summary_stays_text(self):
        base = tmpdir(self)
        touch_outputs(base)
        result = base_result()
        case = {"output_contract": [
            "manuscript", {"name": "references"}, "summary", "verification",
        ]}
        R.apply_contract(result, case, OUTPUTS, base)
        self.assertEqual(result["manuscript"], "manuscript_edited.md")
        self.assertEqual(result["references"], "references.md")
        self.assertEqual(result["verification"], "verification.json")
        # summary is prose, not a path; it must not be replaced by a filename
        self.assertEqual(result["summary"], "中文摘要文本")

    def test_default_fields_without_any_contract(self):
        base = tmpdir(self)
        touch_outputs(base)
        result = base_result()
        R.apply_contract(result, {}, OUTPUTS, base)
        self.assertEqual(result["manuscript"], "manuscript_edited.md")
        self.assertEqual(result["references"], "references.md")
        self.assertEqual(result["change_log"], "changes.json")
        self.assertEqual(result["result"], "result.json")
        self.assertEqual(result["summary"], "中文摘要文本")
        self.assertEqual(result["contract"], {})
        self.assertEqual(result["contract_unmapped"], [])

    def test_contract_single_wrapper_is_expanded(self):
        base = tmpdir(self)
        touch_outputs(base)
        result = base_result()
        case = {"output_contract": {"required": ["manuscript", "references"]}}
        R.apply_contract(result, case, OUTPUTS, base)
        self.assertEqual(result["manuscript"], "manuscript_edited.md")
        self.assertEqual(result["references"], "references.md")
        self.assertNotIn("required", result["contract"])

    def test_unmapped_field_falls_back_to_an_existing_file(self):
        base = tmpdir(self)
        touch_outputs(base)
        result = base_result()
        case = {"output_contract": {"figure_list": "图目录", "unknown_note": "说明"}}
        R.apply_contract(result, case, OUTPUTS, base)
        for field in ("figure_list", "unknown_note"):
            self.assertIsNotNone(result[field])
            self.assertIsInstance(result[field], str)
            self.assertTrue(os.path.isfile(os.path.join(base, result[field])))
            self.assertIn(field, result["contract_unmapped"])
            self.assertIn(field, result["contract_notes"])

    def test_structural_fields_are_not_overwritten(self):
        base = tmpdir(self)
        touch_outputs(base)
        result = base_result()
        case = {"output_contract": {"status": "状态", "evidence": "证据"}}
        R.apply_contract(result, case, OUTPUTS, base)
        self.assertIsInstance(result["status"], dict)
        self.assertEqual(result["status"]["state"], "ok")
        self.assertIsInstance(result["evidence"], list)
        self.assertEqual(len(result["evidence"]), 1)
        self.assertIn("status", result["contract_notes"])
        self.assertIn("evidence", result["contract_notes"])


# ---------------------------------------------------------------------------
# PDF input
# ---------------------------------------------------------------------------

def fake_pdf(base, payload=b"%PDF-1.4\n% not a real pdf\n"):
    path = os.path.join(base, "paper.pdf")
    with open(path, "wb") as handle:
        handle.write(payload)
    return path


class PDFInputTests(unittest.TestCase):
    def test_pdf_without_any_reader_fails_honestly(self):
        base = tmpdir(self)
        pdf = fake_pdf(base)
        out = os.path.join(base, "out")
        original = cite.available_pdf_providers
        cite.available_pdf_providers = lambda: []
        try:
            code, result = cite.run(pdf, out, mode="auto", manuscript_override=pdf)
        finally:
            cite.available_pdf_providers = original
        self.assertEqual(code, 2)
        self.assertEqual(result["status"]["state"], "failed")
        self.assertTrue(any("PDF" in note for note in result["status"]["notes"]),
                        result["status"]["notes"])
        self.assertTrue(os.path.isfile(os.path.join(out, "result.json")))
        self.assertFalse(os.path.isfile(os.path.join(out, "manuscript_edited.md")))

    def test_pdf_text_is_used_when_a_reader_exists(self):
        base = tmpdir(self)
        pdf = fake_pdf(base)
        out = os.path.join(base, "out")
        demo_text = read(DEMO_MANUSCRIPT)
        original = cite.available_pdf_providers
        cite.available_pdf_providers = lambda: [("fake", lambda path: demo_text)]
        try:
            code, result = cite.run(pdf, out, mode="auto", manuscript_override=pdf)
        finally:
            cite.available_pdf_providers = original
        self.assertIn(code, (0, 1))
        self.assertEqual(result["source"]["manuscript_format"], "pdf")
        self.assertEqual(result["source"]["pdf_reader"], "fake")
        self.assertTrue(os.path.isfile(os.path.join(out, "manuscript_edited.md")))
        self.assertTrue(result["manuscript"].endswith(".md"))

    def test_pdf_without_text_layer_fails(self):
        base = tmpdir(self)
        pdf = fake_pdf(base)
        out = os.path.join(base, "out")
        original = cite.available_pdf_providers
        cite.available_pdf_providers = lambda: [("fake", lambda path: "  \n\n")]
        try:
            code, result = cite.run(pdf, out, mode="auto", manuscript_override=pdf)
        finally:
            cite.available_pdf_providers = original
        self.assertEqual(code, 2)
        self.assertEqual(result["status"]["state"], "failed")
        self.assertTrue(any("文字层" in note for note in result["status"]["notes"]),
                        result["status"]["notes"])

    def test_pdf_manuscript_beats_declared_task_md(self):
        base = tmpdir(self)
        fake_pdf(base)
        write(os.path.join(base, "task.md"), "# 任务说明\n\n这是题面，不是稿件。\n")
        write(os.path.join(base, "case.json"), json.dumps({
            "case_id": "pdf-case",
            "instructions": "task.md",
            "manuscript": "paper.pdf",
        }, ensure_ascii=False))
        out = os.path.join(base, "out")
        demo_text = read(DEMO_MANUSCRIPT)
        original = cite.available_pdf_providers
        cite.available_pdf_providers = lambda: [("fake", lambda path: demo_text)]
        try:
            code, result = cite.run(os.path.join(base, "case.json"), out, mode="auto")
        finally:
            cite.available_pdf_providers = original
        self.assertIn(code, (0, 1))
        self.assertEqual(result["source"]["manuscript"], "paper.pdf")
        self.assertEqual(result["source"]["manuscript_format"], "pdf")

    def test_pdf_found_when_case_only_declares_the_library(self):
        base = tmpdir(self)
        fake_pdf(base)
        write(os.path.join(base, "library.bib"),
              "@article{a, title={Alpha study}, author={Alpha, Ann}, "
              "journal={Journal of Tests}, year={2020}}\n")
        write(os.path.join(base, "case.json"), json.dumps({
            "case_id": "lib-only", "library": "library.bib",
        }, ensure_ascii=False))
        out = os.path.join(base, "out")
        demo_text = read(DEMO_MANUSCRIPT)
        original = cite.available_pdf_providers
        cite.available_pdf_providers = lambda: [("fake", lambda path: demo_text)]
        try:
            code, result = cite.run(os.path.join(base, "case.json"), out, mode="auto")
        finally:
            cite.available_pdf_providers = original
        self.assertIn(code, (0, 1))
        self.assertEqual(result["source"]["manuscript_format"], "pdf")
        self.assertIn("library.bib", result["source"]["libraries"])

    def test_provider_chain_is_tried_in_order(self):
        base = tmpdir(self)
        pdf = fake_pdf(base)
        calls = []

        def broken(path):
            calls.append("broken")
            raise RuntimeError("boom")

        def empty(path):
            calls.append("empty")
            return ""

        def good(path):
            calls.append("good")
            return "提取正文"

        text, engine = cite.pdf_to_text(pdf, [("broken", broken), ("empty", empty),
                                              ("good", good)])
        self.assertEqual(text, "提取正文")
        self.assertEqual(engine, "good")
        self.assertEqual(calls, ["broken", "empty", "good"])


# ---------------------------------------------------------------------------
# DOCX input / output
# ---------------------------------------------------------------------------

def build_minimal_docx(path, paragraphs):
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = "".join(
        "<w:p><w:r><w:t>%s</w:t></w:r></w:p>" % escape(paragraph)
        for paragraph in paragraphs)
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="%s"><w:body>%s</w:body></w:document>' % (ns, body))
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml",
                         '<?xml version="1.0" encoding="UTF-8"?>'
                         '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        archive.writestr("word/document.xml", document)


class DocxTests(unittest.TestCase):
    def test_docx_input_and_output_produce_both_files(self):
        try:
            import docx  # python-docx is optional
        except ImportError:
            self.skipTest("python-docx 不可用，跳过生成侧断言")
        base = tmpdir(self)
        source = os.path.join(base, "paper.docx")
        document = docx.Document()
        document.add_paragraph("图神经网络在分子性质预测中取得了进展[1]。")
        document.add_paragraph("Tox21 上的平均 AUC 达到 0.85。")
        document.save(source)
        out = os.path.join(base, "out")
        code, result = cite.run(source, out, mode="auto", manuscript_override=source)
        self.assertIn(code, (0, 1))
        self.assertTrue(os.path.isfile(os.path.join(out, "manuscript_edited.md")))
        docx_path = os.path.join(out, "manuscript_edited.docx")
        self.assertTrue(os.path.isfile(docx_path))
        self.assertEqual(result["outputs"].get("manuscript_docx"),
                         "manuscript_edited.docx")
        self.assertTrue(os.path.isfile(os.path.join(out, result["manuscript_docx"])))

    def test_docx_output_skipped_with_reason_without_python_docx(self):
        base = tmpdir(self)
        target = os.path.join(base, "out.docx")
        saved = sys.modules.get("docx", _MISSING)
        sys.modules["docx"] = None
        try:
            ok, reason = cite.write_docx(target, "# 标题\n\n正文。\n")
        finally:
            if saved is _MISSING:
                sys.modules.pop("docx", None)
            else:
                sys.modules["docx"] = saved
        self.assertFalse(ok)
        self.assertIn("python-docx", reason)
        self.assertFalse(os.path.isfile(target))

    def test_docx_input_falls_back_to_stdlib_ooxml(self):
        base = tmpdir(self)
        path = os.path.join(base, "paper.docx")
        build_minimal_docx(path, ["第一段正文。", "第二段正文。"])
        saved = sys.modules.get("docx", _MISSING)
        sys.modules["docx"] = None
        try:
            text, engine = cite.docx_to_text(path)
        finally:
            if saved is _MISSING:
                sys.modules.pop("docx", None)
            else:
                sys.modules["docx"] = saved
        self.assertEqual(engine, "stdlib-ooxml")
        self.assertIn("第一段正文", text)
        self.assertIn("第二段正文", text)


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------

class CheckCommandTests(unittest.TestCase):
    def test_check_flags_missing_top_level_contract_file(self):
        base = tmpdir(self)
        write(os.path.join(base, "manuscript_edited.md"), "正文。[1]\n")
        write(os.path.join(base, "check.json"), json.dumps({"ok": True, "problems": []}))
        write(os.path.join(base, "result.json"), json.dumps({
            "case_id": "c1",
            "status": {"state": "partial"},
            "outputs": {"manuscript": "manuscript_edited.md"},
            "manuscript": "manuscript_edited.md",
            "references": "references_missing.md",
            "check": {"ok": True, "problems": []},
        }, ensure_ascii=False))
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cite.check_command(os.path.join(base, "case.json"), base)
        self.assertEqual(code, 1)
        self.assertIn("references_missing.md", buffer.getvalue())

    def test_check_requires_declared_contract_fields(self):
        base = tmpdir(self)
        write(os.path.join(base, "manuscript_edited.md"), "正文。\n")
        write(os.path.join(base, "result.json"), json.dumps({
            "case_id": "c1",
            "status": {"state": "ok"},
            "outputs": {"manuscript": "manuscript_edited.md"},
            "manuscript": "manuscript_edited.md",
        }, ensure_ascii=False))
        write(os.path.join(base, "case.json"), json.dumps({
            "case_id": "c1", "output_contract": {"manuscript": "稿件", "figure_list": "图"}
        }, ensure_ascii=False))
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cite.check_command(os.path.join(base, "case.json"), base)
        self.assertEqual(code, 1)
        self.assertIn("figure_list", buffer.getvalue())


class DiscoveryTests(unittest.TestCase):
    def test_readme_is_not_chosen_over_the_manuscript(self):
        base = tmpdir(self)
        shutil.copyfile(DEMO_MANUSCRIPT, os.path.join(base, "manuscript.md"))
        write(os.path.join(base, "README.md"), "# demo\n\nsee [1] and [2]\n")
        manuscripts, libraries, candidates = cite.discover(
            {}, os.path.join(base, "case.json"))
        self.assertEqual(os.path.basename(manuscripts[0]), "manuscript.md")


# ---------------------------------------------------------------------------
# auto fallback
# ---------------------------------------------------------------------------

class AutoFallbackTests(unittest.TestCase):
    def test_auto_without_decisions_produces_every_artifact(self):
        base = tmpdir(self)
        manuscript = os.path.join(base, "manuscript.md")
        shutil.copyfile(DEMO_MANUSCRIPT, manuscript)
        out = os.path.join(base, "out")
        code, result = cite.run(manuscript, out, mode="auto",
                                manuscript_override=manuscript)
        self.assertIn(code, (0, 1))
        for name in ("manuscript_edited.md", "references.md", "ledger.json",
                     "changes.json", "verification.json", "result.json",
                     "check.json"):
            self.assertTrue(os.path.isfile(os.path.join(out, name)), name)
        self.assertIn(result["status"]["state"], ("ok", "partial"))
        for field in ("manuscript", "references", "change_log", "summary", "result"):
            self.assertIn(field, result)
        loaded = load(os.path.join(out, "result.json"))
        self.assertEqual(loaded["manuscript"], "manuscript_edited.md")

    def test_auto_with_case_contract_passes_check(self):
        base = tmpdir(self)
        shutil.copyfile(DEMO_MANUSCRIPT, os.path.join(base, "manuscript.md"))
        shutil.copyfile(os.path.join(ROOT, "examples", "demo", "library.bib"),
                        os.path.join(base, "library.bib"))
        write(os.path.join(base, "case.json"), json.dumps({
            "case_id": "demo-contract",
            "output_contract": {
                "manuscript": "主稿件",
                "references": "文献表",
                "change_log": "改动记录",
                "result": "结构化结果",
                "figure_list": "图像清单（本 Skill 不产出）",
            },
        }, ensure_ascii=False))
        out = os.path.join(base, "out")
        code, result = cite.run(os.path.join(base, "case.json"), out, mode="auto")
        self.assertIn(code, (0, 1))
        self.assertEqual(result["case_id"], "demo-contract")
        self.assertEqual(result["manuscript"], "manuscript_edited.md")
        self.assertIsNotNone(result["figure_list"])
        self.assertTrue(os.path.isfile(os.path.join(out, result["figure_list"])))
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            check_code = cite.check_command(os.path.join(base, "case.json"), out)
        self.assertEqual(check_code, 0, buffer.getvalue())


# ---------------------------------------------------------------------------
# SKILL.md evaluation path
# ---------------------------------------------------------------------------

class SkillDocTests(unittest.TestCase):
    def test_shortest_path_is_documented_first_and_budget_is_kept(self):
        path = os.path.join(ROOT, "SKILL.md")
        text = read(path)
        auto_command = ("python3 scripts/cite.py auto --case /input/case.json "
                        "--out /app/output")
        self.assertIn("评测最短路径", text)
        self.assertIn(auto_command, text)
        self.assertIn("python3 scripts/cite.py check", text)
        self.assertLessEqual(len(text.encode("utf-8")), 12 * 1024)
        self.assertLess(text.index(auto_command), text.index("cite.py audit"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
