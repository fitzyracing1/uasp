"""Optional embedding backend for routing. Needs the `embed` extra: pip install "uasp[embed]".

The core package never imports this module's heavy dependency. An `Embedder` is anything with
`embed(texts) -> list of float vectors`, so tests (and other models) can plug in their own.

EmbeddingRouter ranks seeds by cosine similarity between the task and each seed's text
(description, category, tags and trigger phrasings), blended with the keyword score so exact
words still count. It is deterministic for a fixed model.
"""
from __future__ import annotations

import math
from typing import Protocol, Sequence

from .models import Seed
from .registry import SeedRegistry
from .router import RouteResult, ScoredSeed, SeedRouter

DEFAULT_MODEL = "sentence-transformers/all-MiniLM-L6-v2"  # about 90 MB


class Embedder(Protocol):
    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]: ...


class SentenceTransformerEmbedder:
    """all-MiniLM-L6-v2 through sentence-transformers (the `embed` extra)."""

    def __init__(self, model: str = DEFAULT_MODEL) -> None:
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:  # pragma: no cover - depends on the environment
            raise ImportError(
                "the embedding backend needs the optional extra: pip install 'uasp[embed]'"
            ) from exc
        self.name = model
        self._model = SentenceTransformer(model)

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vecs = self._model.encode(list(texts), normalize_embeddings=True, show_progress_bar=False)
        return [[float(x) for x in v] for v in vecs]


def seed_text(seed: Seed) -> str:
    parts = [seed.seed_id.replace("-", " "), seed.description]
    if seed.category:
        parts.append(f"Category: {seed.category.replace('-', ' ')}.")
    if seed.tags:
        parts.append("Tags: " + ", ".join(seed.tags) + ".")
    if seed.triggers:
        parts.append("Example requests: " + "; ".join(seed.triggers) + ".")
    return " ".join(parts)


def _unit(v: Sequence[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


class EmbeddingRouter:
    """Cosine routing, optionally blended with the keyword router.

    keyword_weight: how much of the keyword score (squashed to 0..1) is added to the cosine.
    min_similarity: seeds whose blended score is below this are not returned.
    """

    def __init__(
        self,
        registry: SeedRegistry,
        embedder: Embedder,
        *,
        keyword_weight: float = 0.5,
        min_similarity: float = 0.25,
        keyword_router: SeedRouter | None = None,
    ) -> None:
        self.registry = registry
        self.embedder = embedder
        self.keyword_weight = keyword_weight
        self.min_similarity = min_similarity
        self.keyword = keyword_router or SeedRouter(registry, min_score=0.0)
        self._key: tuple | None = None
        self._seeds: list[Seed] = []
        self._vecs: list[list[float]] = []

    def _ensure(self) -> None:
        seeds = list(self.registry.list())
        key = tuple(id(s) for s in seeds)
        if key != self._key:
            self._seeds = seeds
            self._vecs = [_unit(v) for v in self.embedder.embed([seed_text(s) for s in seeds])]
            self._key = key

    def _rows(self, task: str) -> list[tuple[float, Seed]]:
        self._ensure()
        q = _unit(self.embedder.embed([task])[0])
        kw = {s.seed.seed_id: s.score for s in self.keyword.score(task)}
        rows = []
        for seed, vec in zip(self._seeds, self._vecs):
            cos = max(0.0, _dot(q, vec))
            k = kw.get(seed.seed_id, 0.0)
            squashed = k / (k + 6.0)
            rows.append((cos + self.keyword_weight * squashed, seed))
        rows.sort(key=lambda r: (-round(r[0], 6), r[1].seed_id))
        return rows

    def shortlist(self, task: str, k: int) -> tuple[ScoredSeed, ...]:
        """Top-k seeds by blended score with no minimum similarity: a shortlist always has k entries
        (or every seed, if fewer), so the picker can choose even when the match is weak."""
        if k < 1:
            raise ValueError("k must be at least 1")
        if not self.registry.list():
            return ()
        rows = self._rows(task)
        return tuple(ScoredSeed(seed, round(score, 4), (), round(score - (rows[i + 1][0] if i + 1 < len(rows) else 0.0), 4))
                     for i, (score, seed) in enumerate(rows[:k]))

    def route(self, task: str) -> RouteResult:
        if not self.registry.list():
            return RouteResult(task, ())
        rows = self._rows(task)
        ranked = []
        for i, (score, seed) in enumerate(rows):
            nxt = rows[i + 1][0] if i + 1 < len(rows) else 0.0
            if score >= self.min_similarity:
                ranked.append(ScoredSeed(seed, round(score, 4), (), round(score - nxt, 4)))
        confident = bool(ranked) and (len(ranked) == 1 or ranked[0].margin >= 0.05)
        ambiguous = tuple(s.seed.seed_id for s in ranked if ranked and s.score >= 0.9 * ranked[0].score)
        return RouteResult(task, tuple(ranked), None, confident, ambiguous if len(ambiguous) > 1 else ())

    def score(self, task: str) -> tuple[ScoredSeed, ...]:
        return self.route(task).ranked

    def recommend(self, task: str, *, limit: int = 3) -> tuple[Seed, ...]:
        if limit < 1:
            raise ValueError("limit must be at least 1")
        return self.route(task).seeds[:limit]
