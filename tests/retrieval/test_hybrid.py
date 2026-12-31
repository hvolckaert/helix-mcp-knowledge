import json
from dataclasses import dataclass

import pytest

from helix_mcp_knowledge.errors import SearchValidationError, SemanticBackendError
from helix_mcp_knowledge.evaluation import (
    EvaluationCase,
    evaluate_retrieval,
    render_evaluation_markdown,
)
from helix_mcp_knowledge.models.search import SearchRequest
from helix_mcp_knowledge.models.source import SourceScope
from helix_mcp_knowledge.retrieval.fusion import FusedCandidate, fuse_rankings
from helix_mcp_knowledge.retrieval.reranker import RerankScore
from helix_mcp_knowledge.retrieval.search_engine import SearchEngine
from helix_mcp_knowledge.storage.vectors import SemanticCandidate


@dataclass
class FakeEmbedder:
    dimension: int = 2

    def encode(self, texts: list[str]) -> list[list[float]]:
        return [[1.0, 0.0] for _ in texts]


class FakeVectorIndex:
    enabled = True

    def upsert(self, records) -> None:
        return None

    def delete(self, chunk_ids) -> None:
        return None

    def search(self, vector, **kwargs) -> list[SemanticCandidate]:
        return [
            SemanticCandidate(chunk_id="chk_atlas", rank=1),
            SemanticCandidate(chunk_id="chk_example_project", rank=2),
        ]


class FailingEmbedder:
    dimension = 2

    def encode(self, texts: list[str]) -> list[list[float]]:
        raise SemanticBackendError("service unavailable")


def test_rrf_rewards_candidates_present_in_both_rankings() -> None:
    fused = fuse_rankings(
        ["lexical", "both"],
        ["semantic", "both"],
        rrf_k=60,
    )
    assert fused[0].chunk_id == "both"
    assert fused[0].lexical is True
    assert fused[0].semantic is True


def test_semantic_candidates_are_revalidated_by_sqlite_project_filter(app) -> None:
    app.config.retrieval.semantic.enabled = True
    engine = SearchEngine(
        app.database,
        app.config,
        app.catalog,
        app.project_context,
        embedder=FakeEmbedder(),
        vector_index=FakeVectorIndex(),
    )
    response = engine.search(
        SearchRequest(
            query="NoLexicalMatchExpected",
            project_id="example_project",
            source_scope=SourceScope.PROJECT,
        )
    )
    assert [result.chunk_id for result in response.results] == ["chk_example_project"]
    assert response.results[0].match.lexical is False
    assert response.results[0].match.semantic is True


class FailingIndex(FakeVectorIndex):
    def search(self, vector, **kwargs):
        raise SemanticBackendError("private backend details")


class EmptyIndex(FakeVectorIndex):
    def search(self, vector, **kwargs):
        return []


class InvalidEmbedder(FakeEmbedder):
    def encode(self, texts):
        return []


@pytest.mark.parametrize(
    ("embedder", "index", "status", "error"),
    [
        (None, FakeVectorIndex(), "unavailable", SearchValidationError),
        (FakeEmbedder(), None, "unavailable", SearchValidationError),
        (FailingEmbedder(), FakeVectorIndex(), "embedding_error", SemanticBackendError),
        (FakeEmbedder(), FailingIndex(), "index_error", SemanticBackendError),
    ],
)
def test_semantic_fallback_keeps_scope_and_requires_lexical(app, embedder, index, status, error):
    engine = SearchEngine(
        app.database,
        app.config,
        app.catalog,
        app.project_context,
        embedder=embedder,
        vector_index=index,
    )
    app.config.retrieval.semantic.enabled = True
    request = SearchRequest(
        query="reconciliation",
        project_id="example_project",
        product="cmdb",
        version="26.1",
        source_scope=SourceScope.PROJECT,
    )
    response, execution = engine.search_with_diagnostics(request, semantic_enabled=True)
    assert execution.status == status
    assert [item.chunk_id for item in response.results] == ["chk_example_project"]
    assert response == engine.search(request)
    assert set(response.model_dump()) == {"query", "results", "context"}
    for change in (
        {"version": "25.1"},
        {"source_scope": SourceScope.BMC_OFFICIAL},
        {"product": "itsm"},
    ):
        assert not engine.search(request.model_copy(update=change)).results
    app.config.retrieval.lexical.enabled = False
    with pytest.raises(error):
        engine.search(request)


@pytest.mark.parametrize("lexical", [True, False])
@pytest.mark.parametrize(
    ("index", "scope", "status", "before", "after"),
    [
        (EmptyIndex(), SourceScope.PROJECT, "executed_empty", 0, 0),
        (FakeVectorIndex(), SourceScope.BMC_OFFICIAL, "executed", 2, 0),
        (FakeVectorIndex(), SourceScope.PROJECT, "executed", 2, 1),
    ],
)
def test_semantic_counts_precede_fusion(app, lexical, index, scope, status, before, after):
    app.config.retrieval.lexical.enabled = lexical
    engine = SearchEngine(
        app.database,
        app.config,
        app.catalog,
        app.project_context,
        embedder=FakeEmbedder(),
        vector_index=index,
    )
    request = SearchRequest(
        query="NoLexicalMatchExpected", project_id="example_project", source_scope=scope
    )
    response, execution = engine.search_with_diagnostics(request, semantic_enabled=True)
    assert execution.status == status
    assert execution.candidates_before_filters == before
    assert execution.candidates_after_filters == after
    assert len(response.results) == after


def _case(query):
    return EvaluationCase(query, query, SearchRequest(query=query), {"doc_official"}, [])


def test_invalid_embedding_still_raises_without_changing_configuration(app):
    app.config.retrieval.semantic.enabled = True
    app.config.retrieval.reranker.enabled = True
    engine = SearchEngine(
        app.database,
        app.config,
        app.catalog,
        app.project_context,
        embedder=InvalidEmbedder(),
        vector_index=FakeVectorIndex(),
    )
    with pytest.raises(SearchValidationError, match="one query vector"):
        evaluate_retrieval(engine, [_case("reconciliation")])
    assert app.config.retrieval.semantic.enabled
    assert app.config.retrieval.reranker.enabled


def test_empty_index_is_a_valid_hybrid_measurement(app):
    app.config.retrieval.semantic.enabled = True
    engine = SearchEngine(
        app.database,
        app.config,
        app.catalog,
        app.project_context,
        embedder=FakeEmbedder(),
        vector_index=EmptyIndex(),
    )
    report = evaluate_retrieval(engine, [_case("nothingmatches")])
    summary = report["summary"]
    assert summary["semantic"]["baseline"]["comparison_valid"]
    assert summary["hybrid_hits"] == 0
    assert summary["hybrid_mrr"] == 0.0
    assert summary["executed_pairs"]["total"] == 1
    assert "Full hybrid comparison unavailable" not in render_evaluation_markdown(report)


def test_unavailable_semantics_do_not_publish_hybrid_quality(app):
    app.config.retrieval.semantic.enabled = True
    report = evaluate_retrieval(app.search_engine, [_case("reconciliation")])
    summary = report["summary"]
    assert summary["semantic"]["baseline"]["reasons"] == {"unavailable": 1}
    assert summary["quality"]["baseline"]["hits"] == 1
    assert summary["hybrid_hits"] is summary["hybrid_mrr"] is summary["improved"] is None
    assert report["cases"][0]["hybrid_rank"] is None
    assert "Full hybrid comparison unavailable" in render_evaluation_markdown(report)


def test_partial_evaluation_isolates_warmup_and_modes(app):
    class IntermittentIndex(EmptyIndex):
        calls = 0

        def search(self, vector, **kwargs):
            self.calls += 1
            if self.calls in (1, 3):  # baseline warmup and first measurement
                raise SemanticBackendError("private backend details")
            return []

    class Reranker:
        def rerank(self, *, query, candidates):
            return [RerankScore(item.chunk_id, 1.0) for item in candidates]

    app.config.retrieval.semantic.enabled = True
    engine = SearchEngine(
        app.database,
        app.config,
        app.catalog,
        app.project_context,
        embedder=FakeEmbedder(),
        vector_index=IntermittentIndex(),
        reranker=Reranker(),
    )
    report = evaluate_retrieval(engine, [_case("reconciliation"), _case("nothingmatches")])
    summary = report["summary"]
    first, second = report["cases"]
    assert first["semantic"]["lexical"]["status"] == "disabled"
    assert first["semantic"]["baseline"]["status"] == "index_error"
    assert second["semantic"]["baseline"]["status"] == "executed_empty"
    assert summary["semantic"]["lexical"]["requested"] == 0
    assert summary["semantic"]["baseline"] == {
        "requested": 2,
        "executed": 1,
        "empty": 1,
        "degraded": 1,
        "reasons": {"index_error": 1},
        "comparison_valid": False,
    }
    assert summary["semantic"]["reranked"]["executed"] == 2
    assert summary["reranker"]["comparison_valid"]
    assert summary["quality"]["baseline"]["hit_rate_at_k"] == 0.5
    assert summary["hybrid_mrr"] is None
    assert summary["executed_pairs"]["total"] == 1
    assert summary["executed_pairs"]["baseline"]["mrr"] == 0.0
    assert summary["executed_pairs"]["lexical"]["mrr"] == 0.0
    assert "private backend details" not in json.dumps(report)
    markdown = render_evaluation_markdown(report)
    assert "| baseline | 2 | 1 | 1 | 1 | index_error (1) |" in markdown
    assert "executed_empty" in markdown
    assert "Executed pairs only (1/2)" in markdown
    assert not app.config.retrieval.reranker.enabled


def _candidate(chunk_id: str, score: float) -> FusedCandidate:
    return FusedCandidate(
        chunk_id=chunk_id,
        lexical=True,
        semantic=False,
        fused_score=score,
    )


def test_diversification_prefers_distinct_documents_before_sections() -> None:
    candidates = [
        _candidate("first", 4.0),
        _candidate("same-section", 3.0),
        _candidate("other-section", 2.0),
        _candidate("other-document", 1.0),
    ]
    rows = {
        "first": {"document_id": "doc-a", "heading_path_json": '["Overview"]'},
        "same-section": {"document_id": "doc-a", "heading_path_json": '["Overview"]'},
        "other-section": {"document_id": "doc-a", "heading_path_json": '["Jobs"]'},
        "other-document": {"document_id": "doc-b", "heading_path_json": '["Overview"]'},
    }

    selected = SearchEngine._diversify_candidates(candidates, rows, 3)

    assert [candidate.chunk_id for candidate in selected] == [
        "first",
        "other-document",
        "other-section",
    ]


def test_diversification_backfills_ranked_chunks_when_unique_sections_are_exhausted() -> None:
    candidates = [
        _candidate("first", 3.0),
        _candidate("same-section", 2.0),
        _candidate("other-section", 1.0),
    ]
    rows = {
        "first": {"document_id": "doc-a", "heading_path_json": '["Overview"]'},
        "same-section": {"document_id": "doc-a", "heading_path_json": '["Overview"]'},
        "other-section": {"document_id": "doc-a", "heading_path_json": '["Jobs"]'},
    }

    selected = SearchEngine._diversify_candidates(candidates, rows, 3)

    assert [candidate.chunk_id for candidate in selected] == [
        "first",
        "other-section",
        "same-section",
    ]
