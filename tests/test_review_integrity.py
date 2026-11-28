"""Wire compatibility and fail-closed review evidence tests."""

from dataclasses import FrozenInstanceError, asdict, replace
import hashlib
import json

import pytest

from khonliang_reviewer import (
    EXAMPLE_POLICY,
    AuthorTrailer,
    Decision,
    ModelLineage,
    ReviewCoverage,
    ReviewerModel,
    ReviewReceiptV1,
    evaluate,
    extract_author_trailers,
    lineage_digest,
    load_policy,
)


KEY = "Khonliang-Author-v1"
CLAUDE = "anthropic/claude-opus-5-5"
QWEN = "ollama/qwen2.5-coder:14b"
COPILOT_CLAUDE = "github-copilot/claude-opus-5-5"
CLAUDE_AUTHOR = AuthorTrailer("model", "omp/19.2.1", CLAUDE)
QWEN_AUTHOR = AuthorTrailer("model", "omp/19.2.1", QWEN)
HUMAN = AuthorTrailer("human", "khonliang-developer/1.0")
UNKNOWN = AuthorTrailer("unknown", "claude-code/2.2")


@pytest.mark.parametrize(("entry", "value"), [
    (CLAUDE_AUTHOR, f"kind=model; model={CLAUDE}; client=omp/19.2.1"),
    (QWEN_AUTHOR, f"kind=model; model={QWEN}; client=omp/19.2.1"),
    (HUMAN, "kind=human; client=khonliang-developer/1.0"),
    (UNKNOWN, "kind=unknown; client=claude-code/2.2"),
])
def test_author_trailer_wire(entry, value):
    line = f"{KEY}: {value}"
    assert entry.format() == line
    assert AuthorTrailer.parse(line) == entry


@pytest.mark.parametrize("value", [
    "kind=bot; client=omp/1",                           # unknown kind
    "kind=model; client=omp/1",                         # missing model
    "kind=model; model=foo/bar",                        # missing client
    "kind=human",                                       # missing client
    "client=omp/1",                                     # missing kind
    "kind=human; model=foo/bar; client=omp/1",           # unexpected model
    "kind=unknown; model=foo/bar; client=omp/1",
    "kind=model; client=omp/1; model=foo/bar",           # incorrect field order
    "client=omp/1; kind=human",
    "kind=human; client=omp/1; extra=x",                 # extra key
    "kind=human; client=omp/1; client=omp/2",            # duplicate key
    "kind=human; client=omp=1",                          # delimiters in values
    "kind=human; client=omp/1\n",
    "kind=human;client=omp/1",                           # wrong separators
    "kind=human ; client=omp/1",
    "Kind=human; client=omp/1",                          # wrong key casing
    "kind=human; client=omp",                            # malformed client
    "kind=human; client=omp/",
    "kind=human; client=omp/1/2",
    "kind=human; client=omp/1 ",
    "kind=model; model=foo; client=omp/1",               # malformed model
    "kind=model; model=foo/; client=omp/1",
    "kind=model; model=foo/\x00; client=omp/1",
])
def test_malformed_author_value(value):
    with pytest.raises(ValueError):
        AuthorTrailer.parse(f"{KEY}: {value}")


@pytest.mark.parametrize("key", ["Other-Key", "Khonliang-Author-v2", "khonliang-author-v1"])
def test_noncanonical_author_key(key):
    with pytest.raises(ValueError):
        AuthorTrailer.parse(f"{key}: kind=human; client=omp/1")


def test_extract_git_trailer_paragraph_only():
    message = (
        f"{HUMAN.format()}\nThis is the title paragraph.\n\n"
        f"{UNKNOWN.format()}\n\n"
        "Some context.\n\n"
        f"{CLAUDE_AUTHOR.format()}\nCo-authored-by: Someone <a@b.co>\n"
        f"\tcontinuation of co-author\n{QWEN_AUTHOR.format()}\n\n# trailing comment\n"
    )
    expected = (CLAUDE_AUTHOR, QWEN_AUTHOR)
    assert extract_author_trailers(message) == expected
    assert extract_author_trailers(message.replace("\n", "\r\n")) == expected
    assert extract_author_trailers(HUMAN.format()) == ()
    assert extract_author_trailers(f"Title\n\n{HUMAN.format()}\n\nMore prose.") == ()
    assert extract_author_trailers(f"Title\n\n{HUMAN.format()}\n\n---\n\n{UNKNOWN.format()}") == (UNKNOWN,)
    assert extract_author_trailers("") == ()


def test_git_trailer_heuristic():
    prefix = "Title\n\n"
    assert extract_author_trailers(prefix + "A\nB\nC\n" + HUMAN.format()) == (HUMAN,)
    assert extract_author_trailers(prefix + "A\nB\nC\nD\n" + HUMAN.format()) == ()


@pytest.mark.parametrize("bad_line", [
    f"{KEY}: kind=camel; client=omp/1",
    f"{KEY}: kind=human; client=omp/1\n\tfolded value",
    f"{KEY} kind=human; client=omp/1",
    f"{KEY.lower()}: kind=human; client=omp/1",
    "Khonliang-Author-v2: kind=human; client=omp/1",
])
def test_bad_author_trailer_invalidates_entire_commit(bad_line):
    message = f"Title\n\n{CLAUDE_AUTHOR.format()}\n{bad_line}"
    with pytest.raises(ValueError):
        extract_author_trailers(message)


def test_lineage_digest_canonical_and_order_independent():
    expected = hashlib.sha256((
        '{"a":["Khonliang-Author-v1: kind=human; client=khonliang-developer/1.0",'
        '"Khonliang-Author-v1: kind=model; model=anthropic/claude-opus-5-5; client=omp/19.2.1"],'
        '"b":[],"c":["Khonliang-Author-v1: kind=unknown; client=claude-code/2.2"]}'
    ).encode("ascii")).hexdigest()
    first = {"c": [UNKNOWN], "b": [], "a": [CLAUDE_AUTHOR, HUMAN, CLAUDE_AUTHOR]}
    assert lineage_digest(first) == expected
    assert lineage_digest({"a": [HUMAN, CLAUDE_AUTHOR], "b": [], "c": [UNKNOWN]}) == expected
    assert lineage_digest({"a": [HUMAN, CLAUDE_AUTHOR], "c": [UNKNOWN]}) != expected
    assert lineage_digest({"a": [UNKNOWN], "b": [], "c": [HUMAN, CLAUDE_AUTHOR]}) != expected


@pytest.fixture
def receipt():
    return ReviewReceiptV1(
        version=1, request_id="review-3", repo_id=351, pr_number=7,
        head_sha="a" * 40, base_sha="b" * 40, merge_base_sha="c" * 40,
        author_lineage_digest=lineage_digest({"a" * 40: [CLAUDE_AUTHOR]}),
        policy_id=EXAMPLE_POLICY.policy_id,
        reviewer_models=(ReviewerModel(QWEN, "alibaba", "qwen", ("diff", "spec:FR-3")),),
        disposition="approved", coverage=ReviewCoverage(True, False, 2, 2, ()),
        reviewed_at="2026-11-27T13:05:48Z",
    )


def test_receipt_block_round_trip_and_frozen_fields(receipt):
    block = receipt.to_block()
    marker, payload, close = block.splitlines()
    assert marker == "<!-- khonliang-review-receipt v1"
    assert payload == json.dumps(asdict(receipt), sort_keys=True, separators=(",", ":"))
    assert close == "-->"
    restored = ReviewReceiptV1.from_block(f"Human prose before.\n\n{block}\n\nMore prose.")
    assert restored == receipt
    assert ReviewReceiptV1.from_block(block.replace("\n", "\r\n")) == receipt
    with pytest.raises(FrozenInstanceError):
        restored.coverage.complete = False


def test_receipt_payload_cannot_inject_another_comment(receipt):
    injected = replace(receipt, request_id="-->\n<!-- khonliang-review-receipt v2\n{}\n-->")
    block = injected.to_block()
    assert block.count("<!--") == block.count("-->") == 1
    assert ReviewReceiptV1.from_block(block) == injected


def test_review_evidence_defensively_freezes_collections(receipt):
    units = ["diff"]
    reasons = ["diff_truncated"]
    models = [ReviewerModel(QWEN, "alibaba", "qwen", units)]
    incomplete = replace(receipt, reviewer_models=models, disposition="incomplete",
                         coverage=ReviewCoverage(False, True, 1, 0, reasons))
    units.append("other")
    reasons.clear()
    models.clear()
    assert incomplete.reviewer_models[0].units == ("diff",)
    assert incomplete.coverage.reasons == ("diff_truncated",)
    assert ReviewReceiptV1.from_block(incomplete.to_block()) == incomplete


@pytest.mark.parametrize("edit", [
    lambda block: "no block",
    lambda block: f"{block}\n{block}",
    lambda block: f"{block}\n<!-- khonliang-review-receipt v2 malformed",
    lambda block: block.replace("receipt v1", "receipt v2"),
    lambda block: block.removesuffix("-->"),
    lambda block: block.replace('"version":1', '"version":2'),
    lambda block: block.replace('"version":1', '"version":true'),
    lambda block: block.replace('"version":1', '"version":1.0'),
    lambda block: block.replace('"version":1', '"version":NaN'),
    lambda block: block.replace('"version":1', '"version":'),
    lambda block: block.replace('"version":1', '"version":1,"version":1'),
    lambda block: block.replace('"version":1', '"version":1,"unexpected":1'),
    lambda block: block.replace(',"version":1', ''),
    lambda block: block.replace('"vendor":"alibaba"', '"vendor":"alibaba","unknown":true'),
    lambda block: block.replace('"vendor":"alibaba"', '"vendor":"alibaba","vendor":"openai"'),
    lambda block: block.replace('"truncated":false', '"truncated":false,"credit":true'),
    lambda block: block.replace('"complete":true', '"complete":1'),
    lambda block: block.replace('"truncated":false', '"truncated":true'),
    lambda block: block.replace('"expected_units":2', '"expected_units":1'),
    lambda block: block.replace('"completed_units":2', '"completed_units":1'),
    lambda block: block.replace('"reasons":[]', '"reasons":["not a reason code"]'),
    lambda block: block.replace('"approved"', '"posted"'),
    lambda block: block.replace('"pr_number":7', '"pr_number":0'),
    lambda block: block.replace('"repo_id":351', '"repo_id":"owner/repo"'),
    lambda block: block.replace('a' * 40, 'a' * 39),
    lambda block: block.replace('b' * 40, 'b' * 64),
    lambda block: block.replace('"request_id":"review-3"', '"request_id":""'),
    lambda block: block.replace('13:05:48Z', '13:05:48+10:00'),
    lambda block: block.replace('2026-11-27', '2026-11-31'),
])
def test_receipt_rejects_forgery_and_malformed_data(receipt, edit):
    with pytest.raises(ValueError):
        ReviewReceiptV1.from_block(edit(receipt.to_block()))


def test_no_approval_without_complete_coverage_and_reviewer(receipt):
    with pytest.raises(ValueError):
        replace(receipt, coverage=ReviewCoverage(False, True, 2, 1, ("diff_truncated",)))
    with pytest.raises(ValueError):
        replace(receipt, reviewer_models=())


@pytest.mark.parametrize(("authors", "reviewers", "expected"), [
    ([CLAUDE_AUTHOR], [QWEN], Decision(True, [])),
    ([CLAUDE_AUTHOR], [COPILOT_CLAUDE], Decision(False, ["same_vendor"])),
    ([UNKNOWN], [QWEN], Decision(False, ["unknown_author_model"])),
    ([CLAUDE_AUTHOR, UNKNOWN], [QWEN], Decision(False, ["unknown_author_model"])),
    ([CLAUDE_AUTHOR, QWEN_AUTHOR], [COPILOT_CLAUDE], Decision(False, ["same_vendor"])),
    ([CLAUDE_AUTHOR], [QWEN, COPILOT_CLAUDE], Decision(False, ["same_vendor"])),
    ([CLAUDE_AUTHOR], [QWEN, "other/unknown"], Decision(False, ["unknown_reviewer_model"])),
    ([AuthorTrailer("model", "omp/19.2.1", "other/unmapped")], [QWEN],
     Decision(False, ["unknown_author_model"])),
    ([], [QWEN], Decision(False, ["need_lineage"])),
    ([CLAUDE_AUTHOR], [], Decision(False, ["unknown_reviewer_model"])),
    ([HUMAN], [QWEN], Decision(True, ["human_only"])),
    ([HUMAN], [], Decision(False, ["unknown_reviewer_model", "human_only"])),
])
def test_independence(authors, reviewers, expected):
    assert evaluate(iter(authors), iter(reviewers), EXAMPLE_POLICY) == expected


def test_receipt_lineage_claim_does_not_override_policy(receipt):
    claimed = replace(receipt, reviewer_models=(ReviewerModel(
        COPILOT_CLAUDE, "alibaba", "qwen", ("diff", "spec:FR-3"),
    ),))
    parsed = ReviewReceiptV1.from_block(claimed.to_block())
    assert parsed.reviewer_models[0].vendor == "alibaba"
    selectors = (model.model_id for model in parsed.reviewer_models)
    assert evaluate([CLAUDE_AUTHOR], selectors, EXAMPLE_POLICY) == Decision(False, ["same_vendor"])


@pytest.mark.parametrize(("mode", "distinct_vendor_only", "distinct_family_only", "same"), [
    ("different_vendor", [], ["same_vendor"], ["same_vendor"]),
    ("different_vendor_and_family", ["same_family"], ["same_vendor"], ["same_vendor", "same_family"]),
    ("different_family", ["same_family"], [], ["same_family"]),
])
def test_independence_modes(mode, distinct_vendor_only, distinct_family_only, same):
    policy = load_policy({"policy_id": "test-v1", "mode": mode, "aliases": {
        "x/a": {"vendor": "x", "family": "a"},
        "x/b": {"vendor": "x", "family": "b"},
        "y/a": {"vendor": "y", "family": "a"},
    }})
    author = AuthorTrailer("model", "omp/1", "x/a")
    for selector, reasons in (("y/a", distinct_vendor_only), ("x/b", distinct_family_only), ("x/a", same)):
        assert evaluate([author], [selector], policy) == Decision(not reasons, reasons)


@pytest.mark.parametrize(("selector", "vendor", "family"), [
    (CLAUDE, "anthropic", "claude"),
    ("openai-codex/gpt-6", "openai", "gpt"),
    ("openai/gpt-6", "openai", "gpt"),
    ("github-copilot/gemini-3", "google", "gemini"),
    (COPILOT_CLAUDE, "anthropic", "claude"),
    ("github-copilot/gpt-6", "openai", "gpt"),
    (QWEN, "alibaba", "qwen"),
    ("ollama/gemma3", "google", "gemma"),
    ("ollama/llama3", "meta", "llama"),
    ("ollama/deepseek-r1", "deepseek", "deepseek"),
])
def test_example_policy_aliases(selector, vendor, family):
    assert EXAMPLE_POLICY.resolve(selector) == ModelLineage(vendor, family)


def test_policy_alias_precedence_and_ambiguity():
    data = {"policy_id": "overlap", "aliases": {
        "ollama/*": {"vendor": "meta", "family": "llama"},
        "ollama/qwen*": {"vendor": "alibaba", "family": "qwen"},
        "ollama/q*": {"vendor": "alibaba", "family": "qwen"},
        QWEN: {"vendor": "alibaba", "family": "qwen"},
    }}
    policy = load_policy(data)
    data["aliases"].clear()
    assert policy.mode == "different_vendor"
    assert policy.resolve(QWEN) == ModelLineage("alibaba", "qwen")
    assert policy.resolve("ollama/qwen3") is None
    assert policy.resolve("ollama/llama3") == ModelLineage("meta", "llama")
    assert policy.resolve("other/llama3") is None


@pytest.mark.parametrize("data", [
    "policy.yml", {}, {"policy_id": "x"}, {"policy_id": "x", "aliases": []},
    {"policy_id": "x", "aliases": {}, "mode": "any"},
    {"policy_id": "x", "aliases": {}, "extra": "something"},
    {"policy_id": "x", "aliases": {"foo/bar": {"vendor": "foo"}}},
    {"policy_id": "x", "aliases": {"foo/bar": {"vendor": "foo", "family": ""}}},
    {"policy_id": "x", "aliases": {"foo/bar": {"vendor": "Foo", "family": "bar"}}},
    {"policy_id": "x", "aliases": {"foo": {"vendor": "foo", "family": "bar"}}},
])
def test_policy_rejects_invalid_data(data):
    with pytest.raises(ValueError):
        load_policy(data)
