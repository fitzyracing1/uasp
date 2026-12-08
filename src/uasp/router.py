"""The default router: rarity-weighted keyword scoring over id, tags, triggers, description,
category and (weakly) instructions, with stopwords, stemming, synonyms, phrase matching,
margin-based tie-breaks and optional category-first routing.

Dependency-free and deterministic: the same registry and task always give the same answer.

The pre-0.3 router is kept as `uasp.legacy.LegacyRouter` for comparison.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .models import Seed
from .registry import SeedRegistry
from .text import STOPWORDS, SYNONYMS, content_terms, stem, tokenize

__all__ = [
    "SeedRouter", "ScoredSeed", "RouteResult", "query_terms", "tokenize", "stem", "STOPWORDS",
    "DEFAULT_MIN_SCORE", "FIELD_WEIGHTS",
]

# Field weights. The id and tags say what a seed is for; triggers are example user phrasings;
# the description is prose; instructions are long and incidental, so they are a weak signal.
FIELD_WEIGHTS = {
    "id": 5.0,
    "tags": 4.0,
    "triggers": 4.0,
    "category": 2.0,
    "description": 2.0,
    "instructions": 1.0,
}
SYNONYM_WEIGHT = 0.8
RARITY_SPREAD = 1.5
RARITY_CENTER = 0.35
PHRASE_BONUS = 4.0
DEFAULT_MIN_SCORE = 3.0
CONFIDENT_MARGIN_RATIO = 0.25
_TIE_EPS = 1e-9


def query_terms(task: str) -> list[str]:
    """Stemmed content terms of a task (no stopwords, numbers or repeats)."""
    return content_terms(task)


@dataclass(frozen=True)
class ScoredSeed:
    seed: Seed
    score: float
    matched: tuple[str, ...] = ()
    margin: float = 0.0  # score minus the next seed's score (0 for the last one)


@dataclass(frozen=True)
class RouteResult:
    """A routing decision with its confidence."""

    task: str
    ranked: tuple[ScoredSeed, ...]  # only seeds at or above min_score, best first
    category: str | None = None  # category chosen by hierarchical routing, if used
    confident: bool = False
    ambiguous: tuple[str, ...] = ()  # seed ids that scored within 80% of the top one

    @property
    def top(self) -> Seed | None:
        return self.ranked[0].seed if self.ranked else None

    @property
    def margin(self) -> float:
        return self.ranked[0].margin if self.ranked else 0.0

    @property
    def seeds(self) -> tuple[Seed, ...]:
        return tuple(s.seed for s in self.ranked)


@dataclass
class _Entry:
    seed: Seed
    terms: dict[str, frozenset[str]]
    phrases: list[frozenset[str]]
    breadth: int  # how much vocabulary the seed's id, tags and triggers have (smaller = more specific)


@dataclass
class _Index:
    entries: list[_Entry]
    df: dict[str, int]
    n: int
    key: tuple = field(default=())


def _build_entry(seed: Seed) -> _Entry:
    terms = {
        "id": frozenset(content_terms(seed.seed_id)),
        "tags": frozenset(t for tag in seed.tags for t in content_terms(tag)),
        "triggers": frozenset(t for trig in seed.triggers for t in content_terms(trig)),
        "category": frozenset(content_terms(seed.category)),
        "description": frozenset(content_terms(seed.description)),
        "instructions": frozenset(t for line in seed.instructions for t in content_terms(line)),
    }
    phrases = [frozenset(content_terms(trig)) for trig in seed.triggers]
    phrases = [p for p in phrases if len(p) >= 2]
    breadth = len(terms["id"] | terms["tags"] | terms["triggers"])
    return _Entry(seed, terms, phrases, breadth)


def _build_index(seeds: list[Seed]) -> _Index:
    entries = [_build_entry(s) for s in seeds]
    df: dict[str, int] = {}
    for e in entries:
        vocab: set[str] = set()
        for t in e.terms.values():
            vocab |= t
        for term in vocab:
            df[term] = df.get(term, 0) + 1
    return _Index(entries, df, len(entries))


class SeedRouter:
    """Rank seeds for a task.

    `recommend()` returns seeds at or above `min_score`. `route()` also returns the margin and a
    confidence flag so a caller can ask the user when the top two seeds are close.

    hierarchical: first choose the best category (seeds that declare `category`), then rank seeds
    inside it. Seeds without a category always compete.
    """

    def __init__(
        self,
        registry: SeedRegistry,
        *,
        min_score: float = DEFAULT_MIN_SCORE,
        hierarchical: bool = False,
        use_synonyms: bool = True,
    ) -> None:
        self.registry = registry
        self.min_score = min_score
        self.hierarchical = hierarchical
        self.use_synonyms = use_synonyms
        self._index: _Index | None = None

    # ---- index
    def _get_index(self) -> _Index:
        seeds = list(self.registry.list())
        key = tuple(id(s) for s in seeds)
        if self._index is None or self._index.key != key:
            self._index = _build_index(seeds)
            self._index.key = key
        return self._index

    def _rarity(self, idx: _Index, term: str) -> float:
        """Rare terms count up to ~2x, terms found in most seeds about half. Needs a few seeds to mean anything."""
        n = idx.n
        df = idx.df.get(term, 0)
        if n < 2 or df == 0:
            return 1.0
        confidence = min(1.0, (n - 1) / 8.0)
        norm = math.log((n + 1) / df) / math.log(n + 1)  # 1 for a term in one seed, ~0 for a term in all
        return 1.0 + confidence * (norm - RARITY_CENTER) * RARITY_SPREAD

    # ---- scoring
    def _flat_scores(self, task: str) -> list[ScoredSeed]:
        idx = self._get_index()
        qterms = query_terms(task)
        qset = set(qterms)
        variants: dict[str, list[tuple[str, float]]] = {}
        for t in qterms:
            v = [(t, 1.0)]
            if self.use_synonyms:
                v += [(s, SYNONYM_WEIGHT) for s in SYNONYMS.get(t, ())]
            variants[t] = v
        rarity = {v: self._rarity(idx, v) for vs in variants.values() for v, _ in vs}

        scored: list[tuple[float, int, int, str, ScoredSeed]] = []
        for e in idx.entries:
            total, matched = 0.0, []
            for t in qterms:
                best = 0.0
                for v, w in variants[t]:
                    for fname, fw in FIELD_WEIGHTS.items():
                        if v in e.terms[fname]:
                            val = fw * w * rarity[v]
                            if val > best:
                                best = val
                if best:
                    total += best
                    matched.append(t)
            if e.phrases and qset:
                bonus = 0.0
                for p in e.phrases:
                    common = len(p & qset)
                    cov = common / len(p)
                    if common >= 2 and cov >= 0.75:
                        bonus = max(bonus, PHRASE_BONUS * cov)
                total += bonus
            if total:
                scored.append((total, len(matched), e.breadth, e.seed.seed_id, ScoredSeed(e.seed, round(total, 4), tuple(matched))))
        # Best score first. Within a tie (equal scores): more matched query terms, then the more
        # specific seed (less vocabulary), and only then the id, so the order is always repeatable.
        scored.sort(key=lambda r: (-round(r[0], 6), -r[1], r[2], r[3]))
        return [r[4] for r in scored]

    def _with_margins(self, ranked: list[ScoredSeed]) -> list[ScoredSeed]:
        out = []
        for i, s in enumerate(ranked):
            nxt = ranked[i + 1].score if i + 1 < len(ranked) else 0.0
            out.append(ScoredSeed(s.seed, s.score, s.matched, round(s.score - nxt, 4)))
        return out

    def score(self, task: str) -> tuple[ScoredSeed, ...]:
        """All seeds with a non-zero score, best first (flat, before any category filtering)."""
        return tuple(self._with_margins(self._flat_scores(task)))

    def _choose_categories(self, scored: list[ScoredSeed]) -> list[str]:
        evidence: dict[str, list[float]] = {}
        for s in scored:
            if s.seed.category and s.score >= self.min_score:
                evidence.setdefault(s.seed.category, []).append(s.score)
        if not evidence:
            return []
        totals = {}
        for c, scores in evidence.items():
            top = sorted(scores, reverse=True)[:3]
            weights = (1.0, 0.5, 0.25)
            totals[c] = sum(w * x for w, x in zip(weights, top))
        ranked = sorted(totals.items(), key=lambda kv: (-round(kv[1], 6), kv[0]))
        best = ranked[0][1]
        return [c for c, v in ranked[:2] if v >= 0.85 * best]

    def route(self, task: str) -> RouteResult:
        scored = self._flat_scores(task)
        category = None
        if self.hierarchical and any(s.seed.category for s in scored):
            chosen = self._choose_categories(scored)
            if chosen:
                category = ", ".join(chosen)
                inside = [s for s in scored if not s.seed.category or s.seed.category in chosen]
                if any(s.score >= self.min_score for s in inside):
                    scored = inside
        ranked = [s for s in self._with_margins(scored) if s.score >= self.min_score]
        confident = bool(ranked) and (
            len(ranked) == 1 or ranked[0].margin >= max(1.0, CONFIDENT_MARGIN_RATIO * ranked[0].score)
        )
        ambiguous = tuple(s.seed.seed_id for s in ranked if ranked and s.score >= 0.8 * ranked[0].score)
        return RouteResult(task, tuple(ranked), category, confident, ambiguous if len(ambiguous) > 1 else ())

    def shortlist(self, task: str, k: int) -> tuple[ScoredSeed, ...]:
        """Top-k seeds with any evidence at all, best first. Unlike `route`, there is no minimum score:
        a shortlist feeds a picker (see twostage), and the picker, not a threshold, decides."""
        if k < 1:
            raise ValueError("k must be at least 1")
        return tuple(self._with_margins(self._flat_scores(task))[:k])

    def recommend(self, task: str, *, limit: int = 3) -> tuple[Seed, ...]:
        if limit < 1:
            raise ValueError("limit must be at least 1")
        return self.route(task).seeds[:limit]
