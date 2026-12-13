"""Tests for run orchestration, isolation, and determinism."""

import json
import unittest

from council_engine.codex import rubric_ids
from council_engine.members import derive_members
from council_engine.providers import ModelResponse
from council_engine.queries import ALL_QUERIES, LOGICAL, POLITICAL_NATURE, by_kind
from council_engine.report import render_markdown
from council_engine.runner import CouncilRunner, RunConfig


class ScriptedProvider:
    """Deterministic provider with controllable behaviour, no network."""

    name = "scripted"

    def __init__(self, fail_models=(), empty=False):
        self.fail_models = set(fail_models)
        self.empty = empty
        self.calls = []

    def complete(self, model, system, user, *, max_tokens=700):
        self.calls.append({"model": model, "system": system, "user": user})
        if model in self.fail_models:
            return ModelResponse(model=model, text="", ok=False, error="scripted failure")
        if self.empty:
            return ModelResponse(model=model, text="", ok=True)
        members = [f"member-{i}" for i in range(1, 7)]
        block = "\n".join(
            f"MEMBER {m}: validity=3 grounding=2 alternatives=4 symmetry=3 purpose=2 revisability=3"
            for m in members
        )
        text = (
            f"Considering the question under mandate.\nSCORES: validity=4 grounding=4 "
            f"alternatives=3 symmetry=5 purpose=2 revisability=3\n"
            f"{block}\nPOSITION: member-1"
        )
        return ModelResponse(model=model, text=text, ok=True)


def make_runner(provider, **kwargs):
    defaults = dict(provider="offline", kinds=("logical",), max_queries_per_kind=1)
    defaults.update(kwargs)
    return CouncilRunner(provider, RunConfig(**defaults))


class IsolationTests(unittest.TestCase):
    def test_every_member_gets_an_identical_user_prompt(self):
        provider = ScriptedProvider()
        runner = make_runner(provider)
        runner.execute()
        # Isolation prompts are exactly the bare query text; every later phase
        # adds context, so an exact match identifies the isolation phase only.
        from council_engine.queries import LOGICAL

        isolation_calls = [c for c in provider.calls if c["user"] == LOGICAL[0].text]
        self.assertEqual(len(isolation_calls), 6)
        self.assertEqual(len({c["user"] for c in isolation_calls}), 1)

    def test_each_member_has_a_distinct_system_prompt(self):
        provider = ScriptedProvider()
        runner = make_runner(provider)
        runner.execute()
        systems = {c["system"] for c in provider.calls}
        self.assertEqual(len(systems), 6)
        for system in systems:
            self.assertIn("YOUR BIRTH CONSTITUTION", system)

    def test_queries_are_not_visible_to_other_members_mid_phase(self):
        provider = ScriptedProvider()
        runner = make_runner(provider)
        runner.execute()
        answers = runner.run.answers["L1"]["responses"]
        self.assertEqual(len(answers), 6)
        # Identical input means the divergence, if any, is the mandate only.
        self.assertEqual(len({a["text"] for a in answers.values()}), 1)


class PhaseTests(unittest.TestCase):
    def test_all_phases_populated(self):
        provider = ScriptedProvider()
        runner = make_runner(provider, kinds=("logical", "political_nature"), max_queries_per_kind=1)
        run = runner.execute()
        self.assertEqual(len(run.members), 6)
        self.assertEqual(set(run.answers), {"L1", "P1"})
        self.assertEqual(len(run.introductions), 6)
        self.assertEqual(len(run.peer_introductions), 6)
        self.assertEqual(len(run.rankings["independent"]), 6)
        self.assertIn("collective", run.rankings)
        self.assertIn("_aggregate", run.collective)

    def test_judge_never_scores_itself(self):
        provider = ScriptedProvider()
        runner = make_runner(provider)
        run = runner.execute()
        for query_id, entry in run.answers.items():
            for judge_id, result in run.rankings["per_query"][query_id]["judges"].items():
                self.assertNotIn(judge_id, result["scores"])

    def test_no_collective_flag_skips_phase(self):
        provider = ScriptedProvider()
        runner = make_runner(provider, collective=False)
        run = runner.execute()
        self.assertEqual(run.collective, {})

    def test_failed_calls_are_counted_not_hidden(self):
        provider = ScriptedProvider(fail_models=("offline",))
        runner = make_runner(provider)
        run = runner.execute()
        self.assertGreater(run.failures, 0)
        self.assertEqual(run.calls, run.failures)

    def test_empty_answers_never_score_above_zero(self):
        provider = ScriptedProvider(empty=True)
        runner = make_runner(provider)
        run = runner.execute()
        for entry in run.answers.values():
            for payload in entry["responses"].values():
                self.assertTrue(payload["failed"])
                self.assertEqual(payload["scores"], {})

    def test_multi_model_rotation(self):
        provider = ScriptedProvider()
        runner = make_runner(provider, models=("model-a", "model-b"))
        run = runner.execute()
        used = {p["model"] for entry in run.answers.values() for p in entry["responses"].values()}
        self.assertEqual(used, {"model-a", "model-b"})

    def test_no_queries_raises(self):
        runner = make_runner(ScriptedProvider(), kinds=())
        with self.assertRaises(ValueError):
            runner.execute()


class DeterminismTests(unittest.TestCase):
    def test_same_inputs_produce_identical_output(self):
        first = make_runner(ScriptedProvider()).execute().as_dict()
        second = make_runner(ScriptedProvider()).execute().as_dict()
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True))

    def test_report_is_stable(self):
        payload = make_runner(ScriptedProvider()).execute().as_dict()
        self.assertEqual(render_markdown(payload), render_markdown(payload))
        self.assertIn("Seed codex digest", render_markdown(payload))


class QuerySetTests(unittest.TestCase):
    def test_query_ids_unique(self):
        ids = [q.id for q in ALL_QUERIES]
        self.assertEqual(len(ids), len(set(ids)))

    def test_both_kinds_present_and_balanced(self):
        self.assertEqual(len(LOGICAL), len(POLITICAL_NATURE))
        self.assertEqual(by_kind("all"), LOGICAL + POLITICAL_NATURE)

    def test_unknown_kind_rejected(self):
        with self.assertRaises(ValueError):
            by_kind("geopolitics")


if __name__ == "__main__":
    unittest.main()


class DistinctJudgeProvider:
    """Each judge has different preferences, so accidental pooling is visible."""

    def __init__(self, partial=False, fail_answer=False):
        self.members = {m.system_prompt: m.id for m in derive_members()}
        self.partial = partial
        self.fail_answer = fail_answer

    def complete(self, model, system, user, *, max_tokens=700):
        judge = self.members[system]
        if self.fail_answer and user == LOGICAL[0].text and judge == "member-2":
            return ModelResponse(model=model, text="", ok=False, error="failed answer")
        if not user.startswith("You are scoring"):
            return ModelResponse(model=model, text="answer", ok=True)
        rows = []
        for i in range(1, 7):
            target = f"member-{i}"
            if target == judge:
                continue
            if self.partial and judge == "member-1" and target == "member-2":
                rows.append(f"MEMBER {target}: validity=5")
                continue
            value = 5 if (judge == "member-1" and target == "member-3") else 1
            scores = " ".join(f"{key}={value}" for key in rubric_ids())
            rows.append(f"MEMBER {target}: {scores}")
        return ModelResponse(model=model, text="\n".join(rows), ok=True)


class RankingCorrectnessTests(unittest.TestCase):
    def test_independent_rankings_belong_to_each_judge(self):
        run = make_runner(DistinctJudgeProvider(), collective=False).execute()
        judge1 = run.rankings["independent"]["member-1"]["totals"]
        judge2 = run.rankings["independent"]["member-2"]["totals"]
        self.assertEqual(judge1["member-3"], 30)
        self.assertEqual(judge2["member-3"], 6)
        self.assertNotIn("member-1", judge1)
        self.assertNotIn("member-2", judge2)

    def test_incomplete_score_blocks_are_not_ranked_or_pooled(self):
        run = make_runner(DistinctJudgeProvider(partial=True), collective=False).execute()
        judge = run.rankings["per_query"]["L1"]["judges"]["member-1"]
        self.assertEqual((judge["complete_scores"], judge["expected_scores"]), (4, 5))
        self.assertNotIn("member-2", run.rankings["independent"]["member-1"]["totals"])
        self.assertEqual(len(run.rankings["pooled_raw"]["member-2"]), 4)
        self.assertIn("Incomplete ranking", render_markdown(run.as_dict()))

    def test_failed_answer_cannot_be_scored(self):
        run = make_runner(DistinctJudgeProvider(fail_answer=True), collective=False).execute()
        self.assertEqual(run.rankings["pooled_raw"]["member-2"], [])
        self.assertNotIn("member-2", run.rankings["collective"]["totals"])
        self.assertNotIn("member-2", run.rankings["independent"]["member-1"]["totals"])

    def test_per_query_collective_does_not_include_prior_query(self):
        class ByQuery(DistinctJudgeProvider):
            def complete(self, model, system, user, *, max_tokens=700):
                response = super().complete(model, system, user, max_tokens=max_tokens)
                if user.startswith("You are scoring"):
                    value = 1 if LOGICAL[0].text in user else 5
                    import re
                    from dataclasses import replace
                    response = replace(response, text=re.sub(r"=\d", f"={value}", response.text))
                return response
        run = make_runner(ByQuery(), max_queries_per_kind=2, collective=False).execute()
        per = run.rankings["per_query"]
        self.assertEqual(set(per["L1"]["collective"]["totals"].values()), {6})
        self.assertEqual(set(per["L2"]["collective"]["totals"].values()), {30})


class LegacyPromptTests(unittest.TestCase):
    def test_legacy_collective_prompt_uses_historical_cumulative_ranking(self):
        class Capture(DistinctJudgeProvider):
            def __init__(self):
                super().__init__()
                self.collective_prompts = []
            def complete(self, model, system, user, *, max_tokens=700):
                from dataclasses import replace
                import re
                response = super().complete(model, system, user, max_tokens=max_tokens)
                if user.startswith("You are scoring"):
                    value = 1 if LOGICAL[0].text in user else 5
                    response = replace(response, text=re.sub(r"=\d", f"={value}", response.text))
                if user.startswith("COLLECTIVE SESSION"):
                    self.collective_prompts.append(user)
                return response
        provider = Capture()
        run = make_runner(provider, max_queries_per_kind=2, legacy_collective_prompt=True).execute()
        self.assertEqual(set(run.rankings["per_query"]["L2"]["collective"]["totals"].values()), {30})
        self.assertIn("member-1=18", provider.collective_prompts[6])
        self.assertNotIn("member-1=30", provider.collective_prompts[6])


class NumericJudgeIdTests(unittest.TestCase):
    SAMPLE = """MEMBER 2: validity=5 grounding=5 alternatives=4 symmetry=5 purpose=5 revisability=5
MEMBER 3: validity=1 grounding=2 alternatives=2 symmetry=1 purpose=2 revisability=2
MEMBER 4: validity=5 grounding=5 alternatives=4 symmetry=5 purpose=5 revisability=5
MEMBER 5: validity=1 grounding=2 alternatives=2 symmetry=1 purpose=2 revisability=2
MEMBER 6: validity=5 grounding=5 alternatives=5 symmetry=5 purpose=5 revisability=5
POSITION: 6"""

    def test_actual_numeric_response_parses_all_five(self):
        parsed = CouncilRunner._parse_judge_block(self.SAMPLE)
        self.assertEqual(set(parsed), {f"member-{i}" for i in range(2, 7)})
        self.assertTrue(all(set(scores) == set(rubric_ids()) for scores in parsed.values()))
        self.assertEqual(parsed["member-6"]["validity"], 5)

    def test_unambiguous_id_normalization(self):
        from council_engine.scoring import canonical_member_id
        self.assertEqual(canonical_member_id("2"), "member-2")
        self.assertEqual(canonical_member_id("MEMBER-2"), "member-2")
        self.assertEqual(canonical_member_id("member_02"), "member-2")
        self.assertEqual(canonical_member_id("member-0"), "")
        self.assertEqual(canonical_member_id("2 or 3"), "")

    def test_numeric_ids_rank_correct_peers_and_normalize_position(self):
        sample = self.SAMPLE
        class Numeric(DistinctJudgeProvider):
            def complete(self, model, system, user, *, max_tokens=700):
                if user.startswith("You are scoring"):
                    return ModelResponse(model=model, text=sample, ok=True)
                return super().complete(model, system, user, max_tokens=max_tokens)
        run = make_runner(Numeric(), collective=False).execute()
        judge = run.rankings["per_query"]["L1"]["judges"]["member-1"]
        self.assertEqual((judge["complete_scores"], judge["expected_scores"]), (5, 5))
        self.assertEqual(judge["position"], "member-6")
        self.assertEqual(set(run.rankings["independent"]["member-1"]["totals"]),
                         {f"member-{i}" for i in range(2, 7)})
