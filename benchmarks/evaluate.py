"""Score triage decisions on fixed, synthetic evidence with a model or local rules."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

from playwright_heal.analyzer import LLMRootCauseEngine
from playwright_heal.models import FailureCategory, FailureManifest, NetworkEvent
from playwright_heal.pruner import DOMPruner


@dataclass(frozen=True)
class Case:
    name: str
    expected: FailureCategory
    defect: bool
    endpoint: str = ""
    status: int = 0
    dom: str = '<button data-test="submit-order">Submit</button>'
    trace: str = 'TimeoutError: waiting for locator("#old-submit")'
    statement: str = 'page.locator("#old-submit").click()'

    def evidence(self) -> FailureManifest:
        html, stats = DOMPruner().prune(self.dom)
        return FailureManifest(
            test_name="test_order",
            nodeid="test_shop.py::test_order",
            test_file="test_shop.py",
            current_url="https://shop.test/cart",
            error_message=self.trace,
            traceback=self.trace,
            test_source=f"def test_order(page):\n    {self.statement}\n",
            pruned_dom=html,
            token_stats=stats,
            network_logs=(
                [NetworkEvent(url=self.endpoint, status=self.status)] if self.endpoint else []
            ),
        )


CASES = (
    Case("button renamed", FailureCategory.UI_SELECTOR_DRIFT, False),
    Case("analytics outage", FailureCategory.UI_SELECTOR_DRIFT, False, "https://stats.test/p", 503),
    Case(
        "different port", FailureCategory.UI_SELECTOR_DRIFT, False, "https://shop.test:8443/p", 500
    ),
    Case("API outage", FailureCategory.BACKEND_API_ERROR, True, "/orders", 500),
    Case(
        "default HTTPS port",
        FailureCategory.BACKEND_API_ERROR,
        True,
        "https://shop.test:443/orders",
        503,
    ),
    Case("gateway failure", FailureCategory.BACKEND_API_ERROR, True, "//shop.test/orders", 502),
    Case(
        "disabled button",
        FailureCategory.FLAKY_TIMEOUT,
        False,
        dom='<button id="old-submit" disabled>Submit</button>',
    ),
    Case(
        "wrong total",
        FailureCategory.ASSERTION_FAIL,
        True,
        dom="<output>19</output>",
        trace="AssertionError: expected 20, got 19",
        statement='assert page.locator("output").inner_text() == "20"',
    ),
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--model", default="heuristic", help="Use heuristic or a LiteLLM model identifier"
    )
    parser.add_argument("--output", type=Path, help="Optional JSON file for comparing runs")
    args = parser.parse_args()
    engine = LLMRootCauseEngine(args.model)
    rows = []
    for case in CASES:
        result = engine.analyze_failure(case.evidence())
        row = {
            "case": case.name,
            "source": engine.last_inference_source,
            "expected": case.expected.value,
            "actual": result.category.value,
            "correct": result.category == case.expected and result.is_app_bug == case.defect,
            "missed_defect": case.defect and not result.is_app_bug,
            "false_alarm": not case.defect and result.is_app_bug,
        }
        if engine.last_inference_model:
            row["model"] = engine.last_inference_model
        rows.append(row)
        print(
            f"{'OK' if row['correct'] else 'FAIL':4}  {case.name:20} {row['source']:10} {row['actual']}"
        )

    counts = {
        key: sum(bool(row[key]) for row in rows)
        for key in ("correct", "missed_defect", "false_alarm")
    }
    fallback_count = sum(args.model != "heuristic" and row["source"] != "litellm" for row in rows)
    report = {"requested_model": args.model, "fallbacks": fallback_count, **counts, "cases": rows}
    print(
        f"{counts['correct']}/{len(rows)} correct, {counts['missed_defect']} missed defects, "
        f"{counts['false_alarm']} false alarms, {fallback_count} fallbacks"
    )
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    if counts["correct"] != len(rows) or fallback_count:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
