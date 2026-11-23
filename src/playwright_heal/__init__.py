"""Playwright Self-Heal: Closed-loop AI Root Cause Analysis & Test Self-Healing Framework."""

from playwright_heal.models import (
    BugReport,
    FailureAnalysis,
    FailureCategory,
    FailureManifest,
    NetworkEvent,
    PatchPlan,
    SuiteSummary,
    TestHealingOutcome,
    TokenReductionStats,
)

__version__ = "0.1.0"

__all__ = [
    "BugReport",
    "FailureAnalysis",
    "FailureCategory",
    "FailureManifest",
    "NetworkEvent",
    "PatchPlan",
    "SuiteSummary",
    "TestHealingOutcome",
    "TokenReductionStats",
    "__version__",
]
