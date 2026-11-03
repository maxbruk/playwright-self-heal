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
    "__version__",
    "FailureCategory",
    "FailureAnalysis",
    "PatchPlan",
    "BugReport",
    "TokenReductionStats",
    "NetworkEvent",
    "FailureManifest",
    "TestHealingOutcome",
    "SuiteSummary",
]
