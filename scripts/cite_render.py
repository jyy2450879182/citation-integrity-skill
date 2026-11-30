#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Rendering layer: GB/T 7714-2015, APA 7, edited manuscript, result.json.

Rendering is deliberately the *only* place where citation strings are produced.
Both the in-text markers and the reference list are computed from the same
`ledger["numbers"]` assignment, so a mismatch between them is a bug the
`check_outputs` function can detect by re-parsing its own output.
"""

import json
import os
import re

import cite_core as C

GB_TYPE_TAG = {
    "article": "J",
    "book": "M",
    "incollection": "M",
    "inproceedings": "C",
    "proceedings": "C",
    "thesis": "D",
    "report": "R",
    "standard": "S",
    "patent": "P",
    "preprint": "EB/OL",
    "online": "EB/OL",
    "dataset": "DB/OL",
    "electronic": "EB/OL",
    "misc": "Z",
}


def _is_zh(entry):
    return C.entry_language(entry) == "zh"


def _split_name(author):
    author = C.unbrace(author)
    if "," in author:
        family, given = author.split(",", 1)
        return family.strip(), given.strip()
    return author.strip(), ""


def gbt_name(author):
    family, given = _split_name(author)
    if C.CJK_RE.search(family):
        return family
    if not given:
        return family.upper() if family.isascii() else family
    ini = C.initials(given)
    return ("%s %s" % (family.upper(), ini)).strip()


def gbt_authors(entry):
    authors = entry.get("authors") or []
    names = [gbt_name(a) for a in authors if a]
    if not names:
        return ""
    if len(names) > 3:
        tail = "等" if _is_zh(entry) else "et al."
        return ", ".join(names[:3]) + ", " + tail
    return ", ".join(names)


def apa_name(author):
    family, given = _split_name(author)
    if C.CJK_RE.search(family):
        return family
    ini = C.initials(given)
    if ini:
        ini = " ".join(part + "." for part in ini.split())
        return "%s, %s" % (family, ini)
    return family


def apa_authors(entry):
    names = [apa_name(a) for a in (entry.get("authors") or []) if a]
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    if len(names) <= 20:
        return ", ".join(names[:-1]) + ", & " + names[-1]
    return ", ".join(names[:19]) + ", ... " + names[-1]


def short_author(entry):
    names = [C.author_family(a) for a in (entry.get("authors") or []) if a]
    if not names:
        return "佚名"
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        joiner = " 与 " if _is_zh(entry) else " & "
        return names[0] + joiner + names[1]
    return names[0] + ("等" if _is_zh(entry) else " et al.")


def _clean_sentence(text):
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\.\s*\.", ".", text)
    text = re.sub(r"\s+([,.;:])", r"\1", text)
    return text


def _doi_suffix(entry, style):
    doi = C.norm_doi(entry.get("doi"))
    if not doi:
        return ""
    if style == "apa":
        return "https://doi.org/" + doi
    return "DOI: " + doi + "."


def format_gbt(entry):
    tag = GB_TYPE_TAG.get(entry.get("type", "misc"), "Z")
    authors = gbt_authors(entry)
    title = C.unbrace(entry.get("title", "")) or "（题名缺失）"
    year = entry.get("year", "")
    container = C.unbrace(entry.get("container", ""))
    volume, issue, pages = entry.get("volume", ""), entry.get("issue", ""), entry.get("pages", "")
    publisher, address = C.unbrace(entry.get("publisher", "")), C.unbrace(entry.get("address", ""))
    doi = _doi_suffix(entry, "gbt")
    head = (authors + ". ") if authors else ""
    body = ""
    if entry.get("type") == "article" and container:
        loc = year
        if volume:
            loc += ", " + volume
        if issue:
            loc += "(%s)" % issue
        if pages:
            loc += ": " + pages
        body = "%s%s[%s]. %s, %s." % (head, title, tag, container, loc)
    elif entry.get("type") in ("inproceedings", "incollection", "proceedings"):
        body = "%s%s[%s]//%s." % (head, title, tag, container or "（来源缺失）")
        place = ": ".join(x for x in (address, publisher) if x)
        if place:
            body += " " + place
        if year:
            body += ", " + year
        if pages:
            body += ": " + pages
        body += "."
    elif entry.get("type") in ("book", "thesis", "report", "standard"):
        body = "%s%s[%s]." % (head, title, tag)
        if entry.get("edition"):
            body += " %s版." % entry["edition"]
        pub = ": ".join(x for x in (address, publisher) if x)
        if pub:
            body += " " + pub + ","
        if year:
            body += " " + year
        body += "."
    elif entry.get("type") in ("preprint", "online", "dataset", "electronic"):
        body = "%s%s[%s]." % (head, title, tag)
        if year:
            body += " (%s)." % year
        url = entry.get("url") or ("https://doi.org/" + entry["doi"] if entry.get("doi") else "")
        if url:
            body += " " + url + "."
    else:
        body = "%s%s[%s]." % (head, title, tag)
        if container:
            body += " " + container + ","
        if year:
            body += " " + year
        body += "."
    text = _clean_sentence(body)
    if doi and "doi.org" not in text:
        text = text.rstrip(".") + ". " + doi
    elif doi:
        text = text.rstrip(".") + "."
    return text


def format_apa(entry):
    authors = apa_authors(entry)
    year = entry.get("year", "n.d.")
    title = C.unbrace(entry.get("title", "")) or "（题名缺失）"
    head = (authors + ". ") if authors else ""
    body = ""
    if entry.get("type") == "article" and entry.get("container"):
        container = C.unbrace(entry["container"])
        vol = entry.get("volume", "")
        issue = entry.get("issue", "")
        pages = entry.get("pages", "").replace("-", "–")
        loc = "*%s*" % container
        if vol:
            loc += ", *%s*" % vol
        if issue:
            loc += "(%s)" % issue
        if pages:
            loc += ", " + pages
        body = "%s(%s). %s. %s." % (head, year, title, loc)
    elif entry.get("type") in ("book", "thesis", "report", "standard"):
        body = "%s(%s). *%s*." % (head, year, title)
        if entry.get("publisher"):
            body += " " + C.unbrace(entry["publisher"]) + "."
    elif entry.get("type") in ("inproceedings", "incollection"):
        body = "%s(%s). %s. " % (head, year, title)
        if entry.get("container"):
            body += "In *%s*" % C.unbrace(entry["container"])
            if entry.get("pages"):
                body += " (pp. %s)" % entry["pages"].replace("-", "–")
            body += "."
    else:
        body = "%s(%s). %s." % (head, year, title)
        if entry.get("container"):
            body += " *%s*." % C.unbrace(entry["container"])
    body = _clean_sentence(body)
    doi = _doi_suffix(entry, "apa")
    if doi:
        body = body.rstrip() + " " + doi
    return body


def format_entry(entry, style="gbt7714-2015"):
    if style in ("apa", "apa7", "apa-7"):
        return format_apa(entry)
    return format_gbt(entry)


def compress_numbers(numbers):
    nums = sorted(set(int(n) for n in numbers))
    if not nums:
        return ""
    parts = []
    i = 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        if j - i >= 2:
            parts.append("%d-%d" % (nums[i], nums[j]))
        else:
            parts.extend(str(n) for n in nums[i:j + 1])
        i = j + 1
    return ",".join(parts)


def render_in_text(citation, ledger, style, style_format, doc_format="markdown"):
    entry_ids = citation.get("entry_ids") or []
    if not entry_ids:
        return citation.get("raw", "")
    if doc_format == "latex":
        keys = []
        for eid in entry_ids:
            entry = ledger["by_id"].get(eid, {})
            keys.append((entry.get("keys") or [eid])[0])
        return "\\cite{%s}" % ",".join(keys)
    if style == "author-year":
        parts = []
        all_zh = True
        for eid in entry_ids:
            entry = ledger["by_id"].get(eid, {})
            all_zh = all_zh and _is_zh(entry)
            parts.append("%s, %s" % (short_author(entry), entry.get("year", "n.d.")))
        left, right = ("（", "）") if all_zh else ("(", ")")
        return left + "; ".join(parts) + right
    numbers = [ledger["numbers"][eid] for eid in entry_ids if eid in ledger["numbers"]]
    if not numbers:
        return citation.get("raw", "")
    return "[" + compress_numbers(numbers) + "]"


def render_reference_list(ledger, style, style_format):
    if style == "author-year":
        order = sorted(
            [eid for eid in ledger["order"]],
            key=lambda eid: (
                (C.author_family((ledger["by_id"][eid].get("authors") or [""])[0]) or "zzz").lower(),
                ledger["by_id"][eid].get("year", ""),
            ),
        )
    else:
        order = list(ledger["order"])
    lines = []
    for eid in order:
        entry = ledger["by_id"][eid]
        if style == "author-year":
            lines.append(format_entry(entry, style_format))
        else:
            lines.append("[%d] %s" % (ledger["numbers"][eid], format_entry(entry, style_format)))
    return lines, order


def render_references_bib(ledger):
    out = []
    for eid in ledger["order"]:
        entry = ledger["by_id"][eid]
        key = (entry.get("keys") or [eid])[0]
        fields = []
        for name, value in (
            ("title", entry.get("title")),
            ("author", " and ".join(entry.get("authors") or [])),
            ("year", entry.get("year")),
            ("journal", entry.get("container") if entry.get("type") == "article" else ""),
            ("booktitle", entry.get("container") if entry.get("type") != "article" else ""),
            ("volume", entry.get("volume")),
            ("number", entry.get("issue")),
            ("pages", entry.get("pages")),
            ("doi", entry.get("doi")),
            ("url", entry.get("url")),
            ("publisher", entry.get("publisher")),
        ):
            if value:
                fields.append("  %s = {%s}" % (name, str(value).replace("{", "").replace("}", "")))
        out.append("@%s{%s,\n%s\n}" % (entry.get("type") or "misc", key, ",\n".join(fields)))
    return "\n\n".join(out) + ("\n" if out else "")


# ---------------------------------------------------------------------------
# manuscript rendering
# ---------------------------------------------------------------------------

def _ref_block(doc, ledger, style, style_format):
    if doc.get("format") == "latex":
        items = []
        for eid in ledger["order"]:
            entry = ledger["by_id"][eid]
            key = (entry.get("keys") or [eid])[0]
            items.append("\\bibitem{%s} %s" % (key, format_entry(entry, style_format)))
        return "\\begin{thebibliography}{%d}\n%s\n\\end{thebibliography}\n" % (
            max(1, len(items)), "\n".join(items))
    lines, _ = render_reference_list(ledger, style, style_format)
    return "\n".join(lines)


def render_manuscript(doc, ledger, style="numeric", style_format="gbt7714-2015"):
    """Return (new_text, changes, citation_renders)."""
    citations = ledger["citations"]
    edits = []
    changes = []
    rendered = []

    # group insertions that share a position so they become one marker
    groups = {}
    for citation in citations:
        key = (citation["start"], citation["end"])
        groups.setdefault(key, []).append(citation)

    for (start, end), group in groups.items():
        entry_ids = []
        for citation in group:
            for eid in citation.get("entry_ids") or []:
                if eid not in entry_ids:
                    entry_ids.append(eid)
        merged = dict(group[0])
        merged["entry_ids"] = entry_ids
        text = render_in_text(merged, ledger, style, style_format, doc.get("format", "markdown"))
        edits.append((start, end, text))
        rendered.append({"start": start, "end": end, "text": text,
                         "entry_ids": entry_ids,
                         "sentence_id": merged.get("sentence_id", ""),
                         "inserted": bool(merged.get("inserted"))})
        for citation in group:
            if citation.get("inserted"):
                changes.append({
                    "type": "insert-citation",
                    "sentence_id": citation.get("sentence_id", ""),
                    "after": text,
                    "keys": citation.get("keys", []),
                    "note": citation.get("note", ""),
                })
            else:
                changes.append({
                    "type": "renumber-citation",
                    "sentence_id": citation.get("sentence_id", ""),
                    "before": citation.get("raw", ""),
                    "after": text,
                    "entry_ids": citation.get("entry_ids", []),
                })

    # reference section
    ref_text = _ref_block(doc, ledger, style, style_format)
    if doc.get("ref_heading"):
        heading_end = doc["ref_start"]
        edits.append((heading_end, doc.get("ref_end", len(doc["text"])), "\n" + ref_text + "\n"))
        changes.append({"type": "rebuild-reference-list", "count": len(ledger["order"]),
                        "target": style_format})
    else:
        edits.append((len(doc["text"]), len(doc["text"]),
                      "\n\n## 参考文献\n\n" + ref_text + "\n"))
        changes.append({"type": "append-reference-list", "count": len(ledger["order"]),
                        "target": style_format})

    edits.sort(key=lambda e: (e[0], e[1]), reverse=True)
    text = doc["text"]
    for start, end, replacement in edits:
        text = text[:start] + replacement + text[end:]
    return text, changes, rendered


# ---------------------------------------------------------------------------
# result and integrity check
# ---------------------------------------------------------------------------

def build_result(case_id, status, ledger, verification, changes, outputs,
                 uncertainties, candidates=None, summary=""):
    references = []
    for eid in ledger["order"]:
        entry = ledger["by_id"][eid]
        references.append({
            "number": ledger["numbers"].get(eid),
            "id": eid,
            "key": (entry.get("keys") or [eid])[0],
            "title": entry.get("title", ""),
            "year": entry.get("year", ""),
            "type": entry.get("type", ""),
            "doi": entry.get("doi", ""),
            "formatted": format_entry(entry, "gbt7714-2015"),
        })
    citation_view = []
    for citation in ledger["citations"]:
        citation_view.append({
            "sentence_id": citation.get("sentence_id", ""),
            "kind": citation.get("kind", ""),
            "inserted": bool(citation.get("inserted")),
            "entry_ids": citation.get("entry_ids", []),
            "numbers": [ledger["numbers"].get(eid) for eid in citation.get("entry_ids", [])
                        if eid in ledger["numbers"]],
            "keys": [((ledger["by_id"].get(eid) or {}).get("keys") or [eid])[0]
                     for eid in citation.get("entry_ids", [])],
        })
    result = {
        "case_id": case_id,
        "status": status,
        "summary": summary,
        "outputs": outputs,
        # the *file* references.md is mapped to top-level ``references`` by
        # apply_contract(); the structured records stay here so nothing is lost
        "reference_entries": references,
        "citations": citation_view,
        "verification": verification,
        "duplicates": ledger["clusters"],
        "changes": changes,
        "uncertainties": uncertainties,
        "metrics": {
            "entries_total": len(ledger["entries"]),
            "entries_cited": len(ledger["order"]),
            "entries_uncited": len(ledger["uncited"]),
            "citations_total": len(ledger["citations"]),
            "citations_inserted": sum(1 for c in ledger["citations"] if c.get("inserted")),
            "duplicate_clusters": len(ledger["clusters"]),
            "missing_entries": sum(1 for e in ledger["entries"] if e["id"].startswith("missing:")),
        },
        "warnings": ledger.get("warnings", []),
    }
    if candidates is not None:
        result["claim_candidates"] = [
            {"sentence_id": c["sentence_id"], "auto_key": c.get("auto_key"),
             "top": c.get("candidates", [])[:3]}
            for c in candidates
        ]
    return result


# ---------------------------------------------------------------------------
# output_contract
# ---------------------------------------------------------------------------

#: suffixes that turn a top-level result string into a verifiable artifact path
CONTRACT_FILE_EXTS = (".md", ".markdown", ".json", ".txt", ".docx", ".tex")

#: structured result fields that are never replaced by a contract path; when a
#: contract reuses one of these names the conflict is recorded instead.
STRUCTURAL_RESULT_FIELDS = {
    "case_id", "status", "outputs", "evidence", "uncertainties",
    "contract", "contract_notes", "contract_unmapped",
}

#: default deliverables exposed at the top level even without any contract
DEFAULT_CONTRACT_FIELDS = {
    "manuscript": "manuscript",
    "references": "references",
    "change_log": "changes",
    "summary": "summary",
    "result": "result",
}

#: keyword -> outputs key; order matters (more specific keywords first)
_CONTRACT_TARGETS = (
    (("verif", "校验", "核验"), "verification"),
    (("bibliograph", "reference", "bib", "ref", "文献", "引用"), "references"),
    (("manuscript", "draft", "paper", "article", "document", "text",
      "稿件", "正文", "论文", "手稿"), "manuscript"),
    (("ledger", "账本"), "ledger"),
    (("change", "diff", "change_log", "修改", "改动", "变动", "变更"), "changes"),
    (("check", "自检"), "check"),
    (("report", "报告"), "report"),
    (("result", "json", "结果", "数据"), "result"),
)


def _contract_list_fields(items):
    """Field names from a contract list (strings or ``{"name": ...}`` objects)."""
    fields = []
    for item in items:
        if isinstance(item, str):
            fields.append(item)
        elif isinstance(item, dict):
            for name in ("name", "field", "key", "output", "id"):
                if isinstance(item.get(name), str) and item.get(name):
                    fields.append(item[name])
                    break
    return fields


CONTRACT_WRAPPERS = ("required", "fields", "files", "outputs", "deliverables")


def contract_fields(case):
    """Return every field name declared in ``case.output_contract``.

    The contract may be a dict (field names are the keys) or a list whose items
    are strings or objects with a ``name`` / ``field`` / ``key`` / ``output`` /
    ``id`` member.  A single ``required`` / ``fields`` / ``files`` / ``outputs``
    / ``deliverables`` wrapper is expanded.  Duplicates are dropped, order is
    preserved.
    """
    contract = {}
    if isinstance(case, dict):
        contract = case.get("output_contract") or case.get("outputs_contract") or {}
    fields = []
    if isinstance(contract, dict):
        fields = [str(key) for key in contract.keys()]
        if len(fields) == 1 and fields[0].strip().lower() in CONTRACT_WRAPPERS:
            inner = contract[list(contract.keys())[0]]
            if isinstance(inner, dict):
                fields = [str(key) for key in inner.keys()]
            elif isinstance(inner, list):
                fields = _contract_list_fields(inner)
    elif isinstance(contract, list):
        fields = _contract_list_fields(contract)
    out = []
    for field in fields:
        field = str(field).strip()
        if field and field not in out:
            out.append(field)
    return out


def _contract_key(field):
    return re.sub(r"[^a-z0-9]+", "_", str(field).lower()).strip("_")


def map_contract_field(field, outputs):
    """Map a contract field name to a key of *outputs*; ``None`` if unknown."""
    key = _contract_key(field)
    if key and key in outputs and outputs.get(key):
        return key
    low, raw = str(field).lower(), str(field)
    for keywords, target in _CONTRACT_TARGETS:
        if not outputs.get(target):
            continue
        for keyword in keywords:
            if keyword in low or keyword in raw:
                return target
    return None


def _existing_file(out_dir, path):
    """True when *path* is a non-empty artifact that exists (or is result.json)."""
    if not path:
        return False
    if path == "result.json":
        # written right after the contract is applied
        return True
    if out_dir is None:
        return True
    return os.path.isfile(os.path.join(out_dir, path.replace("/", os.sep)))


def _fallback_path(outputs, out_dir):
    for candidate in (outputs.get("report"), "report.md",
                      outputs.get("references"), "references.md"):
        if _existing_file(out_dir, candidate):
            return candidate
    return "result.json"


def apply_contract(result, case, outputs, out_dir=None):
    """Copy every ``output_contract`` field to the top level of *result*.

    Behaviour, in order:

    1. five default deliverables (``manuscript``, ``references``,
       ``change_log``, ``summary``, ``result``) are exposed at the top level as
       soon as real artifacts exist, so a reader never has to dig into
       ``outputs``;
    2. every field declared by ``case.output_contract`` is written to the top
       level next to ``case_id``/``status``/``outputs`` -- not hidden inside a
       ``contract`` sub-object;
    3. a field that cannot be mapped is pointed at an existing fallback file
       and explained in ``contract_notes``; ``null`` is never written;
    4. structured fields (``status``, ``evidence`` ...) keep their structured
       value when a contract reuses their name; the conflict is noted.
    """
    fields = contract_fields(case)
    mapping, notes, unmapped = {}, {}, []

    # 1) default top-level deliverables, only when the run produced artwork
    defaults = {}
    for name in ("manuscript", "references", "change_log"):
        target = DEFAULT_CONTRACT_FIELDS[name]
        path = outputs.get(target) or ""
        if _existing_file(out_dir, path):
            defaults[name] = path
        elif outputs.get("manuscript"):
            defaults[name] = "result.json"
            notes.setdefault(
                name, "默认字段 %s 的产物未生成，已指向存在的兜底文件 result.json" % name)
    if defaults:
        defaults["summary"] = result.get("summary", "")
        defaults["result"] = "result.json"
        if outputs.get("manuscript_docx"):
            defaults["manuscript_docx"] = outputs["manuscript_docx"]
    for name, value in defaults.items():
        if name in STRUCTURAL_RESULT_FIELDS:
            continue
        if not result.get(name):
            result[name] = value

    # 2) contract fields win over the defaults
    for field in fields:
        key = _contract_key(field)
        if field in STRUCTURAL_RESULT_FIELDS or key in STRUCTURAL_RESULT_FIELDS:
            notes[field] = ("output_contract 字段与 result.json 固定结构字段 %s 同名，"
                            "保留结构化值，实际产物见 outputs" % key)
            mapping[field] = "<structural:%s>" % key
            continue
        if key in ("case_id", "id") or field == "case_id":
            result[field] = result.get("case_id", "")
            mapping[field] = "case_id"
            continue
        if key == "state" or "状态" in str(field):
            result[field] = (result.get("status") or {}).get("state", "partial")
            mapping[field] = "status.state"
            continue
        if key in ("summary", "abstract") or any(
                term in str(field) for term in ("摘要", "总结", "概述")):
            result[field] = result.get("summary", "")
            mapping[field] = "summary（文本，非路径）"
            continue

        target = map_contract_field(field, outputs)
        path = outputs.get(target) if target else ""
        if not _existing_file(out_dir, path):
            reason = ("无法唯一映射到已生成的产物" if not target
                      else "映射目标 %s 不存在" % path)
            path = _fallback_path(outputs, out_dir)
            unmapped.append(field)
            notes[field] = "%s，已指向存在的兜底文件 %s" % (reason, path)
        result[field] = path
        mapping[field] = path

    result["contract"] = mapping
    result["contract_notes"] = notes
    result["contract_unmapped"] = unmapped
    return result


def write_json(path, payload):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# self-check of rendered output
# ---------------------------------------------------------------------------

def check_outputs(text, ledger, style="numeric", fmt="markdown"):
    problems = []
    warnings = []
    if style != "numeric":
        return {"ok": True, "problems": [], "warnings": ["author-year 样式不做编号连续性检查"]}
    if fmt == "latex":
        return {"ok": True, "problems": [], "warnings": ["LaTeX 由编译器编号"]}
    # only the prose counts: numbered entries in the reference list would
    # otherwise mask a missing in-text marker
    body = text
    cut = re.search(
        r"(?m)^\s{0,3}(?:#{1,6}\s*)?(references?|bibliography|参考文献|引用文献)\s*$",
        text, re.I)
    if cut:
        body = text[:cut.start()]
    markers = re.findall(r"\[(\d[\d,\-]*)\]", body)
    nums = set()
    for marker in markers:
        for part in marker.split(","):
            if "-" in part:
                a, b = part.split("-", 1)
                if a.isdigit() and b.isdigit():
                    nums.update(range(int(a), int(b) + 1))
            elif part.isdigit():
                nums.add(int(part))
    expected = set(ledger["numbers"].values())
    missing = sorted(expected - nums)
    extra = sorted(nums - expected)
    if missing:
        problems.append("正文缺少编号：%s" % missing)
    if extra:
        problems.append("正文出现文献表中不存在的编号：%s" % extra)
    if nums:
        top = max(nums)
        gaps = [n for n in range(1, top + 1) if n not in nums]
        if gaps:
            warnings.append("编号不连续（可能该条目只在文献表中）：%s" % gaps)
    doisl = [C.norm_doi(e.get("doi")) for e in ledger["entries"] if e.get("doi")]
    dup = {d for d in doisl if doisl.count(d) > 1}
    if dup:
        problems.append("文献表中仍有重复 DOI：%s" % sorted(dup))
    return {"ok": not problems, "problems": problems, "warnings": warnings}
