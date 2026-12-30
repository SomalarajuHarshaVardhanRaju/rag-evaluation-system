"""Offline pytest suite for Wave 1 (Modules 26-30)."""

from __future__ import annotations

import zipfile
from pathlib import Path

from langchain_core.documents import Document

from src.advanced_evaluation import (
    compare_experiments,
    compute_hit_at_k,
    compute_mrr,
    compute_ndcg_at_k,
    detect_hallucinations,
    evaluate_benchmark_cases,
    export_evaluation_reports,
    load_experiments,
    record_experiment,
)
from src.advanced_rag import (
    AdvancedRAGPipeline,
    decompose_query,
    detect_query_intent,
    generate_multi_queries,
    rewrite_query,
)
from src.hybrid_optimizer import grid_search_hybrid_configs
from src.ingestion_platform import IngestionRegistry, parse_document_file
from src.vector_db_optimizer import (
    analyze_similarity_distribution,
    profile_retrieval_latency,
    validate_embedding_dimensions,
)


def _sample_corpus() -> list[Document]:
    return [
        Document(
            page_content="1. Annual Leave Policy\nFull-time employees receive 20 paid annual leave days per year.",
            metadata={"chunk_id": "c1", "source_file": "handbook.pdf", "page": 0, "chunk_index": 0, "section": "Annual Leave"},
        ),
        Document(
            page_content="2. Remote Work Policy\nEligible employees may work remotely up to 2 days per week.",
            metadata={"chunk_id": "c2", "source_file": "handbook.pdf", "page": 0, "chunk_index": 1, "section": "Remote Work"},
        ),
        Document(
            page_content="3. Probation Period\nNew employees serve a 6 month probation period.",
            metadata={"chunk_id": "c3", "source_file": "handbook.pdf", "page": 0, "chunk_index": 2, "section": "Probation"},
        ),
    ]


def test_module_26_advanced_rag_pipeline() -> None:
    assert "remote work" in rewrite_query("What is the WFH policy?").lower()
    assert detect_query_intent("Compare leave policy vs remote work") == "comparison"
    assert len(decompose_query("What is leave policy? And what is WFH policy?")) == 2
    assert len(generate_multi_queries("What is the remote policy?")) >= 2

    pipe = AdvancedRAGPipeline(corpus=_sample_corpus())
    docs, diag = pipe.retrieve("How many remote work days?", k=2, strategy="multi_query")
    assert docs[0].metadata["chunk_id"] == "c2"
    assert diag.strategy == "multi_query"

    filtered, _ = pipe.retrieve("policy", k=3, metadata_filter={"section": "Probation"})
    assert len(filtered) == 1 and filtered[0].metadata["chunk_id"] == "c3"

    parent_docs, pdiag = pipe.retrieve("annual leave 20 days", k=1, strategy="parent_child")
    assert pdiag.strategy == "parent_child"
    assert parent_docs[0].metadata["chunk_id"] == "c1"


def test_module_27_advanced_evaluation_and_reports(tmp_path: Path) -> None:
    assert compute_hit_at_k(["a", "b", "c"], ["b"], 2) == 1.0
    assert compute_mrr(["a", "b", "c"], ["b"]) == 0.5
    assert compute_ndcg_at_k(["b", "a"], ["b"], 2) == 1.0

    hallu = detect_hallucinations("Employees get 99 days leave.", ["Employees get 20 days leave."])
    assert hallu["hallucination_detected"] is True
    assert "99" in hallu["unsupported_numbers"]

    result = evaluate_benchmark_cases(
        [
            {
                "id": "t1",
                "question": "Annual leave?",
                "answer": "Employees get 20 days.",
                "ground_truth": "Employees get 20 days.",
                "contexts": ["Employees get 20 days."],
                "retrieved_ids": ["c1", "c2"],
                "relevant_ids": ["c1"],
            }
        ]
    )
    assert result["summary"]["hallucination_rate"] == 0.0
    paths = export_evaluation_reports(result, tmp_path)
    assert all(Path(p).exists() for p in paths.values())

    exp_file = tmp_path / "exps.jsonl"
    e1 = record_experiment("base", {"overall": 0.76}, experiments_path=exp_file)
    e2 = record_experiment("opt", {"overall": 0.96}, experiments_path=exp_file)
    assert len(load_experiments(exp_file)) == 2
    assert compare_experiments({"metrics": e1.metrics}, {"metrics": e2.metrics})["overall"]["delta"] == 0.2


def test_module_28_hybrid_optimizer() -> None:
    res = grid_search_hybrid_configs(
        _sample_corpus(),
        [
            {"query": "annual leave 20 days", "relevant_ids": ["c1"]},
            {"query": "remote work 2 days", "relevant_ids": ["c2"]},
        ],
        k1_values=(1.2, 1.5),
        b_values=(0.75,),
        rrf_k_values=(30, 60),
        weight_pairs=((1.0, 1.0),),
        top_k_values=(2,),
    )
    assert res["total_configs_tested"] == 4
    assert res["best"]["hit_at_k"] == 1.0


def test_module_29_ingestion_platform(tmp_path: Path) -> None:
    txt = tmp_path / "notes.txt"
    txt.write_text("Employee policy overview.\n\nAnnual leave is 20 days.", encoding="utf-8")
    html_file = tmp_path / "page.html"
    html_file.write_text("<html><body><h1>Policy</h1><script>evil()</script><p>8 sick days.</p></body></html>", encoding="utf-8")
    csv_file = tmp_path / "data.csv"
    csv_file.write_text("policy,days\nannual,20\n", encoding="utf-8")
    docx_file = tmp_path / "sample.docx"
    with zipfile.ZipFile(str(docx_file), "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Probation is 6 months.</w:t></w:r></w:p></w:body></w:document>',
        )

    assert "8 sick days" in parse_document_file(html_file)[0].page_content
    assert "evil()" not in parse_document_file(html_file)[0].page_content
    assert "policy: annual, days: 20" in parse_document_file(csv_file)[0].page_content.lower()
    assert "Probation is 6 months" in parse_document_file(docx_file)[0].page_content

    reg = IngestionRegistry(tmp_path / "registry.db")
    r1 = reg.ingest_file(txt, strategy="semantic")
    r2 = reg.ingest_file(txt, strategy="semantic")
    assert r1["status"] == "INDEXED" and r1["version"] == 1
    assert r2["status"] == "SKIPPED_DUPLICATE"
    assert reg.delete_document(txt.name) is True


def test_module_30_vector_db_optimizer() -> None:
    assert validate_embedding_dimensions([[0.1, 0.2], [0.3, 0.4]])["valid"] is True
    assert validate_embedding_dimensions([[0.1, 0.2], [0.3]])["valid"] is False
    dist = analyze_similarity_distribution([1.0, 0.0], [[1.0, 0.0], [0.0, 1.0]])
    assert dist["max"] == 1.0 and dist["min"] == 0.0
    prof = profile_retrieval_latency(lambda q: q.upper(), ["a", "b"])
    assert prof["queries"] == 2 and prof["avg_ms"] >= 0
