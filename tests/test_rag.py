"""Document chunking, hybrid retrieval and the upload endpoint."""
import pytest

import backend.rag.retrieval as retrieval
from backend.rag.documents import CHUNK_CHARS, DocumentError, chunk_pages, extract_pages
from tests.pdf_helper import make_pdf


@pytest.fixture(autouse=True)
def no_models(monkeypatch):
    # Unit tests never download models: BM25 only unless a test fakes embeddings.
    monkeypatch.setenv("ENABLE_EMBEDDINGS", "false")


def test_extract_pages_reads_text():
    pages = extract_pages(make_pdf(["UPI grew fast in India.", "Cards declined."]))
    assert [p for p, _ in pages] == [1, 2]
    assert "UPI grew fast" in pages[0][1]


def test_non_pdf_is_rejected():
    with pytest.raises(DocumentError):
        extract_pages(b"not a pdf at all")


def test_chunks_overlap_and_respect_size():
    text = " ".join(f"Sentence number {i} says something." for i in range(200))
    chunks = chunk_pages([(3, text)])
    assert len(chunks) > 1
    assert all(len(c["content"]) <= CHUNK_CHARS for c in chunks)
    assert all(c["page"] == 3 for c in chunks)
    # consecutive chunks share text (overlap), so no sentence is lost at a cut
    assert chunks[0]["content"][-60:].split()[-1] in chunks[1]["content"]


CHUNKS = [
    {"content": "The weather in Paris is mild in spring.", "embedding": [1, 0, 0]},
    {"content": "UPI transaction volume reached 16 billion in March.", "embedding": [0, 1, 0]},
    {"content": "Digital payments grew as merchants adopted QR codes.", "embedding": [0, 0.9, 0.1]},
]


def test_bm25_finds_exact_terms():
    top = retrieval.hybrid_search("UPI transaction volume", CHUNKS, k=1, rerank=False)
    assert "16 billion" in top[0]["content"]


def test_embeddings_add_paraphrase_matches(monkeypatch):
    # A query with no shared keywords: only the embedding ranking can find it.
    monkeypatch.setenv("ENABLE_EMBEDDINGS", "true")
    monkeypatch.setattr(retrieval, "embed", lambda texts: [[0, 0.95, 0.05]])
    top = retrieval.hybrid_search("cashless shopping adoption", CHUNKS, k=2, rerank=False)
    assert {c["content"][:10] for c in top} == {"UPI transa", "Digital pa"}


def test_upload_endpoint_stores_chunks(monkeypatch):
    from fastapi.testclient import TestClient
    import backend.main as main
    import backend.supabase_client as sc

    saved = {}
    monkeypatch.setattr(main, "verify_token", lambda t: type("U", (), {"id": "user-1"})())
    monkeypatch.setattr(sc, "save_document", lambda uid, tok, name, pages, chunks:
                        saved.update(name=name, pages=pages, chunks=chunks) or {"id": "d1"})
    client = TestClient(main.app)
    headers = {"Authorization": "Bearer good"}

    ok = client.post("/api/documents", headers=headers,
                     files={"file": ("notes.pdf", make_pdf(["UPI notes page one."]), "application/pdf")})
    assert ok.status_code == 200 and ok.json()["chunks"] == 1
    assert saved["name"] == "notes.pdf" and "UPI notes" in saved["chunks"][0]["content"]

    bad = client.post("/api/documents", headers=headers,
                      files={"file": ("x.pdf", b"hello", "application/pdf")})
    assert bad.status_code == 400
    assert client.post("/api/documents", files={"file": ("x.pdf", b"%PDF", "application/pdf")}).status_code in (401, 403)


def test_documents_become_cited_sources(fake_pipeline, monkeypatch):
    import asyncio
    import backend.crew as crew

    fake_pipeline(unsupported=())
    chunks = [{"document_id": "d1", "document_name": "notes.pdf", "chunk_index": 0, "page": 2,
               "content": "q is explained here in the uploaded notes."}]
    result = asyncio.run(crew.run_research("q", doc_chunks=chunks))
    doc_sources = [s for s in result["source_list"] if s.get("tool") == "document"]
    assert doc_sources and doc_sources[0]["title"] == "notes.pdf, page 2"
    assert doc_sources[0]["id"] == 1                      # documents listed first
