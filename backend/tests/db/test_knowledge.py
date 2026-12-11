"""5B and 5C: knowledge ingestion, approval, deletion, retrieval and the /knowledge API."""

import os
import uuid
from types import SimpleNamespace

import httpx
import pytest

from app.core.config import get_settings
from app.db.session import get_session
from app.integrations.embeddings.base import EmbeddingError
from app.integrations.embeddings.fake import FakeEmbeddingProvider
from app.integrations.vector.base import VectorStoreError
from app.integrations.vector.memory import MemoryVectorStore
from app.integrations.vector.qdrant import QdrantVectorStore
from app.jobs.runner import process_job
from app.main import create_app
from app.models.job import Job
from app.models.knowledge_document import KnowledgeDocument
from app.services.auth import create_user
from app.services.knowledge import (
    KnowledgeDeps,
    delete_document,
    ingest_document,
    new_document,
    point_id,
    replace_text,
    set_approval,
)
from app.services.retrieval import RetrievalError, retrieve
from app.services.security import create_access_token
from app.services.tenancy import create_workspace
from tests.helpers.pdf import make_pdf

FAQ = """# Frequently asked questions

## How long does onboarding take?

Most schools are live within two weeks of signing. We import student records for you.

## Do you integrate with WhatsApp?

Yes. Fee reminders and attendance alerts go out on WhatsApp.

## Where is student data stored?

All data is stored in data centres in Mumbai, India, encrypted at rest.
"""

PRICING = """# Pricing policy

## Plans

The basic plan costs 400 per month for up to 300 students.

## Discounts

Non-profit schools get a 20 percent discount on every plan.
"""

QDRANT_URL = os.environ.get("QDRANT_URL", "http://127.0.0.1:6333")


def _qdrant_up() -> bool:
    try:
        return httpx.get(f"{QDRANT_URL}/readyz", timeout=1).status_code == 200
    except httpx.HTTPError:
        return False


# --- Fixtures -----------------------------------------------------------------------------------


@pytest.fixture
async def tenant(db_session):
    user = await create_user(db_session, "owner@example.com", "correct horse battery", "Owner")
    ws_a = await create_workspace(db_session, "A", user)
    ws_b = await create_workspace(db_session, "B", user)
    token = create_access_token(user.id, get_settings())

    def headers(workspace):
        return {"Authorization": f"Bearer {token}", "X-Workspace-Id": str(workspace.id)}

    return SimpleNamespace(
        user=user, a=ws_a.id, b=ws_b.id, headers_a=headers(ws_a), headers_b=headers(ws_b)
    )


def make_deps(store, prefix: str = "test") -> KnowledgeDeps:
    settings = get_settings().model_copy(
        update={
            "vector_collection_prefix": f"{prefix}_{uuid.uuid4().hex[:8]}",
            "knowledge_chunk_chars": 400,
            "knowledge_chunk_overlap": 40,
            "knowledge_min_score": 0.3,
        }
    )
    return KnowledgeDeps(settings, store, FakeEmbeddingProvider(dimensions=128))


@pytest.fixture(params=["memory", "qdrant"])
async def deps(request):
    """Service tests run on the in-process store and, when it is up, on a real Qdrant."""
    if request.param == "memory":
        yield make_deps(MemoryVectorStore())
        return
    if not _qdrant_up():
        if os.environ.get("CI"):
            pytest.fail(f"Qdrant is not reachable at {QDRANT_URL}")
        pytest.skip("Qdrant is not running (make infra-up)")
    store = QdrantVectorStore(QDRANT_URL)
    made = make_deps(store)
    yield made
    await store.drop_collection(made.collection)


@pytest.fixture
def memory_deps():
    return make_deps(MemoryVectorStore())


async def add_doc(session, workspace_id, text=FAQ, title="FAQ", doc_type="faq", industry=None):
    document = new_document(
        workspace_id,
        title=title,
        doc_type=doc_type,
        industry=industry,
        filename=f"{title.lower()}.md",
        fmt="markdown",
        text=text,
        size_bytes=len(text),
    )
    session.add(document)
    await session.commit()
    return document


async def indexed(session, deps, workspace_id, approved=True, **kwargs):
    document = await add_doc(session, workspace_id, **kwargs)
    await ingest_document(session, document, deps)
    if approved:
        await set_approval(session, document, True, None, deps)
    return document


async def count(deps, workspace_id, **filters):
    return await deps.store.count(deps.collection, workspace_id, filters or None)


# --- Ingestion (5B) -----------------------------------------------------------------------------


async def test_ingest_indexes_heading_chunks(db_session, tenant, deps):
    document = await add_doc(db_session, tenant.a)
    result = await ingest_document(db_session, document, deps)
    assert result.chunks == 3 and result.removed == 0
    assert document.status == "indexed" and document.chunk_count == 3
    assert document.indexed_version == 1 and document.collection == deps.collection
    assert document.embedding_model == "fake-hash" and document.indexed_at is not None
    assert await count(deps, tenant.a, document_id=str(document.id)) == 3
    hits = await deps.store.search(
        deps.collection, tenant.a, [1.0] * 128, limit=10, filters={"document_id": str(document.id)}
    )
    headings = sorted(h.payload["heading"] for h in hits)
    assert headings[0] == "Frequently asked questions > Do you integrate with WhatsApp?"
    assert all(h.payload["approved"] is False for h in hits)


async def test_reingest_is_idempotent_and_removes_leftover_chunks(db_session, tenant, deps):
    document = await add_doc(db_session, tenant.a)
    await ingest_document(db_session, document, deps)
    await ingest_document(db_session, document, deps)
    assert await count(deps, tenant.a) == 3

    shorter = FAQ.split("## Do you integrate")[0]
    assert replace_text(document, shorter) is True
    assert document.version == 2 and document.status == "pending"
    await db_session.commit()
    result = await ingest_document(db_session, document, deps)
    assert result.chunks == 1 and result.removed == 2
    assert await count(deps, tenant.a) == 1
    assert replace_text(document, shorter) is False  # same text: nothing to do


async def test_unapproved_documents_return_no_chunks(db_session, tenant, deps):
    await indexed(db_session, deps, tenant.a, approved=False)
    result = await retrieve(db_session, tenant.a, "how long does onboarding take", deps)
    assert result.answerable is False and result.chunks == []
    assert result.reason == "no_knowledge"


async def test_deleting_a_document_removes_its_vectors(db_session, tenant, deps):
    keep = await indexed(db_session, deps, tenant.a, text=PRICING, title="Pricing")
    gone = await indexed(db_session, deps, tenant.a)
    await delete_document(db_session, gone, deps)
    assert await db_session.get(KnowledgeDocument, gone.id) is None
    assert await count(deps, tenant.a, document_id=str(gone.id)) == 0
    assert await count(deps, tenant.a, document_id=str(keep.id)) == 2


async def test_changed_text_needs_new_approval(db_session, tenant, deps):
    document = await indexed(db_session, deps, tenant.a)
    assert (await retrieve(db_session, tenant.a, "how long does onboarding take", deps)).answerable
    replace_text(document, FAQ.replace("two weeks", "three weeks"))
    await db_session.commit()
    assert document.approved is False
    # The old vectors still say approved, but Postgres does not: nothing is returned.
    result = await retrieve(db_session, tenant.a, "how long does onboarding take", deps)
    assert result.answerable is False


async def test_embedding_failure_leaves_the_document_unindexed(db_session, tenant, memory_deps):
    class Broken(FakeEmbeddingProvider):
        async def embed(self, texts, *, kind="document"):
            raise EmbeddingError("The embedding API is unavailable (503) after retries.")

    document = await add_doc(db_session, tenant.a)
    broken = KnowledgeDeps(memory_deps.settings, memory_deps.store, Broken(dimensions=128))
    with pytest.raises(EmbeddingError):
        await ingest_document(db_session, document, broken)
    assert document.indexed_version is None


# --- Retrieval (5C) -----------------------------------------------------------------------------


async def test_known_faq_question_returns_the_right_chunk(db_session, tenant, deps):
    await indexed(db_session, deps, tenant.a)
    await indexed(
        db_session, deps, tenant.a, text=PRICING, title="Pricing", doc_type="pricing_policy"
    )
    result = await retrieve(db_session, tenant.a, "How long does onboarding take?", deps)
    assert result.answerable is True and result.reason is None
    top = result.chunks[0]
    assert top.heading == "Frequently asked questions > How long does onboarding take?"
    assert "two weeks" in top.text
    assert top.citation == "FAQ > Frequently asked questions > How long does onboarding take?"
    assert top.score >= result.min_score and result.best_score == top.score
    assert all(c.score >= 0.3 for c in result.chunks)


async def test_off_topic_question_is_not_answerable(db_session, tenant, deps):
    await indexed(db_session, deps, tenant.a)
    result = await retrieve(db_session, tenant.a, "What is the capital of France?", deps)
    assert result.answerable is False and result.chunks == []
    assert result.reason == "below_threshold"
    assert result.best_score is not None and result.best_score < 0.3
    assert len(result.near_misses) >= 1


async def test_cross_tenant_leak(db_session, tenant, deps):
    """The same question in workspace B never sees workspace A's knowledge, and vice versa."""
    await indexed(db_session, deps, tenant.a)
    question = "Where is student data stored?"
    assert (await retrieve(db_session, tenant.a, question, deps)).answerable is True
    in_b = await retrieve(db_session, tenant.b, question, deps)
    assert in_b.answerable is False and in_b.chunks == [] and in_b.near_misses == []
    await indexed(db_session, deps, tenant.b, text=PRICING, title="Pricing")
    in_b = await retrieve(db_session, tenant.b, question, deps, min_score=0)
    assert {c.title for c in in_b.chunks} == {"Pricing"}


async def test_filters_by_type_and_industry(db_session, tenant, deps):
    await indexed(db_session, deps, tenant.a)  # generic FAQ
    await indexed(
        db_session,
        deps,
        tenant.a,
        text="# Clinic FAQ\n\n## Onboarding\n\nClinics are onboarded in one week.",
        title="Clinic FAQ",
        industry="healthcare",
    )
    await indexed(
        db_session, deps, tenant.a, text=PRICING, title="Pricing", doc_type="pricing_policy"
    )
    question = "how long does onboarding take"
    for_schools = await retrieve(db_session, tenant.a, question, deps, industry="education", k=10)
    assert "Clinic FAQ" not in {c.title for c in for_schools.chunks}
    for_clinics = await retrieve(
        db_session, tenant.a, question, deps, industry="healthcare", k=10, min_score=0
    )
    assert {"Clinic FAQ", "FAQ"} <= {c.title for c in for_clinics.chunks}
    pricing = await retrieve(
        db_session, tenant.a, "plan discount", deps, doc_type="pricing_policy", min_score=0
    )
    assert {c.doc_type for c in pricing.chunks} == {"pricing_policy"}


async def test_threshold_is_tunable(db_session, tenant, deps):
    await indexed(db_session, deps, tenant.a)
    question = "student data"
    strict = await retrieve(db_session, tenant.a, question, deps, min_score=0.99)
    loose = await retrieve(db_session, tenant.a, question, deps, min_score=0.05)
    assert strict.answerable is False and loose.answerable is True


async def test_retrieval_rejects_bad_requests(db_session, tenant, memory_deps):
    for kwargs in ({"query": "  "}, {"query": "x" * 2001}, {"query": "x", "k": 0}):
        query = kwargs.pop("query")
        with pytest.raises(RetrievalError):
            await retrieve(db_session, tenant.a, query, memory_deps, **kwargs)
    with pytest.raises(RetrievalError, match="industry"):
        await retrieve(db_session, tenant.a, "x", memory_deps, industry="space_mining")
    with pytest.raises(RetrievalError, match="Document type"):
        await retrieve(db_session, tenant.a, "x", memory_deps, doc_type="memo")


async def test_point_ids_are_stable(tenant):
    doc = uuid.uuid4()
    assert point_id(doc, 3) == point_id(doc, 3) != point_id(doc, 4)


# --- API ----------------------------------------------------------------------------------------


@pytest.fixture
def api(db_session, monkeypatch, memory_deps):
    monkeypatch.setattr("app.services.jobs._enqueue_with_arq", _no_queue)
    for target in ("app.api.knowledge.knowledge_deps", "app.jobs.ingest_document.knowledge_deps"):
        monkeypatch.setattr(target, lambda settings: memory_deps)
    application = create_app()

    async def override():
        yield db_session

    application.dependency_overrides[get_session] = override
    return application


@pytest.fixture
async def client(api):
    transport = httpx.ASGITransport(app=api)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def _no_queue(job_id):
    return None


async def upload(client, headers, name="faq.md", data=None, **form):
    data = FAQ.encode() if data is None else data
    form.setdefault("doc_type", "faq")
    return await client.post(
        "/knowledge/documents", headers=headers, files={"file": (name, data)}, data=form
    )


async def run_job(db_session, document_id):
    document = await db_session.get(KnowledgeDocument, uuid.UUID(document_id))
    return await process_job(db_session, document.job_id, 1)


async def test_upload_approve_then_query_returns_the_chunk(client, db_session, tenant):
    resp = await upload(client, tenant.headers_a, title="School FAQ")
    assert resp.status_code == 202, resp.text
    doc = resp.json()
    assert doc["status"] == "pending" and doc["approved"] is False and doc["searchable"] is False
    assert doc["title"] == "School FAQ" and doc["file_format"] == "markdown"

    assert await run_job(db_session, doc["id"]) == "succeeded"
    listed = (await client.get("/knowledge/documents", headers=tenant.headers_a)).json()
    assert listed["total"] == 1 and listed["items"][0]["status"] == "indexed"
    assert listed["items"][0]["chunk_count"] == 3

    ask = {"query": "How long does onboarding take?"}
    before = (await client.post("/knowledge/search", json=ask, headers=tenant.headers_a)).json()
    assert before["answerable"] is False and before["reason"] == "no_knowledge"

    approve = await client.post(
        f"/knowledge/documents/{doc['id']}/approval",
        json={"approved": True},
        headers=tenant.headers_a,
    )
    assert approve.status_code == 200 and approve.json()["searchable"] is True
    assert approve.json()["approved_by_id"] == str(tenant.user.id)

    found = (await client.post("/knowledge/search", json=ask, headers=tenant.headers_a)).json()
    assert found["answerable"] is True
    assert "two weeks" in found["chunks"][0]["text"]
    assert found["chunks"][0]["citation"].startswith("School FAQ > ")

    # Unapprove removes it from results.
    await client.post(
        f"/knowledge/documents/{doc['id']}/approval",
        json={"approved": False},
        headers=tenant.headers_a,
    )
    gone = (await client.post("/knowledge/search", json=ask, headers=tenant.headers_a)).json()
    assert gone["answerable"] is False

    detail = (
        await client.get(f"/knowledge/documents/{doc['id']}", headers=tenant.headers_a)
    ).json()
    assert detail["text"] == FAQ


async def test_upload_pdf_and_reindex(client, db_session, tenant):
    pdf = make_pdf([["Our support desk is open 9 to 5 on weekdays."], ["Call 080 4000 1234."]])
    resp = await upload(client, tenant.headers_a, name="Support hours.pdf", data=pdf)
    doc = resp.json()
    assert resp.status_code == 202 and doc["pages"] == 2 and doc["title"] == "Support hours"
    assert await run_job(db_session, doc["id"]) == "succeeded"

    again = await client.post(f"/knowledge/documents/{doc['id']}/reindex", headers=tenant.headers_a)
    assert again.status_code == 202 and again.json()["status"] == "pending"
    busy = await client.post(f"/knowledge/documents/{doc['id']}/reindex", headers=tenant.headers_a)
    assert busy.status_code == 409
    assert await run_job(db_session, doc["id"]) == "succeeded"
    listed = (await client.get("/knowledge/documents", headers=tenant.headers_a)).json()
    assert listed["items"][0]["chunk_count"] == 2 and listed["items"][0]["status"] == "indexed"


@pytest.mark.parametrize(
    ("name", "data", "form", "status", "code"),
    [
        ("x.docx", b"hello", {}, 422, "invalid_file"),
        ("x.md", b"", {}, 422, "invalid_file"),
        ("x.md", b"# hi", {"doc_type": "memo"}, 422, "invalid_doc_type"),
        ("x.md", b"# hi", {"industry": "space"}, 422, "invalid_industry"),
        ("x.md", b"a" * 5_000_001, {}, 413, "file_too_large"),
    ],
)
async def test_upload_validation(client, tenant, name, data, form, status, code):
    resp = await upload(client, tenant.headers_a, name=name, data=data, **form)
    assert resp.status_code == status, resp.text
    assert resp.json()["error"]["code"] == code


async def test_delete_removes_document_and_vectors(client, db_session, tenant, memory_deps):
    doc = (await upload(client, tenant.headers_a)).json()
    await run_job(db_session, doc["id"])
    assert await count(memory_deps, tenant.a) == 3
    resp = await client.delete(f"/knowledge/documents/{doc['id']}", headers=tenant.headers_a)
    assert resp.status_code == 204
    assert await count(memory_deps, tenant.a) == 0
    assert (await client.get("/knowledge/documents", headers=tenant.headers_a)).json()["total"] == 0


async def test_delete_keeps_the_document_when_the_store_is_down(
    client, db_session, tenant, memory_deps, monkeypatch
):
    doc = (await upload(client, tenant.headers_a)).json()
    await run_job(db_session, doc["id"])

    async def down(*args, **kwargs):
        raise VectorStoreError("Cannot reach Qdrant.")

    monkeypatch.setattr(memory_deps.store, "delete", down)
    resp = await client.delete(f"/knowledge/documents/{doc['id']}", headers=tenant.headers_a)
    assert resp.status_code == 503
    assert await db_session.get(KnowledgeDocument, uuid.UUID(doc["id"])) is not None


async def test_api_is_workspace_scoped(client, db_session, tenant):
    doc = (await upload(client, tenant.headers_a)).json()
    await run_job(db_session, doc["id"])
    await client.post(
        f"/knowledge/documents/{doc['id']}/approval",
        json={"approved": True},
        headers=tenant.headers_a,
    )
    base = f"/knowledge/documents/{doc['id']}"
    for method, path, body in (
        ("get", base, None),
        ("delete", base, None),
        ("post", f"{base}/reindex", None),
        ("post", f"{base}/approval", {"approved": False}),
    ):
        resp = await client.request(method, path, json=body, headers=tenant.headers_b)
        assert resp.status_code == 404, (method, path)
    listed = (await client.get("/knowledge/documents", headers=tenant.headers_b)).json()
    assert listed["total"] == 0
    found = await client.post(
        "/knowledge/search", json={"query": "onboarding take"}, headers=tenant.headers_b
    )
    assert found.json()["answerable"] is False and found.json()["near_misses"] == []


async def test_failed_job_shows_as_failed(client, db_session, tenant):
    doc = (await upload(client, tenant.headers_a)).json()
    document = await db_session.get(KnowledgeDocument, uuid.UUID(doc["id"]))
    job = await db_session.get(Job, document.job_id)
    job.status, job.error = "failed", "worker crashed"
    await db_session.commit()
    listed = (await client.get("/knowledge/documents", headers=tenant.headers_a)).json()
    assert listed["items"][0]["status"] == "failed"
    assert listed["items"][0]["error"] == "worker crashed"


async def test_job_marks_document_failed_after_last_attempt(
    client, db_session, tenant, memory_deps, monkeypatch
):
    doc = (await upload(client, tenant.headers_a)).json()

    async def broken(texts, *, kind="document"):
        raise EmbeddingError("The embedding API is unavailable (503) after retries.")

    monkeypatch.setattr(memory_deps.embedder, "embed", broken)
    document = await db_session.get(KnowledgeDocument, uuid.UUID(doc["id"]))
    job = await db_session.get(Job, document.job_id)
    assert await process_job(db_session, job.id, 1) == "retry"
    assert await process_job(db_session, job.id, job.max_tries) == "succeeded"
    await db_session.refresh(document)
    assert document.status == "failed" and "unavailable" in document.error


async def test_config_endpoint_and_unavailable_providers(client, tenant, monkeypatch):
    config = (await client.get("/knowledge/config", headers=tenant.headers_a)).json()
    assert config["available"] is True and config["embedding_model"] == "fake-hash"
    assert "faq" in config["doc_types"] and "education" in config["industries"]
    assert "unknown" not in config["industries"]

    def broken(settings):
        raise EmbeddingError("EMBEDDING_PROVIDER=openai needs EMBEDDING_API_KEY in backend/.env.")

    monkeypatch.setattr("app.api.knowledge.knowledge_deps", broken)
    config = (await client.get("/knowledge/config", headers=tenant.headers_a)).json()
    assert config["available"] is False and "EMBEDDING_API_KEY" in config["problem"]
    resp = await upload(client, tenant.headers_a)
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "knowledge_unavailable"


# --- Company knowledge import and industry packs (5E) -------------------------------------------


def company_dir(tmp_path, files):
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    return tmp_path


FILLED = """---
title: Pricing policy
doc_type: pricing_policy
---
# Pricing policy

## Plans

The basic plan costs 400 per month.
"""


async def test_company_import_skips_todo_files_and_is_idempotent(
    db_session, tenant, memory_deps, tmp_path
):
    from app.services.company_knowledge import import_company_files

    root = company_dir(
        tmp_path,
        {
            "pricing_policy.md": FILLED,
            "faq.md": "---\ntitle: FAQ\ndoc_type: faq\n---\n# FAQ\n\nTODO: write answers\n",
            "broken.md": "# no front matter\n",
            "wrong_type.md": "---\ntitle: X\ndoc_type: memo\n---\nbody\n",
        },
    )
    first = {
        r.path.rsplit("/", 1)[-1]: r
        for r in await import_company_files(db_session, tenant.a, memory_deps, root=root)
    }
    assert first["pricing_policy.md"].outcome == "created"
    assert first["pricing_policy.md"].chunks == 1
    assert first["faq.md"].outcome == "skipped_todo"
    assert first["broken.md"].outcome == "invalid"
    assert "Document type" in first["wrong_type.md"].message

    document = await db_session.get(KnowledgeDocument, first["pricing_policy.md"].document_id)
    assert document.source == "company_file"
    assert document.source_path == "knowledge/company/pricing_policy.md"
    assert document.status == "indexed" and document.approved is False
    assert "title:" not in document.text

    again = await import_company_files(db_session, tenant.a, memory_deps, root=root)
    assert {r.outcome for r in again if r.path.endswith("pricing_policy.md")} == {"unchanged"}

    (root / "pricing_policy.md").write_text(FILLED.replace("400", "450"), encoding="utf-8")
    updated = await import_company_files(
        db_session, tenant.a, memory_deps, root=root, approve=True, user_id=tenant.user.id
    )
    assert {r.outcome for r in updated if r.path.endswith("pricing_policy.md")} == {"updated"}
    await db_session.refresh(document)
    assert document.version == 2 and document.approved is True
    result = await retrieve(db_session, tenant.a, "basic plan price per month", memory_deps)
    assert result.answerable and "450" in result.chunks[0].text
    # The other workspace has its own copy only once it imports.
    assert (await retrieve(db_session, tenant.b, "basic plan", memory_deps)).answerable is False


def test_shipped_company_templates_parse_and_still_need_filling():
    from app.services.company_knowledge import COMPANY_DIR, parse_company_file

    names = {p.name for p in COMPANY_DIR.glob("*.md")}
    assert {
        "company_profile.md",
        "services.md",
        "pricing_policy.md",
        "security_privacy.md",
        "faq.md",
        "institute_os_capabilities.md",
        "case_studies.md",
    } <= names
    for path in COMPANY_DIR.glob("*.md"):
        parsed = parse_company_file(path)
        assert parsed.title and parsed.doc_type


async def test_industry_packs_api_labels_hypotheses(client, tenant):
    listed = await client.get("/industry-packs", headers=tenant.headers_a)
    assert listed.status_code == 200
    body = listed.json()
    assert body["kind"] == "hypotheses" and "hypotheses" in body["note"]
    assert [p["industry"] for p in body["items"]][-1] == "generic"

    pack = (await client.get("/industry-packs/education", headers=tenant.headers_a)).json()
    assert pack["kind"] == "hypotheses" and pack["fallback"] is False
    assert pack["pain_points"] and all(p["status"] == "hypothesis" for p in pack["pain_points"])
    assert {"admissions", "accounts"} <= {d["id"] for d in pack["departments"]}

    missing = await client.get("/industry-packs/retail", headers=tenant.headers_a)
    assert missing.status_code == 404
    fallback = await client.get("/industry-packs/retail?fallback=true", headers=tenant.headers_a)
    assert fallback.json()["industry"] == "generic" and fallback.json()["fallback"] is True
    assert fallback.json()["requested_industry"] == "retail"
    assert (await client.get("/industry-packs")).status_code == 401
