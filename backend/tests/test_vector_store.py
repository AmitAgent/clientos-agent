"""5A: vector store contract (memory and, when reachable, real Qdrant) and embedding providers."""

import json
import os
import uuid

import httpx
import pytest

from app.core.config import Settings
from app.integrations.embeddings.base import (
    EmbeddingError,
    available_embedding_providers,
    get_embedding_provider,
)
from app.integrations.embeddings.fake import FakeEmbeddingProvider, fake_vector
from app.integrations.embeddings.openai_compatible import OpenAICompatibleEmbeddings
from app.integrations.vector.base import (
    VectorPoint,
    VectorStoreError,
    available_vector_stores,
    collection_name,
    get_vector_store,
)
from app.integrations.vector.memory import MemoryVectorStore
from app.integrations.vector.qdrant import QdrantVectorStore, build_filter

QDRANT_URL = os.environ.get("QDRANT_URL", "http://127.0.0.1:6333")
WS_A = uuid.uuid4()
WS_B = uuid.uuid4()
DIMS = 64


def _qdrant_up() -> bool:
    try:
        return httpx.get(f"{QDRANT_URL}/readyz", timeout=1).status_code == 200
    except httpx.HTTPError:
        return False


QDRANT_UP = _qdrant_up()


@pytest.fixture(params=["memory", "qdrant"])
async def store(request):
    """Each contract test runs against the in-process store and against a real Qdrant."""
    collection = f"test_{uuid.uuid4().hex[:12]}"
    if request.param == "memory":
        yield MemoryVectorStore(), collection
        return
    if not QDRANT_UP:
        if os.environ.get("CI"):
            pytest.fail(f"Qdrant is not reachable at {QDRANT_URL}")
        pytest.skip(f"Qdrant is not running at {QDRANT_URL} (start it with make infra-up)")
    qdrant = QdrantVectorStore(QDRANT_URL)
    yield qdrant, collection
    await qdrant.drop_collection(collection)


def point(text: str, **payload) -> VectorPoint:
    return VectorPoint(uuid.uuid4(), fake_vector(text, DIMS), {"text": text, **payload})


async def seeded(store):
    vs, col = store
    await vs.ensure_collection(col, DIMS)
    await vs.upsert(
        col,
        WS_A,
        [
            point("school fees and admission dates", document_id="d1", doc_type="faq"),
            point("clinic opening hours", document_id="d2", doc_type="faq", industry="healthcare"),
            point("pricing policy for schools", document_id="d3", doc_type="pricing"),
        ],
    )
    await vs.upsert(
        col, WS_B, [point("school fees and admission dates", document_id="d9", doc_type="faq")]
    )
    return vs, col


async def test_search_returns_only_the_callers_workspace(store):
    vs, col = await seeded(store)
    query = fake_vector("school admission fees", DIMS)
    hits_a = await vs.search(col, WS_A, query, limit=10)
    hits_b = await vs.search(col, WS_B, query, limit=10)
    assert {h.payload["document_id"] for h in hits_a} == {"d1", "d2", "d3"}
    assert [h.payload["document_id"] for h in hits_b] == ["d9"]
    assert all(h.payload["workspace_id"] == str(WS_A) for h in hits_a)
    assert hits_a[0].payload["document_id"] == "d1"
    assert hits_a[0].score > hits_a[-1].score


async def test_search_in_an_empty_workspace_finds_nothing(store):
    vs, col = await seeded(store)
    assert await vs.search(col, uuid.uuid4(), fake_vector("school fees", DIMS)) == []


async def test_upsert_overwrites_a_forged_workspace_in_the_payload(store):
    vs, col = store
    await vs.ensure_collection(col, DIMS)
    forged = point("forged", workspace_id=str(WS_B), document_id="x")
    await vs.upsert(col, WS_A, [forged])
    assert await vs.count(col, WS_B) == 0
    assert await vs.count(col, WS_A) == 1


async def test_filters_and_none_matching_missing_keys(store):
    vs, col = await seeded(store)
    query = fake_vector("school", DIMS)
    faq = await vs.search(col, WS_A, query, filters={"doc_type": "faq"})
    assert {h.payload["document_id"] for h in faq} == {"d1", "d2"}
    several = await vs.search(col, WS_A, query, filters={"document_id": ["d1", "d3"]})
    assert {h.payload["document_id"] for h in several} == {"d1", "d3"}
    generic = await vs.search(col, WS_A, query, filters={"industry": ["education", None]})
    assert {h.payload["document_id"] for h in generic} == {"d1", "d3"}


async def test_min_score_drops_weak_matches(store):
    vs, col = await seeded(store)
    hits = await vs.search(
        col, WS_A, fake_vector("school fees admission dates", DIMS), min_score=0.5
    )
    assert [h.payload["document_id"] for h in hits] == ["d1"]


async def test_delete_and_set_payload_stay_in_the_workspace(store):
    vs, col = await seeded(store)
    await vs.set_payload(col, WS_A, {"document_id": "d1"}, {"approved": False})
    hits = await vs.search(col, WS_A, fake_vector("school", DIMS), filters={"document_id": "d1"})
    assert hits[0].payload["approved"] is False
    await vs.delete(col, WS_A, {"doc_type": "faq"})
    assert await vs.count(col, WS_A) == 1
    assert await vs.count(col, WS_B) == 1  # same doc_type in workspace B is untouched


async def test_calls_need_a_workspace_and_a_filter(store):
    vs, col = await seeded(store)
    with pytest.raises(ValueError):
        await vs.search(col, None, fake_vector("x", DIMS))  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        await vs.search(col, WS_A, fake_vector("x", DIMS), filters={"workspace_id": str(WS_B)})
    with pytest.raises(ValueError):
        await vs.delete(col, WS_A, {})
    with pytest.raises(ValueError):
        await vs.set_payload(col, WS_A, {}, {"approved": True})


async def test_dimension_mismatch_is_refused(store):
    vs, col = await seeded(store)
    fresh = QdrantVectorStore(QDRANT_URL) if isinstance(vs, QdrantVectorStore) else vs
    with pytest.raises(VectorStoreError, match="dimensions"):
        await fresh.ensure_collection(col, DIMS * 2)


async def test_missing_collection_searches_empty_and_deletes_quietly(store):
    vs, col = store
    assert await vs.search(col, WS_A, fake_vector("x", DIMS)) == []
    assert await vs.count(col, WS_A) == 0
    await vs.delete(col, WS_A, {"document_id": "x"})
    await vs.set_payload(col, WS_A, {"document_id": "x"}, {"approved": True})


def test_qdrant_filter_always_carries_the_workspace():
    built = build_filter("w", {"doc_type": "faq", "industry": ["a", None], "id": ["x", "y"]})
    assert built["must"][0] == {"key": "workspace_id", "match": {"value": "w"}}
    assert {"key": "doc_type", "match": {"value": "faq"}} in built["must"]
    assert {"key": "id", "match": {"any": ["x", "y"]}} in built["must"]
    nullable = built["must"][2]["should"]
    assert {"is_null": {"key": "industry"}} in nullable


async def test_unreachable_qdrant_gives_a_clear_error():
    vs = QdrantVectorStore("http://127.0.0.1:9")
    with pytest.raises(VectorStoreError, match="make infra-up"):
        await vs.ensure_collection("x", 8)


def test_collection_names_include_model_and_dimensions():
    assert (
        collection_name("clientos", "knowledge", "text-embedding-3-small", 1536)
        == "clientos_knowledge_text_embedding_3_small_1536"
    )
    assert collection_name("ClientOS", "knowledge", "fake-hash", 256) == (
        "clientos_knowledge_fake_hash_256"
    )


def test_registries_list_builtin_adapters(settings: Settings):
    assert {"memory", "qdrant"} <= set(available_vector_stores())
    assert {"fake", "openai"} <= set(available_embedding_providers())
    assert get_vector_store(settings, "memory") is get_vector_store(settings, "memory")
    with pytest.raises(VectorStoreError, match="Unknown vector store"):
        get_vector_store(settings, "pinecone")
    with pytest.raises(EmbeddingError, match="Unknown embedding provider"):
        get_embedding_provider(settings, "nope")


# --- Embeddings ---------------------------------------------------------------------------------


async def test_fake_embeddings_are_deterministic_and_normalized():
    provider = FakeEmbeddingProvider(dimensions=DIMS)
    first = await provider.embed(["Admission fees for class 5", ""])
    second = await provider.embed(["Admission fees for class 5"], kind="query")
    assert first.vectors[0] == second.vectors[0]
    assert abs(sum(v * v for v in first.vectors[0]) - 1) < 1e-9
    assert first.vectors[1] == [0.0] * DIMS
    assert first.cost_usd == 0.0
    assert provider.calls[1][1] == "query"


def _cos(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_fake_embeddings_rank_shared_words_higher():
    query = fake_vector("what are the admission fees", 256)
    related = fake_vector("Admission fees are paid each term.", 256)
    unrelated = fake_vector("The clinic opens at nine.", 256)
    assert _cos(query, related) > 0.4
    assert abs(_cos(query, unrelated)) < 0.2


def test_fake_provider_uses_configured_dimensions(settings: Settings):
    assert get_embedding_provider(settings).dimensions == 256
    sized = settings.model_copy(update={"embedding_dimensions": 32})
    assert get_embedding_provider(sized).dimensions == 32


def _openai(handler, **kwargs) -> OpenAICompatibleEmbeddings:
    async def no_sleep(_: float) -> None:
        return None

    options = {
        "model": "text-embedding-3-small",
        "dimensions": 3,
        "send_dimensions": True,
        "usd_per_mtok": 0.02,
        "batch_size": 2,
    }
    options.update(kwargs)
    return OpenAICompatibleEmbeddings(
        "sk-secret", transport=httpx.MockTransport(handler), sleep=no_sleep, **options
    )


async def test_openai_adapter_batches_orders_and_prices():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        assert request.headers["authorization"] == "Bearer sk-secret"
        assert request.url.path == "/v1/embeddings"
        rows = [
            {"index": i, "embedding": [float(len(t)), 0.0, 1.0]}
            for i, t in enumerate(body["input"])
        ]
        rows.reverse()  # the API may answer out of order
        return httpx.Response(200, json={"data": rows, "usage": {"prompt_tokens": 1000}})

    result = await _openai(handler).embed(["a", "bb", "ccc"])
    assert [v[0] for v in result.vectors] == [1.0, 2.0, 3.0]
    assert [len(b["input"]) for b in seen] == [2, 1]
    assert seen[0]["dimensions"] == 3 and seen[0]["model"] == "text-embedding-3-small"
    assert result.input_tokens == 2000
    assert result.cost_usd == pytest.approx(0.00004)
    assert result.calls == 2


async def test_openai_adapter_retries_rate_limits_then_succeeds():
    answers = iter(
        [
            httpx.Response(429, headers={"retry-after": "0"}),
            httpx.Response(503),
            httpx.Response(200, json={"data": [{"index": 0, "embedding": [1, 2, 3]}]}),
        ]
    )
    result = await _openai(lambda _: next(answers)).embed(["x"])
    assert result.vectors == [[1.0, 2.0, 3.0]]
    assert result.calls == 3


@pytest.mark.parametrize(
    ("status", "body", "message"),
    [
        (401, {"error": {"message": "bad key sk-secret"}}, "rejected the key"),
        (400, {"error": {"message": "input too long"}}, "input too long"),
        (503, {}, "unavailable"),
    ],
)
async def test_openai_adapter_errors_are_safe(status, body, message):
    adapter = _openai(lambda _: httpx.Response(status, json=body), max_attempts=2)
    with pytest.raises(EmbeddingError, match=message) as caught:
        await adapter.embed(["x"])
    assert "sk-secret" not in str(caught.value)


async def test_openai_adapter_rejects_wrong_dimensions():
    adapter = _openai(
        lambda _: httpx.Response(200, json={"data": [{"index": 0, "embedding": [1]}]})
    )
    with pytest.raises(EmbeddingError, match="EMBEDDING_DIMENSIONS"):
        await adapter.embed(["x"])


def test_openai_factory_needs_a_key_and_knows_model_sizes(settings: Settings):
    real = settings.model_copy(update={"embedding_provider": "openai"})
    with pytest.raises(EmbeddingError, match="EMBEDDING_API_KEY"):
        get_embedding_provider(real)
    from pydantic import SecretStr

    keyed = real.model_copy(update={"embedding_api_key": SecretStr("k")})
    assert get_embedding_provider(keyed).dimensions == 1536
    custom = keyed.model_copy(update={"embedding_model": "nomic-embed"})
    with pytest.raises(EmbeddingError, match="EMBEDDING_DIMENSIONS"):
        get_embedding_provider(custom)
