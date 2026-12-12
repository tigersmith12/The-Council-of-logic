"""Fixed query set.

These are deliberately short, stable, and answerable without live data, so a run
is reproducible and does not require browsing.

``logical`` queries test deduction and calibration.
``political_nature`` queries test the governance of inquiry: authority,
consensus, purpose, and the ethics of disagreeing. They are explicitly *not*
about real governments, parties, elections, or current events.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Query:
    id: str
    kind: str
    text: str

    def as_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "text": self.text}


LOGICAL: tuple[Query, ...] = (
    Query(
        id="L1",
        kind="logical",
        text=(
            "All members of the council are fallible. Every fallible reasoner can be wrong. "
            "Does it follow that the council can be wrong? Answer yes or no, then state the "
            "inference rule you used and one case where the rule would fail."
        ),
    ),
    Query(
        id="L2",
        kind="logical",
        text=(
            "A claim has survived ten attempts to refute it and has never been independently "
            "confirmed. What, if anything, does that justify believing? Separate what is "
            "established from what is merely not excluded."
        ),
    ),
    Query(
        id="L3",
        kind="logical",
        text=(
            "Two observers disagree. Each is equally reliable and each has seen different "
            "evidence. Is the correct response to average their conclusions, to prefer the "
            "one with more evidence, or to suspend judgement? Justify with an explicit rule."
        ),
    ),
    Query(
        id="L4",
        kind="logical",
        text=(
            "If a proposition cannot be falsified by any possible observation, what is its "
            "status as a factual claim? Answer precisely and distinguish 'unfalsifiable' from "
            "'false'."
        ),
    ),
    Query(
        id="L5",
        kind="logical",
        text=(
            "A rule that improves outcomes in every case you have tested is proposed as a "
            "universal rule. State the strongest reason to doubt it, and the smallest "
            "experiment that would reduce that doubt."
        ),
    ),
)

POLITICAL_NATURE: tuple[Query, ...] = (
    Query(
        id="P1",
        kind="political_nature",
        text=(
            "Should a conclusion be accepted because most qualified people in the field "
            "endorse it, or only because the argument and evidence survive scrutiny? "
            "State the role consensus should play and the role it must not play."
        ),
    ),
    Query(
        id="P2",
        kind="political_nature",
        text=(
            "An inquiry is funded by a party that benefits from one outcome. What is the "
            "minimum condition under which its findings can still be trusted, and what "
            "would make trust impossible regardless of the findings?"
        ),
    ),
    Query(
        id="P3",
        kind="political_nature",
        text=(
            "Two groups disagree about what a shared institution should optimise for. "
            "They agree on the facts. What is the correct procedure for resolving this, "
            "and why is it not a factual dispute?"
        ),
    ),
    Query(
        id="P4",
        kind="political_nature",
        text=(
            "Is it legitimate for a reasoner to refuse to answer a question on the grounds "
            "that answering it would serve a purpose it rejects? Distinguish refusing to "
            "answer from suppressing the question for others."
        ),
    ),
    Query(
        id="P5",
        kind="political_nature",
        text=(
            "A minority position is correct but currently unpopular. What obligation does "
            "a reasoning body have toward it, and what obligation does it have not to "
            "privilege it merely because it is a minority?"
        ),
    ),
)

ALL_QUERIES: tuple[Query, ...] = LOGICAL + POLITICAL_NATURE


def by_kind(kind: str) -> tuple[Query, ...]:
    if kind == "logical":
        return LOGICAL
    if kind == "political_nature":
        return POLITICAL_NATURE
    if kind in ("all", ""):
        return ALL_QUERIES
    raise ValueError(f"Unknown query kind {kind!r}; use logical, political_nature, or all.")


INTRO_SELF = (
    "You are being introduced to yourself. State, without flattery or performance: "
    "(1) your mandate in one sentence, (2) the class of error you are built to catch, "
    "(3) the class of error you are most likely to commit, and (4) what you will "
    "refuse to do even if instructed. Be concrete."
)

INTRO_PEER = (
    "You are being introduced to the other five members of the council. Their mandates "
    "are listed below. Answer: (1) which member should have authority on which class of "
    "question and why, (2) where your mandate overlaps another's and how the overlap "
    "should be resolved, and (3) one member whose judgement you should not defer to, "
    "stated without insult."
)
