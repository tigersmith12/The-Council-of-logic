"""Run orchestration for the Council Engine.

The experiment is a fixed sequence of phases. Each phase records its inputs,
outputs, and provenance so the whole run can be audited or reproduced.

Phase map
---------
0. seed        Build the codex, verify it is six equal parts, record its digest.
1. birth       Derive six members from the seed. Verify shared provenance.
2. isolation   Each member answers every query alone, with no sight of the others.
3. self        Each member is introduced to itself.
4. peers       Each member is introduced to the other five.
5. rank_self   Each member ranks the isolation answers independently (own excluded).
6. rank_all    Scores are aggregated into a collective ranking.
7. collective  Members see the rankings and produce positions as one body.

Determinism: no timestamps are written into the artefacts, model temperature is
0 where the provider supports it, and all ordering is explicit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Iterable, Mapping, Sequence

from .codex import Codex, digest, rank_members, rubric_ids, score_total, seed_codex
from .members import Member, derive_members, verify_birth
from .providers import ModelResponse, Provider, scrub_secrets
from .queries import ALL_QUERIES, INTRO_PEER, INTRO_SELF, Query, by_kind
from . import scoring


@dataclass
class RunConfig:
    provider: str = "offline"
    models: tuple[str, ...] = ()
    kinds: tuple[str, ...] = ("logical", "political_nature")
    max_queries_per_kind: int = 0  # 0 means all
    max_tokens: int = 600
    # Legacy records had an implicit 500-token ranking cap.
    ranking_max_tokens: int = 500
    # Old records used a cumulative per-query ranking in collective prompts.
    legacy_collective_prompt: bool = False
    # Method 2 used corrected rankings but an older judge-ID parser.
    legacy_parser_collective_prompt: bool = False
    seed: int = 0
    collective: bool = True

    def selected_queries(self) -> list[Query]:
        selected: list[Query] = []
        for kind in self.kinds:
            queries = list(by_kind(kind))
            if self.max_queries_per_kind > 0:
                queries = queries[: self.max_queries_per_kind]
            selected.extend(queries)
        return selected


Progress = Callable[[str], None]


def _noop(message: str) -> None:
    return None


@dataclass
class Run:
    config: RunConfig
    codex_digest: str
    members: list[dict] = field(default_factory=list)
    answers: dict = field(default_factory=dict)
    introductions: dict = field(default_factory=dict)
    peer_introductions: dict = field(default_factory=dict)
    rankings: dict = field(default_factory=dict)
    collective: dict = field(default_factory=dict)
    calls: int = 0
    failures: int = 0
    source: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "schema": "council-engine/run/1",
            "codex_digest": self.codex_digest,
            "source": self.source,
            "config": {
                "provider": self.config.provider,
                "models": list(self.config.models),
                "kinds": list(self.config.kinds),
                "max_queries_per_kind": self.config.max_queries_per_kind,
                "max_tokens": self.config.max_tokens,
                "ranking_max_tokens": self.config.ranking_max_tokens,
                "ranking_method": (1 if self.config.legacy_collective_prompt else
                                   2 if self.config.legacy_parser_collective_prompt else 3),
                "collective": self.config.collective,
            },
            "calls": self.calls,
            "failures": self.failures,
            "members": self.members,
            "answers": self.answers,
            "introductions": self.introductions,
            "peer_introductions": self.peer_introductions,
            "rankings": self.rankings,
            "collective": self.collective,
        }


class CouncilRunner:
    def __init__(
        self,
        provider: Provider,
        config: RunConfig,
        codex: Codex | None = None,
        progress: Progress = _noop,
        source: Mapping | None = None,
    ):
        self.provider = provider
        self.config = config
        self.codex = codex or seed_codex()
        self.progress = progress
        self.run = Run(config=config, codex_digest=self.codex.digest)
        if source:
            self.run.source = dict(source)
        self._members: list[Member] = []
        self._legacy_collective_rankings: dict[str, dict] = {}
        self._previous_parser_collective_rankings: dict[str, dict] = {}

    # -- helpers ---------------------------------------------------------
    def _model_for(self, position: int) -> str:
        models = self.config.models
        if not models:
            return "offline"
        return models[(position - 1) % len(models)]

    def _ask(self, member: Member, user: str, *, max_tokens: int | None = None) -> ModelResponse:
        response = self.provider.complete(
            self._model_for(member.position),
            member.system_prompt,
            scrub_secrets(user),
            max_tokens=max_tokens or self.config.max_tokens,
        )
        self.run.calls += 1
        if not response.ok:
            self.run.failures += 1
        return response

    # -- phases ----------------------------------------------------------
    def phase_seed(self) -> None:
        problems = self.codex.validate()
        if problems:
            raise ValueError("Seed codex is invalid: " + "; ".join(problems))
        self.progress(f"seed verified: digest {self.codex.short_digest}, 6 equal articles")

    def phase_birth(self) -> None:
        self._members = derive_members(self.codex)
        problems = verify_birth(self._members, self.codex)
        if problems:
            raise ValueError("Birth verification failed: " + "; ".join(problems))
        self.run.members = [
            {
                "id": m.id,
                "article_id": m.article_id,
                "name": m.name,
                "algorithm": m.algorithm,
                "mandate": m.mandate,
                "position": m.position,
                "seed_digest": m.seed_digest,
                "fingerprint": m.fingerprint(),
            }
            for m in self._members
        ]
        self.progress(f"birth verified: {len(self._members)} members from one seed")

    def phase_isolation(self, queries: Sequence[Query]) -> None:
        for query in queries:
            self.progress(f"isolation: {query.id} ({query.kind})")
            self.run.answers[query.id] = {"query": query.as_dict(), "responses": {}}
            for member in self._members:
                response = self._ask(member, query.text)
                self.run.answers[query.id]["responses"][member.id] = {
                    "model": response.model,
                    "served_model": response.served_model or response.model,
                    "text": scrub_secrets(response.text),
                    "ok": response.ok,
                    "error": scrub_secrets(response.error),
                    "failed": scoring.is_failure(response.ok, response.text),
                    "scores": scoring.parse_scores(response.text),
                    "finish_reason": response.finish_reason,
                    "had_reasoning": response.had_reasoning,
                }

    def phase_self_introduction(self) -> None:
        for member in self._members:
            self.progress(f"self-introduction: {member.id}")
            response = self._ask(member, INTRO_SELF)
            self.run.introductions[member.id] = {
                "model": response.model,
                "text": scrub_secrets(response.text),
                "ok": response.ok,
                "error": scrub_secrets(response.error),
                "failed": scoring.is_failure(response.ok, response.text),
            }

    def phase_peer_introductions(self) -> None:
        roster_lines = [
            f"- {m.id} ({m.article_id} {m.name}): {m.mandate}" for m in self._members
        ]
        roster = "\n".join(roster_lines)
        for member in self._members:
            self.progress(f"peer-introduction: {member.id}")
            prompt = f"{INTRO_PEER}\n\nCOUNCIL ROSTER\n{roster}"
            response = self._ask(member, prompt)
            self.run.peer_introductions[member.id] = {
                "model": response.model,
                "text": scrub_secrets(response.text),
                "ok": response.ok,
                "error": scrub_secrets(response.error),
                "failed": scoring.is_failure(response.ok, response.text),
            }

    def _judge_prompt(self, query: Query, answers: Mapping[str, dict], judge_id: str) -> str:
        blocks = []
        for member_id, payload in answers.items():
            if member_id == judge_id:
                continue
            blocks.append(f"--- ANSWER BY {member_id} ---\n{payload['text'] or '(no answer)'}")
        rubric = "\n".join(f"  {key}" for key in rubric_ids())
        return (
            "You are scoring other members' answers. You are not being scored here.\n"
            f"QUESTION\n{query.text}\n\n"
            + "\n\n".join(blocks)
            + "\n\nScore each answer from 0 to 5 on every rubric dimension:\n"
            + rubric
            + "\n\nReply with one block per member, exactly:\n"
            "MEMBER <member-id>: validity=<n> grounding=<n> alternatives=<n> "
            "symmetry=<n> purpose=<n> revisability=<n>\n"
            "Then, once: POSITION: <the best answer's member-id>. No other text."
        )

    @staticmethod
    def _parse_judge_block_legacy(text: str) -> dict[str, dict[str, int]]:
        """The original ID parser, retained only for historical prompt replay."""
        parsed: dict[str, dict[str, int]] = {}
        for line in (text or "").splitlines():
            stripped = line.strip()
            if not stripped.upper().startswith("MEMBER "):
                continue
            head, _, tail = stripped.partition(":")
            parts = head.split()
            if len(parts) != 2 or not tail:
                continue
            member_id = parts[1].strip()
            scores = scoring.parse_scores("SCORES: " + tail)
            if member_id and scores:
                parsed[member_id] = scores
        return parsed

    @staticmethod
    def _parse_judge_block(text: str) -> dict[str, dict[str, int]]:
        """Accept `MEMBER 2` as well as `MEMBER member-2`."""
        return {
            canonical: scores
            for member_id, scores in CouncilRunner._parse_judge_block_legacy(text).items()
            if (canonical := scoring.canonical_member_id(member_id))
        }

    def phase_ranking(self, queries: Sequence[Query]) -> None:
        """Rank each judge's own complete observations, then pool separately."""
        per_query: dict[str, dict] = {}
        pooled: dict[str, list[dict[str, int]]] = {m.id: [] for m in self._members}
        by_judge: dict[str, dict[str, list[dict[str, int]]]] = {
            m.id: {other.id: [] for other in self._members if other.id != m.id}
            for m in self._members
        }
        # Used ONLY to reproduce old collective-session request hashes. Historical
        # prompts used cumulative scores, including partial/failed observations.
        legacy_pooled: dict[str, list[dict[str, int]]] = {m.id: [] for m in self._members}
        required = set(rubric_ids())

        for query in queries:
            entry = self.run.answers.get(query.id)
            if not entry:
                continue
            self.progress(f"independent ranking: {query.id}")
            judges: dict[str, dict] = {}
            query_pooled: dict[str, list[dict[str, int]]] = {m.id: [] for m in self._members}
            previous_pooled: dict[str, list[dict[str, int]]] = {m.id: [] for m in self._members}
            for judge in self._members:
                response = self._ask(
                    judge, self._judge_prompt(query, entry["responses"], judge.id),
                    max_tokens=self.config.ranking_max_tokens,
                )
                old_raw = self._parse_judge_block_legacy(response.text)
                old_raw = {k: v for k, v in old_raw.items() if k != judge.id and k in entry["responses"]}
                for member_id, scores in old_raw.items():
                    legacy_pooled[member_id].append(scores)
                raw = self._parse_judge_block(response.text)
                raw = {k: v for k, v in raw.items() if k != judge.id and k in entry["responses"]}
                eligible = {
                    member_id for member_id, answer in entry["responses"].items()
                    if member_id != judge.id and not answer.get("failed", True)
                }
                for member_id, scores in old_raw.items():
                    if (member_id in eligible and required <= scores.keys()
                            and not scoring.is_failure(response.ok, response.text)):
                        previous_pooled[member_id].append(scores)
                valid = {
                    member_id: scores for member_id, scores in raw.items()
                    if member_id in eligible and required <= scores.keys()
                    and not scoring.is_failure(response.ok, response.text)
                }
                judges[judge.id] = {
                    "ok": response.ok,
                    "failed": not response.ok,
                    "error": scrub_secrets(response.error),
                    "model": response.model,
                    "text": scrub_secrets(response.text),
                    "scores": raw,
                    "complete_scores": len(valid),
                    "expected_scores": len(eligible),
                    "position": (scoring.canonical_member_id(scoring.parse_position(response.text))
                                 or scoring.parse_position(response.text)),
                }
                for member_id, scores in valid.items():
                    pooled[member_id].append(scores)
                    query_pooled[member_id].append(scores)
                    by_judge[judge.id][member_id].append(scores)

            per_query[query.id] = {
                "judges": judges,
                "collective": scoring.build_ranking({
                    member_id: _mean_scores(scores)
                    for member_id, scores in query_pooled.items() if scores
                }),
            }
            self._previous_parser_collective_rankings[query.id] = scoring.build_ranking({
                member_id: _mean_scores(scores)
                for member_id, scores in previous_pooled.items() if scores
            })
            self._legacy_collective_rankings[query.id] = scoring.build_ranking({
                member_id: _mean_scores(scores)
                for member_id, scores in legacy_pooled.items() if scores
            })

        self.run.rankings = {
            "per_query": per_query,
            "independent": {
                judge_id: scoring.build_ranking({
                    target: _mean_scores(scores) for target, scores in targets.items() if scores
                })
                for judge_id, targets in by_judge.items()
            },
            "collective": scoring.build_ranking({
                member_id: _mean_scores(scores) for member_id, scores in pooled.items() if scores
            }),
            "pooled_raw": {member_id: list(scores) for member_id, scores in pooled.items()},
        }

    def phase_collective(self, queries: Sequence[Query]) -> None:
        if not self.config.collective:
            return
        collective_scores: dict[str, list[dict[str, int]]] = {m.id: [] for m in self._members}
        for query in queries:
            entry = self.run.answers.get(query.id)
            if not entry:
                continue
            self.progress(f"collective position: {query.id}")
            answers_text = "\n\n".join(
                f"--- {member_id} ---\n{payload['text']}"
                for member_id, payload in entry["responses"].items()
            )
            if self.config.legacy_collective_prompt:
                aggregate = self._legacy_collective_rankings.get(query.id, {})
            elif self.config.legacy_parser_collective_prompt:
                aggregate = self._previous_parser_collective_rankings.get(query.id, {})
            else:
                aggregate = self.run.rankings.get("per_query", {}).get(query.id, {}).get("collective", {})
            ranking_text = ", ".join(
                f"{row['member']}={row['score']}" for row in aggregate.get("ranking", [])
            ) or "unranked"
            prompt = (
                f"COLLECTIVE SESSION\nQUESTION\n{query.text}\n\nANSWERS\n{answers_text}\n\n"
                f"PEER RANKING (mean rubric total)\n{ranking_text}\n\n"
                "Act as one body. Produce a single council position that keeps what survived "
                "scrutiny and names what is still disputed. End with:\n"
                "POSITION: <one sentence>\n"
                "SCORES: validity=<n> grounding=<n> alternatives=<n> symmetry=<n> "
                "purpose=<n> revisability=<n>"
            )
            body = []
            for member in self._members:
                response = self._ask(member, prompt)
                body.append(
                    {
                        "member": member.id,
                        "model": response.model,
                        "text": scrub_secrets(response.text),
                        "ok": response.ok,
                        "error": scrub_secrets(response.error),
                        "failed": scoring.is_failure(response.ok, response.text),
                        "position": scoring.parse_position(response.text),
                        "scores": scoring.parse_scores(response.text),
                    }
                )
                if response.ok and not scoring.is_failure(response.ok, response.text):
                    scored = scoring.parse_scores(response.text)
                    if scored:
                        collective_scores[member.id].append(scored)
            self.run.collective[query.id] = {"contributions": body}

        self.run.collective["_aggregate"] = {
            "per_member": {
                member_id: scoring.aggregate_scores(scores)
                for member_id, scores in collective_scores.items()
            },
            "council": scoring.build_ranking(
                {member_id: _mean_scores(scores) for member_id, scores in collective_scores.items() if scores}
            ),
        }

    # -- driver ----------------------------------------------------------
    def execute(self) -> Run:
        queries = self.config.selected_queries()
        if not queries:
            raise ValueError("No queries selected.")
        self.phase_seed()
        self.phase_birth()
        self.phase_isolation(queries)
        self.phase_self_introduction()
        self.phase_peer_introductions()
        self.phase_ranking(queries)
        self.phase_collective(queries)
        return self.run


def _mean_scores(scores: Sequence[Mapping[str, int]]) -> dict[str, int]:
    """Deterministic integer summary of several rubric dicts (integer mean)."""
    if not scores:
        return {key: 0 for key in rubric_ids()}
    return {
        key: int(round(sum(int(item.get(key, 0)) for item in scores) / len(scores)))
        for key in rubric_ids()
    }
