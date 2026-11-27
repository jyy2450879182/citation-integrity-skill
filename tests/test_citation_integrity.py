#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for citation-integrity (stdlib unittest, no network)."""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import cite_core as C
import cite_ops as O
import cite_render as R


def entry(**kwargs):
    key = kwargs.pop("key", "k")
    data = {
        "id": key,
        "keys": [key],
        "title": kwargs.pop("title", ""),
        "authors": kwargs.pop("authors", []),
        "year": kwargs.pop("year", ""),
        "type": kwargs.pop("type", "article"),
        "container": kwargs.pop("container", ""),
        "volume": kwargs.pop("volume", ""),
        "issue": kwargs.pop("issue", ""),
        "pages": kwargs.pop("pages", ""),
        "doi": kwargs.pop("doi", ""),
        "publisher": kwargs.pop("publisher", ""),
    }
    data.update(kwargs)
    return C.new_entry(**data)


class TestNormalisation(unittest.TestCase):
    def test_title_similarity(self):
        self.assertGreater(C.title_similarity(
            "Graph Neural Networks for Molecular Property Prediction",
            "Graph neural networks for molecular property prediction"), 0.99)
        self.assertLess(C.title_similarity("Deep Learning", "XGBoost"), 0.2)

    def test_norm_doi(self):
        self.assertEqual(C.norm_doi("https://doi.org/10.1021/ABC.1"),
                         "10.1021/abc.1")
        self.assertEqual(C.norm_doi("doi: 10.1000/x."), "10.1000/x")

    def test_number_ranges(self):
        self.assertEqual(C.expand_number_list("1,3-5"), [1, 3, 4, 5])
        self.assertEqual(C.expand_number_list("2, 2, 7"), [2, 7])


class TestBibliography(unittest.TestCase):
    def test_bibtex_nested_braces(self):
        entries = C.parse_bibtex(r"""
        @article{key1,
          title = {A {Nested} Title with {Braces}},
          author = {Smith, John and Lee, Anna},
          journal = {Journal of {Tests}},
          year = {2020},
          doi = {10.1000/x}
        }""")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["title"], "A Nested Title with Braces")
        self.assertEqual(entries[0]["authors"], ["Smith, John", "Lee, Anna"])

    def test_bibtex_authors_keep_given_names(self):
        entries = C.parse_bibtex(
            "@book{k, title={T}, author={Goodfellow, Ian and Bengio, Yoshua and Courville, Aaron}, year={2016}}")
        self.assertEqual(len(entries[0]["authors"]), 3)
        self.assertEqual(entries[0]["authors"][0], "Goodfellow, Ian")

    def test_ris_multiple_authors(self):
        entries, _ = C.parse_library_text(
            "TY  - JOUR\nAU  - Smith, John\nAU  - Lee, Anna\nTI  - T\nPY  - 2020\nER  - \n", "x.ris")
        self.assertEqual(entries[0]["authors"], ["Smith, John", "Lee, Anna"])

    def test_csl(self):
        entries = C.parse_csl('[{"id":"x","type":"article-journal","title":"T",'
                              '"author":[{"family":"Doe","given":"Jane"}],'
                              '"issued":{"date-parts":[[2019]]},"DOI":"10.1/x"}]')
        self.assertEqual(entries[0]["year"], "2019")
        self.assertEqual(entries[0]["doi"], "10.1/x")

    def test_plain_gbt(self):
        entries, _ = C.parse_library_text(
            "[1] ZHANG Y, LIU Q. A paper[J]. Journal, 2021, 61(3): 1-10. DOI: 10.1000/x.", "r.txt")
        self.assertEqual(entries[0]["type"], "article")
        self.assertEqual(entries[0]["title"], "A paper")
        self.assertEqual(entries[0]["year"], "2021")
        self.assertEqual(entries[0]["doi"], "10.1000/x")


class TestDedupe(unittest.TestCase):
    def test_preprint_and_published_merge(self):
        a = entry(key="pub", title="Graph Neural Networks for Molecules", authors=["Zhang, Yu"],
                  year="2021", doi="10.1021/x", container="JCIM")
        b = entry(key="pre", title="Graph neural networks for molecules", authors=["Zhang, Yu"],
                  year="2020", doi="10.48550/arXiv.2006.1", type="preprint")
        result = O.dedupe_entries([a, b])
        self.assertEqual(len(result["entries"]), 1)
        self.assertEqual(set(result["entries"][0]["keys"]), {"pub", "pre"})

    def test_conflicting_dois_never_merge(self):
        a = entry(key="a", title="Same Title", authors=["Smith, A"], year="2020", doi="10.1000/a")
        b = entry(key="b", title="Same Title", authors=["Smith, A"], year="2020", doi="10.1000/b")
        result = O.dedupe_entries([a, b])
        self.assertEqual(len(result["entries"]), 2)

    def test_same_title_different_author_never_merge(self):
        a = entry(key="a", title="A Study of Things", authors=["Smith, A"], year="2020")
        b = entry(key="b", title="A Study of Things", authors=["Jones, B"], year="2020")
        result = O.dedupe_entries([a, b])
        self.assertEqual(len(result["entries"]), 2)

    def test_blocked_pair(self):
        a = entry(key="a", title="Graph Neural Networks", authors=["Zhang, Y"], year="2020")
        b = entry(key="b", title="Graph Neural Networks", authors=["Zhang, Y"], year="2021")
        result = O.dedupe_entries([a, b], blocked_pairs={("a", "b")})
        self.assertEqual(len(result["entries"]), 2)


class TestManuscript(unittest.TestCase):
    def test_reference_section_is_not_prose(self):
        text = ("正文有一句结论[1]。\n\n## 参考文献\n\n"
                "[1] SMITH J. A paper[J]. Journal, 2020, 1(1): 1-2.\n")
        doc = C.parse_manuscript(text, "markdown")
        self.assertIsNotNone(doc["ref_heading"])
        self.assertTrue(all(s["start"] < doc["ref_start"] for s in doc["sentences"]))
        self.assertEqual(len(doc["citations"]), 1)

    def test_numeric_ranges(self):
        doc = C.parse_manuscript("证据[1,3-5]。\n", "markdown")
        self.assertEqual(doc["citations"][0]["numbers"], [1, 3, 4, 5])

    def test_author_year_binding(self):
        entries = [entry(key="smith2020", title="T", authors=["Smith, John"], year="2020")]
        self.assertEqual(O.bind_author_year("(Smith, 2020)", entries), ["smith2020"])
        self.assertEqual(O.bind_author_year("(Smith, 1999)", entries), [])


class TestRender(unittest.TestCase):
    def test_compress_numbers(self):
        self.assertEqual(R.compress_numbers([1, 2, 3, 6]), "1-3,6")
        self.assertEqual(R.compress_numbers([1, 2]), "1,2")
        self.assertEqual(R.compress_numbers([4]), "4")

    def test_gbt_article(self):
        text = R.format_entry(entry(title="A paper", authors=["Smith, John", "Lee, Anna"],
                                    year="2020", container="Journal of Tests", volume="12",
                                    issue="3", pages="45-67", doi="10.1000/x"))
        self.assertIn("[J]", text)
        self.assertIn("SMITH J, LEE A", text)
        self.assertIn("2020, 12(3): 45-67", text)
        self.assertIn("DOI: 10.1000/x", text)

    def test_gbt_conference(self):
        text = R.format_entry(entry(title="Talk", authors=["Chen, Tianqi"], year="2016",
                                    type="inproceedings", container="Proceedings",
                                    publisher="ACM", pages="1-2"))
        self.assertIn("[C]//Proceedings", text)
        self.assertIn("ACM, 2016: 1-2", text)

    def test_apa(self):
        text = R.format_entry(entry(title="A paper", authors=["Smith, John", "Lee, Anna"],
                                    year="2020", container="Journal", volume="12",
                                    issue="3", pages="45-67", doi="10.1000/x"), "apa7")
        self.assertIn("Smith, J., & Lee, A.", text)
        self.assertIn("https://doi.org/10.1000/x", text)

    def test_check_detects_missing_marker(self):
        ledger = {"numbers": {"a": 1, "b": 2}, "entries": []}
        check = R.check_outputs("只有[1]没有第二条。", ledger)
        self.assertFalse(check["ok"])

    def test_check_ignores_list_numbers(self):
        ledger = {"numbers": {"a": 1, "b": 2}, "entries": []}
        text = "正文[1][2]。\n\n## 参考文献\n\n[1] A\n[2] B\n"
        self.assertTrue(R.check_outputs(text, ledger)["ok"])


class TestInsertion(unittest.TestCase):
    def test_sentence_end_before_punctuation(self):
        pos = O.insertion_position("结论成立。", 100, "sentence_end")
        self.assertEqual(pos, 104)

    def test_clause_end(self):
        pos = O.insertion_position("条件成立，结论成立。", 0, "clause_end")
        self.assertEqual(pos, 4)

    def test_after_anchor(self):
        pos = O.insertion_position("依据见 Table 2 的结果。", 0, "after", "Table 2")
        self.assertEqual(pos, len("依据见 Table 2"))


class TestClaimBridge(unittest.TestCase):
    def test_chinese_claim_matches_english_title(self):
        e = entry(key="z", title="Graph Neural Networks for Molecular Property Prediction",
                  abstract="We evaluate message passing networks on Tox21 and ESOL. AUC 0.85.")
        score, signals = O.score_claim("图神经网络在分子性质预测任务上取得了显著进展", e)
        self.assertGreater(score, 0.4)
        self.assertIn("graph", signals["overlap"])

    def test_off_topic_is_low(self):
        e = entry(key="x", title="XGBoost: A Scalable Tree Boosting System")
        score, _ = O.score_claim("分子性质预测依赖图神经网络的消息传递", e)
        self.assertLess(score, 0.15)


class TestLedger(unittest.TestCase):
    def test_numbering_cascades_after_insertion(self):
        text = "第一句[2]。第二句。第三句[1]。\n"
        doc = C.parse_manuscript(text, "markdown")
        lib = [
            entry(key="a", title="Alpha", authors=["A, A"], year="2020"),
            entry(key="b", title="Beta", authors=["B, B"], year="2020"),
            entry(key="c", title="Gamma", authors=["C, C"], year="2020"),
        ]
        ledger = O.build_ledger(doc, lib)
        citations, rejected = O.apply_insertions(
            doc, ledger, {"insertions": [{"sentence_id": "p001.s02", "keys": ["c"]}]}, [])
        order, numbers = O.assign_numbers(ledger, citations)
        self.assertEqual(order, ["b", "c", "a"])
        self.assertEqual(numbers, {"b": 1, "c": 2, "a": 3})
        self.assertEqual(rejected, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
