"""Keep the native inference library and weights out of batches resolved without a model."""

from time import perf_counter_ns
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .model import Ranker


class OnDemand:
    def __init__(self) -> None:
        self._model: Ranker | None = None
        self.load_ns = 0
        self.rank_ns = 0

    def load(self) -> "Ranker":
        if self._model is None:
            start = perf_counter_ns()
            from .model import Ranker

            self._model = Ranker()
            self.load_ns = perf_counter_ns() - start
        return self._model

    def __call__(self, field: str, menu: tuple[str, ...]) -> int:
        model = self.load()
        start = perf_counter_ns()
        choice = model(field, menu)
        self.rank_ns += perf_counter_ns() - start
        return choice

    def usage(self) -> dict:
        calls = self._model.calls if self._model is not None else []
        return {
            "loaded": self._model is not None,
            "calls": len(calls),
            "tokens": sum(call["total_tokens"] for call in calls),
            "load_ms": round(self.load_ns / 1e6, 2),
            "rank_ms": round(self.rank_ns / 1e6, 2),
        }
