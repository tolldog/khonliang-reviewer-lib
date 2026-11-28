# khonliang-reviewer-lib

Reusable review primitives for the khonliang reviewer agents.

This library contains the shared contracts and helpers used by review-focused
agents (starting with `khonliang-reviewer`) and by any other agent that wants
to produce structured review output — code, specs, FRs, docs, or external
content — without taking a dependency on a specific provider or storage
backend.

## What Belongs Here

- `ReviewRequest`, `ReviewFinding`, `ReviewResult` — generic review contracts,
  content-agnostic.
- `ReviewProvider` — abstract interface every backend (Ollama, Claude-via-CLI,
  future GPT/Gemini) implements.
- `UsageEvent` + `ModelPricing` — token-accounting records and per-model
  pricing entries.
- `ErrorCategory` — canonical error classifications so callers can branch
  on error type without parsing free-form `error` strings. Used on both
  `ReviewResult.error_category` and `UsageEvent.error_category`.
- `estimate_api_cost` — pricing math so subscription-backed calls can be
  compared against pay-per-token API spend.
- `ArtifactRef` — opaque pointer to bus artifacts so large inputs (diffs,
  profiles, instructions) can be passed by reference instead of inline.
- `AuthorTrailer`, `ReviewReceiptV1`, and `IndependencePolicy` — the shared
  provenance wire format, review evidence format, and policy evaluation.

## What Does Not Belong Here

- Concrete provider implementations (Ollama HTTP client, Claude CLI subprocess,
  etc.). Those live in `khonliang-reviewer`.
- Bus registration, skill wiring, or agent lifecycle. Those live in
  `khonliang-reviewer` and use `khonliang-bus-lib`.
- GitHub review posting, SQLite usage storage, repo-profile fetch. Those live
  in `khonliang-reviewer`.
- Rule-table policy for picking `(backend, model)` from `(kind, profile, size)`.
  Policy primitives may end up here later once patterns stabilize; initial
  implementation keeps policy in the reviewer app.

## Kind-Extensibility

`ReviewRequest.kind` carries a free-form string (`"pr_diff"` initially). New
kinds — `"spec"`, `"fr"`, `"pr_description"`, `"doc"` — slot in without any
change to this library. Kind-specific prompt templates and rule-table rows
live in the agent that handles them.

## Typical Consumer

```python
from khonliang_reviewer import (
    ReviewProvider,
    ReviewRequest,
    ReviewResult,
    ReviewFinding,
    UsageEvent,
    ModelPricing,
    estimate_api_cost,
)


class OllamaProvider(ReviewProvider):
    name = "ollama"

    async def review(self, request: ReviewRequest) -> ReviewResult:
        # ...call the Ollama endpoint, build findings, compute usage
        ...
```

## Review integrity

`AuthorTrailer(kind, client, model=None).format()` emits one
`Khonliang-Author-v1` line for a contributing author. Put the deduplicated
lines in the commit message's final Git trailer block. For `kind="model"`,
use the client's reported `provider/model-id`, without thinking-effort
metadata; preserve actual model tags such as `ollama/qwen2.5-coder:14b`.
For `human` or `unknown`, omit the `model` field. `AuthorTrailer.parse()`
reads a full line; `extract_author_trailers()` reads a commit message.
An empty extraction or a `ValueError` must count as unknown lineage for
that commit. An explicit `human` trailer needs external attestation.
`lineage_digest()` binds each commit ID to its sorted, deduplicated author
trailer lines by hashing the canonical JSON map with SHA-256.

`ReviewReceiptV1.to_block()` emits canonical JSON inside an HTML comment
for a submitted GitHub review body. `ReviewReceiptV1.from_block()` requires
exactly one well-formed v1 receipt. It does not verify the GitHub reviewer,
review state, or revision; callers must verify them before granting credit.
`ReviewerModel` identifies a verdict model and the units it reviewed.
`ReviewCoverage` describes the expected and completed unit counts,
completeness, truncation, and reason codes.

`load_policy()` accepts a decoded mapping, so the operator can choose the
configuration format. For example:

```python
from khonliang_reviewer import AuthorTrailer, evaluate, load_policy

policy = load_policy({
    "policy_id": "independence-v1",
    "aliases": {
        "anthropic/*": {"vendor": "anthropic", "family": "claude"},
        "ollama/qwen*": {"vendor": "alibaba", "family": "qwen"},
    },
})
authors = [AuthorTrailer("model", "omp/19.2.1", "anthropic/claude-opus-5-5")]
decision = evaluate(authors, ["ollama/qwen2.5-coder:14b"], policy)
```

`EXAMPLE_POLICY` contains more aliases. An exact alias takes priority over
globs; conflicting matching globs are treated as unknown. Use lowercase
vendor and family identifiers. By default `evaluate()` requires every
verdict model to have a different vendor from every author model; the
explicit alternative modes are `different_vendor_and_family` and
`different_family`. Pass the reviewer selectors (`model.model_id`), not
vendor or family claims from a receipt. Only the operator's aliases supply
lineage. The `Decision.reasons` codes explain the result; `human_only` is
informational and does not waive the need for a known model reviewer.

## Validation

```sh
.venv/bin/python -m pytest -q
.venv/bin/python -m compileall khonliang_reviewer
```
