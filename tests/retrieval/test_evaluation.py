import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from helix_mcp_knowledge.errors import ConfigurationError
from helix_mcp_knowledge.evaluation import (
    EvaluationCase,
    _expected_rank,
    _ndcg_at_k,
    _recall_at_k,
    evaluate_retrieval,
    load_evaluation_cases,
    load_evaluation_dataset,
    render_evaluation_markdown,
)
from helix_mcp_knowledge.models.search import SearchRequest
from helix_mcp_knowledge.retrieval.search_engine import SemanticExecution


class FakeEngine:
    def __init__(
        self,
        *,
        reranker_available: bool = True,
        empty_queries: set[str] | None = None,
    ) -> None:
        self.reranker = object() if reranker_available else None
        self.reranker_available = reranker_available
        self.empty_queries = empty_queries or set()
        self.calls: list[str] = []
        self.config = SimpleNamespace(
            retrieval=SimpleNamespace(
                semantic=SimpleNamespace(enabled=True),
                reranker=SimpleNamespace(enabled=False),
            )
        )

    def search_with_diagnostics(self, request, *, semantic_enabled, reranker_enabled):
        execution = (
            SemanticExecution("executed", 1, 1)
            if semantic_enabled
            else SemanticExecution("disabled")
        )
        mode = "reranked" if reranker_enabled else "baseline" if semantic_enabled else "lexical"
        self.calls.append(mode)
        if request.query in self.empty_queries:
            return SimpleNamespace(results=[]), SemanticExecution(
                "executed_empty" if semantic_enabled else "disabled"
            )
        expected = SimpleNamespace(
            document_id="doc-expected",
            title="Expected",
            heading_path=[],
            text="normalization and reconciliation",
            match=SimpleNamespace(reranked=reranker_enabled),
        )
        unrelated = SimpleNamespace(
            document_id="doc-other",
            title="Other",
            heading_path=[],
            text="unrelated",
            match=SimpleNamespace(reranked=reranker_enabled),
        )
        reranker_applied = reranker_enabled and self.reranker_available
        expected.match.reranked = reranker_applied
        unrelated.match.reranked = reranker_applied
        if reranker_applied:
            results = [unrelated, expected]
        elif semantic_enabled:
            results = [expected, unrelated]
        else:
            results = [unrelated]
        return SimpleNamespace(results=results), execution


def test_evaluation_compares_lexical_and_hybrid_rankings(tmp_path: Path) -> None:
    dataset = tmp_path / "evaluation.json"
    dataset.write_text(
        json.dumps(
            [
                {
                    "name": "conceptual wording",
                    "query": "data consistency jobs",
                    "product": "cmdb",
                    "version": "26.1",
                    "expected_terms": ["normalization", "reconciliation"],
                }
            ]
        ),
        encoding="utf-8",
    )

    timings = iter([0.0, 0.001, 1.0, 1.002, 2.0, 2.004])
    result = evaluate_retrieval(
        FakeEngine(),
        load_evaluation_cases(dataset, top_k=5),
        timer=lambda: next(timings),
    )

    summary = result["summary"]
    assert {
        key: summary[key]
        for key in ("total", "lexical_hits", "hybrid_hits", "improved", "lexical_mrr", "hybrid_mrr")
    } == {
        "total": 1,
        "lexical_hits": 0,
        "hybrid_hits": 1,
        "improved": 1,
        "lexical_mrr": 0.0,
        "hybrid_mrr": 1.0,
    }
    assert summary["reranker"] == {
        "semantic_enabled": True,
        "backend_present": True,
        "status": "evaluated",
        "comparison_valid": True,
        "guidance": None,
        "applicable_cases": 1,
        "applied_cases": 1,
        "scored_results": 2,
        "returned_results": 2,
        "baseline_hits": 1,
        "reranked_hits": 1,
        "improved": 0,
        "regressed": 1,
        "baseline_mrr": 1.0,
        "reranked_mrr": 0.5,
        "baseline_recall_at_k": 1.0,
        "reranked_recall_at_k": 1.0,
        "baseline_ndcg_at_k": 1.0,
        "reranked_ndcg_at_k": 0.6309,
    }
    assert result["cases"][0]["latency_ms"] == {
        "lexical": 1.0,
        "baseline": 2.0,
        "reranked": 4.0,
    }
    assert summary["latency_ms"] == {
        "lexical": {"p50": 1.0, "p95": 1.0},
        "baseline": {"p50": 2.0, "p95": 2.0},
        "reranked": {"p50": 4.0, "p95": 4.0},
    }
    assert result["cases"][0]["measurement_order"] == [
        "lexical",
        "baseline",
        "reranked",
    ]
    assert summary["measurement"] == {
        "warmup": True,
        "warmup_searches": 3,
        "order_strategy": "rotating",
        "modes": ["lexical", "baseline", "reranked"],
    }


def test_evaluation_can_compare_reranker_with_semantic_disabled(tmp_path: Path) -> None:
    dataset = tmp_path / "evaluation.json"
    dataset.write_text(
        json.dumps(
            [
                {
                    "query": "data consistency jobs",
                    "expected_document_ids": ["doc-expected"],
                }
            ]
        ),
        encoding="utf-8",
    )
    engine = FakeEngine()
    engine.config.retrieval.semantic.enabled = False

    result = evaluate_retrieval(engine, load_evaluation_cases(dataset, top_k=5))

    assert result["summary"]["reranker"]["semantic_enabled"] is False
    assert engine.config.retrieval.semantic.enabled is False
    assert engine.config.retrieval.reranker.enabled is False


def test_evaluation_exposes_when_no_reranker_was_actually_applied(tmp_path: Path) -> None:
    dataset = tmp_path / "evaluation.json"
    dataset.write_text(
        json.dumps([{"query": "data consistency", "expected_terms": ["normalization"]}]),
        encoding="utf-8",
    )

    engine = FakeEngine(reranker_available=False)
    result = evaluate_retrieval(engine, load_evaluation_cases(dataset, top_k=5))

    reranker = result["summary"]["reranker"]
    assert reranker["backend_present"] is False
    assert reranker["status"] == "skipped_backend_unavailable"
    assert reranker["comparison_valid"] is False
    assert "Enable and install" in reranker["guidance"]
    assert reranker["applicable_cases"] == 0
    assert reranker["applied_cases"] == 0
    assert reranker["scored_results"] == 0
    assert reranker["reranked_hits"] is None
    assert reranker["reranked_mrr"] is None
    assert reranker["reranked_recall_at_k"] is None
    assert reranker["reranked_ndcg_at_k"] is None
    assert result["cases"][0]["reranker_applied"] is False
    assert result["cases"][0]["reranked_rank"] is None
    assert result["cases"][0]["reranked_recall_at_k"] is None
    assert result["cases"][0]["reranked_ndcg_at_k"] is None
    assert result["cases"][0]["latency_ms"]["reranked"] is None
    assert result["summary"]["latency_ms"]["reranked"] == {"p50": None, "p95": None}
    assert result["summary"]["measurement"]["modes"] == ["lexical", "baseline"]
    assert "reranked" not in engine.calls


def test_evaluation_invalidates_comparison_when_configured_backend_never_applies(
    tmp_path: Path,
) -> None:
    dataset = tmp_path / "evaluation.json"
    dataset.write_text(
        json.dumps([{"query": "data consistency", "expected_terms": ["normalization"]}]),
        encoding="utf-8",
    )
    engine = FakeEngine()
    # Preserve a configured backend object while simulating a cold or failed service.
    engine.reranker_available = False

    result = evaluate_retrieval(engine, load_evaluation_cases(dataset, top_k=5))

    reranker = result["summary"]["reranker"]
    assert reranker["backend_present"] is True
    assert reranker["status"] == "backend_not_applied"
    assert reranker["comparison_valid"] is False
    assert reranker["applicable_cases"] == 1
    assert reranker["applied_cases"] == 0
    assert reranker["reranked_hits"] is None
    assert reranker["improved"] is None
    assert reranker["regressed"] is None
    assert result["cases"][0]["reranker_comparison_valid"] is False
    assert result["cases"][0]["reranked_rank"] is None
    assert result["cases"][0]["reranked_recall_at_k"] is None
    assert result["cases"][0]["reranked_ndcg_at_k"] is None


def test_evaluation_counts_empty_cases_as_zero_in_valid_reranker_metrics(
    tmp_path: Path,
) -> None:
    dataset = tmp_path / "evaluation.json"
    dataset.write_text(
        json.dumps(
            [
                {"query": "no matching documents", "expected_terms": ["missing"]},
                {"query": "data consistency", "expected_terms": ["normalization"]},
            ]
        ),
        encoding="utf-8",
    )

    result = evaluate_retrieval(
        FakeEngine(empty_queries={"no matching documents"}),
        load_evaluation_cases(dataset, top_k=5),
    )

    reranker = result["summary"]["reranker"]
    assert reranker["comparison_valid"] is True
    assert reranker["applicable_cases"] == 1
    assert reranker["applied_cases"] == 1
    assert reranker["reranked_recall_at_k"] == 0.5
    assert reranker["reranked_ndcg_at_k"] == 0.3155
    assert result["cases"][0]["reranker_comparison_valid"] is False
    assert result["cases"][0]["reranked_recall_at_k"] == 0.0
    assert result["cases"][0]["reranked_ndcg_at_k"] == 0.0


def test_evaluation_reports_missing_dataset_without_raw_os_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="could not read evaluation dataset"):
        load_evaluation_cases(tmp_path / "missing.json", top_k=5)


def test_evaluation_reports_invalid_json(tmp_path: Path) -> None:
    dataset = tmp_path / "invalid.json"
    dataset.write_text("not-json", encoding="utf-8")

    with pytest.raises(ConfigurationError, match="not valid JSON"):
        load_evaluation_cases(dataset, top_k=5)


def test_evaluation_rejects_ambiguous_expected_evidence(tmp_path: Path) -> None:
    dataset = tmp_path / "ambiguous.json"
    dataset.write_text(
        json.dumps(
            [
                {
                    "query": "reconciliation",
                    "expected_document_ids": ["doc-expected"],
                    "expected_terms": ["normalization"],
                }
            ]
        ),
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match="or expected_terms, not both"):
        load_evaluation_cases(dataset, top_k=5)


def test_evaluation_normalizes_and_deduplicates_expected_terms(tmp_path: Path) -> None:
    dataset = tmp_path / "normalized.json"
    dataset.write_text(
        json.dumps(
            [
                {
                    "query": "reconciliation",
                    "expected_terms": [" Normalization ", "normalization", "RECONCILIATION"],
                }
            ]
        ),
        encoding="utf-8",
    )

    cases = load_evaluation_cases(dataset, top_k=5)

    assert cases[0].expected_terms == ["normalization", "reconciliation"]


@pytest.mark.parametrize("value", ["", "   ", "\t\n"])
def test_evaluation_rejects_empty_expected_term_values(tmp_path: Path, value: str) -> None:
    dataset = tmp_path / "empty-term.json"
    dataset.write_text(
        json.dumps([{"query": "reconciliation", "expected_terms": [value]}]),
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match="empty expected_terms"):
        load_evaluation_cases(dataset, top_k=5)


def test_evaluation_rejects_empty_expected_document_id(tmp_path: Path) -> None:
    dataset = tmp_path / "empty-document-id.json"
    dataset.write_text(
        json.dumps([{"query": "reconciliation", "expected_document_ids": ["  "]}]),
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match="empty expected_document_ids"):
        load_evaluation_cases(dataset, top_k=5)


def test_evaluation_rotates_timed_mode_order_after_warmup(tmp_path: Path) -> None:
    dataset = tmp_path / "rotating.json"
    dataset.write_text(
        json.dumps(
            [
                {
                    "name": f"case-{index}",
                    "query": "consistency",
                    "expected_terms": ["normalization"],
                }
                for index in range(3)
            ]
        ),
        encoding="utf-8",
    )
    engine = FakeEngine()

    report = evaluate_retrieval(engine, load_evaluation_cases(dataset, top_k=5))

    assert engine.calls == [
        "lexical",
        "baseline",
        "reranked",
        "lexical",
        "baseline",
        "reranked",
        "baseline",
        "reranked",
        "lexical",
        "reranked",
        "lexical",
        "baseline",
    ]
    assert [case["measurement_order"] for case in report["cases"]] == [
        ["lexical", "baseline", "reranked"],
        ["baseline", "reranked", "lexical"],
        ["reranked", "lexical", "baseline"],
    ]


def test_versioned_dataset_records_metadata_fingerprint_and_slices(tmp_path: Path) -> None:
    dataset_path = tmp_path / "evaluation.json"
    dataset_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "name": "Synthetic baseline",
                "description": "No third-party source text.",
                "cases": [
                    {
                        "case_id": "concept-en-001",
                        "name": "Conceptual wording",
                        "category": "concept",
                        "difficulty": "medium",
                        "language": "EN",
                        "query": "data consistency jobs",
                        "expected_terms": ["normalization", "reconciliation"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    dataset = load_evaluation_dataset(dataset_path, top_k=5)
    report = evaluate_retrieval(FakeEngine(), dataset)

    assert dataset.name == "Synthetic baseline"
    assert len(dataset.sha256) == 64
    assert dataset.cases[0].case_id == "concept-en-001"
    assert dataset.cases[0].language == "en"
    assert report["dataset"] == {
        "name": "Synthetic baseline",
        "description": "No third-party source text.",
        "schema_version": 1,
        "sha256": dataset.sha256,
        "source": "evaluation.json",
    }
    assert report["summary"]["quality"]["lexical"] == {
        "hits": 0,
        "hit_rate_at_k": 0.0,
        "mrr": 0.0,
        "recall_at_k": 0.0,
        "ndcg_at_k": 0.0,
    }
    assert report["summary"]["quality"]["baseline"]["hit_rate_at_k"] == 1.0
    assert report["summary"]["slices"]["category"]["concept"]["total"] == 1
    assert report["summary"]["slices"]["difficulty"]["medium"]["quality"]["baseline"]["mrr"] == 1.0

    markdown = render_evaluation_markdown(report)
    assert "# Retrieval evaluation: Synthetic baseline" in markdown
    assert f"Dataset SHA-256: `{dataset.sha256}`" in markdown
    assert "| baseline | 1 | 1 | 1 | 1 | 1 |" in markdown
    assert "normalization and reconciliation" not in markdown


def test_versioned_dataset_rejects_duplicate_case_ids(tmp_path: Path) -> None:
    dataset = tmp_path / "duplicate.json"
    dataset.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "name": "Duplicates",
                "cases": [
                    {
                        "case_id": "same",
                        "query": "first",
                        "expected_terms": ["first"],
                    },
                    {
                        "case_id": "same",
                        "query": "second",
                        "expected_terms": ["second"],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match="case_id must be unique"):
        load_evaluation_dataset(dataset, top_k=5)


def test_versioned_dataset_rejects_unknown_schema_and_difficulty(tmp_path: Path) -> None:
    dataset = tmp_path / "invalid.json"
    dataset.write_text(
        json.dumps({"schema_version": 2, "name": "Future", "cases": []}),
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationError, match="schema_version must be 1"):
        load_evaluation_dataset(dataset, top_k=5)

    dataset.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "name": "Bad difficulty",
                "cases": [
                    {
                        "case_id": "bad",
                        "difficulty": "impossible",
                        "query": "test",
                        "expected_terms": ["test"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationError, match="difficulty must be easy, medium, or hard"):
        load_evaluation_dataset(dataset, top_k=5)


@pytest.mark.parametrize(
    ("k", "ids", "ndcg", "recall", "rank"),
    [
        (5, "A", 0.6131, 0.5, 1),
        (5, "AC", 0.6131, 0.5, 1),
        (5, "AB", 1.0, 1.0, 1),
        (1, "A", 1.0, 0.5, 1),
        (5, "", 0.0, 0.0, None),
        (5, "CA", 0.3869, 0.5, 2),
        (5, "AA", 0.6131, 0.5, 1),
        (5, "AAB", 0.9197, 1.0, 1),
        (5, "C", 0.0, 0.0, None),
        (1, "AB", 1.0, 0.5, 1),
        (1, "CA", 0.0, 0.0, None),
    ],
)
def test_document_metrics_use_requested_cutoff(k, ids, ndcg, recall, rank):
    case = EvaluationCase("multi", "multi", SearchRequest(query="orion", top_k=k), {"A", "B"}, [])
    response = SimpleNamespace(
        results=[SimpleNamespace(document_id=i, title="", heading_path=[], text="") for i in ids]
    )
    actual = _ndcg_at_k(response, case)
    assert 0 <= actual <= 1
    assert actual == ndcg
    assert _recall_at_k(response, case) == recall
    assert _expected_rank(response, case) == rank


@pytest.mark.parametrize(
    ("texts", "ndcg"),
    [
        (["amber queue", "amber queue"], 1.0),
        (["other", "amber queue"], 0.6309),
        (["amber", "queue"], 0.0),
        (["other", "other", "amber queue"], 0.0),
    ],
)
def test_term_evidence_scores_only_first_matching_chunk(texts, ndcg):
    case = EvaluationCase(
        "terms", "terms", SearchRequest(query="orion", top_k=2), set(), ["amber", "queue"]
    )
    response = SimpleNamespace(
        results=[
            SimpleNamespace(document_id=str(i), title="", heading_path=[], text=text)
            for i, text in enumerate(texts)
        ]
    )
    assert _ndcg_at_k(response, case) == ndcg
    assert _recall_at_k(response, case) == float(ndcg > 0)


def test_short_document_lists_reach_report_and_slices(tmp_path, app):
    path = tmp_path / "multi.json"
    cases = [
        {
            "query": query,
            "category": "procedure",
            "language": "en",
            "source_scope": "bmc_official",
            "expected_document_ids": ["doc_official", "missing"],
        }
        for query in ("reconciliation", "nothingmatches")
    ]
    path.write_text(json.dumps(cases), encoding="utf-8")
    report = evaluate_retrieval(app.search_engine, load_evaluation_dataset(path, top_k=5))
    assert [row["lexical_ndcg_at_k"] for row in report["cases"]] == [0.6131, 0.0]
    summary = report["summary"]
    quality = summary["quality"]
    assert quality["lexical"] == quality["baseline"]
    assert quality["lexical"]["ndcg_at_k"] == round(0.6131 / 2, 4)
    assert quality["lexical"]["recall_at_k"] == 0.25
    assert quality["lexical"]["mrr"] == 0.5
    assert quality["reranked"] is None
    for field, label in (
        ("category", "procedure"),
        ("language", "en"),
        ("difficulty", "unspecified"),
    ):
        assert summary["slices"][field][label]["quality"] == quality
    assert summary["ndcg_version"] == 2
    assert "nDCG@k version: `2`" in render_evaluation_markdown(report)
