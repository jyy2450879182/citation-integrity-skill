#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""citation-integrity CLI.

Three commands matter in an evaluation run:

    python3 scripts/cite.py audit --case /input/case.json --out /app/work
    python3 scripts/cite.py apply --case /input/case.json --decisions /app/work/decisions.json --out /app/output
    python3 scripts/cite.py auto  --case /input/case.json --out /app/output     # one-shot fallback

`audit` never guesses silently: it lists the claims that need a source and the
candidate entries, and writes a decisions template.  `apply` validates every
decision against the parsed manuscript (sentence ids must exist, keys must be in
the library) and refuses the ones it cannot verify.  `auto` runs both steps with
only high-confidence automatic insertions, so it is safe to use when the agent
has no time to review the brief.

All paths are resolved relative to the case file, /input and the current
directory, so the same command works in the official image and on a laptop.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import cite_core as C
import cite_ops as O
import cite_render as R

MANUSCRIPT_EXT = {".md", ".markdown", ".tex", ".txt", ".docx", ".pdf"}
LIBRARY_EXT = {".bib", ".bibtex", ".ris", ".enw", ".nbib", ".json"}
PRIORITY = {".md": 0, ".markdown": 0, ".tex": 1, ".docx": 2, ".pdf": 3,
            ".txt": 4, ".json": 5}
CONTRACT_FILE_EXTS = R.CONTRACT_FILE_EXTS


class PDFUnavailable(RuntimeError):
    """Raised when no PDF reader can produce text -- never faked."""


# ---------------------------------------------------------------------------
# input discovery
# ---------------------------------------------------------------------------

def read_text(path):
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=encoding) as handle:
                return handle.read()
        except (UnicodeDecodeError, UnicodeError):
            continue
    with open(path, "rb") as handle:
        return handle.read().decode("utf-8", "replace")


def docx_zip_text(path):
    """Read .docx text without python-docx (OOXML is a zip of XML)."""
    import xml.etree.ElementTree as ET
    import zipfile

    try:
        with zipfile.ZipFile(path) as archive:
            payload = archive.read("word/document.xml")
    except (KeyError, OSError, zipfile.BadZipFile) as exc:
        raise RuntimeError(
            "无法读取 .docx（没有 python-docx，且不是有效的 OOXML 包）：%s" % exc)
    root = ET.fromstring(payload)
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    paragraphs = []
    for para in root.iter(ns + "p"):
        pieces = []
        for node in para.iter():
            if node.tag == ns + "t" and node.text:
                pieces.append(node.text)
            elif node.tag == ns + "tab":
                pieces.append("\t")
            elif node.tag == ns + "br":
                pieces.append("\n")
        text = "".join(pieces).strip()
        if text:
            paragraphs.append(text)
    return "\n\n".join(paragraphs)


def docx_to_text(path):
    """Return ``(text, engine)``; degrades to pure-stdlib OOXML parsing."""
    try:
        import docx  # python-docx, optional
    except ImportError:
        return docx_zip_text(path), "stdlib-ooxml"
    try:
        document = docx.Document(path)
    except Exception:
        return docx_zip_text(path), "stdlib-ooxml"
    parts = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            if any(cells):
                parts.append("\t".join(cells))
    return "\n\n".join(part for part in parts if part.strip()), "python-docx"


# ---------------------------------------------------------------------------
# PDF input (optional readers, strict fallback order, never fabricated)
# ---------------------------------------------------------------------------

def pdf_fitz(path):
    import fitz  # PyMuPDF

    document = fitz.open(path)
    try:
        return "\n".join(page.get_text("text") for page in document)
    finally:
        try:
            document.close()
        except Exception:
            pass


def pdf_pdfplumber(path):
    import pdfplumber

    parts = []
    with pdfplumber.open(path) as document:
        for page in document.pages:
            parts.append(page.extract_text() or "")
    return "\n".join(parts)


def pdf_pypdf(path):
    from pypdf import PdfReader

    reader = PdfReader(path)
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def pdf_pdftotext(path):
    exe = shutil.which("pdftotext")
    if not exe:
        raise PDFUnavailable("pdftotext 不在 PATH 中")
    proc = subprocess.run([exe, "-layout", path, "-"], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=120)
    if proc.returncode != 0:
        raise PDFUnavailable("pdftotext 退出码 %d：%s" % (
            proc.returncode, proc.stderr.decode("utf-8", "replace")[-200:]))
    return proc.stdout.decode("utf-8", "replace")


def available_pdf_providers():
    """PDF readers in fallback order; only importable/installed ones are kept."""
    providers = []
    for name, reader, module in (
        ("fitz", pdf_fitz, "fitz"),
        ("pdfplumber", pdf_pdfplumber, "pdfplumber"),
        ("pypdf", pdf_pypdf, "pypdf"),
    ):
        try:
            __import__(module)
        except Exception:
            continue
        providers.append((name, reader))
    if shutil.which("pdftotext"):
        providers.append(("pdftotext", pdf_pdftotext))
    return providers


def pdf_to_text(path, providers=None):
    """Extract text, trying fitz -> pdfplumber -> pypdf -> pdftotext.

    Returns ``(text, engine)``.  Raises :class:`PDFUnavailable` when no reader
    is installed or none finds a text layer: a scanned PDF is reported as
    failed, never replaced by invented text.
    """
    providers = available_pdf_providers() if providers is None else providers
    errors = []
    for name, reader in providers:
        try:
            text = reader(path)
        except Exception as exc:
            errors.append("%s: %s" % (name, exc))
            continue
        if text and text.strip():
            return text, name
        errors.append("%s: 未提取到文字" % name)
    if not providers:
        raise PDFUnavailable(
            "没有可用的 PDF 解析器（依次尝试 fitz / pdfplumber / pypdf / pdftotext）；"
            "请安装其中之一，或先把 PDF 转成 Markdown/LaTeX/文本")
    raise PDFUnavailable(
        "PDF 没有可提取的文字层（可能是扫描件，需先 OCR 再提交）："
        + "；".join(errors[:4]))


def load_case(case_path):
    if case_path and os.path.isfile(case_path):
        try:
            data = json.loads(read_text(case_path))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    return {}


def resolve_candidate(raw, bases):
    raw = raw.strip().strip('"\'')
    if not raw or len(raw) > 400 or "\n" in raw:
        return None
    if os.path.isabs(raw) and os.path.isfile(raw):
        return os.path.abspath(raw)
    for base in bases:
        candidate = os.path.abspath(os.path.join(base, raw))
        if os.path.isfile(candidate):
            return candidate
    return None


def collect_declared_paths(case, case_path):
    """Return ([(absolute_path, key_hint)], bases) for strings in case.json."""
    bases = []
    if case_path:
        bases.append(os.path.dirname(os.path.abspath(case_path)))
    bases += ["/input", os.path.join(os.getcwd(), "input"), os.getcwd()]
    found, seen = [], {}

    def walk(node, hint=""):
        if isinstance(node, dict):
            for key, value in node.items():
                walk(value, (hint + " " + str(key)).strip())
        elif isinstance(node, list):
            for value in node:
                walk(value, hint)
        elif isinstance(node, str):
            lowered = node.lower()
            if any(lowered.endswith(ext) for ext in MANUSCRIPT_EXT | LIBRARY_EXT):
                path = resolve_candidate(node, bases)
                if path and path != os.path.abspath(case_path or "") and path not in seen:
                    seen[path] = hint
                    found.append((path, hint))

    walk(case)
    return found, bases


#: case.json keys naming the actual manuscript, so paper.pdf beats task.md
MANUSCRIPT_HINT_RE = re.compile(
    r"(manuscript|paper|draft|article|document|source|正文|稿件|论文|手稿|原稿)", re.I)
#: aux files that may be declared in case.json but are never the manuscript
AUX_NAME_RE = re.compile(
    r"^(?:task|readme|brief|instructions?|guidelines?|notes?|case)\.(?:md|markdown|txt)$",
    re.I)


def scan_dirs(bases):
    found = []
    for base in bases:
        if not base or not os.path.isdir(base):
            continue
        for name in sorted(os.listdir(base)):
            path = os.path.join(base, name)
            if os.path.isfile(path) and os.path.splitext(name)[1].lower() in MANUSCRIPT_EXT | LIBRARY_EXT:
                found.append(os.path.abspath(path))
        input_dir = os.path.join(base, "input")
        if os.path.isdir(input_dir):
            for name in sorted(os.listdir(input_dir)):
                path = os.path.join(input_dir, name)
                if os.path.isfile(path) and os.path.splitext(name)[1].lower() in MANUSCRIPT_EXT | LIBRARY_EXT:
                    found.append(os.path.abspath(path))
    return found


def looks_like_library(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in (".bib", ".bibtex", ".ris", ".enw", ".nbib"):
        return True
    if ext == ".json":
        try:
            data = json.loads(read_text(path))
        except Exception:
            return False
        if isinstance(data, dict):
            return isinstance(data.get("items"), list) or isinstance(data.get("references"), list)
        if not (isinstance(data, list) and data and isinstance(data[0], dict)):
            return False
        marker = {"DOI", "doi", "type", "author", "container-title", "issued", "citation-key"}
        return bool(marker & set(data[0].keys()))
    if ext == ".txt":
        text = read_text(path)
        marks = len(re.findall(r"\[(?:J|M|D|C|R|EB/OL)\]", text))
        ris = len(re.findall(r"^TY\s{2}-", text, re.M))
        numbered = len(re.findall(r"(?m)^\s*(?:\[\d{1,3}\]|\d{1,3}[.)、])\s*", text))
        return marks >= 3 or ris >= 1 or numbered >= 3
    return False


def discover(case, case_path):
    declared, bases = collect_declared_paths(case, case_path)
    hints = {path: hint for path, hint in declared}
    candidates = list(dict.fromkeys(path for path, _ in declared))
    if not candidates:
        # prefer the case directory and /input; only fall back to cwd when they
        # contain nothing, so an unrelated README in the working dir is not
        # mistaken for the manuscript
        candidates = scan_dirs([b for b in bases[:3] if b])
    if not candidates:
        candidates = scan_dirs([os.getcwd()])
    manuscripts, libraries = [], []
    for path in candidates:
        ext = os.path.splitext(path)[1].lower()
        if looks_like_library(path):
            libraries.append(path)
        elif ext in MANUSCRIPT_EXT:
            manuscripts.append(path)
    if not manuscripts:
        # case.json may declare only the bibliography: look for the manuscript
        # next to it and in /input (never a bare cwd README)
        for path in scan_dirs([b for b in bases[:3] if b]):
            if path in candidates:
                continue
            ext = os.path.splitext(path)[1].lower()
            if looks_like_library(path):
                libraries.append(path)
            elif ext in MANUSCRIPT_EXT:
                candidates.append(path)
                manuscripts.append(path)
    # a case.json key such as "manuscript" / "稿件" is stronger evidence than
    # the extension; task.md / README.md are never picked while a hint matches
    manuscripts.sort(key=lambda p: (
        0 if MANUSCRIPT_HINT_RE.search(hints.get(p, "")) else 1,
        1 if AUX_NAME_RE.match(os.path.basename(p)) else 0,
        PRIORITY.get(os.path.splitext(p)[1].lower(), 9),
        -os.path.getsize(p)))
    unique_libs = []
    for path in libraries:
        if path not in unique_libs:
            unique_libs.append(path)
    return manuscripts[:1], unique_libs, candidates


def detect_format(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in (".md", ".markdown"):
        return "markdown"
    if ext == ".tex":
        return "latex"
    if ext == ".docx":
        return "docx"
    if ext == ".pdf":
        return "pdf"
    return "text"


# ---------------------------------------------------------------------------
# pipeline
# ---------------------------------------------------------------------------

def detect_style(doc, hint_text=""):
    kinds = {c["kind"] for c in doc["citations"]}
    if "numeric" in kinds:
        return "numeric"
    if "author-year" in kinds:
        return "author-year"
    if re.search(r"APA|著者[—\-－]出版年|author[- ]year", hint_text or "", re.I):
        return "author-year"
    return "numeric"


def detect_target(hint_text=""):
    if re.search(r"APA\s*7?|APA7", hint_text or "", re.I):
        return "apa7"
    return "gbt7714-2015"


def load_decisions(path):
    if path and os.path.isfile(path):
        try:
            return json.loads(read_text(path))
        except Exception as exc:
            raise SystemExit("decisions.json 无法解析：%s" % exc)
    return {}


def pair_set(pairs):
    out = set()
    for pair in pairs or []:
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            out.add(tuple(sorted([str(pair[0]), str(pair[1])])))
    return out


def support_report(doc, ledger, decisions):
    sentences = {s["id"]: s["text"] for s in doc["sentences"]}
    agent = {}
    for item in decisions.get("claim_verdicts") or []:
        sid = item.get("sentence_id")
        key = item.get("key") or (item.get("keys") or [None])[0]
        if sid and key:
            agent[(sid, key)] = item
    rows = []
    for citation in ledger["citations"]:
        if not citation.get("entry_ids"):
            continue
        sentence = sentences.get(citation.get("sentence_id", ""), "")
        entry = ledger["by_id"].get(citation["entry_ids"][0])
        if not entry:
            continue
        key = (entry.get("keys") or [entry["id"]])[0]
        score, signals = O.score_claim(sentence, entry)
        if (citation.get("sentence_id"), key) in agent:
            decision = agent[(citation["sentence_id"], key)]
            verdict = decision.get("verdict", "unverified")
            reason = decision.get("reason", "由 Agent 判定")
            source = "agent"
        elif entry["id"].startswith("missing:"):
            verdict, reason, source = "unverified", "文献库缺少该条目", "heuristic"
        elif signals.get("language_gap"):
            verdict, reason, source = "cannot_assess", "中英语言不同，且无可用词面对应", "heuristic"
        elif score >= 0.45:
            verdict, reason, source = "strong_overlap", "词面覆盖 %.2f" % score, "heuristic"
        elif score >= 0.22:
            verdict, reason, source = "partial_overlap", "词面覆盖 %.2f" % score, "heuristic"
        elif score >= 0.08:
            verdict, reason, source = "weak_overlap", "词面覆盖仅 %.2f" % score, "heuristic"
        else:
            verdict, reason, source = "no_overlap", "与条目词面覆盖 %.2f" % score, "heuristic"
        rows.append({
            "sentence_id": citation.get("sentence_id", ""),
            "sentence": sentence[:160],
            "key": key,
            "score": score,
            "signals": signals,
            "verdict": verdict,
            "reason": reason,
            "source": source,
        })
    return rows


def write_docx(path, text):
    """Write *path*; return ``(ok, reason)`` so a missing lib never aborts."""
    try:
        import docx
    except ImportError:
        return False, "python-docx 不可用，已跳过 .docx 输出（Markdown 稿仍可用）"
    try:
        document = docx.Document()
        for block in text.split("\n\n"):
            block = block.strip()
            if not block:
                continue
            if block.startswith("#"):
                document.add_heading(block.lstrip("#").strip(), level=min(3, block.count("#")))
            else:
                document.add_paragraph(block)
        document.save(path)
    except Exception as exc:
        return False, "生成 .docx 失败：%s；Markdown 稿仍可用" % exc
    return True, ""


def result_paths(out_dir):
    return {
        "manuscript": "",
        "manuscript_docx": "",
        "references": "references.md",
        "bibliography": "references.bib",
        "ledger": "ledger.json",
        "changes": "changes.json",
        "verification": "verification.json",
        "report": "report.md",
        "result": "result.json",
        "check": "check.json",
    }


def failed_result(out_dir, case, case_id, notes, candidates=None):
    """Write an honest failed result.json (contract fields still mapped)."""
    result = {
        "case_id": case_id,
        "status": {"state": "failed", "notes": list(notes)},
        "outputs": {},
        "evidence": [],
        "uncertainties": list(notes),
    }
    if candidates:
        result["candidates_found"] = candidates
    R.apply_contract(result, case, {"result": "result.json"}, out_dir=out_dir)
    R.write_json(os.path.join(out_dir, "result.json"), result)
    return result


def run(case_path, out_dir, mode="apply", decisions_path=None, style=None,
        target=None, online=False, manuscript_override="", library_override=None):
    os.makedirs(out_dir, exist_ok=True)
    case = load_case(case_path)
    case_id = str(case.get("case_id") or case.get("id") or
                  (os.path.splitext(os.path.basename(case_path))[0] if case_path else "case"))
    hint_text = " ".join(str(case.get(k, "")) for k in ("content", "task", "title", "instruction"))
    if case_path and os.path.isfile(os.path.join(os.path.dirname(os.path.abspath(case_path)), "task.md")):
        hint_text += " " + read_text(os.path.join(os.path.dirname(os.path.abspath(case_path)), "task.md"))

    manuscripts, libraries, all_paths = discover(case, case_path)
    if manuscript_override:
        path = os.path.abspath(manuscript_override)
        if os.path.isfile(path):
            manuscripts = [path]
    if library_override:
        libraries = [os.path.abspath(p) for p in library_override if os.path.isfile(p)]
    elif manuscript_override:
        # an explicit manuscript means the surrounding folder is not necessarily
        # a challenge package: only look for structured library files in /input
        # and next to the manuscript, never for loose .txt files in a repo root
        search = [d for d in ("/input", os.path.dirname(os.path.abspath(manuscript_override))) if os.path.isdir(d)]
        libraries = [p for p in scan_dirs(search)
                     if os.path.splitext(p)[1].lower() in (".bib", ".bibtex", ".ris", ".json", ".enw", ".nbib")
                     and looks_like_library(p)]
    warnings, uncertainties = [], []
    if not manuscripts:
        result = failed_result(out_dir, case, case_id,
                               ["没有找到可读的稿件文件"], all_paths)
        return 2, result

    manuscript_path = manuscripts[0]
    fmt = detect_format(manuscript_path)
    doc_format = fmt
    source = {"manuscript_format": fmt}
    if fmt == "docx":
        try:
            text, docx_engine = docx_to_text(manuscript_path)
        except Exception as exc:
            return 2, failed_result(out_dir, case, case_id, [str(exc)], all_paths)
        doc_format = "markdown"
        source["docx_reader"] = docx_engine
        if docx_engine != "python-docx":
            warnings.append(
                "未安装 python-docx，已用标准库读取 .docx 文本（样式/批注不可见）")
    elif fmt == "pdf":
        try:
            text, pdf_engine = pdf_to_text(manuscript_path)
        except Exception as exc:
            return 2, failed_result(out_dir, case, case_id, [str(exc)], all_paths)
        doc_format = "markdown"
        source["pdf_reader"] = pdf_engine
        warnings.append(
            "PDF 文本由 %s 提取，版面/公式/表格可能失真，请人工核对" % pdf_engine)
    else:
        text = read_text(manuscript_path)

    doc = C.parse_manuscript(text, doc_format)
    if doc["stats"]["chars"] == 0:
        warnings.append("稿件为空")

    library = []
    for path in libraries:
        try:
            entries, parsed_fmt = C.parse_library_text(read_text(path), os.path.basename(path))
        except Exception as exc:
            warnings.append("文献库 %s 解析失败：%s" % (os.path.basename(path), exc))
            continue
        for entry in entries:
            entry["source"] = os.path.basename(path)
        library.extend(entries)

    decisions = load_decisions(decisions_path) if mode in ("apply", "auto") else {}
    blocked = pair_set(decisions.get("merge_blocks"))
    forced = pair_set(decisions.get("merge_forces"))
    ledger = O.build_ledger(doc, library, blocked_pairs=blocked, forced_pairs=forced)
    warnings.extend(ledger["warnings"])

    chosen_style = decisions.get("style") or style or detect_style(doc, hint_text)
    chosen_target = decisions.get("target") or target or detect_target(hint_text)

    candidates = O.claim_candidates(doc, ledger)
    verification = O.verify_entries(ledger["entries"], online=online)

    if mode == "audit":
        O.assign_numbers(ledger, ledger["citations"])
        write_audit(out_dir, case_id, doc, ledger, candidates, verification, warnings,
                    chosen_style, chosen_target, manuscript_path, libraries)
        return 0, {"status": {"state": "ok"}, "candidates": len(candidates)}

    # ---- insertions ----
    insertions = list(decisions.get("insertions") or [])
    if mode == "auto" or decisions.get("auto_insert"):
        existing = {item.get("sentence_id") for item in insertions}
        best = {}
        for cand in candidates:
            key = cand.get("auto_key")
            if not key or cand["sentence_id"] in existing:
                continue
            pair = (cand.get("paragraph_id"), key)
            score = cand["candidates"][0]["score"] if cand.get("candidates") else 0.0
            if pair not in best or score > best[pair][0]:
                best[pair] = (score, cand)
        for _, cand in best.values():
            insertions.append({
                "sentence_id": cand["sentence_id"],
                "keys": [cand["auto_key"]],
                "at": "sentence_end",
                "note": "auto: 词面覆盖 ≥ 0.45 且领先第二名 ≥ 0.15（同段同源取最高分句）",
            })
    citations, rejected = O.apply_insertions(doc, ledger, {"insertions": insertions}, warnings)
    O.assign_numbers(ledger, citations)
    if rejected:
        R.write_json(os.path.join(out_dir, "rejected_decisions.json"), rejected)

    support = support_report(doc, ledger, decisions)
    review_needed = [row for row in support if row["verdict"] in
                     ("no_overlap", "weak_overlap", "cannot_assess", "unverified")]
    for row in review_needed:
        uncertainties.append("论断 %s 与所引 %s：%s（%s）" % (
            row["sentence_id"], row["key"], row["verdict"], row["reason"]))
    for report in verification:
        if report["state"] == "suspect":
            uncertainties.append("条目 %s 存在核验问题：%s" % (
                report["key"], "；".join(i["message"] for i in report["issues"] if i["level"] == "error")))
    if ledger["uncited"]:
        uncertainties.append("文献库中 %d 条未被正文引用（已从文献表移除，可按需保留）" % len(ledger["uncited"]))
    if not libraries:
        uncertainties.append("未单独提供文献库，条目来自稿件文末列表，字段完整性可能不足")

    # ---- render ----
    new_text, changes, rendered = R.render_manuscript(doc, ledger, chosen_style, chosen_target)
    ext = ".tex" if doc_format == "latex" else (".txt" if fmt == "text" else ".md")
    man_name = "manuscript_edited" + ext
    man_path = os.path.join(out_dir, man_name)
    with open(man_path, "w", encoding="utf-8") as handle:
        handle.write(new_text)

    outputs = result_paths(out_dir)
    outputs["manuscript"] = man_name
    outputs["references"] = "references.md"
    outputs["check"] = "check.json"
    output_notes = []
    if fmt == "docx":
        docx_name = "manuscript_edited.docx"
        docx_ok, docx_reason = write_docx(os.path.join(out_dir, docx_name), new_text)
        if docx_ok:
            outputs["manuscript_docx"] = docx_name
        else:
            output_notes.append(docx_reason)
            warnings.append(docx_reason)
    if not outputs.get("manuscript_docx"):
        outputs.pop("manuscript_docx", None)

    ref_lines, order = R.render_reference_list(ledger, chosen_style, chosen_target)
    with open(os.path.join(out_dir, "references.md"), "w", encoding="utf-8") as handle:
        handle.write("# 参考文献\n\n" + "\n\n".join(ref_lines) + "\n")
    with open(os.path.join(out_dir, "references.bib"), "w", encoding="utf-8") as handle:
        handle.write(R.render_references_bib(ledger))

    check = R.check_outputs(new_text, ledger, chosen_style, doc_format)
    if not check["ok"]:
        warnings.extend(check["problems"])
        uncertainties.extend(check["problems"])

    status_state = "ok"
    if warnings or rejected or not check["ok"]:
        status_state = "partial"
    if any(report["state"] == "suspect" for report in verification
           if report["id"] in ledger["numbers"]):
        status_state = "partial"
    if any(entry["id"].startswith("missing:") for entry in ledger["entries"]):
        status_state = "partial"
    notes = list(warnings[:20])
    if review_needed:
        notes.append("%d 处论断—来源对应需要人工复核（不阻断交付）" % len(review_needed))

    summary = (
        "共 %d 条文献、%d 处引用；插入 %d 处，去重 %d 组，文献表重建 %d 条；"
        "%d 处论断对应关系需人工复核，%d 条存在可疑字段。" % (
            len(ledger["entries"]), len(ledger["citations"]),
            sum(1 for c in ledger["citations"] if c.get("inserted")),
            len(ledger["clusters"]), len(ledger["order"]),
            len(review_needed),
            sum(1 for r in verification if r["state"] == "suspect"),
        ))

    result = R.build_result(
        case_id,
        {"state": status_state, "notes": notes},
        ledger, verification, changes, outputs, uncertainties,
        candidates=candidates, summary=summary,
    )
    result["support"] = support
    result["evidence"] = support
    result["metrics"]["review_required"] = len(review_needed)
    result["check"] = check
    if output_notes:
        result["output_notes"] = output_notes
    result["source"] = dict(
        source,
        manuscript=os.path.basename(manuscript_path),
        libraries=[os.path.basename(p) for p in libraries],
        style=chosen_style,
        target=chosen_target,
        mode=mode,
    )

    # artifacts first: an unmapped contract field must fall back to a file that
    # already exists (report.md / references.md / result.json)
    R.write_json(os.path.join(out_dir, "check.json"), check)
    R.write_json(os.path.join(out_dir, "verification.json"), verification)
    R.write_json(os.path.join(out_dir, "changes.json"), changes)
    R.write_json(os.path.join(out_dir, "ledger.json"), {
        "case_id": case_id,
        "entries": ledger["entries"],
        "citations": ledger["citations"],
        "numbers": ledger["numbers"],
        "order": ledger["order"],
        "clusters": ledger["clusters"],
        "uncited": ledger["uncited"],
    })
    write_report(out_dir, case_id, doc, ledger, verification, support, changes,
                 uncertainties, chosen_style, chosen_target, check, summary)
    result = R.apply_contract(result, case, outputs, out_dir)
    R.write_json(os.path.join(out_dir, "result.json"), result)
    return (0 if status_state == "ok" else 1), result


def write_audit(out_dir, case_id, doc, ledger, candidates, verification, warnings,
                style, target, manuscript_path, libraries):
    template = {
        "style": style,
        "target": target,
        "insertions": [],
        "merge_blocks": [],
        "merge_forces": [],
        "claim_verdicts": [],
        "_hint": "从 brief.md 里选好 key 后填 insertions；拒绝自动合并时写 merge_blocks。",
    }
    R.write_json(os.path.join(out_dir, "decisions.template.json"), template)
    R.write_json(os.path.join(out_dir, "candidates.json"), candidates)
    R.write_json(os.path.join(out_dir, "duplicates.json"), ledger["clusters"])
    R.write_json(os.path.join(out_dir, "verification.json"), verification)
    R.write_json(os.path.join(out_dir, "audit.json"), {
        "case_id": case_id,
        "manuscript": os.path.basename(manuscript_path),
        "libraries": [os.path.basename(p) for p in libraries],
        "stats": doc["stats"],
        "entries": len(ledger["entries"]),
        "clusters": len(ledger["clusters"]),
        "uncited": len(ledger["uncited"]),
        "candidates": len(candidates),
        "warnings": warnings,
        "style": style,
        "target": target,
    })
    brief = O.build_brief(doc, ledger, candidates)
    with open(os.path.join(out_dir, "brief.md"), "w", encoding="utf-8") as handle:
        handle.write(brief + "\n")


def write_report(out_dir, case_id, doc, ledger, verification, support, changes,
                 uncertainties, style, target, check, summary):
    lines = [
        "# 引用整理报告",
        "",
        "- case_id：%s" % case_id,
        "- 稿件：%d 字 / %d 句" % (doc["stats"]["chars"], doc["stats"]["sentences"]),
        "- 文献：%d 条（引用 %d 条，未引用 %d 条）" % (
            len(ledger["entries"]), len(ledger["order"]), len(ledger["uncited"])),
        "- 样式：%s；目标规范：%s" % (style, target),
        "- 摘要：%s" % summary,
        "",
        "## 改动",
        "",
    ]
    counts = {}
    for change in changes:
        counts[change["type"]] = counts.get(change["type"], 0) + 1
    for name, count in sorted(counts.items()):
        lines.append("- %s：%d 处" % (name, count))
    lines += ["", "## 来源核验", ""]
    for report in verification:
        if report["issues"]:
            lines.append("- %s：%s（%s）" % (
                report["key"], report["state"],
                "；".join(i["message"] for i in report["issues"][:3])))
    if not any(r["issues"] for r in verification):
        lines.append("- 所有条目通过离线字段检查。")
    lines += ["", "## 论断—来源对应", ""]
    if not support:
        lines.append("- 没有可评估的引用句。")
    for row in support:
        lines.append("- %s → %s：%s（%s，%s）" % (
            row["sentence_id"], row["key"], row["verdict"], row["source"], row["reason"]))
    lines += ["", "## 不确定与限制", ""]
    if uncertainties:
        lines += ["- " + item for item in uncertainties[:30]]
    else:
        lines.append("- 无。")
    lines += ["", "## 自检", "", "- 通过：%s" % ("是" if check["ok"] else "否")]
    for problem in check["problems"]:
        lines.append("- 问题：" + problem)
    with open(os.path.join(out_dir, "report.md"), "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def check_command(case_path, out_dir):
    case = load_case(case_path)
    case_id = str(case.get("case_id") or case.get("id") or "case")
    result_path = os.path.join(out_dir, "result.json")
    if not os.path.isfile(result_path):
        print(json.dumps({"ok": False, "problems": ["result.json 不存在"]},
                         ensure_ascii=False))
        return 1
    try:
        result = json.loads(read_text(result_path))
    except Exception as exc:
        print(json.dumps({"ok": False, "problems": ["result.json 无法解析：%s" % exc]},
                         ensure_ascii=False))
        return 1
    if not isinstance(result, dict):
        print(json.dumps({"ok": False, "problems": ["result.json 不是 JSON 对象"]},
                         ensure_ascii=False))
        return 1

    problems, warnings = [], []
    status = result.get("status") if isinstance(result.get("status"), dict) else {}
    state = status.get("state")
    if state not in ("ok", "partial", "failed"):
        problems.append("status.state 非法：%r" % (state,))
    elif state == "failed":
        problems.append("status.state=failed：材料未成功解析，产物不可用")
    checked_paths = set()
    outputs = result.get("outputs") if isinstance(result.get("outputs"), dict) else {}
    man = outputs.get("manuscript") or result.get("manuscript")
    if not man:
        problems.append("result.json 没有 manuscript 输出")
    else:
        checked_paths.add(str(man).replace("\\", "/"))
        path = os.path.join(out_dir, man)
        if not os.path.isfile(path):
            problems.append("稿件输出不存在：%s" % man)
        else:
            text = read_text(path)
            if "[待补]" in text or "TODO" in text:
                problems.append("稿件中仍有占位符")

    check = result.get("check") if isinstance(result.get("check"), dict) else {}
    problems.extend(check.get("problems") or [])
    warnings.extend(check.get("warnings") or [])

    # every top-level artifact-looking string must point at a real file: this is
    # what makes the output_contract fields trustworthy
    for field, value in result.items():
        if not isinstance(value, str):
            continue
        if not value.lower().endswith(CONTRACT_FILE_EXTS):
            continue
        normalized = value.replace("\\", "/")
        if normalized in checked_paths:
            continue
        checked_paths.add(normalized)
        if not os.path.isfile(os.path.join(out_dir, value)):
            problems.append(
                "result.json 顶层字段 %s 指向的文件不存在：%s" % (field, value))

    # every field declared by case.json.output_contract must be at the top level
    for field in R.contract_fields(case):
        if field not in result:
            problems.append("result.json 缺少 output_contract 顶层字段：%s" % field)

    if os.path.isfile(case_path) and str(result.get("case_id")) != case_id:
        problems.append("case_id 不一致：%s != %s" % (result.get("case_id"), case_id))

    unique = []
    for problem in problems:
        if problem not in unique:
            unique.append(problem)
    print(json.dumps({"ok": not unique, "problems": unique, "warnings": warnings},
                     ensure_ascii=False, indent=2))
    return 0 if not unique else 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog="cite.py", description="citation-integrity")
    sub = parser.add_subparsers(dest="command", required=True)

    audit = sub.add_parser("audit", help="解析并输出审计摘要，不修改稿件")
    audit.add_argument("--case", default="/input/case.json")
    audit.add_argument("--out", default="/app/work")
    audit.add_argument("--manuscript", default="")
    audit.add_argument("--library", action="append", default=[])

    apply_cmd = sub.add_parser("apply", help="应用决策并渲染最终产物")
    apply_cmd.add_argument("--case", default="/input/case.json")
    apply_cmd.add_argument("--out", default="/app/output")
    apply_cmd.add_argument("--decisions", default="")
    apply_cmd.add_argument("--manuscript", default="")
    apply_cmd.add_argument("--library", action="append", default=[])
    apply_cmd.add_argument("--style", choices=["numeric", "author-year"], default=None)
    apply_cmd.add_argument("--target", choices=["gbt7714-2015", "apa7"], default=None)
    apply_cmd.add_argument("--online", action="store_true", help="用 Crossref 在线核验 DOI")

    auto = sub.add_parser("auto", help="审计 + 高置信度自动插入 + 渲染（无交互兜底）")
    auto.add_argument("--case", default="/input/case.json")
    auto.add_argument("--out", default="/app/output")
    auto.add_argument("--decisions", default="")
    auto.add_argument("--manuscript", default="")
    auto.add_argument("--library", action="append", default=[])
    auto.add_argument("--style", choices=["numeric", "author-year"], default=None)
    auto.add_argument("--target", choices=["gbt7714-2015", "apa7"], default=None)
    auto.add_argument("--online", action="store_true")

    check = sub.add_parser("check", help="检查已生成产物的编号一致性")
    check.add_argument("--case", default="/input/case.json")
    check.add_argument("--out", default="/app/output")

    sub.add_parser("selftest", help="端到端自测")

    args = parser.parse_args(argv)
    if args.command == "selftest":
        import selftest
        return selftest.main()
    if args.command == "check":
        return check_command(args.case, args.out)

    try:
        code, result = run(
            args.case, args.out, mode=args.command,
            decisions_path=getattr(args, "decisions", ""),
            style=getattr(args, "style", None),
            target=getattr(args, "target", None),
            online=getattr(args, "online", False),
            manuscript_override=getattr(args, "manuscript", ""),
            library_override=getattr(args, "library", []),
        )
    except SystemExit:
        raise
    except Exception as exc:
        try:
            os.makedirs(args.out, exist_ok=True)
            case = load_case(args.case)
            case_id = str(case.get("case_id") or case.get("id") or
                          (os.path.splitext(os.path.basename(args.case))[0]
                           if args.case else "case"))
            payload = {
                "case_id": case_id,
                "status": {"state": "failed",
                           "notes": ["运行异常：%s" % exc]},
                "outputs": {},
                "evidence": [],
                "uncertainties": ["运行异常：%s" % exc],
                "traceback": traceback.format_exc()[-4000:],
            }
            payload = R.apply_contract(payload, case, {"result": "result.json"},
                                       args.out)
            R.write_json(os.path.join(args.out, "result.json"), payload)
        except Exception:
            pass
        print("failed: %s" % exc, file=sys.stderr)
        return 2
    state = result.get("status", {}).get("state", "unknown")
    print(json.dumps({
        "status": state,
        "case_id": result.get("case_id"),
        "summary": result.get("summary", ""),
        "outputs": result.get("outputs", {}),
        "warnings": result.get("warnings", [])[:8],
    }, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
