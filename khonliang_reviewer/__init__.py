"""khonliang-reviewer-lib — shared review primitives.

Content-agnostic contracts and helpers for reviewer agents. Concrete provider
implementations (Ollama HTTP, Claude CLI subprocess, etc.) live in
`khonliang-reviewer`. Rule-table policy, GitHub posting, and SQLite usage
storage also live in the agent, not here.
"""

from khonliang_reviewer.contracts import (
    EXAMPLE_POLICY,
    SEVERITY_ORDER,
    ArtifactRef,
    AuthorTrailer,
    Decision,
    Disposition,
    ErrorCategory,
    IndependencePolicy,
    ModelLineage,
    ReviewCoverage,
    ReviewFinding,
    ReviewRequest,
    ReviewReceiptV1,
    ReviewResult,
    ReviewerModel,
    Severity,
    UsageEvent,
    Verdict,
    evaluate,
    extract_author_trailers,
    lineage_digest,
    load_policy,
    severity_rank,
)
from khonliang_reviewer.pricing import ModelPricing, estimate_api_cost
from khonliang_reviewer.provider import ReviewProvider


__all__ = [
    "ArtifactRef",
    "AuthorTrailer",
    "Decision",
    "Disposition",
    "ErrorCategory",
    "EXAMPLE_POLICY",
    "IndependencePolicy",
    "ModelLineage",
    "ModelPricing",
    "ReviewCoverage",
    "ReviewFinding",
    "ReviewProvider",
    "ReviewReceiptV1",
    "ReviewRequest",
    "ReviewResult",
    "ReviewerModel",
    "SEVERITY_ORDER",
    "Severity",
    "UsageEvent",
    "Verdict",
    "estimate_api_cost",
    "evaluate",
    "extract_author_trailers",
    "lineage_digest",
    "load_policy",
    "severity_rank",
]
