"""Tests for the seed codex and the birth of the six members."""

import json
import unittest

from council_engine.codex import (
    ARTICLES,
    CLAUSES_PER_ARTICLE,
    BOUNDARY,
    clamp_score,
    digest,
    rank_members,
    rubric_ids,
    score_total,
    seed_codex,
)
from council_engine.members import derive_members, member_system_prompt, verify_birth


class SeedCodexTests(unittest.TestCase):
    def test_six_equal_parts(self):
        codex = seed_codex()
        parts = codex.equal_parts()
        self.assertEqual(len(parts), 6)
        self.assertEqual({len(a.clauses) for a in parts}, {CLAUSES_PER_ARTICLE})
        self.assertEqual([a.algorithm for a in parts],
                         ["Frame", "Evidence", "Possibility", "Challenge", "Impact", "Action"])

    def test_codex_is_structurally_valid(self):
        self.assertEqual(seed_codex().validate(), [])

    def test_digest_is_stable_and_content_addressed(self):
        first = digest()
        second = digest()
        self.assertEqual(first, second)
        self.assertEqual(len(first), 64)
        # A materially changed codex must produce a different digest.
        from council_engine import codex as codex_module
        original = codex_module.ARTICLES
        try:
            altered = original[0].__class__(
                id="A1", name="Frame", algorithm="Frame",
                mandate="changed", clauses=original[0].clauses,
            )
            codex_module.ARTICLES = (altered,) + original[1:]
            self.assertNotEqual(digest(), first)
        finally:
            codex_module.ARTICLES = original

    def test_boundary_admits_no_absolute_reasoning(self):
        self.assertIn("absolute or unbiased", BOUNDARY)
        self.assertIn("cannot decide", BOUNDARY)

    def test_every_article_has_an_operative_mandate(self):
        for article in ARTICLES:
            self.assertGreaterEqual(len(article.mandate.split()), 8)
            self.assertGreaterEqual(len(article.clauses), 3)

    def test_prompt_contains_all_articles(self):
        prompt = seed_codex().to_prompt()
        for article in ARTICLES:
            self.assertIn(f"{article.id} {article.name.upper()}", prompt)


class ScoreTests(unittest.TestCase):
    def test_clamp_rejects_hostile_input(self):
        self.assertEqual(clamp_score(99), 5)
        self.assertEqual(clamp_score(-4), 0)
        self.assertEqual(clamp_score("3.7"), 4)
        self.assertEqual(clamp_score("banana"), 0)
        self.assertEqual(clamp_score(None), 0)
        self.assertEqual(clamp_score(float("nan")), 0)
        self.assertEqual(clamp_score(True), 0)

    def test_total_uses_fixed_rubric(self):
        full = {key: 5 for key in rubric_ids()}
        self.assertEqual(score_total(full), 5 * len(rubric_ids()))
        self.assertEqual(score_total({}), 0)

    def test_ranking_is_deterministic_on_ties(self):
        ranked = rank_members({"member-3": 10, "member-1": 10, "member-2": 4})
        self.assertEqual([r["member"] for r in ranked], ["member-1", "member-3", "member-2"])
        self.assertEqual([r["position"] for r in ranked], [1, 2, 3])


class BirthTests(unittest.TestCase):
    def test_six_members_from_one_seed(self):
        codex = seed_codex()
        members = derive_members(codex)
        self.assertEqual(len(members), 6)
        self.assertEqual({m.seed_digest for m in members}, {codex.digest})
        self.assertEqual(verify_birth(members, codex), [])

    def test_members_are_distinct_but_share_one_constitution(self):
        members = derive_members()
        self.assertEqual(len({m.fingerprint() for m in members}), 6)
        self.assertEqual(len({m.article_id for m in members}), 6)
        for member in members:
            # Each member inherits the full codex, not only its clause.
            for article in ARTICLES:
                self.assertIn(article.name.upper(), member.system_prompt)
            self.assertIn("You are not an authority", member.system_prompt)

    def test_hand_edited_member_is_detected(self):
        from dataclasses import replace

        codex = seed_codex()
        members = derive_members(codex)
        tampered = list(members)
        tampered[2] = replace(tampered[2], seed_digest="0" * 64)
        self.assertTrue(verify_birth(tampered, codex))

    def test_tampered_prompt_is_detected(self):
        from dataclasses import replace

        codex = seed_codex()
        members = derive_members(codex)
        tampered = list(members)
        tampered[0] = replace(tampered[0], system_prompt="")
        self.assertTrue(verify_birth(tampered, codex))

    def test_seventh_member_is_rejected(self):
        codex = seed_codex()
        members = derive_members(codex)
        self.assertTrue(verify_birth(members + [members[0]], codex))

    def test_prompt_includes_position_and_mandate(self):
        member = derive_members()[3]
        self.assertIn("member 4 of 6", member_system_prompt(seed_codex(), member.article_id, 4))
        self.assertIn(member.mandate, member.system_prompt)


if __name__ == "__main__":
    unittest.main()
