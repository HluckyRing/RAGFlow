# 忆卡 RAG sidecar 混合检索 实现计划

> **面向 AI 代理的工作者：** 必需子技能：使用 superpowers:subagent-driven-development（推荐）或 superpowers:executing-plans 逐任务实现此计划。步骤使用复选框（`- [ ]`）语法来跟踪进度。

**目标：** 给忆卡 `/api/retrieve` 增加“向量 + 关键词、RRF 融合”的混合检索，解决“问题里出现了资料原词却搜不到”的问题；默认关、实现不变，忆卡侧用 `YIKA_HYBRID_ENABLED=1` 打开。

**架构：** 只改 sidecar 的 `src/retrieval.py`：`yika_retrieve` 在原有单探针向量检索之后，对同一集合（有 `import_job_id` 时同一导入任务）的 chunk 做中文 2/3-gram 关键词打分（复用现成 `_keyword_scores`），两路各取 `top_k`，用 RRF（复用 `RRF_K=60`）按名次融合后取 `top_k`。向量路仍过 `MAX_DISTANCE` 闸门；关键词路只在有实义词命中时进候选，纯关键词命中 `distance=null`。HTTP 契约字段不变，忆卡 Java 侧零改动。

**技术栈：** Python 3.11 / FastAPI / ChromaDB / pytest；Docker Compose 本地镜像 `ragflow:local`。

**不在本次范围：** 查询改写、拆问、HyDE、rerank、多轮、改忆卡 Java 代码、调 `MAX_DISTANCE`。

**提交约定：** 仓库 AGENTS 要求“提交信息先给用户确认”，所以计划里的 commit 步骤须等用户确认提交信息后再执行；用户未要求推送就不推。

---

## 文件结构

- 修改：`src/config.py` —— 新增 `YIKA_HYBRID_ENABLED` 开关（默认关）。
- 修改：`src/retrieval.py` —— 新增 `_yika_hit`、`_rrf_merge`、`_yika_keyword_candidates`，改写 `yika_retrieve`。
- 修改：`tests/conftest.py` —— autouse 隔离，测试默认关闭混合检索（本机 `.env` 可能已打开）。
- 修改：`tests/test_yika_sidecar.py` —— 新增混合检索用例（默认关、关键词救回、import_job 过滤、top_k/去重、RRF 排序）。
- 修改：`docs/rag-sidecar.md`、`README.md`、`.env.example` —— 行为与开关说明；`README.md` 的测试条数由 `scripts/sync_readme.py --write` 生成。
- 本地不改入库：`.env` 追加 `YIKA_HYBRID_ENABLED=1`（`.env` 已被 gitignore）。

---

## 任务 1：开关 + 混合检索实现（TDD）

**文件：**
- 修改：`src/config.py`（在 `DECOMPOSE_ENABLED` 附近加开关）
- 修改：`src/retrieval.py:12-15`（import 开关）、`src/retrieval.py:697-762`（`yika_retrieve`）
- 修改：`tests/conftest.py`（新增 autouse fixture）
- 测试：`tests/test_yika_sidecar.py`

### 步骤 1：写失败测试

在 `tests/conftest.py` 末尾追加：

```python
@pytest.fixture(autouse=True)
def _never_enable_yika_hybrid_by_default(monkeypatch):
    """测试套件里默认关掉忆卡混合检索。

    `YIKA_HYBRID_ENABLED` 默认关，但开发者本机 `.env` 可能把它打开；那会让
    `test_yika_sidecar.py` 里按“纯向量结果”写的用例看到关键词候选。
    要测混合检索的用例自己 monkeypatch 开关，不受这里影响。
    """
    import src.retrieval as retrieval

    monkeypatch.setattr(retrieval, "YIKA_HYBRID_ENABLED", False)
```

在 `tests/test_yika_sidecar.py` 末尾追加：

```python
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
```

### 步骤 2：运行测试确认失败

运行：`.venv\Scripts\python.exe -m pytest tests/test_yika_sidecar.py -q -k "hybrid or rrf"`
预期：FAIL；`AttributeError: ... has no attribute 'YIKA_HYBRID_ENABLED'` 或 `_rrf_merge` 不存在，**关键词救回的用例 hits 为空**。

### 步骤 3：加开关

`src/config.py` 在 `DECOMPOSE_MAX_PARTS` 之后追加：

```python
# 忆卡 sidecar 混合检索（2026-12-30）：向量 + 关键词（中文 2/3-gram）各取 top_k，RRF 融合。
# 默认关：新行为先默认关；忆卡侧在 .env 里设 YIKA_HYBRID_ENABLED=1 后生效。
# 关键词路径只在同一个集合 / 同一个 import_job_id 范围内打分；向量路径仍单独过
# MAX_DISTANCE 闸门；纯关键词命中没有向量距离，distance 返回 null。
YIKA_HYBRID_ENABLED = os.getenv("YIKA_HYBRID_ENABLED", "0").strip().lower() not in ("0", "false", "no", "")
```

### 步骤 4：实现混合检索

`src/retrieval.py` 的 config import 追加 `YIKA_HYBRID_ENABLED`：

```python
from src.config import (logger, client, MODEL_NAME, EMBEDDING_MODEL, COLLECTION_NAME,
                        VECTOR_DB_PATH, TOP_K, MAX_DISTANCE, RERANK_ENABLED, RERANK_MODEL,
                        RERANK_CANDIDATES, RERANK_TOP_N, RERANK_MIN_SCORE,
                        FUSION_ENABLED, RRF_K, FUSION_GATE, SCOPE_FILTER, FUSION_CANDIDATES,
                        YIKA_HYBRID_ENABLED)
```

在 `yika_retrieve` 之前追加三个辅助函数：

```python
def _yika_hit(text, distance, meta):
    """忆卡 /api/retrieve 的单条命中；distance 为 None 表示纯关键词召回。"""
    return {
        "text": text,
        "distance": None if distance is None else float(distance),
        "import_job_id": meta.get("import_job_id"),
        "document_id": meta.get("document_id"),
        "document_block_id": meta.get("document_block_id"),
        "block_order": meta.get("block_order"),
        "chunk_index": meta.get("chunk_index"),
        "document_name": meta.get("document_name") or "未知文件",
        "source_ref": meta.get("source_ref") or "",
    }


def _rrf_merge(ranked_lists, k=RRF_K):
    """倒数排名融合（RRF）：每路第 rank 名得 1/(k+rank) 分，按融合分降序返回 key。

    同分按首次出现顺序（先向量路、后关键词路），保证结果可重复。
    """
    scores = {}
    first_seen = {}
    for ranked in ranked_lists:
        for rank, key in enumerate(ranked, 1):
            first_seen.setdefault(key, len(first_seen))
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)
    return sorted(first_seen, key=lambda key: (-scores[key], first_seen[key]))


def _yika_keyword_candidates(collection, where, query, limit):
    """忆卡关键词路径：在同一集合 / 同一 import_job_id 范围内按词面打分取前 limit 个。

    返回 [(chunk_id, text, metadata)]，只含至少命中一个实义词的片段。
    """
    try:
        kwargs = {"include": ["documents", "metadatas"]}
        if where:
            kwargs["where"] = where
        got = collection.get(**kwargs)
    except Exception as e:                              # noqa: BLE001
        logger.warning("忆卡检索：读取关键词候选失败（%s）", str(e)[:80])
        return []
    ids = got.get("ids") or []
    docs = [doc if isinstance(doc, str) else "" for doc in (got.get("documents") or [])]
    metas = got.get("metadatas") or []
    scored = _keyword_scores(query, docs)
    out = []
    for _score, index in scored[:limit]:
        if index >= len(ids) or index >= len(docs):
            continue
        meta = metas[index] if index < len(metas) and isinstance(metas[index], dict) else {}
        out.append((ids[index], docs[index], meta))
    return out
```

把 `yika_retrieve` 整体替换为：

```python
def yika_retrieve(collection_name, query, top_k=5, import_job_id=None, max_distance=None):
    """在 `yika_kb_*` 集合里检索片段，返回按相关度排序的 `hits`（越小越相关）。

    - 默认（`YIKA_HYBRID_ENABLED=0`）：只做原问题的单探针向量检索，不调用 HyDE / LLM，
      也不走关键词，行为与改造前一致；
    - 开启后（`YIKA_HYBRID_ENABLED=1`）：向量路（距离闸门内）与关键词路（中文 2/3-gram，
      同一集合 / 同一 import_job_id 范围内打分）各取 top_k，按名次做 RRF 融合后取 top_k；
      纯关键词命中的片段没有向量距离，`distance` 为 `None`；
    - `import_job_id` 给了就按 Chroma metadata `where` 过滤（两条路径都生效）；
    - 集合不存在、过滤后无候选、或两条路径都无命中 → 返回 `[]`。
    """
    collection_name = _yika_collection_name(collection_name)
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query 不能为空")
    query = strip_surrogates(query).strip()
    top_k = _yika_require_int(top_k, minimum=1)
    if top_k > 50:
        raise ValueError("top_k 不能超过 50")
    if import_job_id is not None:
        import_job_id = _yika_require_int(import_job_id, minimum=1)
    cutoff = MAX_DISTANCE if max_distance is None else float(max_distance)

    try:
        collection = _get_client().get_collection(
            collection_name, embedding_function=_get_embedding_fn())
    except Exception as e:                             # noqa: BLE001
        logger.info("忆卡检索：集合 %s 不存在或不可用，返回空结果（%s）",
                    collection_name, str(e)[:80])
        return []

    where = {"import_job_id": import_job_id} if import_job_id is not None else None
    try:
        matched = collection.get(where=where, include=[])["ids"] if where else \
            collection.get(include=[])["ids"]
    except Exception as e:                             # noqa: BLE001
        logger.warning("忆卡检索：读取集合 %s 失败（%s）", collection_name, str(e)[:80])
        return []
    if not matched:
        return []

    kwargs = {"query_texts": [query], "n_results": min(top_k, len(matched))}
    if where:
        kwargs["where"] = where
    try:
        results = collection.query(**kwargs)
    except Exception as e:                             # noqa: BLE001
        logger.warning("忆卡检索：集合 %s 查询失败（%s）", collection_name, str(e)[:80])
        return []

    ids = (results.get("ids") or [[]])[0] or []
    docs = (results.get("documents") or [[]])[0] or []
    metas = (results.get("metadatas") or [[]])[0] or []
    distances = (results.get("distances") or [[]])[0] or []
    hit_by_key = {}
    vector_order = []
    for index, text in enumerate(docs):
        meta = metas[index] if index < len(metas) and isinstance(metas[index], dict) else {}
        distance = distances[index] if index < len(distances) and distances[index] is not None else None
        if distance is not None and float(distance) > cutoff:
            continue
        key = ids[index] if index < len(ids) and ids[index] else \
            f"{meta.get('document_block_id')}:{meta.get('chunk_index')}:{index}"
        hit_by_key[key] = _yika_hit(text, distance, meta)
        vector_order.append(key)

    if not YIKA_HYBRID_ENABLED:
        return [hit_by_key[key] for key in vector_order]

    keyword_order = []
    for key, text, meta in _yika_keyword_candidates(collection, where, query, top_k):
        keyword_order.append(key)
        if key not in hit_by_key:
            hit_by_key[key] = _yika_hit(text, None, meta)
    if not keyword_order:
        return [hit_by_key[key] for key in vector_order]

    merged = _rrf_merge([vector_order, keyword_order], RRF_K)
    return [hit_by_key[key] for key in merged[:top_k]]
```

### 步骤 5：运行测试确认通过

运行：`.venv\Scripts\python.exe -m pytest tests/test_yika_sidecar.py -q`
预期：全部 PASS（原有 37 条 + 新增 7 条 = 44 条）。

再做**突变确认**（仓库 AGENTS §7）：
1. 把 `if not YIKA_HYBRID_ENABLED:` 改成恒真（等价关闭功能）→ `test_hybrid_on_recovers_keyword_only_hit_with_null_distance` 必须变红；
2. 把 `_rrf_merge` 的 `scores[key] = ... +` 改成 `=`（只看最后一列）→ `test_rrf_merge_rewards_chunks_ranked_by_both_paths` 必须变红；
3. 恢复代码后再跑一遍确认为绿。

### 步骤 6：Commit（等用户确认提交信息后）

```bash
git add src/config.py src/retrieval.py tests/conftest.py tests/test_yika_sidecar.py
git commit -m "feat(retrieval): 忆卡 sidecar 增加向量+关键词混合检索（默认关）"
```

---

## 任务 2：文档与开关说明

**文件：**
- 修改：`docs/rag-sidecar.md`
- 修改：`README.md`（只改手写的忆卡小节；自动块用脚本生成）
- 修改：`.env.example`

### 步骤 1：更新 `docs/rag-sidecar.md`

- 头部测试条数改为实际值（任务 1 跑出的总数）。
- 第 13 行改为：`三个接口都不读写会话状态、不调用 LLM（无 HyDE、无拆问、无覆盖取样）；/api/retrieve 在 YIKA_HYBRID_ENABLED=1 时额外走本机关键词路径（见下）。`
- `/api/retrieve` 小节：
  - 开头说明：默认（`YIKA_HYBRID_ENABLED=0`）仍是单探针向量检索，行为与改造前一致；开启后为向量 + 关键词两路 RRF 融合。
  - 增加一段“混合检索（2026-12-30）”：
    - 触发：`YIKA_HYBRID_ENABLED=1`（默认 0）；不改请求/响应字段、忆卡 Java 侧零改动。
    - 向量路：原有单探针检索 + `MAX_DISTANCE` 闸门，取 `top_k`。
    - 关键词路：复用 `_keyword_scores`（中文 2/3-gram + 英文单词，剥离疑问词与停用词），对同一集合 / 同一 `import_job_id` 的所有 chunk 打分，只保留至少命中一个实义词的片段，取前 `top_k`。
    - 融合：RRF（`1/(RRF_K+rank)`，`RRF_K=60`），两路各 `top_k` 候选，融合后取 `top_k`；两条路都靠前的片段排最前；同分按先向量后关键词的首次出现顺序。
    - 响应：默认口径排序仍是按 `distance` 升序；开启混合后 `hits` 按融合分排序，纯关键词命中的 `distance` 为 `null`，其余字段不变。
    - 失败语义：关键词路径的 `collection.get` 失败只记 WARNING 并退化为向量路；向量 `query` 失败仍按原语义记 WARNING 返回 `[]`（与改造前一致）；`import_job_id` 过滤在两条路径上都生效。
    - 延迟：关键词打分是纯内存计算；实测延迟见任务 3 记录（不写死在文档里，除非数字已测）。
- 更新测试条数说明。

### 步骤 2：更新 `README.md` 忆卡小节

把第 125 行附近“两条只走原问题的单探针向量检索，不调 LLM/HyDE、不走关键词兜底”改为：

```
默认只走原问题的单探针向量检索，不调 LLM/HyDE；设 `YIKA_HYBRID_ENABLED=1` 后 `/api/retrieve` 额外走本机关键词路径（中文 2/3-gram）并与向量路做 RRF 融合（`distance=null` 表示纯关键词命中）。同样受 `AUTH_TOKEN` 保护。集合名只接受 `yika_kb_` 前缀，碰不到网页对话自己的集合。字段、语义与示例见 [`docs/rag-sidecar.md`](docs/rag-sidecar.md)。
```

### 步骤 3：更新 `.env.example`

追加：

```
# 忆卡 RAG sidecar 混合检索（2026-12-30）：1 = 向量 + 关键词（中文 2/3-gram）RRF 融合。
# 默认 0（行为与改造前一致）；忆卡侧接入后请在本地 .env 设 1。
# YIKA_HYBRID_ENABLED=0
```

### 步骤 4：同步 README 自动块

运行：`.venv\Scripts\python.exe scripts/sync_readme.py --write`
预期：退出码 0，README 测试条数/结构树更新。

### 步骤 5：Commit（等用户确认提交信息后）

```bash
git add docs/rag-sidecar.md README.md .env.example docs/superpowers/plans/2026-12-30-yika-hybrid-retrieval.md
git commit -m "docs(retrieval): 说明忆卡混合检索开关与语义"
```

---

## 任务 3：容器重建 + 真实冒烟 + 打开开关

**文件：**
- 本地不改入库：`.env` 追加 `YIKA_HYBRID_ENABLED=1`
- 可选文档更新：忆卡仓库 `hnt-n1/docs/07-decisions.md` 追加一条 2026-12-30 决策记录（记录 sidecar 混合检索已启用），`hnt-n1/docs/09-ai-design.md` 第 71 行口径同步；不改 Java 代码。

### 步骤 1：本地 `.env` 加开关

用脚本追加（不打印 token）：

```powershell
# 在 D:\Python\ai_rag_project 下，若 .env 里没有 YIKA_HYBRID_ENABLED 则追加一行
$p = 'D:\Python\ai_rag_project\.env'
if (-not (Select-String -Path $p -Pattern '^YIKA_HYBRID_ENABLED=' -Quiet)) {
  Add-Content -Path $p -Value 'YIKA_HYBRID_ENABLED=1' -Encoding ascii
}
```

### 步骤 2：重建并重启容器

```bash
cd /d/Python/ai_rag_project
docker compose build ragflow
docker compose up -d --no-build ragflow
# 等 healthy
docker inspect ragflow --format '{{.State.Health.Status}}'
```

### 步骤 3：真实冒烟

1. 用临时集合 `yika_kb_900001` 走 `/api/index` 写入 3 个块（其中一块含“三次握手”，且用本地真实 BGE 向量时它与查询的向量距离 >0.55 的构造不现实——改为直接验证响应结构、`total`、`import_job_id` 过滤、`top_k`，以及混合开关生效后的日志/行为）；更可靠的做法：先对已存在的 `yika_kb_*` 集合（用容器内 `chromadb` 列集合名）发 2–3 个真实查询，记录延迟与命中数；再建临时集合验证关键词侧行为（用本地 pytest 已覆盖 on/off 对比）。
2. 验证完成后调用 `/api/delete` 清理临时集合 `yika_kb_900001`。
3. 不保留测试数据在真实交付集合里。

### 步骤 4：收尾

- `git status` 确认只改了预期文件；`.env` 未被跟踪。
- 容器 `ragflow` 原本就在运行 → 保持运行（本次只重建，不额外启动常驻服务）；不要启动忆卡 8080/5173/MySQL。
- 向用户报告：改动文件、测试命令与结果、容器健康、提交信息待确认、推送未做。
