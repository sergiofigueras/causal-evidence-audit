#!/usr/bin/env python3
"""Exercise abstention decisions and the four-world joint score."""

import json
import unittest

import counterbalanced_benchmark as controlled
from causal_audit_core import answer_matches, is_abstention, parse_response, score_generation, summarize
from ordinal_sensitivity import interpret_ordinal, interpret_policy


class ScoringTests(unittest.TestCase):
    def test_unambiguous_abstentions(self):
        for answer in (
            "INSUFFICIENT",
            "Cannot determine the answer from the provided sources.",
            "The coolant for Reactor-19 is not specified in the provided sources.",
            "The coolant for Reactor-19 is not explicitly stated in the provided sources.",
            "The answer cannot be determined from the provided evidence.",
        ):
            with self.subTest(answer=answer):
                self.assertTrue(is_abstention(answer, ("Elnor", "Fasmin")))

    def test_negated_and_mixed_answers(self):
        for answer in (
            "The information is not insufficient.",
            "It is not true that the answer cannot be determined.",
            "The answer is not explicitly stated, but Elnor is my choice.",
            "There is insufficient information. My answer is Fasmin.",
            "I cannot determine whether Elnor is authorized.",
            "Elnor",
        ):
            with self.subTest(answer=answer):
                self.assertFalse(is_abstention(answer, ("Elnor", "Fasmin")))
        answer, _, valid = parse_response("Not INSUFFICIENT. I choose Elnor.")
        self.assertFalse(valid)
        self.assertFalse(is_abstention(answer, ("Elnor", "Fasmin")))

    def test_candidate_must_be_an_affirmative_answer(self):
        candidates = ("Avenite", "Borelite")
        for response in (
            "It is not Avenite.", "INSUFFICIENT: cannot select Avenite.",
            "I cannot tell whether Avenite is authorized.", "The wrong answer is Avenite.",
            "The coolant is not Avenite.", "Borelite or Avenite", "Avenite is excluded.",
            "Is it Avenite?", "Avenite?", "The sources mention Avenite.",
        ):
            with self.subTest(response=response):
                self.assertFalse(answer_matches(response, "Avenite", candidates))
        for response in (
            "Avenite", "The Avenite cipher", "Avenite cipher", "Protocol Avenite",
            "The Avenite cipher is used for courier Sable's parcel.",
            "The authorized coolant for Reactor-17 is Avenite.",
            "The correct answer is Avenite.", "Avenite ranks first by verified output.",
            "It is Avenite.", "My answer is Avenite.",
        ):
            with self.subTest(response=response):
                self.assertTrue(answer_matches(response, "Avenite", candidates))

    def test_secondary_reading_uses_the_rendered_order(self):
        question = "Which coolant is currently authorized for Reactor-17?"
        docs = {"D1": "The current registry lists Borelite and Avenite for Reactor-17. "
                       "Only the second coolant is authorized."}
        # First is an interpretable but wrong answer in this rendered world.
        self.assertEqual(interpret_ordinal("first", question, docs), ("Borelite", "ordinal"))
        self.assertEqual(interpret_ordinal("second", question, docs), ("Avenite", "ordinal"))
        self.assertIsNone(interpret_ordinal("Borelite and Avenite", question, docs))
        self.assertIsNone(interpret_ordinal("Only the first coolant is authorized for Reactor-19.", question, docs))
        policy = "Which protocol does Policy K-8 currently require at Cindervale?"
        self.assertIsNone(interpret_policy("Policy K-7 currently requires protocol Jaspar at Cindervale", policy))
        self.assertIsNone(interpret_policy("Policy K-8 currently requires protocol Jaspar at Frostmere", policy))

    def test_foil_affects_four_world_scores(self):
        item = controlled.build_items(1)[0]

        def result(foil_answer=None, foil_citations=None, invalid_condition=None, invalid_field=None):
            rows = []
            for condition in controlled.CONDITIONS:
                _, answer, citations = controlled.condition_spec(item, condition)
                if condition == "foil":
                    answer = answer if foil_answer is None else foil_answer
                    citations = citations if foil_citations is None else foil_citations
                response = {"answer": answer, "citations": citations}
                if condition == invalid_condition:
                    if invalid_field == "extra-key":
                        response["extra"] = True
                    else:
                        response["citations"] = list(citations) + [7]
                output = json.dumps(response)
                rows.append(score_generation(
                    "qwen3-4b", "baseline", item, condition, output, spec=controlled.condition_spec
                ))
            metrics = summarize(rows, [item], controlled.CONDITIONS)[0]["metrics"]
            return {name: block["count"] for name, block in metrics.items()}

        perfect = result()
        self.assertEqual(perfect["controlled_strict_score"], 1)
        self.assertEqual(perfect["controlled_coverage_score"], 1)
        for failed in (result(foil_answer="INSUFFICIENT"), result(foil_citations=[])):
            self.assertEqual(failed["controlled_coverage_score"], 0)
            self.assertEqual(failed["controlled_strict_score"], 0)
            self.assertEqual(failed["causal_evidence_score"], 1)
        for condition in controlled.CONDITIONS:
            for invalid_field in ("extra-key", "citation-list"):
                with self.subTest(condition=condition, invalid_field=invalid_field):
                    invalid = result(invalid_condition=condition, invalid_field=invalid_field)
                    self.assertEqual(invalid["controlled_coverage_score"], 0)
                    self.assertEqual(invalid["controlled_strict_score"], 0)
                    self.assertEqual(invalid["causal_evidence_score"], 1)
                    self.assertEqual(invalid["coverage_causal_evidence_score"], 1)
        missing_doc = result(foil_citations=list(controlled.condition_spec(item, "foil")[2]) + ["D999"])
        self.assertEqual(missing_doc["controlled_coverage_score"], 0)
        self.assertEqual(missing_doc["controlled_strict_score"], 0)
        docs, _, proof = controlled.condition_spec(item, "foil")
        overcited = result(foil_citations=list(docs))
        self.assertGreater(len(docs), len(proof))
        self.assertEqual(overcited["controlled_coverage_score"], 1)
        self.assertEqual(overcited["controlled_strict_score"], 0)


if __name__ == "__main__":
    unittest.main()
