"""Offline pytest suite for Wave 4 (Modules 39-43)."""

from __future__ import annotations

from pathlib import Path

from langchain_core.documents import Document
from PIL import Image

from src.graph_rag import GraphRAGIndex, compare_rag_paradigms
from src.knowledge_graph_rag import KnowledgeGraphStore
from src.load_testing import run_concurrent_load_test
from src.multimodal_rag import MultimodalRetriever, ingest_multimodal_asset


def test_module_39_load_testing() -> None:
    report = run_concurrent_load_test(lambda i: i * 2, profile="normal")
    assert report["total_requests"] == 10
    assert report["failed_requests"] == 0
    assert report["p95_latency_ms"] >= report["p50_latency_ms"]
    assert report["throughput_rps"] > 0


def test_module_41_and_42_knowledge_graph_and_graphrag(tmp_path: Path) -> None:
    docs = [
        Document(page_content="1. Annual Leave Policy\nEmployees receive 20 days per year with manager approval.", metadata={"section": "1. Annual Leave Policy", "source_file": "h.pdf"}),
        Document(page_content="2. Sick Leave Policy\nEmployees receive 8 days per year and HR may request certificate.", metadata={"section": "2. Sick Leave Policy", "source_file": "h.pdf"}),
        Document(page_content="3. Learning Allowance\nEmployees may request up to ₹15,000 per year.", metadata={"section": "3. Learning Allowance", "source_file": "h.pdf"}),
    ]

    kg = KnowledgeGraphStore()
    stats = kg.build_from_documents(docs)
    assert stats["nodes"] > 0 and stats["edges"] > 0

    sub = kg.retrieve_subgraph("annual leave", hops=1)
    assert "annual leave policy" in sub["nodes"]

    out_path = tmp_path / "kg.json"
    kg.save_json(out_path)
    reloaded = KnowledgeGraphStore.load_json(out_path)
    assert reloaded.graph.number_of_nodes() == kg.graph.number_of_nodes()

    gr = GraphRAGIndex(kg)
    comms = gr.detect_communities()
    assert len(comms) >= 1
    assert gr.global_search("annual leave")["context"]
    cmp_res = compare_rag_paradigms("annual leave", docs[:1], kg, gr)
    assert cmp_res["graph_rag_communities"] >= 1


def test_module_43_multimodal_rag(tmp_path: Path) -> None:
    img_path = tmp_path / "chart.png"
    Image.new("RGB", (64, 32), color="white").save(str(img_path))
    txt_path = tmp_path / "note.txt"
    txt_path.write_text("Annual leave policy is 20 days.", encoding="utf-8")

    img_item = ingest_multimodal_asset(
        img_path,
        caption_fn=lambda p: "Leave policy summary bar chart",
        ocr_fn=lambda p: "20 days paid annual leave",
    )
    txt_item = ingest_multimodal_asset(txt_path)

    ret = MultimodalRetriever([img_item, txt_item])
    img_only = ret.search("bar chart leave", top_k=2, modalities=["image"])
    assert len(img_only) == 1 and img_only[0].metadata["modality"] == "image"
    assert img_only[0].metadata["width"] == 64
