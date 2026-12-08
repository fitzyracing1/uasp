"""The original (0.2.0) keyword router, kept unchanged so results can be compared with the new default.

Use `uasp.router.SeedRouter` for real work. This class ignores `triggers` and `category`."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .models import Seed
from .registry import SeedRegistry

# Query words that say nothing about which seed fits.
STOPWORDS = frozenset("""
a an the me my mine you your we our us they them their i
to for of in on at by with from as is are was were be been being am
and or but if then than so
find finding get gets getting more please just can could would should
do does did want need help some any all this that these those it its
""".split())

# Field weights: the id and tags describe what a seed is for; instruction text
# is long and mentions many incidental words, so it counts least.
WEIGHT_ID = 5
WEIGHT_TAG = 4
WEIGHT_DESCRIPTION = 2
WEIGHT_INSTRUCTION = 1

DEFAULT_MIN_SCORE = 3

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def stem(word: str) -> str:
    """Tiny plural fold: jobs -> job, sponsors -> sponsor. Leaves 'ss' words alone."""
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def query_terms(task: str) -> list[str]:
    seen, out = set(), []
    for tok in tokenize(task):
        if tok in STOPWORDS:
            continue
        s = stem(tok)
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _terms(texts) -> set[str]:
    return {stem(t) for text in texts for t in tokenize(text)}


@dataclass(frozen=True)
class ScoredSeed:
    seed: Seed
    score: int
    matched: tuple[str, ...]


class LegacyRouter:
    def __init__(self, registry: SeedRegistry, *, min_score: int = DEFAULT_MIN_SCORE) -> None:
        self.registry = registry
        self.min_score = min_score

    def score(self, task: str) -> tuple[ScoredSeed, ...]:
        terms = query_terms(task)
        scored = []
        for seed in self.registry.list():
            fields = (
                (WEIGHT_ID, _terms([seed.seed_id])),
                (WEIGHT_TAG, _terms(seed.tags)),
                (WEIGHT_DESCRIPTION, _terms([seed.description])),
                (WEIGHT_INSTRUCTION, _terms(seed.instructions)),
            )
            total, matched = 0, []
            for term in terms:
                best = max((w for w, vocab in fields if term in vocab), default=0)
                if best:
                    total += best
                    matched.append(term)
            if total:
                scored.append(ScoredSeed(seed, total, tuple(matched)))
        scored.sort(key=lambda s: (-s.score, s.seed.seed_id))
        return tuple(scored)

    def recommend(self, task: str, *, limit: int = 3) -> tuple[Seed, ...]:
        if limit < 1:
            raise ValueError("limit must be at least 1")
        return tuple(s.seed for s in self.score(task) if s.score >= self.min_score)[:limit]
