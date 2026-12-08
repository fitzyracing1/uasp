from .models import Seed


class SeedRegistry:
    def __init__(self) -> None:
        self._seeds: dict[str, Seed] = {}

    def register(self, seed: Seed, *, replace: bool = False) -> None:
        if seed.seed_id in self._seeds and not replace:
            raise ValueError(f"seed already registered: {seed.seed_id}")
        self._seeds[seed.seed_id] = seed

    def get(self, seed_id: str) -> Seed:
        try:
            return self._seeds[seed_id]
        except KeyError as exc:
            raise KeyError(f"unknown seed: {seed_id}") from exc

    def list(self) -> tuple[Seed, ...]:
        return tuple(self._seeds[key] for key in sorted(self._seeds))

    def search(self, query: str) -> tuple[Seed, ...]:
        terms = set(query.lower().split())
        ranked = []
        for seed in self._seeds.values():
            haystack = " ".join(
                [seed.seed_id, seed.description, *seed.tags,
                 *seed.instructions]
            ).lower()
            score = sum(1 for term in terms if term in haystack)
            if score:
                ranked.append((score, seed.seed_id, seed))
        ranked.sort(key=lambda item: (-item[0], item[1]))
        return tuple(item[2] for item in ranked)
