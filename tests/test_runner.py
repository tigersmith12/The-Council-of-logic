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
