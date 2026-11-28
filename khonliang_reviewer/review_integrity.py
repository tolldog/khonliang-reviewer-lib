"""Dependency-free wire contracts for author provenance and review receipts."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from fnmatch import fnmatchcase
from types import MappingProxyType
from typing import Any, Literal


_AUTHOR_KEY = "Khonliang-Author-v1"
_AUTHOR_LINE = re.compile(
    rf"{_AUTHOR_KEY}: kind=(model|human|unknown)(?:; model=([^;=\r\n]+))?; client=([^;=\r\n]+)"
)
_SELECTOR = re.compile(r"[^\s;/=\x00]+/[^\s;=\x00]+")
_CLIENT = re.compile(r"[^\s;/=\x00]+/[^\s;/=\x00]+")
_TRAILER_LINE = re.compile(r"([A-Za-z0-9-]+)[ \t]*:")
_AUTHOR_CANDIDATE = re.compile(r"khonliang-author(?:-[a-z0-9-]+)?(?=[ \t:=]|$)", re.IGNORECASE | re.ASCII)
_GIT_GENERATED = ("Signed-off-by: ", "(cherry picked from commit ")


@dataclass(frozen=True)
class AuthorTrailer:
    """One contributor to the commit, using the client's reported selector."""

    kind: Literal["model", "human", "unknown"]
    client: str
    model: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in ("model", "human", "unknown"):
            raise ValueError("unknown author kind")
        if not isinstance(self.client, str) or not _CLIENT.fullmatch(self.client):
            raise ValueError("author client must be client/version")
        if self.kind == "model":
            if not isinstance(self.model, str) or not _SELECTOR.fullmatch(self.model):
                raise ValueError("author model must be provider/model-id")
        elif self.model is not None:
            raise ValueError("non-model authors cannot have a model")

    def format(self) -> str:
        """Return the canonical full trailer line, without a trailing newline."""
        model_field = f"; model={self.model}" if self.kind == "model" else ""
        return f"{_AUTHOR_KEY}: kind={self.kind}{model_field}; client={self.client}"

    @classmethod
    def parse(cls, line: str) -> AuthorTrailer:
        """Parse a canonical full trailer line; raise ValueError on invalid wire data."""
        match = _AUTHOR_LINE.fullmatch(line)
        if match is None:
            raise ValueError("invalid Khonliang-Author-v1 trailer")
        kind, model, client = match.groups()
        return cls(kind=kind, client=client, model=model)


def extract_author_trailers(message: str) -> tuple[AuthorTrailer, ...]:
    """Read author trailers from the last Git trailer paragraph, not the prose.

    Uses Git's default colon separator and recognized-trailer heuristic in
    no-divider mode (the input is a commit message, not an email patch),
    recognizing this protocol's namespace regardless of local Git config.
    Folded author trailers are invalid on this wire. Empty output means absent;
    ValueError means malformed. Admission callers must record either outcome
    as unknown lineage for that commit, not discard the commit.
    """
    lines = [line.removesuffix("\r") for line in message.split("\n")]
    while lines and (not lines[-1].strip() or lines[-1].startswith("#")):
        lines.pop()
    start = len(lines)
    while start and lines[start - 1].strip():
        start -= 1
    if not any(line.strip() and not line.startswith("#") for line in lines[:start]):
        return ()  # A trailer block cannot be the commit title.

    candidates: list[tuple[str, bool]] = []
    trailers = nontrailers = 0
    recognized = previous_trailer = previous_author = False
    for line in lines[start:]:
        if line.startswith((" ", "\t")) and previous_trailer:
            if previous_author:
                candidates[-1] = (candidates[-1][0], True)
            continue

        author = _AUTHOR_CANDIDATE.match(line) is not None
        trailer = _TRAILER_LINE.match(line) is not None
        generated = line.startswith(_GIT_GENERATED)
        if trailer or generated:
            trailers += 1
            recognized |= author or generated
        elif not line.startswith("#"):
            nontrailers += 1
        if author:
            candidates.append((line, False))
        previous_trailer, previous_author = trailer, author

    if nontrailers and (not recognized or 3 * trailers < nontrailers):
        return ()

    entries = []
    for line, folded in candidates:
        if folded:
            raise ValueError("folded Khonliang-Author-v1 trailer")
        entries.append(AuthorTrailer.parse(line))
    return tuple(entries)


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def lineage_digest(entries_by_commit: Mapping[str, Iterable[AuthorTrailer]]) -> str:
    """Hash canonical JSON mapping each commit to its sorted, unique trailer lines."""
    manifest = {
        commit: sorted({entry.format() for entry in entries})
        for commit, entries in entries_by_commit.items()
    }
    return hashlib.sha256(_canonical_json(manifest).encode("ascii")).hexdigest()


_MODEL_LINEAGE_FIELDS = {"vendor", "family"}
_Mode = Literal["different_vendor", "different_vendor_and_family", "different_family"]
_MODES = ("different_vendor", "different_vendor_and_family", "different_family")


def _require_text(value: object, label: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a nonempty string")


@dataclass(frozen=True)
class ModelLineage:
    vendor: str
    family: str

    def __post_init__(self) -> None:
        _require_text(self.vendor, "vendor")
        _require_text(self.family, "family")
        if any(not re.fullmatch(r"[a-z0-9][a-z0-9_.-]*", part) for part in (self.vendor, self.family)):
            raise ValueError("vendor and family must be lowercase lineage identifiers")


@dataclass(frozen=True)
class IndependencePolicy:
    """Operator-supplied alias resolution; no identity is inferred from a transport."""

    policy_id: str
    aliases: Mapping[str, ModelLineage]
    mode: _Mode = "different_vendor"

    def __post_init__(self) -> None:
        _require_text(self.policy_id, "policy_id")
        if self.mode not in _MODES:
            raise ValueError("unknown independence mode")
        if not isinstance(self.aliases, Mapping):
            raise ValueError("aliases must be a mapping")
        aliases = dict(self.aliases)
        for selector, lineage in aliases.items():
            if not isinstance(selector, str) or not _SELECTOR.fullmatch(selector):
                raise ValueError("alias must be a provider/model selector or glob")
            if not isinstance(lineage, ModelLineage):
                raise ValueError("alias value must be ModelLineage")
        object.__setattr__(self, "aliases", MappingProxyType(aliases))

    def resolve(self, selector: str) -> ModelLineage | None:
        """Use an exact selector first; disagreeing matching globs are unknown."""
        if not isinstance(selector, str) or not _SELECTOR.fullmatch(selector):
            return None
        if selector in self.aliases:
            return self.aliases[selector]
        matches = {
            lineage for pattern, lineage in self.aliases.items()
            if fnmatchcase(selector, pattern)
        }
        return matches.pop() if len(matches) == 1 else None


def load_policy(data: Mapping[str, Any]) -> IndependencePolicy:
    """Load an operator policy from an already-decoded mapping, not a file."""
    if not isinstance(data, Mapping) or not {"policy_id", "aliases"} <= data.keys() <= {
        "policy_id", "mode", "aliases",
    }:
        raise ValueError("invalid independence policy fields")
    raw_aliases = data["aliases"]
    if not isinstance(raw_aliases, Mapping):
        raise ValueError("aliases must be a mapping")
    aliases = {}
    for selector, lineage in raw_aliases.items():
        if not isinstance(lineage, Mapping) or lineage.keys() != _MODEL_LINEAGE_FIELDS:
            raise ValueError("alias must specify exactly vendor and family")
        aliases[selector] = ModelLineage(**lineage)
    return IndependencePolicy(data["policy_id"], aliases, data.get("mode", "different_vendor"))


EXAMPLE_POLICY = load_policy({
    "policy_id": "example-v1",
    "aliases": {
        "anthropic/*": {"vendor": "anthropic", "family": "claude"},
        "openai*/*": {"vendor": "openai", "family": "gpt"},
        "github-copilot/gemini*": {"vendor": "google", "family": "gemini"},
        "github-copilot/claude*": {"vendor": "anthropic", "family": "claude"},
        "github-copilot/gpt*": {"vendor": "openai", "family": "gpt"},
        "ollama/qwen*": {"vendor": "alibaba", "family": "qwen"},
        "ollama/gemma*": {"vendor": "google", "family": "gemma"},
        "ollama/llama*": {"vendor": "meta", "family": "llama"},
        "ollama/deepseek*": {"vendor": "deepseek", "family": "deepseek"},
    },
})


@dataclass(frozen=True)
class Decision:
    independent: bool
    reasons: list[str]


def evaluate(
    author_entries: Iterable[AuthorTrailer],
    reviewer_models: Iterable[str],
    policy: IndependencePolicy,
) -> Decision:
    """Compare every verdict model to every contributing author under policy.

    Pass only selectors from reviewer evidence: receipt vendor/family are
    informational and never used. Human entries must be independently attested
    by the caller; supply unknown entries for missing/untrusted lineage.
    """
    entries = tuple(author_entries)
    unresolved_author = False
    authors: set[ModelLineage] = set()
    for entry in entries:
        if entry.kind == "human":
            continue
        lineage = policy.resolve(entry.model) if entry.model is not None else None
        if lineage is None:
            unresolved_author = True
        else:
            authors.add(lineage)

    selectors = tuple(reviewer_models)
    resolved = {policy.resolve(selector) for selector in selectors}
    reviewers = {lineage for lineage in resolved if lineage is not None}

    reasons = []
    if not entries:
        reasons.append("need_lineage")
    if unresolved_author:
        reasons.append("unknown_author_model")
    if not selectors or None in resolved:
        reasons.append("unknown_reviewer_model")
    if policy.mode != "different_family" and (
        {author.vendor for author in authors} & {reviewer.vendor for reviewer in reviewers}
    ):
        reasons.append("same_vendor")
    if policy.mode != "different_vendor" and (
        {author.family for author in authors} & {reviewer.family for reviewer in reviewers}
    ):
        reasons.append("same_family")
    independent = not reasons
    if entries and not unresolved_author and not authors:
        reasons.append("human_only")
    return Decision(independent, reasons)


_Disposition = Literal["approved", "changes_requested", "incomplete", "errored"]
_DISPOSITIONS = ("approved", "changes_requested", "incomplete", "errored")
_OBJECT_ID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_REASON = re.compile(r"[a-z][a-z0-9_]{0,63}")
_UTC_TIMESTAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|\+00:00)", re.ASCII)
_RECEIPT_MARKER = re.compile(r"<!--\s*khonliang-review-receipt\b")
_RECEIPT_BLOCK = re.compile(r"<!-- khonliang-review-receipt v1\r?\n(.*?)\r?\n-->", re.DOTALL)


def _text_tuple(values: object, label: str) -> tuple[str, ...]:
    if not isinstance(values, (tuple, list)):
        raise ValueError(f"{label} must be an array")
    for value in values:
        _require_text(value, label)
    return tuple(values)


@dataclass(frozen=True)
class ReviewerModel:
    """Verdict-producing model and its review parts; vendor/family are diagnostic."""

    model_id: str
    vendor: str
    family: str
    units: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.model_id, str) or not _SELECTOR.fullmatch(self.model_id):
            raise ValueError("reviewer model_id must be provider/model-id")
        ModelLineage(self.vendor, self.family)
        object.__setattr__(self, "units", _text_tuple(self.units, "reviewer units"))


@dataclass(frozen=True)
class ReviewCoverage:
    complete: bool
    truncated: bool
    expected_units: int
    completed_units: int
    reasons: tuple[str, ...]

    def __post_init__(self) -> None:
        if type(self.complete) is not bool or type(self.truncated) is not bool:
            raise ValueError("coverage flags must be booleans")
        if any(type(count) is not int for count in (self.expected_units, self.completed_units)):
            raise ValueError("coverage counts must be integers")
        if not 0 <= self.completed_units <= self.expected_units:
            raise ValueError("invalid coverage counts")
        if self.complete and (self.truncated or self.completed_units != self.expected_units):
            raise ValueError("complete coverage must be nontruncated and account for every unit")
        reasons = _text_tuple(self.reasons, "coverage reasons")
        if not all(_REASON.fullmatch(reason) for reason in reasons):
            raise ValueError("invalid coverage reason code")
        object.__setattr__(self, "reasons", reasons)


def _require_fields(cls: type, data: Any) -> None:
    if not isinstance(data, dict) or data.keys() != {field.name for field in fields(cls)}:
        raise ValueError(f"invalid {cls.__name__} fields")


def _json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate receipt JSON field: {key}")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"invalid receipt JSON constant: {value}")


@dataclass(frozen=True)
class ReviewReceiptV1:
    """A review's claimed evidence, not proof of the GitHub review's issuer."""

    version: Literal[1]
    request_id: str
    repo_id: int
    pr_number: int
    head_sha: str
    base_sha: str
    merge_base_sha: str
    author_lineage_digest: str
    policy_id: str
    reviewer_models: tuple[ReviewerModel, ...]
    disposition: _Disposition
    coverage: ReviewCoverage
    reviewed_at: str

    def __post_init__(self) -> None:
        if type(self.version) is not int or self.version != 1:
            raise ValueError("unsupported review receipt version")
        _require_text(self.request_id, "request_id")
        _require_text(self.policy_id, "policy_id")
        for name in ("repo_id", "pr_number"):
            value = getattr(self, name)
            if type(value) is not int or value <= 0:
                raise ValueError(f"{name} must be a positive integer")
        for name in ("head_sha", "base_sha", "merge_base_sha"):
            value = getattr(self, name)
            if not isinstance(value, str) or not _OBJECT_ID.fullmatch(value):
                raise ValueError(f"{name} must be a full Git object ID")
        if len({len(self.head_sha), len(self.base_sha), len(self.merge_base_sha)}) != 1:
            raise ValueError("Git object IDs must use the same hash format")
        if not isinstance(self.author_lineage_digest, str) or not _DIGEST.fullmatch(self.author_lineage_digest):
            raise ValueError("author_lineage_digest must be a SHA-256 hex digest")
        if self.disposition not in _DISPOSITIONS:
            raise ValueError("invalid review receipt disposition")
        if not isinstance(self.reviewer_models, (tuple, list)) or not all(
            isinstance(model, ReviewerModel) for model in self.reviewer_models
        ):
            raise ValueError("reviewer_models must be an array of ReviewerModel")
        object.__setattr__(self, "reviewer_models", tuple(self.reviewer_models))
        if not isinstance(self.coverage, ReviewCoverage):
            raise ValueError("coverage must be ReviewCoverage")
        if self.disposition == "approved" and (not self.coverage.complete or not self.reviewer_models):
            raise ValueError("approval requires complete coverage and a verdict model")
        if not isinstance(self.reviewed_at, str) or not _UTC_TIMESTAMP.fullmatch(self.reviewed_at):
            raise ValueError("reviewed_at must be an RFC 3339 UTC timestamp")
        datetime.fromisoformat(self.reviewed_at)

    def to_block(self) -> str:
        """Emit one HTML-comment block; JSON strings cannot inject comment delimiters."""
        payload = _canonical_json(asdict(self)).replace("<", r"\u003c").replace(">", r"\u003e")
        return f"<!-- khonliang-review-receipt v1\n{payload}\n-->"

    @classmethod
    def from_block(cls, body: str) -> ReviewReceiptV1:
        """Parse one receipt in a review body, rejecting malformed or multiple markers."""
        markers = list(_RECEIPT_MARKER.finditer(body))
        if len(markers) != 1:
            raise ValueError("expected exactly one review receipt marker")
        block = _RECEIPT_BLOCK.match(body, markers[0].start())
        if block is None or "<!--" in block[1] or "-->" in block[1] or "--!>" in block[1]:
            raise ValueError("malformed or unsupported review receipt block")
        try:
            data = json.loads(block[1], object_pairs_hook=_json_object, parse_constant=_reject_json_constant)
        except RecursionError as exc:
            raise ValueError("review receipt JSON is nested too deeply") from exc
        _require_fields(cls, data)
        models = data["reviewer_models"]
        if not isinstance(models, list):
            raise ValueError("reviewer_models must be an array")
        for model in models:
            _require_fields(ReviewerModel, model)
        _require_fields(ReviewCoverage, data["coverage"])
        data["reviewer_models"] = tuple(ReviewerModel(**model) for model in models)
        data["coverage"] = ReviewCoverage(**data["coverage"])
        return cls(**data)
