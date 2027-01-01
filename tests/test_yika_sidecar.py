# -*- coding: utf-8 -*-
"""R1：忆卡 RAG sidecar 接口（POST /api/index、POST /api/retrieve）。

这组测试只走公开 HTTP seam，用真实 Chroma（tmp_path 下的 PersistentClient）和一个
确定性的假 embedding 函数：

- 不加载 BGE 模型、不调 LLM（假向量只看关键词计数，相关文本距离近、无关文本距离远）；
- 不碰真实 chroma_db/、state/、uploads/（全部在 tmp_path 下隔离）。
"""
import base64
import json

import pytest
from chromadb.api.types import EmbeddingFunction
from fastapi.testclient import TestClient

import src.config as config
import src.retrieval as retrieval
import src.server as server


class _YikaEF(EmbeddingFunction):
    """确定性假向量：关键词计数归一化。相关文本 L2 距离小，无关文本距离 ≈ √2。"""

    def __init__(self):
        pass

    def __call__(self, input):
        vectors = []
        for text in input:
            vec = [
                float(text.count("TCP")),
                float(text.count("握手")),
                float(text.count("二叉树")),
                float(text.count("操作系统")),
                0.01,
            ]
            norm = sum(x * x for x in vec) ** 0.5
            vectors.append([x / norm for x in vec])
        return vectors

    @staticmethod
    def name():
        return "yika-test-ef"

    @staticmethod
    def get_config():
        return {}

    @staticmethod
    def build_from_config(cfg):
        return _YikaEF()


@pytest.fixture(autouse=True)
def _isolated_chroma(tmp_path, monkeypatch):
    import chromadb

    client = chromadb.PersistentClient(path=str(tmp_path / "chroma"))
    monkeypatch.setattr(retrieval, "_chroma_client", client)
    monkeypatch.setattr(retrieval, "_embedding_fn", _YikaEF())
    # 假向量下相关文本距离 0、无关文本距离 ≈√2；阈值用项目默认 0.55 即可区分。
    monkeypatch.setattr(retrieval, "MAX_DISTANCE", 0.55)


@pytest.fixture()
def http():
    return TestClient(server.app)


def _block(block_id=101, text="TCP 三次握手用于建立连接。", document_id=8, order=1,
           name="计算机网络.pptx", source_ref="slide 3"):
    return {
        "document_block_id": block_id,
        "document_id": document_id,
        "block_order": order,
        "document_name": name,
        "source_ref": source_ref,
        "text": text,
    }


def _index(http, blocks, collection="yika_kb_1", job=12):
    return http.post("/api/index", json={
        "collection": collection,
        "import_job_id": job,
        "blocks": blocks,
    })


def _retrieve(http, query="TCP 握手", collection="yika_kb_1", **extra):
    body = {"collection": collection, "query": query}
    body.update(extra)
    return http.post("/api/retrieve", json=body)


def test_index_then_retrieve_returns_hit_with_source_metadata(http):
    resp = _index(http, [_block()])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["collection"] == "yika_kb_1"
    assert body["import_job_id"] == 12
    assert body["block_count"] == 1
    assert body["chunk_count"] == 1

    resp = _retrieve(http, "TCP 握手", import_job_id=12, top_k=5)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["collection"] == "yika_kb_1"
    assert body["total"] == len(body["hits"]) == 1
    hit = body["hits"][0]
    assert "三次握手" in hit["text"]
    assert hit["document_block_id"] == 101
    assert hit["document_id"] == 8
    assert hit["import_job_id"] == 12
    assert hit["block_order"] == 1
    assert hit["chunk_index"] == 0
    assert hit["document_name"] == "计算机网络.pptx"
    assert hit["source_ref"] == "slide 3"
    assert isinstance(hit["distance"], float)


def test_retrieve_filters_to_requested_import_job(http):
    _index(http, [_block(101, "TCP 三次握手用于建立连接。", order=1)], job=12)
    _index(http, [_block(201, "TCP 三次握手和四次挥手。", order=2)], job=13)

    only_12 = _retrieve(http, "TCP 握手", import_job_id=12, top_k=5).json()
    assert {h["import_job_id"] for h in only_12["hits"]} == {12}
    assert [h["document_block_id"] for h in only_12["hits"]] == [101]

    both = _retrieve(http, "TCP 握手", top_k=5).json()
    assert {h["import_job_id"] for h in both["hits"]} == {12, 13}
    assert len(both["hits"]) == 2


def test_reindex_replaces_only_that_import_jobs_vectors(http):
    _index(http, [_block(101, "TCP 三次握手。", order=1),
                  _block(102, "TCP 握手后建立连接。", order=2)], job=12)
    _index(http, [_block(201, "二叉树遍历。", order=1)], job=13)
    assert retrieval._get_client().get_collection("yika_kb_1").count() == 3

    # 重新索引 job 12：只剩 block 101，旧的 block 102 向量必须被清掉
    resp = _index(http, [_block(101, "TCP 三次握手。", order=1)], job=12)
    assert resp.status_code == 200
    collection = retrieval._get_client().get_collection("yika_kb_1")
    assert collection.count() == 2
    docs = collection.get(where={"import_job_id": 12})["metadatas"]
    assert {m["document_block_id"] for m in docs} == {101}

    # job 13 的向量不受影响
    only_13 = _retrieve(http, "二叉树", import_job_id=13, top_k=5).json()
    assert {h["document_block_id"] for h in only_13["hits"]} == {201}


def test_index_with_empty_blocks_clears_only_that_jobs_vectors(http):
    _index(http, [_block(101, "TCP 三次握手。")], job=12)
    _index(http, [_block(201, "TCP 三次握手。")], job=13)
    resp = _index(http, [], job=12)
    assert resp.status_code == 200
    assert resp.json()["chunk_count"] == 0
    assert _retrieve(http, "TCP 握手", import_job_id=12).json()["hits"] == []
    assert len(_retrieve(http, "TCP 握手", import_job_id=13).json()["hits"]) == 1


def test_long_block_is_chunked_with_increasing_chunk_index(http):
    long_text = "TCP 三次握手用于建立连接。" * 80
    resp = _index(http, [_block(101, long_text)])
    assert resp.status_code == 200, resp.text
    assert resp.json()["block_count"] == 1
    assert resp.json()["chunk_count"] > 1

    hits = _retrieve(http, "TCP 握手", import_job_id=12, top_k=10).json()["hits"]
    indexes = {h["chunk_index"] for h in hits}
    assert 0 in indexes and 1 in indexes
    assert {h["document_block_id"] for h in hits} == {101}
    assert len({h["chunk_index"] for h in hits}) == len(hits), "同一块的 chunk 不重复"


def test_retrieve_respects_top_k_and_distance_threshold(http):
    _index(http, [
        _block(101, "TCP 三次握手。", order=1),
        _block(102, "TCP 握手建立连接。", order=2),
        _block(103, "TCP 三次握手与握手超时。", order=3),
        _block(104, "二叉树遍历。", order=4),
    ])
    hits = _retrieve(http, "TCP 握手", import_job_id=12, top_k=2).json()["hits"]
    assert len(hits) == 2
    assert hits == sorted(hits, key=lambda h: h["distance"])

    # top_k 给到 10（超过候选数）时，无关块仍必须被距离阈值挡掉，不能全塞回来
    all_hits = _retrieve(http, "TCP 握手", import_job_id=12, top_k=10).json()["hits"]
    assert len(all_hits) == 3
    assert all(h["document_block_id"] != 104 for h in all_hits), "无关的块被距离阈值挡掉"
    assert all(h["distance"] <= 0.55 for h in all_hits)


def test_retrieve_unknown_collection_returns_empty_hits(http):
    resp = _retrieve(http, "TCP 握手", collection="yika_kb_404")
    assert resp.status_code == 200
    assert resp.json()["hits"] == []
    assert resp.json()["total"] == 0


def test_delete_removes_the_yika_collection_and_is_idempotent(http):
    _index(http, [_block()])
    assert len(_retrieve(http, "TCP 握手", import_job_id=12).json()["hits"]) == 1

    resp = http.post("/api/delete", json={"collection": "yika_kb_1"})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"collection": "yika_kb_1", "deleted": True}
    assert _retrieve(http, "TCP 握手", import_job_id=12).json()["hits"] == []
    assert "yika_kb_1" not in [c.name for c in retrieval._get_client().list_collections()]

    again = http.post("/api/delete", json={"collection": "yika_kb_1"})
    assert again.status_code == 200
    assert again.json() == {"collection": "yika_kb_1", "deleted": False}


@pytest.mark.parametrize("collection", ["kb_existing", "yika_kb_", "", "yika_kb_1;drop"])
def test_delete_rejects_invalid_collection_names(http, collection):
    resp = http.post("/api/delete", json={"collection": collection})
    assert resp.status_code == 400, resp.text
    assert "error" in resp.json()


def test_index_with_empty_blocks_does_not_create_a_missing_collection(http):
    resp = _index(http, [], collection="yika_kb_404", job=12)
    assert resp.status_code == 200
    assert resp.json()["chunk_count"] == 0
    names = [c.name for c in retrieval._get_client().list_collections()]
    assert "yika_kb_404" not in names


def test_optional_source_fields_default_safely(http):
    resp = _index(http, [{
        "document_block_id": 101, "document_id": 8, "block_order": 0,
        "text": "TCP 三次握手用于建立连接。",
    }])
    assert resp.status_code == 200, resp.text
    hit = _retrieve(http, "TCP 握手", import_job_id=12).json()["hits"][0]
    assert hit["document_name"] == "未知文件"
    assert hit["source_ref"] == ""


def test_failed_reindex_keeps_the_old_vectors(http, monkeypatch):
    _index(http, [_block(101, "TCP 三次握手。", order=1)], job=12)

    class _ExplodingEF(_YikaEF):
        def __call__(self, input):
            if any("BOOM" in text for text in input):
                raise RuntimeError("embedding failed")
            return super().__call__(input)

    monkeypatch.setattr(retrieval, "_embedding_fn", _ExplodingEF())
    resp = _index(http, [_block(101, "BOOM 替换内容", order=1)], job=12)
    assert resp.status_code == 503
    assert "error" in resp.json()

    monkeypatch.setattr(retrieval, "_embedding_fn", _YikaEF())
    hits = _retrieve(http, "TCP 握手", import_job_id=12).json()["hits"]
    assert len(hits) == 1
    assert "三次握手" in hits[0]["text"], "写入失败时旧向量必须还在"


@pytest.mark.parametrize("collection", ["kb_existing", "yika_kb_", "", "yika_kb_1;drop", "yika_kb_a b"])
def test_collection_must_use_yika_kb_prefix(http, collection):
    resp = _index(http, [_block()], collection=collection)
    assert resp.status_code == 400
    assert "error" in resp.json()
    resp = _retrieve(http, collection=collection)
    assert resp.status_code == 400
    assert "error" in resp.json()


@pytest.mark.parametrize("payload", [
    {"collection": "yika_kb_1", "blocks": [_block()]},                       # 缺 import_job_id
    {"collection": "yika_kb_1", "import_job_id": 12},                        # 缺 blocks
    {"collection": "yika_kb_1", "import_job_id": 12, "blocks": "not-list"},
    {"collection": "yika_kb_1", "import_job_id": "12", "blocks": [_block()]},
    {"collection": "yika_kb_1", "import_job_id": True, "blocks": [_block()]},
    {"collection": "yika_kb_1", "import_job_id": 12, "blocks": [{"text": "x"}]},
    {"collection": "yika_kb_1", "import_job_id": 12,
     "blocks": [{**_block(), "text": "   "}]},
    {"collection": "yika_kb_1", "import_job_id": 12,
     "blocks": [{**_block(), "text": 123}]},
])
def test_index_rejects_bad_payloads(http, payload):
    resp = http.post("/api/index", json=payload)
    assert resp.status_code == 400, resp.text
    assert "error" in resp.json()


@pytest.mark.parametrize("payload", [
    {"collection": "yika_kb_1"},                                  # 缺 query
    {"collection": "yika_kb_1", "query": "  "},
    {"collection": "yika_kb_1", "query": 123},
    {"collection": "yika_kb_1", "query": "x", "top_k": 0},
    {"collection": "yika_kb_1", "query": "x", "top_k": 51},
    {"collection": "yika_kb_1", "query": "x", "top_k": "5"},
    {"collection": "yika_kb_1", "query": "x", "import_job_id": "12"},
])
def test_retrieve_rejects_bad_payloads(http, payload):
    resp = http.post("/api/retrieve", json=payload)
    assert resp.status_code == 400, resp.text
    assert "error" in resp.json()


def test_lone_surrogate_is_stripped_before_indexing(http):
    # httpx 自身用 ensure_ascii=False 编码，发不出孤立代理字符；手工拼转义后的 JSON 原始字节，
    # 模拟 Java 侧 JSON（\ud800）到达服务端的真实形态。
    raw = json.dumps({
        "collection": "yika_kb_1", "import_job_id": 12,
        "blocks": [_block(101, "TCP 三次握手\ud800 用于建立连接。")],
    }, ensure_ascii=True).encode("utf-8")
    assert b"\\ud800" in raw
    resp = http.post("/api/index", content=raw,
                     headers={"Content-Type": "application/json"})
    assert resp.status_code == 200, resp.text
    text = _retrieve(http, "TCP 握手", import_job_id=12).json()["hits"][0]["text"]
    assert "\ud800" not in text
    assert "三次握手" in text


def test_new_endpoints_require_basic_auth_when_token_is_configured(http, monkeypatch):
    monkeypatch.setattr(config, "AUTH_TOKEN", "s3cret-token")
    assert _index(http, [_block()]).status_code == 401
    assert _retrieve(http, "TCP 握手").status_code == 401

    raw = base64.b64encode(b"yika:s3cret-token").decode("ascii")
    headers = {"Authorization": "Basic " + raw}
    resp = http.post("/api/index", headers=headers, json={
        "collection": "yika_kb_1", "import_job_id": 12, "blocks": [_block()],
    })
    assert resp.status_code == 200, resp.text
    resp = http.post("/api/retrieve", headers=headers, json={
        "collection": "yika_kb_1", "query": "TCP 握手", "import_job_id": 12,
    })
    assert resp.status_code == 200, resp.text


# ── 混合检索（YIKA_HYBRID_ENABLED）────────────────────────────────────

def test_hybrid_off_keeps_keyword_only_chunks_out(http):
    # 查询“三次”不在 _YikaEF 的维度里 → 向量距离 > 0.55 被闸门挡掉；只有关键词能命中。
    _index(http, [_block(101, "TCP 三次握手用于建立连接。")])
    assert _retrieve(http, "三次", import_job_id=12).json()["hits"] == []


def test_hybrid_on_recovers_keyword_only_hit_with_null_distance(http, monkeypatch):
    monkeypatch.setattr(retrieval, "YIKA_HYBRID_ENABLED", True)
    _index(http, [_block(101, "TCP 三次握手用于建立连接。")])
    hits = _retrieve(http, "三次", import_job_id=12, top_k=5).json()["hits"]
    assert [h["document_block_id"] for h in hits] == [101]
    assert hits[0]["distance"] is None
    assert hits[0]["text"] == "TCP 三次握手用于建立连接。"


def test_hybrid_keyword_path_respects_import_job_filter(http, monkeypatch):
    monkeypatch.setattr(retrieval, "YIKA_HYBRID_ENABLED", True)
    _index(http, [_block(101, "TCP 三次握手。", order=1)], job=12)
    _index(http, [_block(201, "三次握手超时处理。", order=2)], job=13)

    only_12 = _retrieve(http, "三次", import_job_id=12).json()["hits"]
    assert {h["import_job_id"] for h in only_12} == {12}
    assert [h["document_block_id"] for h in only_12] == [101]

    both = _retrieve(http, "三次", top_k=5).json()["hits"]
    assert {h["import_job_id"] for h in both} == {12, 13}
    assert {h["document_block_id"] for h in both} == {101, 201}


def test_hybrid_keeps_vector_hits_and_drops_unrelated_chunks(http, monkeypatch):
    monkeypatch.setattr(retrieval, "YIKA_HYBRID_ENABLED", True)
    _index(http, [
        _block(101, "TCP 三次握手用于建立连接。", order=1),
        _block(102, "二叉树遍历。", order=2),
    ])
    hits = _retrieve(http, "TCP 握手", import_job_id=12, top_k=5).json()["hits"]
    ids = [h["document_block_id"] for h in hits]
    assert 101 in ids and 102 not in ids


def test_hybrid_respects_top_k_and_never_duplicates_chunks(http, monkeypatch):
    monkeypatch.setattr(retrieval, "YIKA_HYBRID_ENABLED", True)
    _index(http, [
        _block(101, "三次握手建立连接。", order=1),
        _block(102, "三次握手超时重传。", order=2),
        _block(103, "三次握手状态机。", order=3),
    ])
    hits = _retrieve(http, "三次", import_job_id=12, top_k=2).json()["hits"]
    assert len(hits) == 2
    assert len({(h["document_block_id"], h["chunk_index"]) for h in hits}) == 2


def test_hybrid_unknown_collection_returns_empty(http, monkeypatch):
    monkeypatch.setattr(retrieval, "YIKA_HYBRID_ENABLED", True)
    resp = _retrieve(http, "三次", collection="yika_kb_404")
    assert resp.status_code == 200
    assert resp.json()["hits"] == []


def test_rrf_merge_rewards_chunks_ranked_by_both_paths():
    # b 在两条路都靠前：1/62 + 1/61 > a 的 1/61 > c 的 1/62
    assert retrieval._rrf_merge([["a", "b"], ["b", "c"]], k=60) == ["b", "a", "c"]


def test_hybrid_collapses_duplicate_toc_and_recalls_heading_slide(http, monkeypatch):
    """重复的“内容导航”页不能占满 top_k，真正以考点为标题的内容页要能被召回。"""
    monkeypatch.setattr(retrieval, "YIKA_HYBRID_ENABLED", True)
    toc = ("Date 内容导航： 1.1 操作系统的目标和作用 1.2 操作系统的发展过程 "
           "1.3 操作系统的基本特征 1.4 操作系统的主要功能")
    blocks = [
        _block(100 + i, toc, order=i + 3, name="操作系统引论.pptx", source_ref=f"slide {i + 7}")
        for i in range(8)
    ]
    blocks.append(_block(
        200, "操作系统的基本特征\n并发与并行：两个或多个事件在同一时间间隔内发生。",
        order=26, name="操作系统引论.pptx", source_ref="slide 26"))
    blocks.extend(
        _block(300 + i, f"操作系统的发展过程 {i}\n第 {i} 节内容。",
               order=30 + i, name="操作系统引论.pptx", source_ref=f"slide {30 + i}")
        for i in range(20)
    )
    _index(http, blocks)

    hits = _retrieve(http, "操作系统的基本特征", top_k=3).json()["hits"]

    assert len(hits) == 3
    assert hits[0]["document_block_id"] == 200
    texts = [hit["text"].strip() for hit in hits]
    assert len(set(texts)) == len(texts)
