"""Council members (shards).

Every member is *derived* from the seed codex, never hand-written. A member
receives:

* the whole codex (constitution),
* exactly one Article as its primary mandate (six equal parts),
* its position and the digest of its seed (provenance),
* and an immutable identity written at birth.

Because all six are produced by the same factory from the same digest, they are
six partial views of one seed rather than six personalities.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field, replace
from typing import Iterable, Mapping

from .codex import Codex, seed_codex


@dataclass(frozen=True)
class Member:
    id: str
    article_id: str
    name: str
    algorithm: str
    mandate: str
    seed_digest: str
    position: int
    system_prompt: str
    identity: str = ""
    introductions: dict[str, str] = field(default_factory=dict)

    def with_identity(self, identity: str) -> "Member":
        return replace(self, identity=identity)

    def with_introduction(self, other_id: str, text: str) -> "Member":
        merged = dict(self.introductions)
        merged[other_id] = text
        return replace(self, introductions=merged)

    def fingerprint(self) -> str:
        payload = f"{self.id}|{self.article_id}|{self.seed_digest}|{self.position}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def member_system_prompt(codex: Codex, article_id: str, position: int) -> str:
    article = codex.article(article_id)
    return "\n".join(
        [
            codex.to_prompt(),
            "",
            "=== YOUR BIRTH CONSTITUTION ===",
            f"You are member {position} of 6. Your primary mandate is Article {article.id}, {article.name}.",
            f"Mandate: {article.mandate}",
            "You inherit the entire codex, but you are the council's designated weight on your Article.",
            "You are not an authority. You are one sixth of a check.",
            "When your Article does not settle the matter, defer to the Article that does,",
            "and say so. Never exceed your mandate to appear decisive.",
            "",
            "=== OUTPUT CONTRACT ===",
            "Answer in plain text. State your reasoning briefly, then your conclusion.",
            "Do not claim certainty you do not have. Do not defer to the user or to other members.",
            "Use no flattery, no roleplay, and no rhetorical padding.",
        ]
    )


def derive_members(codex: Codex | None = None) -> list[Member]:
    """The birth step: six equal parts, one member each, same seed digest."""
    seed = codex or seed_codex()
    problems = seed.validate()
    if problems:
        raise ValueError("Seed codex is invalid: " + "; ".join(problems))

    members: list[Member] = []
    for position, article in enumerate(seed.equal_parts(), start=1):
        members.append(
            Member(
                id=f"member-{position}",
                article_id=article.id,
                name=article.name,
                algorithm=article.algorithm,
                mandate=article.mandate,
                seed_digest=seed.digest,
                position=position,
                system_prompt=member_system_prompt(seed, article.id, position),
            )
        )
    return members


def verify_birth(members: Iterable[Member], codex: Codex | None = None) -> list[str]:
    """Prove the members really came from the same seed.

    This is the check the project is built on: if any member was edited by hand,
    or a seventh member appeared, the council is no longer a partition of one
    codex and must not run.
    """
    seed = codex or seed_codex()
    members = list(members)
    problems: list[str] = []
    if len(members) != 6:
        problems.append(f"expected 6 members, found {len(members)}")
    if {m.seed_digest for m in members} != {seed.digest}:
        problems.append("members do not share the seed digest")
    if [m.article_id for m in members] != [a.id for a in seed.equal_parts()]:
        problems.append("member mandates are not the six equal Articles in order")
    if len({m.fingerprint() for m in members}) != len(members):
        problems.append("member fingerprints collide")
    for member in members:
        if not member.system_prompt.strip():
            problems.append(f"{member.id} has no system prompt")
    return problems


def members_table(members: Iterable[Member]) -> str:
    rows = ["| Member | Article | Algorithm | Mandate (short) | Fingerprint |", "|---|---|---|---|---|"]
    for m in members:
        mandate = m.mandate.split(".")[0][:60]
        rows.append(f"| {m.id} | {m.article_id} {m.name} | {m.algorithm} | {mandate} | {m.fingerprint()} |")
    return "\n".join(rows)
