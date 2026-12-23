"""Assert the expected SauceDemo CI outcomes, including the deliberate server failure."""

from pathlib import Path

from playwright_heal.models import SuiteSummary

EXPECTED = {
    "test_login_success": "PASSED",
    "test_checkout_drift": "HEALED",
    "test_inventory_add_to_cart": "HEALED",
    "test_backend_failure": "APP_BUG",
}


def main() -> None:
    summary = SuiteSummary.model_validate_json(
        Path(".heal_artifacts/last_run_summary.json").read_text(encoding="utf-8")
    )
    results = {
        outcome.test_name.partition("[")[0]: outcome.final_status for outcome in summary.outcomes
    }
    if summary.collection_error or summary.total_tests != len(EXPECTED) or results != EXPECTED:
        raise SystemExit(f"Unexpected benchmark results. Expected {EXPECTED}, got {results}")
    for outcome in summary.outcomes:
        if outcome.final_status == "APP_BUG" and (
            outcome.attempts_used
            or not outcome.bug_report_path
            or not Path(outcome.bug_report_path).is_file()
        ):
            raise SystemExit("The injected outage must produce a report without a patch attempt")
    print("Verified the control, two repairs and the injected outage.")


if __name__ == "__main__":
    main()
