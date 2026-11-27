#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Parsing layer for citation-integrity.

The module turns two raw inputs into one neutral model:

* a manuscript (Markdown / LaTeX / plain text), kept byte-for-byte, with
  paragraph, sentence and citation-marker offsets recorded -- never rewritten
  here;
* a bibliography library (BibTeX / RIS / CSL-JSON / EndNote / PubMed / a plain
  GB/T 7714 reference list), normalised into a single record shape.

Everything downstream (dedupe, renumber, render) works on this model.  That is
what makes the "one ledger, two renderings" guarantee possible: the original
files are read once and every later step is a declared edit with an offset.

No third-party dependency is used here; the code runs on Python 3.9+.
"""

import difflib
import hashlib
import json
import os
import re
import unicodedata

# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

CJK_RE = re.compile(r"[\u3400-\u9fff]")
SPACE_RE = re.compile(r"\s+")
DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"'<>]+", re.I)
YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
ARXIV_DOI_RE = re.compile(r"^10\.48550/arxiv\.", re.I)

# words that must not end a sentence when followed by a full stop
ABBREV = {
    "al", "e.g", "i.e", "eg", "ie", "fig", "figs", "eq", "eqs", "ref", "refs",
    "vs", "etc", "no", "nos", "vol", "vols", "pp", "p", "dr", "mr", "mrs",
    "ms", "prof", "approx", "ca", "cf", "sec", "secs", "tab", "supp", "st",
    "jr", "sr", "inc", "ltd", "co", "corp", "dept", "univ", "ed", "eds",
    "edn", "ch", "chap", "resp", "min", "max", "avg", "ref", "sect", "para",
}
CLOSERS = "\"')]}”’」，。；：！？"
CORPORATE_HINTS = re.compile(
    r"(University|Institute|Organization|Association|Committee|Consortium|"
    r"Group|Team|Corporation|Inc\.|Ltd\.|Center|Centre|Department|Ministry|"
    r"Agency|Society|Council|Foundation|WHO|World Health)",
    re.I)


def nfkc(text):
    """Normalise full-width characters (［１］ -> [1]) without touching newlines."""
    return unicodedata.normalize("NFKC", text or "")


def clean_text(value):
    if value is None:
        return ""
    text = str(value)
    text = text.replace("\u00a0", " ").replace("\u3000", " ")
    text = re.sub(r"\\&", "&", text)
    # strip one level of LaTeX protection, keep inner braces for later steps
    text = text.replace("~", " ")
    text = SPACE_RE.sub(" ", text)
    return text.strip()


def unbrace(text):
    text = clean_text(text)
    prev = None
    while prev != text:
        prev = text
        text = re.sub(r"\{([^{}]*)\}", r"\1", text)
    return text.replace("{", "").replace("}", "").strip()


def norm_title(title):
    text = unbrace(title).lower()
    text = nfkc(text)
    text = re.sub(r"[^\w\u3400-\u9fff]+", " ", text, flags=re.U)
    return SPACE_RE.sub(" ", text).strip()


def title_tokens(title):
    """Latin content words plus CJK bigrams -- enough for blocking and scoring."""
    text = nfkc(unbrace(title)).lower()
    tokens = set()
    for word in re.findall(r"[a-z][a-z0-9\-]{2,}", text):
        if word not in STOPWORDS:
            tokens.add(word)
    cjk = "".join(CJK_RE.findall(text))
    for i in range(len(cjk) - 1):
        tokens.add(cjk[i:i + 2])
    return tokens


def title_similarity(a, b):
    """Blend of character similarity and token Jaccard, in [0, 1]."""
    na, nb = norm_title(a), norm_title(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    seq = difflib.SequenceMatcher(None, na, nb).ratio()
    ta, tb = title_tokens(a), title_tokens(b)
    jac = (len(ta & tb) / len(ta | tb)) if (ta and tb) else 0.0
    return round(0.6 * seq + 0.4 * jac, 3)


def norm_doi(doi):
    text = nfkc(doi or "").strip()
    text = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", text, flags=re.I)
    text = text.strip().rstrip(".,;)")
    return text.lower()


def norm_pages(pages):
    text = nfkc(pages or "").strip()
    text = re.sub(r"\s*[-–—~]+\s*", "-", text)
    return text.strip(" .")


def year_of(value):
    m = YEAR_RE.search(str(value or ""))
    return m.group(1) if m else ""


def author_family(author):
    author = unbrace(author).strip()
    if not author:
        return ""
    if "," in author:
        return author.split(",", 1)[0].strip()
    parts = author.split()
    if len(parts) >= 3 and parts[-2].lower() in ("van", "von", "de", "der", "den", "da", "di", "la", "le"):
        return " ".join(parts[-2:])
    return parts[-1] if parts else author


def split_bib_authors(raw):
    """Split a BibTeX author field on top-level ' and ' only.

    A comma inside 'Family, Given' is part of the name, not a separator; using
    the generic list splitter here turns every given name into a separate
    author, which then breaks GB/T and APA rendering.
    """
    raw = unbrace(raw)
    parts, buf, depth = [], "", 0
    i = 0
    while i < len(raw):
        c = raw[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth = max(0, depth - 1)
        if depth == 0 and raw[i:i + 5].lower() == " and ":
            parts.append(buf)
            buf = ""
            i += 5
            continue
        buf += c
        i += 1
    parts.append(buf)
    return [p.strip() for p in parts if p.strip()]


def split_list_authors(raw):
    """Split a plain reference-list author string: 'SMITH J, LEE A'."""
    raw = unbrace(raw)
    parts = re.split(r"[;,]", raw)
    return [p.strip() for p in parts if p.strip()]


def split_authors_raw(raw):
    """Backward-compatible alias used by older callers."""
    return split_list_authors(raw)


def normalise_author(name):
    """Return 'Family, Given' where possible, otherwise the original name."""
    name = clean_text(name).strip(" .,;")
    if not name:
        return ""
    if CJK_RE.search(name):
        return name
    if CORPORATE_HINTS.search(name) and len(name.split()) >= 2:
        return name
    # GB/T-style "SMITH J" / "LEE A K": surname first, initials after
    if name.isupper() and " " in name:
        parts = name.split()
        if len(parts) >= 2 and re.fullmatch(r"[A-Z]{1,3}\.?", parts[-1]):
            family = " ".join(parts[:-1]).title()
            return "%s, %s" % (family, parts[-1].rstrip("."))
    if "," in name:
        family, given = name.split(",", 1)
        family, given = family.strip(), given.strip()
    else:
        parts = name.split()
        if len(parts) == 1:
            return name
        # particle surnames such as "van der Waals"
        cut = len(parts) - 1
        while cut > 0 and parts[cut - 1].lower() in (
            "van", "von", "de", "der", "den", "da", "di", "la", "le", "del",
        ):
            cut -= 1
        family, given = " ".join(parts[cut:]), " ".join(parts[:cut])
    if not given:
        return family
    return "%s, %s" % (family, given)


def initials(given):
    """'John Ronald' -> 'J R' / 'J. R.' stripped of punctuation."""
    tokens = re.findall(r"[A-Za-z]+", given or "")
    return " ".join(t[0].upper() for t in tokens) if tokens else ""


def entry_language(entry):
    return "zh" if CJK_RE.search(entry.get("title", "") or "") else "en"


STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "these", "those",
    "are", "was", "were", "have", "has", "had", "not", "but", "can", "may",
    "using", "used", "use", "based", "into", "than", "then", "when", "where",
    "which", "while", "also", "such", "more", "most", "between", "through",
    "their", "there", "they", "them", "its", "our", "your", "his", "her",
    "study", "paper", "results", "method", "methods", "approach", "propose",
    "proposed", "show", "shows", "shown", "one", "two", "new", "high", "low",
}


# ---------------------------------------------------------------------------
# entry construction
# ---------------------------------------------------------------------------

def new_entry(**kwargs):
    entry = {
        "id": "",
        "keys": [],
        "type": "misc",
        "title": "",
        "authors": [],
        "year": "",
        "container": "",
        "volume": "",
        "issue": "",
        "pages": "",
        "doi": "",
        "url": "",
        "publisher": "",
        "address": "",
        "edition": "",
        "abstract": "",
        "language": "",
        "source": "",
        "source_format": "",
        "parse_quality": "high",
        "raw": "",
        "extra": {},
    }
    for key, value in kwargs.items():
        if key in entry:
            entry[key] = value
        else:
            entry["extra"][key] = value
    entry["doi"] = norm_doi(entry.get("doi"))
    entry["year"] = year_of(entry.get("year"))
    entry["pages"] = norm_pages(entry.get("pages"))
    if not entry["language"]:
        entry["language"] = entry_language(entry)
    if not entry["id"]:
        first_author = author_family(entry["authors"][0]) if entry.get("authors") else ""
        seed = (norm_title(entry["title"]) + "|" + entry["year"] + "|"
                + entry["doi"] + "|" + first_author.lower())
        entry["id"] = "e" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:10]
    if entry["keys"] and entry["id"] in entry["keys"]:
        pass
    return entry


def _finish(entry, key=None):
    if key:
        entry["id"] = key
        entry["keys"] = [key]
    return new_entry(**entry)


# ---------------------------------------------------------------------------
# BibTeX
# ---------------------------------------------------------------------------

BIB_TYPE_MAP = {
    "article": "article",
    "book": "book",
    "booklet": "book",
    "inbook": "incollection",
    "incollection": "incollection",
    "inproceedings": "inproceedings",
    "conference": "inproceedings",
    "proceedings": "proceedings",
    "manual": "misc",
    "mastersthesis": "thesis",
    "phdthesis": "thesis",
    "techreport": "report",
    "unpublished": "preprint",
    "online": "online",
    "misc": "misc",
}


def _read_group(text, index, opener="{"):
    closer = "}" if opener == "{" else ")"
    depth = 0
    out = []
    i = index
    while i < len(text):
        c = text[i]
        if c == "{":
            depth += 1
            if depth > 1:
                out.append(c)
        elif c == "}":
            depth -= 1
            if depth == 0:
                return "".join(out), i + 1
            out.append(c)
        elif c == closer and closer == ")" and depth == 0:
            return "".join(out), i + 1
        else:
            out.append(c)
        i += 1
    return "".join(out), i


def _read_quoted(text, index):
    i = index + 1
    out = []
    while i < len(text) and text[i] != '"':
        if text[i] == "\\" and i + 1 < len(text):
            out.append(text[i:i + 2])
            i += 2
        else:
            out.append(text[i])
            i += 1
    return "".join(out), i + 1


def _parse_bib_fields(body):
    fields = {}
    i, n = 0, len(body)
    while i < n:
        while i < n and body[i] in " \t\r\n,":
            i += 1
        if i >= n:
            break
        m = re.match(r"([A-Za-z][\w\-]*)\s*=\s*", body[i:])
        if not m:
            i += 1
            continue
        name = m.group(1).lower()
        i += m.end()
        parts = []
        while i < n:
            while i < n and body[i] in " \t\r\n":
                i += 1
            if i < n and body[i] == "{":
                value, i = _read_group(body, i, "{")
            elif i < n and body[i] == '"':
                value, i = _read_quoted(body, i)
            else:
                j = i
                while j < n and body[j] not in ",\n":
                    j += 1
                value = body[i:j].strip()
                i = j
            parts.append(value)
            while i < n and body[i] in " \t\r\n":
                i += 1
            if i < n and body[i] == "#":
                i += 1
                continue
            break
        fields[name] = "".join(parts)
    return fields


def parse_bibtex(text):
    entries = []
    i, n = 0, len(text)
    while True:
        at = text.find("@", i)
        if at < 0:
            break
        m = re.match(r"@([A-Za-z]+)\s*([{(])", text[at:])
        if not m:
            i = at + 1
            continue
        bib_type = m.group(1).lower()
        opener = m.group(2)
        if bib_type in ("comment", "preamble", "string"):
            i = at + m.end()
            continue
        start = at + m.end()
        depth = 0
        j = start
        while j < n:
            c = text[j]
            if c == "{":
                depth += 1
            elif c == "}":
                if depth == 0:
                    break
                depth -= 1
            elif c == ")" and opener == "(" and depth == 0:
                break
            j += 1
        body = text[start:j]
        i = j + 1
        # split key / fields at the first top-level comma
        k, depth = 0, 0
        while k < len(body):
            if body[k] == "{":
                depth += 1
            elif body[k] == "}":
                depth -= 1
            elif body[k] == "," and depth == 0:
                break
            k += 1
        key = body[:k].strip().strip('"')
        fields = _parse_bib_fields(body[k + 1:])
        entry = _entry_from_bib(key, bib_type, fields)
        if entry:
            entries.append(entry)
    return entries


def _entry_from_bib(key, bib_type, fields):
    title = unbrace(fields.get("title", ""))
    if not title and not fields:
        return None
    authors = [normalise_author(a) for a in split_bib_authors(fields.get("author", ""))]
    authors = [a for a in authors if a]
    container = unbrace(fields.get("journal") or fields.get("booktitle") or "")
    year = year_of(fields.get("year") or fields.get("date") or "")
    entry_type = BIB_TYPE_MAP.get(bib_type, "misc")
    if not container and entry_type == "article":
        entry_type = "misc"
    doi = fields.get("doi", "")
    url = fields.get("url", "")
    if not doi and url:
        m = DOI_RE.search(url)
        if m:
            doi = m.group(0)
    return _finish({
        "type": entry_type,
        "title": title,
        "authors": authors,
        "year": year,
        "container": container,
        "volume": unbrace(fields.get("volume", "")),
        "issue": unbrace(fields.get("number", "")),
        "pages": fields.get("pages", ""),
        "doi": doi,
        "url": url,
        "publisher": unbrace(fields.get("publisher", "")),
        "address": unbrace(fields.get("address", "")),
        "edition": unbrace(fields.get("edition", "")),
        "abstract": unbrace(fields.get("abstract", "")),
        "source_format": "bibtex",
        "raw": "@%s{%s}" % (bib_type, key),
    }, key or None)


# ---------------------------------------------------------------------------
# RIS
# ---------------------------------------------------------------------------

RIS_TYPE_MAP = {
    "JOUR": "article", "JFULL": "article", "MGZN": "article", "NEWS": "article",
    "BOOK": "book", "EBOOK": "book", "CHAP": "incollection", "ECHAP": "incollection",
    "CONF": "inproceedings", "CPAPER": "inproceedings", "THES": "thesis",
    "RPRT": "report", "ELEC": "online", "WEB": "online", "GEN": "misc",
    "UNPB": "preprint", "PAT": "patent", "STAND": "standard",
}


def parse_ris(text):
    """Compatibility wrapper; the list-preserving parser is authoritative."""
    return parse_ris_entries(text)


def parse_ris_entries(text):
    """RIS parser that keeps repeated AU/TI tags instead of collapsing them."""
    records, cur, last_tag = [], None, None
    for raw_line in text.splitlines():
        m = re.match(r"^([A-Z][A-Z0-9])\s{2}-\s?(.*)$", raw_line)
        if not m:
            if cur is not None and last_tag and raw_line.strip():
                cur[last_tag].append(raw_line.strip())
            continue
        tag, value = m.group(1), m.group(2).strip()
        if tag == "TY":
            cur = {"TY": [value]}
        elif tag == "ER":
            if cur is not None:
                records.append(cur)
            cur = None
        elif cur is not None:
            cur.setdefault(tag, []).append(value)
        last_tag = tag
    if cur is not None:
        records.append(cur)
    out = []
    for rec in records:
        out.append(_entry_from_ris({k: v[0] for k, v in rec.items()}, rec))
    return [e for e in out if e]


def _entry_from_ris(flat, lists=None):
    lists = lists or {}
    ty = (flat.get("TY") or "GEN").upper()
    authors = [normalise_author(a) for a in lists.get("AU", []) + lists.get("A1", [])]
    authors = [a for a in authors if a]
    title = unbrace(flat.get("TI") or flat.get("T1") or "")
    container = unbrace(flat.get("JO") or flat.get("JF") or flat.get("T2") or "")
    year = year_of(flat.get("PY") or flat.get("Y1") or "")
    doi = flat.get("DO", "")
    url = flat.get("UR", "")
    if not doi and url:
        m = DOI_RE.search(url)
        if m:
            doi = m.group(0)
    sp, ep = norm_pages(flat.get("SP", "")), norm_pages(flat.get("EP", ""))
    pages = sp if not ep else (sp + "-" + ep if sp else ep)
    return _finish({
        "type": RIS_TYPE_MAP.get(ty, "misc"),
        "title": title,
        "authors": authors,
        "year": year,
        "container": container,
        "volume": flat.get("VL", ""),
        "issue": flat.get("IS", ""),
        "pages": pages,
        "doi": doi,
        "url": url,
        "publisher": flat.get("PB", ""),
        "address": flat.get("CY", ""),
        "abstract": unbrace(flat.get("AB", "")),
        "source_format": "ris",
        "raw": "TY  - %s / TI  - %s" % (ty, title),
    })


# ---------------------------------------------------------------------------
# CSL-JSON
# ---------------------------------------------------------------------------

CSL_TYPE_MAP = {
    "article-journal": "article", "article-magazine": "article",
    "article-newspaper": "article", "book": "book", "chapter": "incollection",
    "paper-conference": "inproceedings", "thesis": "thesis", "report": "report",
    "posted-content": "preprint", "manuscript": "misc", "webpage": "online",
    "dataset": "dataset", "patent": "patent", "standard": "standard",
}


def parse_csl(text):
    try:
        data = json.loads(text)
    except Exception:
        return []
    if isinstance(data, dict):
        items = data.get("items") or data.get("references") or []
        if isinstance(items, dict):
            items = list(items.values())
    elif isinstance(data, list):
        items = data
    else:
        items = []
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        authors = []
        for a in item.get("author") or []:
            if isinstance(a, dict):
                family, given = a.get("family", ""), a.get("given", "")
                if family and given:
                    authors.append(normalise_author("%s, %s" % (family, given)))
                elif family or given or a.get("literal"):
                    authors.append(clean_text(family or given or a.get("literal")))
            elif isinstance(a, str):
                authors.append(normalise_author(a))
        issued = item.get("issued") or {}
        parts = (issued.get("date-parts") or [[None]])[0] if isinstance(issued, dict) else []
        year = str(parts[0]) if parts and parts[0] else year_of(item.get("issued", ""))
        doi = item.get("DOI", "") or item.get("doi", "")
        container = item.get("container-title", "") or ""
        if isinstance(container, list):
            container = container[0] if container else ""
        return_type = CSL_TYPE_MAP.get(item.get("type", ""), "misc")
        key = item.get("id") or item.get("citation-key") or ""
        entry = _finish({
            "type": return_type,
            "title": unbrace(item.get("title", "")),
            "authors": [a for a in authors if a],
            "year": year,
            "container": unbrace(container),
            "volume": str(item.get("volume", "") or ""),
            "issue": str(item.get("issue", "") or ""),
            "pages": item.get("page", "") or "",
            "doi": doi,
            "url": item.get("URL", "") or item.get("url", ""),
            "publisher": item.get("publisher", "") or "",
            "abstract": unbrace(item.get("abstract", "")),
            "source_format": "csl-json",
            "raw": json.dumps(item, ensure_ascii=False)[:400],
        }, key or None)
        out.append(entry)
    return out


# ---------------------------------------------------------------------------
# EndNote / PubMed / plain text
# ---------------------------------------------------------------------------

ENW_TYPE_MAP = {
    "journal article": "article", "book": "book", "book section": "incollection",
    "conference paper": "inproceedings", "thesis": "thesis", "report": "report",
    "web page": "online", "generic": "misc",
}


def parse_enw(text):
    records, cur, last = [], None, None
    for line in text.splitlines():
        m = re.match(r"^(%[0-9A-Za-z@!])\s+(.*)$", line)
        if m:
            tag, value = m.group(1), m.group(2).strip()
            if tag == "%0":
                if cur:
                    records.append(cur)
                cur = {"%0": [value]}
            elif cur is not None:
                cur.setdefault(tag, []).append(value)
            last = tag
        elif cur is not None and last and line.strip():
            cur.setdefault(last, []).append(line.strip())
    if cur:
        records.append(cur)
    out = []
    for rec in records:
        flat = {k: v[0] for k, v in rec.items()}
        authors = [normalise_author(a) for a in rec.get("%A", [])]
        out.append(_finish({
            "type": ENW_TYPE_MAP.get(flat.get("%0", "").lower(), "misc"),
            "title": unbrace(flat.get("%T", "")),
            "authors": [a for a in authors if a],
            "year": year_of(flat.get("%D", "")),
            "container": unbrace(flat.get("%J", "") or flat.get("%B", "")),
            "volume": flat.get("%V", ""),
            "issue": flat.get("%N", ""),
            "pages": flat.get("%P", ""),
            "doi": flat.get("%R", ""),
            "url": flat.get("%U", ""),
            "publisher": flat.get("%I", ""),
            "abstract": unbrace(flat.get("%X", "")),
            "source_format": "endnote",
            "raw": "%0 " + flat.get("%0", ""),
        }, None))
    return out


def parse_nbib(text):
    records, cur, last = [], None, None
    for line in text.splitlines():
        m = re.match(r"^([A-Z]{2,4})\s*-\s?(.*)$", line)
        if m:
            tag, value = m.group(1), m.group(2).strip()
            if tag == "PMID":
                if cur:
                    records.append(cur)
                cur = {"PMID": [value]}
            elif cur is not None:
                cur.setdefault(tag, []).append(value)
            last = tag
        elif cur is not None and last and line.startswith("      ") and line.strip():
            cur.setdefault(last, []).append(line.strip())
    if cur:
        records.append(cur)
    out = []
    for rec in records:
        flat = {k: " ".join(v) for k, v in rec.items()}
        authors = [normalise_author(a) for a in rec.get("AU", [])]
        doi = ""
        for lid in rec.get("LID", []) + rec.get("AID", []):
            m = DOI_RE.search(lid)
            if m:
                doi = m.group(0)
                break
        pages = flat.get("PG", "")
        out.append(_finish({
            "type": "article" if flat.get("TA") else "misc",
            "title": unbrace(flat.get("TI", "")),
            "authors": [a for a in authors if a],
            "year": year_of(flat.get("DP", "")),
            "container": flat.get("TA", ""),
            "volume": flat.get("VI", ""),
            "issue": flat.get("IP", ""),
            "pages": pages,
            "doi": doi,
            "url": "",
            "abstract": unbrace(flat.get("AB", "")),
            "source_format": "pubmed",
            "raw": "PMID " + flat.get("PMID", ""),
        }, None))
    return out


REF_TYPE_MARK = re.compile(r"\[(J|M|D|C|N|R|S|P|G|Z|A|K|EB/OL|DB/OL|CP/DK|EB|DB)\]")
REF_TYPE_MAP = {
    "J": "article", "M": "book", "D": "thesis", "C": "inproceedings",
    "N": "article", "R": "report", "S": "standard", "P": "patent",
    "G": "misc", "Z": "misc", "A": "incollection", "K": "misc",
    "EB/OL": "online", "DB/OL": "dataset", "CP/DK": "electronic",
    "EB": "online", "DB": "dataset",
}


def split_reference_blocks(text):
    """Split a plain reference section into numbered blocks."""
    lines = text.splitlines()
    blocks, cur = [], None
    for line in lines:
        if not line.strip():
            continue
        m = re.match(r"^\s*(?:\[(\d{1,3})\]|(\d{1,3})[.)、])\s*(.*)$", line)
        if m:
            if cur:
                blocks.append(cur)
            cur = {"number": int(m.group(1) or m.group(2)), "text": m.group(3).strip()}
        elif cur is not None:
            cur["text"] = (cur["text"] + " " + line.strip()).strip()
    if cur:
        blocks.append(cur)
    return blocks


def parse_plain_reference(text):
    body = clean_text(text)
    mark = REF_TYPE_MARK.search(body)
    entry_type, before, after = "misc", body, ""
    if mark:
        entry_type = REF_TYPE_MAP.get(mark.group(1), "misc")
        before = body[:mark.start()].strip(" .")
        after = body[mark.end():].strip(" .")
    authors_raw, title = "", before
    if ". " in before:
        authors_raw, title = before.rsplit(". ", 1)
    authors = [normalise_author(a) for a in split_list_authors(authors_raw)] if authors_raw else []
    doi = ""
    m = DOI_RE.search(body)
    if m:
        doi = m.group(0)
    year = ""
    container, volume, issue, pages, publisher, address = "", "", "", "", "", ""
    rest = after
    ym = YEAR_RE.search(rest)
    if ym and entry_type in ("article", "inproceedings", "incollection"):
        year = ym.group(1)
        head = rest[:ym.start()].strip(" ,.")
        container = head.split(",")[0].strip() if head else ""
        tail = rest[ym.end():].strip(" ,.")
        vm = re.match(r"([\w\-]+)\s*(?:\(([^)]+)\))?\s*[:：]\s*([A-Za-z]?\d[\w\-–—]*)", tail)
        if vm:
            volume, issue, pages = vm.group(1), vm.group(2) or "", norm_pages(vm.group(3))
        else:
            pm = re.search(r"[:：]\s*([A-Za-z]?\d[\w\-–—]*)\s*$", tail)
            if pm:
                pages = norm_pages(pm.group(1))
    elif ym:
        year = ym.group(1)
        head = rest[:ym.start()].strip(" ,.")
        if ":" in head:
            address, publisher = [p.strip() for p in head.rsplit(":", 1)]
        else:
            publisher = head.strip(" .")
        pm = re.search(r"[:：]\s*([A-Za-z]?\d[\w\-–—]*)\s*$", rest[ym.end():])
        if pm:
            pages = norm_pages(pm.group(1))
    entry = _finish({
        "type": entry_type,
        "title": title,
        "authors": [a for a in authors if a],
        "year": year,
        "container": container,
        "volume": volume,
        "issue": issue,
        "pages": pages,
        "doi": doi,
        "publisher": publisher,
        "address": address,
        "source_format": "plain-text",
        "parse_quality": "medium" if mark else "low",
        "raw": body[:400],
    }, None)
    return entry


# ---------------------------------------------------------------------------
# library loading
# ---------------------------------------------------------------------------

def sniff_format(text, filename=""):
    ext = os.path.splitext(filename or "")[1].lower()
    if ext in (".bib", ".bibtex"):
        return "bibtex"
    if ext == ".ris":
        return "ris"
    if ext in (".json", ".csl"):
        return "csl-json"
    if ext in (".enw",):
        return "endnote"
    if ext in (".nbib", ".pubmed"):
        return "pubmed"
    stripped = text.lstrip()
    if stripped.startswith("@") and re.match(r"@\w+\s*[{(]", stripped):
        return "bibtex"
    if re.search(r"^TY\s{2}-", text, re.M):
        return "ris"
    if re.match(r"^\s*[\[{]", stripped) and ('"type"' in text or '"title"' in text):
        return "csl-json"
    if re.search(r"^%0\s", text, re.M):
        return "endnote"
    if re.search(r"^PMID-\s", text, re.M):
        return "pubmed"
    return "plain-text"


def parse_library_text(text, filename=""):
    fmt = sniff_format(text, filename)
    if fmt == "bibtex":
        entries = parse_bibtex(text)
    elif fmt == "ris":
        entries = parse_ris_entries(text)
    elif fmt == "csl-json":
        entries = parse_csl(text)
    elif fmt == "endnote":
        entries = parse_enw(text)
    elif fmt == "pubmed":
        entries = parse_nbib(text)
    else:
        entries = [parse_plain_reference(b["text"]) for b in split_reference_blocks(text)]
        if not entries:
            entries = [parse_plain_reference(line) for line in text.splitlines() if line.strip()]
    for entry in entries:
        entry["source"] = entry.get("source") or filename
    return entries, fmt


# ---------------------------------------------------------------------------
# manuscript
# ---------------------------------------------------------------------------

REF_HEAD_RE = re.compile(
    r"^\s{0,3}(?:#{1,6}\s*)?(references?|bibliography|works\s+cited|"
    r"参考文献|引用文献|文献列表|參考文獻)\s*[:：]?\s*$",
    re.I,
)

PANDOC_RE = re.compile(r"\[([^\[\]]*@[^\[\]]+)\]")
PANDOC_KEY_RE = re.compile(r"@([A-Za-z0-9_.:\-]+)")
LATEX_CITE_RE = re.compile(
    r"\\(?:cite|citep|citet|citealp|citealt|citeauthor|citeyear|parencite|"
    r"textcite|autocite|footcite|supercite|nocite)\*?"
    r"(?:\s*\[[^\]]*\]){0,2}\s*\{([^}]*)\}"
)
NUMERIC_RE = re.compile(r"(?<![\[(])\[(\d{1,3}(?:\s*[,，、;；\-–—~]\s*\d{1,3})*)\](?!\s*\()")
AUTHOR_YEAR_RE = re.compile(
    r"\(([A-Z][A-Za-z'’\-]+(?:\s+(?:and|&)\s+[A-Z][A-Za-z'’\-]+)?"
    r"(?:\s+et\s+al\.)?,\s*(?:19|20)\d{2}[a-z]?(?:\s*;\s*[^()]{1,80})?)\)"
)


def split_paragraphs(text, fmt):
    """Split on blank lines while respecting Markdown/LaTeX code blocks."""
    lines = text.splitlines(keepends=True)
    blocks, cur, cur_start, offset = [], [], 0, 0
    in_code = False
    fence = None
    for line in lines:
        stripped = line.strip()
        if fmt == "markdown" and (stripped.startswith("```") or stripped.startswith("~~~")):
            token = stripped[:3]
            if not in_code:
                in_code, fence = True, token
            elif token == fence:
                in_code, fence = False, None
        if not in_code and not stripped and cur:
            block_text = "".join(cur)
            blocks.append(_make_paragraph(len(blocks) + 1, cur_start, block_text))
            cur, cur_start = [], offset + len(line)
        else:
            if not cur:
                cur_start = offset
            cur.append(line)
        offset += len(line)
    if cur:
        blocks.append(_make_paragraph(len(blocks) + 1, cur_start, "".join(cur)))
    return blocks


def _make_paragraph(index, start, text):
    stripped = text.lstrip()
    kind = "para"
    if stripped.startswith("#"):
        kind = "heading"
    if stripped.startswith("```") or stripped.startswith("~~~"):
        kind = "code"
    return {
        "id": "p%03d" % index,
        "start": start,
        "end": start + len(text),
        "text": text,
        "kind": kind,
    }


def _is_abbreviation(text, start, dot_index):
    word = re.search(r"([A-Za-z][A-Za-z.]*)$", text[start:dot_index])
    if not word:
        return False
    token = word.group(1).lower().rstrip(".")
    if token in ABBREV:
        return True
    if len(token) == 1 and token.isalpha():
        return True
    if re.fullmatch(r"(?:[A-Za-z]\.)+[A-Za-z]", word.group(1)):
        return True
    return False


def split_sentences(text):
    """Return (start, end, sentence) triples with global offsets."""
    out = []
    n = len(text)
    start = 0
    i = 0
    while i < n:
        c = text[i]
        boundary = False
        if c in "。！？":
            boundary = True
        elif c in ".!?":
            nxt = text[i + 1] if i + 1 < n else ""
            if c == "." and i > 0 and text[i - 1].isdigit() and nxt.isdigit():
                boundary = False
            elif nxt and not (nxt.isspace() or nxt in CLOSERS or nxt == "\n"):
                boundary = False
            elif c == "." and _is_abbreviation(text, start, i):
                boundary = False
            elif c == "." and nxt and nxt.islower():
                boundary = False
            else:
                boundary = True
        if boundary:
            end = i + 1
            while end < n and text[end] in CLOSERS:
                end += 1
            piece = text[start:end]
            if piece.strip():
                lead = len(piece) - len(piece.lstrip())
                out.append((start + lead, end, piece.strip()))
            start = end
            i = end
            continue
        i += 1
    tail = text[start:]
    if tail.strip():
        lead = len(tail) - len(tail.lstrip())
        out.append((start + lead, start + len(tail), tail.strip()))
    return out


def parse_manuscript(text, fmt="markdown"):
    paragraphs = split_paragraphs(text, fmt)
    sentences = []
    for para in paragraphs:
        if para["kind"] == "code":
            continue
        for local_start, local_end, sentence in split_sentences(para["text"]):
            sentences.append({
                "id": "%s.s%02d" % (para["id"], len(sentences) + 1),
                "para_id": para["id"],
                "start": para["start"] + local_start,
                "end": para["start"] + local_end,
                "text": sentence,
                "has_citation": False,
            })
    # re-number per paragraph for stable ids
    counters = {}
    for s in sentences:
        counters[s["para_id"]] = counters.get(s["para_id"], 0) + 1
        s["id"] = "%s.s%02d" % (s["para_id"], counters[s["para_id"]])

    ref_heading = None
    for para in paragraphs:
        if REF_HEAD_RE.match(para["text"].strip()):
            ref_heading = para
            break
    if ref_heading is None:
        section = re.search(r"\\section\*?\s*\{\s*(?:References|Bibliography|参考文献)\s*\}", text)
        if section:
            ref_heading = {"id": "ref", "start": section.start(), "end": section.end(),
                           "text": section.group(0), "kind": "ref"}
        else:
            begin = re.search(r"\\begin\{thebibliography\}", text)
            if begin:
                # replacing from the environment start keeps the parser able to
                # see the \bibitem list that follows
                ref_heading = {"id": "ref", "start": begin.start(), "end": begin.start(),
                               "text": begin.group(0), "kind": "ref"}
            else:
                bib = re.search(r"\\bibliography\{", text)
                if bib:
                    ref_heading = {"id": "ref", "start": bib.start(), "end": bib.start(),
                                   "text": bib.group(0), "kind": "ref"}
    ref_start = ref_heading["end"] if ref_heading else len(text)
    ref_end = len(text)
    if ref_heading:
        tail = text[ref_start:]
        end_env = re.search(r"\\end\{thebibliography\}", tail)
        if end_env:
            ref_end = ref_start + end_env.end()

    # the reference list is data, not prose: exclude it from sentence-level
    # claim detection so it can never be mistaken for an uncited claim
    sentences = [s for s in sentences if s["end"] <= ref_start + 1]

    citations = find_citations(text, paragraphs, sentences, ref_start)
    for c in citations:
        for s in sentences:
            if s["start"] <= c["start"] < s["end"]:
                s["has_citation"] = True
                c["sentence_id"] = s["id"]
                break

    doc = {
        "text": text,
        "format": fmt,
        "paragraphs": paragraphs,
        "sentences": sentences,
        "citations": citations,
        "ref_heading": ref_heading,
        "ref_start": ref_start,
        "ref_end": ref_end,
        "stats": {
            "chars": len(text),
            "paragraphs": len([p for p in paragraphs if p["kind"] == "para"]),
            "sentences": len(sentences),
            "citations": len(citations),
        },
    }
    return doc


def find_citations(text, paragraphs, sentences, ref_start):
    code_ranges = [(p["start"], p["end"]) for p in paragraphs if p["kind"] == "code"]
    citations = []

    def inside_code(pos):
        return any(a <= pos < b for a, b in code_ranges)

    def add(kind, start, end, raw, keys=None, numbers=None):
        if start >= ref_start or inside_code(start):
            return
        citations.append({
            "kind": kind,
            "start": start,
            "end": end,
            "raw": raw,
            "keys": keys or [],
            "numbers": numbers or [],
            "sentence_id": "",
            "inserted": False,
        })

    occupied = []

    def free(start, end):
        return not any(not (end <= a or start >= b) for a, b in occupied)

    for para in paragraphs:
        if para["kind"] == "code" or para["start"] >= ref_start:
            continue
        chunk = para["text"]
        base = para["start"]
        # pandoc: [@key; @key2]
        for m in PANDOC_RE.finditer(chunk):
            keys = [k for k in PANDOC_KEY_RE.findall(m.group(1)) if k]
            if keys and free(base + m.start(), base + m.end()):
                add("pandoc", base + m.start(), base + m.end(), m.group(0), keys=keys)
                occupied.append((base + m.start(), base + m.end()))
        # latex: \cite{a,b}
        for m in LATEX_CITE_RE.finditer(chunk):
            keys = [k.strip() for k in m.group(1).split(",") if k.strip()]
            if keys and free(base + m.start(), base + m.end()):
                add("latex", base + m.start(), base + m.end(), m.group(0), keys=keys)
                occupied.append((base + m.start(), base + m.end()))
        # numeric: [1, 3-5]
        for m in NUMERIC_RE.finditer(chunk):
            if not free(base + m.start(), base + m.end()):
                continue
            numbers = expand_number_list(m.group(1))
            if not numbers:
                continue
            add("numeric", base + m.start(), base + m.end(), m.group(0), numbers=numbers)
            occupied.append((base + m.start(), base + m.end()))
        # author-year is recorded for diagnosis only; it is never renumbered
        for m in AUTHOR_YEAR_RE.finditer(chunk):
            if free(base + m.start(), base + m.end()):
                add("author-year", base + m.start(), base + m.end(), m.group(0))
                occupied.append((base + m.start(), base + m.end()))

    citations.sort(key=lambda c: c["start"])
    return citations


def expand_number_list(raw):
    text = nfkc(raw)
    numbers = []
    for part in re.split(r"[,，、;；]", text):
        part = part.strip()
        if not part:
            continue
        m = re.match(r"^(\d{1,3})\s*[\-–—~]\s*(\d{1,3})$", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a <= b and b - a <= 60:
                numbers.extend(range(a, b + 1))
            continue
        if part.isdigit():
            numbers.append(int(part))
    out = []
    for n in numbers:
        if n not in out:
            out.append(n)
    return out


def parse_embedded_references(doc):
    """Return [(number, raw_text)] parsed from the manuscript's own list."""
    if not doc.get("ref_heading"):
        return []
    text = doc["text"][doc["ref_start"]:]
    if "\\begin{thebibliography}" in text:
        items = []
        for m in re.finditer(r"\\bibitem(?:\[[^\]]*\])?\{([^}]*)\}\s*(.*?)(?=\\bibitem|\\end\{thebibliography\})", text, re.S):
            items.append((len(items) + 1, m.group(1).strip(), m.group(2).strip()))
        return items
    blocks = split_reference_blocks(text)
    return [(b["number"], "", b["text"]) for b in blocks]


__all__ = [
    "nfkc", "clean_text", "unbrace", "norm_title", "title_tokens",
    "title_similarity", "norm_doi", "norm_pages", "year_of", "author_family",
    "normalise_author", "initials", "new_entry", "parse_bibtex",    "parse_ris_entries", "parse_csl", "parse_enw", "parse_nbib",
    "parse_plain_reference", "split_reference_blocks", "sniff_format",
    "parse_library_text", "parse_manuscript", "find_citations",
    "expand_number_list", "parse_embedded_references", "entry_language",
    "REF_HEAD_RE",
]
