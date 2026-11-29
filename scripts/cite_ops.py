#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Operations layer: ledger, dedupe, citation binding, insertion, verification.

The ledger is the single source of truth.  A citation is a pointer to an entry
id; a number is an attribute of the entry, not a string pasted into the
manuscript.  Renumbering therefore cannot desynchronise the text from the
reference list -- both are rendered from the same assignment.

Design rules enforced here:

* no automatic merge when two different, non-preprint DOIs are present;
* no automatic merge across different first authors or years > 1 apart;
* every merge keeps its evidence and every original key stays resolvable;
* an unknown citation key is preserved as a visible placeholder, never dropped;
* claim-source judgements are lexical heuristics and are labelled as such.
"""

import hashlib
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

import cite_core as C

CLAIM_HINTS = re.compile(
    r"(\d|%|％|首次|表明|显示|证明|说明|显著|优于|超过|提高|降低|减少|增加|"
    r"first|novel|show|shows|shown|demonstrat|suggest|significant|"
    r"outperform|improv|reduc|increas|decreas|we find|we show)",
    re.I,
)
CAPTION_RE = re.compile(r"^\s*(figure|fig\.|table|图|表)\s*\d+", re.I)
TEST_DOI_PREFIXES = ("10.5555/", "10.1234/", "10.0000/", "10.xxxx/")


# ---------------------------------------------------------------------------
# matching helpers
# ---------------------------------------------------------------------------

def first_family(entry):
    for author in entry.get("authors") or []:
        family = C.author_family(author)
        if family:
            return family.lower()
    return ""


def same_preprint_pair(a, b):
    """True when exactly one DOI is an arXiv-style preprint DOI."""
    da, db = a.get("doi", ""), b.get("doi", "")
    if not da or not db:
        return False
    return bool(C.ARXIV_DOI_RE.match(da)) != bool(C.ARXIV_DOI_RE.match(db))


def same_work(a, b):
    """Return (is_same_work, evidence_sentence or '')."""
    if a.get("id") == b.get("id"):
        return True, "同一条记录"
    da, db = a.get("doi", ""), b.get("doi", "")
    if da and db and da == db:
        return True, "DOI 相同：%s" % da
    arxiv_a = (a.get("extra") or {}).get("arxiv_id") or ""
    arxiv_b = (b.get("extra") or {}).get("arxiv_id") or ""
    if arxiv_a and arxiv_a.lower() == arxiv_b.lower():
        return True, "arXiv 编号相同：%s" % arxiv_a

    ta, tb = a.get("title", ""), b.get("title", "")
    if not ta or not tb:
        return False, ""
    sim = C.title_similarity(ta, tb)
    fa, fb = first_family(a), first_family(b)
    ya, yb = a.get("year", ""), b.get("year", "")
    year_gap = abs(int(ya) - int(yb)) if ya.isdigit() and yb.isdigit() else 99

    # two different real DOIs are a hard stop, unless one is a preprint DOI
    if da and db and da != db and not same_preprint_pair(a, b):
        return False, ""

    if sim >= 0.90 and fa and fb and fa == fb and year_gap <= 1:
        return True, "标题相似度 %.2f ≥ 0.90，第一作者同为 %s，年份相差 ≤ 1" % (sim, fa)
    if sim >= 0.97 and (not fa or not fb or fa == fb) and year_gap <= 1:
        return True, "标题相似度 %.2f ≥ 0.97，作者不冲突" % sim
    if same_preprint_pair(a, b) and sim >= 0.88 and (not fa or not fb or fa == fb):
        return True, "预印本 DOI 与正式版 DOI 共存，标题相似度 %.2f ≥ 0.88，第一作者一致" % sim
    return False, ""


def field_score(entry):
    score = 0
    for key in ("title", "authors", "year", "container", "volume", "issue",
                "pages", "doi", "url", "publisher", "abstract"):
        if entry.get(key):
            score += 2 if key in ("title", "authors", "year", "doi") else 1
    if entry.get("doi") and not C.ARXIV_DOI_RE.match(entry["doi"]):
        score += 6
    if entry.get("type") in ("article", "book", "incollection", "inproceedings"):
        score += 2
    if entry.get("parse_quality") == "low":
        score -= 3
    return score


def merge_entries(cluster):
    """Pick a canonical record and fill its empty fields from the others."""
    ordered = sorted(cluster, key=field_score, reverse=True)
    keep = C.new_entry(**{k: v for k, v in ordered[0].items() if k != "extra"})
    keep["extra"] = dict(ordered[0].get("extra") or {})
    keep["keys"] = []
    aliases = []
    merged_from = []
    for entry in ordered:
        for key in entry.get("keys") or []:
            if key and key not in keep["keys"]:
                keep["keys"].append(key)
        if entry.get("id") and entry["id"] != keep.get("id"):
            merged_from.append(entry["id"])
        aliases.append({
            "key": (entry.get("keys") or [entry.get("id")])[0],
            "title": entry.get("title", ""),
            "year": entry.get("year", ""),
            "doi": entry.get("doi", ""),
            "source_format": entry.get("source_format", ""),
        })
        for key in ("title", "year", "container", "volume", "issue", "pages",
                    "doi", "url", "publisher", "address", "edition", "abstract"):
            if not keep.get(key) and entry.get(key):
                keep[key] = entry[key]
        if not keep.get("authors") and entry.get("authors"):
            keep["authors"] = list(entry["authors"])
    if not keep.get("id"):
        seed = C.norm_title(keep.get("title", "")) + "|" + keep.get("year", "")
        keep["id"] = "e" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:10]
    keep["aliases"] = aliases
    keep["merged_from"] = merged_from
    keep["language"] = C.entry_language(keep)
    return keep


def dedupe_entries(entries, blocked_pairs=None, forced_pairs=None):
    """Union-find dedupe with an audit trail of the evidence for every merge."""
    blocked_pairs = blocked_pairs or set()
    forced_pairs = forced_pairs or set()
    n = len(entries)
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    evidence = []
    for i in range(n):
        for j in range(i + 1, n):
            ka = (entries[i].get("keys") or [entries[i].get("id")])[0]
            kb = (entries[j].get("keys") or [entries[j].get("id")])[0]
            if (ka, kb) in blocked_pairs or (kb, ka) in blocked_pairs:
                evidence.append({"keys": [ka, kb], "merged": False,
                                 "reason": "用户在 decisions 中明确拒绝合并"})
                continue
            forced = (ka, kb) in forced_pairs or (kb, ka) in forced_pairs
            same, reason = same_work(entries[i], entries[j])
            if forced and not same:
                same, reason = True, "用户在 decisions 中指定合并"
            if same:
                union(i, j)
                evidence.append({"keys": [ka, kb], "merged": True, "reason": reason})
            elif forced:
                evidence.append({"keys": [ka, kb], "merged": False,
                                 "reason": "强制合并被安全规则拒绝"})

    clusters = {}
    for i in range(n):
        clusters.setdefault(find(i), []).append(entries[i])
    canon, key_map, cluster_reports = [], {}, []
    for root, members in clusters.items():
        keep = merge_entries(members)
        canon.append(keep)
        for member in members:
            for key in (member.get("keys") or []):
                key_map[key] = keep["id"]
            if member.get("id"):
                key_map[member["id"]] = keep["id"]
        cluster_reports.append({
            "canonical": keep["id"],
            "keys": keep["keys"],
            "titles": [m.get("title", "") for m in members],
            "evidence": [e["reason"] for e in evidence
                         if set(e["keys"]) <= set(keep["keys"]) and e["merged"]],
            "merged_from": keep.get("merged_from", []),
        })
    by_key = {}
    for entry in canon:
        for key in entry.get("keys") or []:
            by_key[key] = entry["id"]
        by_key[entry["id"]] = entry["id"]
    return {
        "entries": canon,
        "key_map": key_map,
        "by_key": by_key,
        "clusters": [c for c in cluster_reports if len(c["titles"]) > 1],
        "evidence": evidence,
        "warnings": [],
    }


# ---------------------------------------------------------------------------
# library + manuscript binding
# ---------------------------------------------------------------------------

def match_reference_to_library(raw_text, library):
    """Bind a manuscript-list entry to a library record, in three passes."""
    probe = C.parse_plain_reference(raw_text)
    doi = C.norm_doi(probe.get("doi"))
    if doi:
        for entry in library:
            if C.norm_doi(entry.get("doi")) == doi:
                return entry, "DOI 相同"
    best, best_sim = None, 0.0
    for entry in library:
        sim = C.title_similarity(probe.get("title", ""), entry.get("title", ""))
        if sim > best_sim:
            best, best_sim = entry, sim
    if best is not None and best_sim >= 0.90:
        return best, "标题相似度 %.2f" % best_sim
    py, ey = probe.get("year", ""), best.get("year", "") if best else ""
    if best is not None and best_sim >= 0.75 and py and py == ey:
        return best, "标题相似度 %.2f 且年份一致" % best_sim
    return None, ""


AUTHOR_YEAR_ITEM = re.compile(
    r"([A-Z][A-Za-z'’\-]+)(?:\s+(?:and|&)\s+[A-Z][A-Za-z'’\-]+)?"
    r"(?:\s+et\s+al\.)?\s*,\s*((?:19|20)\d{2})"
)


def bind_author_year(raw, entries):
    """Bind '(Smith, 2020)' to the unique entry by first author + year."""
    ids = []
    for match in AUTHOR_YEAR_ITEM.finditer(raw or ""):
        family, year = match.group(1).lower(), match.group(2)
        candidates = [e for e in entries if first_family(e) == family and e.get("year") == year]
        if candidates:
            candidates.sort(key=field_score, reverse=True)
            ids.append(candidates[0]["id"])
    return dedupe_ids(ids)


def build_ledger(doc, library, blocked_pairs=None, forced_pairs=None):
    """Bind manuscript citations and reference list to one canonical ledger."""
    warnings = []
    embedded = C.parse_embedded_references(doc)
    number_map = {}
    pool = list(library)
    extra_keys = {e["id"] for e in pool}

    for number, key, raw in embedded:
        matched, why = match_reference_to_library(raw, library)
        if matched:
            entry = matched
            number_map[number] = entry["id"]
        else:
            entry = C.parse_plain_reference(raw)
            entry["keys"] = [key or ("ref%d" % number)]
            entry["id"] = key or ("ref%d" % number)
            entry["source"] = "manuscript"
            if entry["id"] in extra_keys:
                entry["id"] = "%s_r%d" % (entry["id"], number)
            extra_keys.add(entry["id"])
            pool.append(entry)
            number_map[number] = entry["id"]
            if number <= len(library):
                warnings.append("第 %d 条参考文献未能与文献库匹配，按稿件原文保留" % number)

    # a manuscript with numeric markers but no reference list can still be
    # processed when the library is given: bind by library order, with a warning
    if not embedded and library:
        numeric = sorted({n for c in doc["citations"] if c["kind"] == "numeric"
                          for n in (c.get("numbers") or [])})
        if numeric:
            for number in numeric:
                if 1 <= number <= len(library):
                    number_map[number] = library[number - 1]["id"]
            warnings.append("稿件没有文末文献表，正文编号按文献库顺序绑定（请复核）")

    deduped = dedupe_entries(pool, blocked_pairs=blocked_pairs, forced_pairs=forced_pairs)
    entries = deduped["entries"]
    by_id = {e["id"]: e for e in entries}

    # remap numbers through dedupe
    number_map = {n: deduped["key_map"].get(eid, eid) for n, eid in number_map.items()}

    def resolve_key(key):
        if key in deduped["key_map"]:
            return deduped["key_map"][key]
        for entry in entries:
            if key.lower() == entry.get("id", "").lower():
                return entry["id"]
        return None

    def placeholder(key):
        pid = "missing:" + key
        if pid not in by_id:
            entry = C.new_entry(title="[缺失条目：%s]" % key, type="misc",
                                source="manuscript", source_format="placeholder",
                                parse_quality="low")
            entry["id"] = pid
            entry["keys"] = [key]
            entry["language"] = "en"
            entries.append(entry)
            by_id[pid] = entry
            warnings.append("正文引用了 %s，但文献库中没有该条目；已保留占位条目" % key)
        return pid

    citations = []
    for cite in doc["citations"]:
        entry_ids = []
        if cite["kind"] == "numeric":
            for number in cite.get("numbers") or []:
                eid = number_map.get(number)
                if eid:
                    entry_ids.append(eid)
                else:
                    warnings.append("正文编号 [%d] 在文末列表中不存在" % number)
        elif cite["kind"] == "author-year":
            entry_ids = bind_author_year(cite.get("raw", ""), entries)
            if not entry_ids:
                warnings.append("未能把著者—出版年引用绑定到条目：%s" % cite.get("raw", ""))
        else:
            for key in cite.get("keys") or []:
                eid = resolve_key(key)
                entry_ids.append(eid if eid else placeholder(key))
        cite = dict(cite)
        cite["entry_ids"] = dedupe_ids(entry_ids)
        citations.append(cite)

    order = []
    for cite in citations:
        for eid in cite["entry_ids"]:
            if eid not in order:
                order.append(eid)

    ledger = {
        "entries": entries,
        "by_id": by_id,
        "clusters": deduped["clusters"],
        "merge_evidence": deduped["evidence"],
        "number_map": number_map,
        "citations": citations,
        "order": order,
        "uncited": [e["id"] for e in entries if e["id"] not in order],
        "warnings": warnings,
        "dedupe": deduped,
        "blocked_pairs": sorted(["%s|%s" % p for p in (blocked_pairs or set())]),
    }
    return ledger


def dedupe_ids(ids):
    out = []
    for i in ids:
        if i not in out:
            out.append(i)
    return out


# ---------------------------------------------------------------------------
# insertions
# ---------------------------------------------------------------------------

SENT_PUNCT = "。！？.!?;；"


def insertion_position(sentence_text, sentence_start, at, anchor=""):
    """Return a global offset where a citation marker should be inserted."""
    text = sentence_text.rstrip()
    end = sentence_start + len(text)
    if at == "clause_end":
        cut = max(text.rfind("，"), text.rfind(","), text.rfind("；"), text.rfind(";"))
        if cut > 0:
            return sentence_start + cut
    if at == "after" and anchor:
        idx = sentence_text.find(anchor)
        if idx >= 0:
            return sentence_start + idx + len(anchor)
        return None
    # sentence_end: before the trailing punctuation and closing quotes
    i = len(text) - 1
    while i >= 0 and (text[i] in SENT_PUNCT or text[i] in "\"')]}”’"):
        i -= 1
    return sentence_start + i + 1


def apply_insertions(doc, ledger, decisions, warnings):
    """Turn decisions.insertions into citation objects; validate everything."""
    sentences = {s["id"]: s for s in doc["sentences"]}
    by_key = ledger["dedupe"]["by_key"]
    new_citations, rejected = [], []
    for item in decisions.get("insertions") or []:
        sid = item.get("sentence_id", "")
        keys = item.get("keys") or ([item["key"]] if item.get("key") else [])
        keys = [k for k in keys if k]
        if sid not in sentences:
            rejected.append({"decision": item, "reason": "sentence_id 不存在"})
            continue
        if not keys:
            rejected.append({"decision": item, "reason": "没有给出引用 key"})
            continue
        entry_ids = []
        for key in keys:
            eid = by_key.get(key) or ledger["by_id"].get(key)
            if not eid:
                rejected.append({"decision": item, "reason": "key 不在文献库中：%s" % key})
                entry_ids = []
                break
            entry_ids.append(eid)
        if not entry_ids:
            continue
        sentence = sentences[sid]
        at = item.get("at", "sentence_end")
        pos = insertion_position(sentence["text"], sentence["start"], at, item.get("anchor", ""))
        if pos is None:
            rejected.append({"decision": item, "reason": "anchor 未在句子中找到"})
            continue
        new_citations.append({
            "kind": "inserted",
            "start": pos,
            "end": pos,
            "raw": "",
            "keys": keys,
            "numbers": [],
            "sentence_id": sid,
            "inserted": True,
            "entry_ids": dedupe_ids(entry_ids),
            "note": item.get("note", ""),
        })
    if rejected:
        warnings.append("有 %d 条插入决策未通过校验，见 rejected_decisions" % len(rejected))
    merged = list(ledger["citations"]) + new_citations
    merged.sort(key=lambda c: (c["start"], 0 if not c.get("inserted") else 1))
    return merged, rejected


def assign_numbers(ledger, citations):
    """Number entries in order of first appearance across the final citations."""
    order = []
    for cite in citations:
        for eid in cite.get("entry_ids") or []:
            if eid not in order:
                order.append(eid)
    numbers = {eid: i + 1 for i, eid in enumerate(order)}
    ledger["order"] = order
    ledger["numbers"] = numbers
    ledger["citations"] = citations
    ledger["uncited"] = [e["id"] for e in ledger["entries"] if e["id"] not in numbers]
    return order, numbers


# ---------------------------------------------------------------------------
# claim candidates
# ---------------------------------------------------------------------------

def _stem(word):
    word = word.lower()
    if len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    return word


_LEXICON = None
_TOKEN_CACHE = {}


def load_lexicon():
    """Load the bilingual concept bridge (reference/lexicon.json).

    JSON is the shipped format because the evaluation platform rejects .tsv
    Skill resources; the older .tsv is still accepted locally as a fallback.
    Multi-word English phrases are expanded to individual words so they can
    match an entry whose text is tokenised word by word.
    """
    global _LEXICON
    if _LEXICON is not None:
        return _LEXICON
    _LEXICON = {}
    base = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "reference")
    json_path = os.path.join(base, "lexicon.json")
    tsv_path = os.path.join(base, "lexicon.tsv")
    if os.path.isfile(json_path):
        try:
            with open(json_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            terms = data.get("terms", data) if isinstance(data, dict) else {}
            for term, values in terms.items():
                words = []
                for item in values if isinstance(values, list) else [values]:
                    words.extend(w.strip().lower() for w in str(item).split() if w.strip())
                _LEXICON[str(term).strip()] = list(dict.fromkeys(words))
        except (OSError, ValueError):
            _LEXICON = {}
        return _LEXICON
    try:
        with open(tsv_path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line or line.startswith("#") or "\t" not in line:
                    continue
                term, rest = line.split("\t", 1)
                words = []
                for item in rest.split(","):
                    words.extend(w.strip().lower() for w in item.split() if w.strip())
                _LEXICON[term.strip()] = list(dict.fromkeys(words))
    except OSError:
        _LEXICON = {}
    return _LEXICON


def claim_tokens(text, include_cjk=True, map_terms=True):
    """Content tokens for overlap: Latin stems, numbers, CJK bigrams, mapped terms."""
    cache_key = (text, include_cjk, map_terms)
    if cache_key in _TOKEN_CACHE:
        return _TOKEN_CACHE[cache_key]
    tokens = set()
    for word in re.findall(r"[a-z][a-z0-9\-]{2,}", (text or "").lower()):
        if word not in C.STOPWORDS:
            tokens.add(_stem(word))
    for number in re.findall(r"\d+\.\d+|\d+%", text or ""):
        tokens.add(number)
    if include_cjk:
        cjk = "".join(C.CJK_RE.findall(text or ""))
        for i in range(len(cjk) - 1):
            tokens.add(cjk[i:i + 2])
    if map_terms:
        for term, english in load_lexicon().items():
            if term in (text or ""):
                tokens.update(_stem(word) for word in english)
    _TOKEN_CACHE[cache_key] = tokens
    return tokens


def entry_tokens(entry):
    is_zh = bool(C.CJK_RE.search(entry.get("title", "") or ""))
    text = (entry.get("title", "") or "") + " " + (entry.get("abstract", "") or "")
    return claim_tokens(text, include_cjk=is_zh, map_terms=is_zh), is_zh


def score_claim(claim, entry):
    """Lexical evidence only; never a truth judgement."""
    _, entry_is_zh = entry_tokens(entry)
    a = claim_tokens(claim, include_cjk=entry_is_zh, map_terms=True)
    b, _ = entry_tokens(entry)
    signals = {"method": "bilingual-lexicon + token coverage v1"}
    if not a or not b:
        signals.update({"score": 0.0, "language_gap": True, "overlap": []})
        return 0.0, signals
    inter = a & b
    coverage = len(inter) / len(a)
    dice = 2 * len(inter) / (len(a) + len(b)) if inter else 0.0
    title_tokens, _ = entry_tokens({"title": entry.get("title", ""), "abstract": ""})
    title_cover = len(a & title_tokens) / len(a) if a else 0.0
    family = first_family(entry)
    bonus = 0.0
    if family and family in (claim or "").lower():
        bonus = 0.1
        signals["author_mentioned"] = family
    bridged = any(term in (claim or "") for term in load_lexicon())
    score = min(1.0, max(coverage, 0.8 * dice) + bonus)
    signals.update({
        "score": round(score, 3),
        "coverage": round(coverage, 3),
        "dice": round(dice, 3),
        "title_coverage": round(title_cover, 3),
        "overlap": sorted(inter)[:12],
        "language_gap": (bool(C.CJK_RE.search(claim or "")) and not entry_is_zh
                         and not inter and not bridged),
    })
    return signals["score"], signals


def claim_candidates(doc, ledger, limit=120):
    entries = [e for e in ledger["entries"] if not e["id"].startswith("missing:")]
    out = []
    for sentence in doc["sentences"]:
        text = sentence["text"].strip()
        if sentence.get("has_citation") or len(text) < 12:
            continue
        if CAPTION_RE.match(text) or text.startswith("#"):
            continue
        if not CLAIM_HINTS.search(text):
            continue
        scored = []
        for entry in entries:
            score, signals = score_claim(text, entry)
            if score > 0.03:
                scored.append({"key": (entry.get("keys") or [entry["id"]])[0],
                               "id": entry["id"], "score": score, "signals": signals})
        scored.sort(key=lambda x: -x["score"])
        top = scored[:3]
        auto = None
        if top and top[0]["score"] >= 0.45 and (len(top) == 1 or top[0]["score"] - top[1]["score"] >= 0.15):
            auto = top[0]["key"]
        out.append({
            "sentence_id": sentence["id"],
            "paragraph_id": sentence["para_id"],
            "sentence": text,
            "candidates": top,
            "auto_key": auto,
        })
        if len(out) >= limit:
            break
    return out


def uncited_candidates(ledger, doc_text, limit=20):
    """Entries never cited, with one line of context for the agent to judge."""
    out = []
    for eid in ledger["uncited"][:limit]:
        entry = ledger["by_id"].get(eid, {})
        out.append({
            "key": (entry.get("keys") or [eid])[0],
            "title": entry.get("title", ""),
            "year": entry.get("year", ""),
            "authors": entry.get("authors", [])[:3],
        })
    return out


# ---------------------------------------------------------------------------
# verification
# ---------------------------------------------------------------------------

DOI_SYNTAX = re.compile(r"^10\.\d{4,9}/\S+$")


def _crossref_lookup(doi, timeout=6):
    url = "https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="")
    req = urllib.request.Request(url, headers={
        "User-Agent": "citation-integrity/1.0 (offline-first verifier)",
        "Accept": "application/json",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(200000).decode("utf-8", "replace")
    payload = json_loads(data)
    message = payload.get("message") or {}
    title = message.get("title") or []
    year = ""
    issued = (message.get("issued") or {}).get("date-parts") or [[None]]
    if issued and issued[0] and issued[0][0]:
        year = str(issued[0][0])
    return {"found": True, "title": title[0] if title else "", "year": year}


def json_loads(data):
    import json
    return json.loads(data)


def verify_entries(entries, online=False, cache=None):
    cache = cache if cache is not None else {}
    report = []
    seen_doi = {}
    for entry in entries:
        issues = []
        doi = C.norm_doi(entry.get("doi"))
        if doi and not DOI_SYNTAX.match(doi):
            issues.append({"level": "error", "code": "doi-syntax",
                           "message": "DOI 形式不合法：%s" % doi})
        if doi and doi.startswith(TEST_DOI_PREFIXES):
            issues.append({"level": "warn", "code": "doi-test-prefix",
                           "message": "DOI 使用了示例/测试前缀，疑似占位"})
        if doi and doi in seen_doi:
            issues.append({"level": "error", "code": "duplicate-doi",
                           "message": "DOI 重复：%s（另见 %s）" % (doi, seen_doi[doi])})
        elif doi:
            seen_doi[doi] = entry["id"]

        if not entry.get("title"):
            issues.append({"level": "error", "code": "missing-title", "message": "缺题名"})
        if not entry.get("authors"):
            issues.append({"level": "warn", "code": "missing-authors", "message": "缺作者"})
        if not entry.get("year"):
            issues.append({"level": "warn", "code": "missing-year", "message": "缺年份"})

        typ = entry.get("type")
        if typ == "article":
            for key, label in (("container", "刊名"), ("volume", "卷"), ("pages", "页码")):
                if not entry.get(key):
                    issues.append({"level": "info", "code": "missing-" + key,
                                   "message": "期刊论文缺%s" % label})
        elif typ in ("book", "thesis", "report"):
            if not entry.get("publisher") and not entry.get("address"):
                issues.append({"level": "info", "code": "missing-publisher",
                               "message": "缺出版者/出版社"})
        if not doi and not entry.get("url"):
            issues.append({"level": "info", "code": "unverifiable",
                           "message": "无 DOI/URL，离线无法核验真实性"})

        online_result = {"status": "skipped", "reason": "offline mode"}
        if online and doi and DOI_SYNTAX.match(doi) and not doi.startswith(TEST_DOI_PREFIXES):
            if doi in cache:
                online_result = cache[doi]
            else:
                try:
                    online_result = _crossref_lookup(doi)
                    if entry.get("title"):
                        sim = C.title_similarity(entry["title"], online_result.get("title", ""))
                        online_result["title_similarity"] = sim
                        if sim < 0.75:
                            issues.append({"level": "error", "code": "crossref-title-mismatch",
                                           "message": "Crossref 题名与条目差异较大（相似度 %.2f）" % sim})
                    if entry.get("year") and online_result.get("year") and entry["year"] != online_result["year"]:
                        issues.append({"level": "warn", "code": "crossref-year-mismatch",
                                       "message": "Crossref 年份 %s 与条目 %s 不一致" % (online_result["year"], entry["year"])})
                    cache[doi] = online_result
                except Exception as exc:  # network is optional
                    online_result = {"status": "unavailable", "reason": str(exc)[:160]}
                    cache[doi] = online_result

        if online_result.get("found"):
            state = "verified-online"
        elif any(i["level"] == "error" for i in issues) or any(
                i["code"] in ("doi-test-prefix", "duplicate-doi") for i in issues):
            state = "suspect"
        elif doi:
            state = "syntax-ok"
        else:
            state = "unverified"

        report.append({
            "id": entry["id"],
            "key": (entry.get("keys") or [entry["id"]])[0],
            "title": entry.get("title", ""),
            "doi": doi,
            "state": state,
            "issues": issues,
            "online": online_result,
        })
    return report


# ---------------------------------------------------------------------------
# brief for the agent
# ---------------------------------------------------------------------------

def build_brief(doc, ledger, candidates, rejected=None):
    cited = sum(1 for c in ledger["citations"] if c.get("entry_ids"))
    lines = [
        "# 引用审计摘要",
        "",
        "- 稿件：%d 字，%d 段，%d 句" % (
            doc["stats"]["chars"], doc["stats"]["paragraphs"], doc["stats"]["sentences"]),
        "- 文献条目：%d 条；正文引用 %d 处，覆盖 %d 条" % (
            len(ledger["entries"]), len(ledger["citations"]), cited),
        "- 去重：%d 组候选" % len(ledger["clusters"]),
        "- 未被正文引用：%d 条" % len(ledger["uncited"]),
        "- 疑似需要引用但尚无引用的论断：%d 条" % len(candidates),
        "",
    ]
    if ledger["warnings"]:
        lines.append("## 解析告警")
        lines += ["- " + w for w in ledger["warnings"][:12]]
        lines.append("")
    if ledger["clusters"]:
        lines.append("## 去重候选（证据见 duplicates.json）")
        for cluster in ledger["clusters"][:8]:
            lines.append("- %s" % " / ".join(cluster["keys"]))
            for ev in cluster["evidence"][:3]:
                lines.append("  - " + ev)
        lines.append("")
    if candidates:
        lines.append("## 需要判断的论断（从候选中选 key，写进 decisions.json）")
        for cand in candidates[:25]:
            top = cand["candidates"][:3]
            cand_text = "；".join("%s=%.2f" % (c["key"], c["score"]) for c in top) or "无候选"
            lines.append("- `%s` %s" % (cand["sentence_id"], cand["sentence"][:80]))
            lines.append("  候选：%s" % cand_text)
        if len(candidates) > 25:
            lines.append("- ……其余 %d 条见 candidates.json" % (len(candidates) - 25))
        lines.append("")
    if rejected:
        lines.append("## 被拒绝的决策")
        for item in rejected[:10]:
            lines.append("- %s" % item.get("reason", ""))
        lines.append("")
    lines.append("## 下一步")
    lines.append("把判断写进 decisions.json（格式见 reference/schema.md），再运行 apply。")
    return "\n".join(lines)


__all__ = [
    "same_work", "dedupe_entries", "merge_entries", "build_ledger",
    "apply_insertions", "assign_numbers", "claim_candidates", "score_claim",
    "verify_entries", "build_brief", "uncited_candidates", "insertion_position",
]
