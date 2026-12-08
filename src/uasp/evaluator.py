from .models import Evaluation


class SeedEvaluator:
    def __init__(self) -> None:
        self._results: list[Evaluation] = []

    def record(self, evaluation: Evaluation) -> None:
        self._results.append(evaluation)

    def results(self) -> tuple[Evaluation, ...]:
        return tuple(self._results)

    def average_score(self, seed_id: str) -> float | None:
        scores = [r.score for r in self._results if r.seed_id == seed_id]
        return sum(scores) / len(scores) if scores else None
