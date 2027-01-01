# 忆卡 RAG sidecar 接口（R1）

> 代码：`src/retrieval.py` 的 `yika_index_blocks` / `yika_retrieve`，路由在 `src/server.py`。
> 测试：`tests/test_yika_sidecar.py`（44 条）。
> 供忆卡 Java 后端（R3/R4）调用；与网页对话链路隔离。

## 通用约定

- 地址：宿主机 `http://127.0.0.1:9090`（容器内 8080）；三个接口都是 POST，请求体 `application/json`。
- 鉴权：与所有接口一样走 HTTP Basic（用户名随便填，密码 = `.env` 的 `AUTH_TOKEN`）；设了 token 时缺凭证返回 401，跨站写请求 403。
- 集合名：只能匹配 `yika_kb_` 前缀（字母/数字/下划线，总长 ≤128），例如 `yika_kb_1`。不合法返回 400；绝不接受 RAGFlow 自己的 `kb_*` 集合名。
- 错误形态：参数/校验失败 → 400 `{"error": "..."}`；向量模型/Chroma 等内部失败 → 503 `{"error": "..."}`（忆卡侧按“检索不可用”回退全文或拒答）。
- 三个接口都不读写会话状态、不调用 LLM（无 HyDE、无拆问、无覆盖取样）；`/api/retrieve` 在 `YIKA_HYBRID_ENABLED=1` 时额外走本机关键词路径（见下）。

## POST /api/index

把一个导入任务的文档块写入/重建到指定知识库集合。

请求：

```json
{
  "collection": "yika_kb_1",
  "import_job_id": 12,
  "blocks": [
    {
      "document_block_id": 101,
      "document_id": 8,
      "block_order": 3,
      "document_name": "计算机网络.pptx",
      "source_ref": "slide 12",
      "text": "TCP 建立连接需要三次握手……"
    }
  ]
}
```

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `collection` | string | 是 | `yika_kb_` 前缀，按知识库划分 |
| `import_job_id` | int ≥1 | 是 | 导入任务 id；本集合内该任务的向量会被重建 |
| `blocks` | array | 是 | 文档块列表；`[]` 表示清空该任务的旧向量（不删同集合其他任务） |
| `blocks[].document_block_id` | int ≥0 | 是 | 忆卡 `document_blocks.id` |
| `blocks[].document_id` | int ≥0 | 是 | 忆卡 `documents.id` |
| `blocks[].block_order` | int ≥0 | 是 | 块原文顺序（`blockOrder`） |
| `blocks[].text` | string | 是 | 块正文；先去孤立代理字符再按 `CHUNK_SIZE`/`CHUNK_OVERLAP` 切 chunk |
| `blocks[].document_name` | string | 否 | 缺省为 `未知文件` |
| `blocks[].source_ref` | string | 否 | 缺省为空串 |

行为：

- 每个文档块单独切 chunk（不跨块），`chunk_index` 在块内从 0 递增；每个 chunk 写入 Chroma metadata：`import_job_id`、`document_id`、`document_block_id`、`block_order`、`chunk_index`、`document_name`、`source_ref`。
- 幂等重建：重复提交同一个导入任务 = 先加新 chunk，成功后再删旧 chunk（RAGFlow 硬约束 15）。写入中途失败会回滚本批新 id，旧索引仍在，接口返回 503。
- 集合不存在时懒建；`blocks=[]` 且集合不存在时什么都不做（不建空集合）。
- 同一时刻只允许一个索引写入（进程内锁）；单 worker 部署约束不变。

响应：

```json
{"collection": "yika_kb_1", "import_job_id": 12, "block_count": 1, "chunk_count": 1}
```

## POST /api/retrieve

在指定集合里检索片段，可按导入任务过滤。默认（`YIKA_HYBRID_ENABLED=0`）按原问题做单探针向量检索，行为与改造前一致；开启 `YIKA_HYBRID_ENABLED=1` 后为“向量 + 关键词”混合检索。

请求：

```json
{
  "collection": "yika_kb_1",
  "query": "TCP 三次握手",
  "top_k": 5,
  "import_job_id": 12
}
```

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `collection` | string | 是 | `yika_kb_` 前缀 |
| `query` | string | 是 | 非空；卡片生成传知识点节点标题，问答传用户问题 |
| `top_k` | int 1–50 | 否 | 默认 5；超过候选数时自动收紧 |
| `import_job_id` | int ≥1 | 否 | 传了就只检索该导入任务的向量（Chroma `where` 过滤）；不传检索整个集合 |

响应：

```json
{
  "collection": "yika_kb_1",
  "total": 1,
  "hits": [
    {
      "text": "TCP 建立连接需要三次握手……",
      "distance": 0.4123,
      "import_job_id": 12,
      "document_id": 8,
      "document_block_id": 101,
      "block_order": 3,
      "chunk_index": 0,
      "document_name": "计算机网络.pptx",
      "source_ref": "slide 12"
    }
  ]
}
```

- 默认口径下 `hits` 按 `distance` 升序；`distance` 是 Chroma 对归一化 BGE 向量的 L2 平方距离（越小越相关，取值范围 [0, 4]）。开启混合检索后 `hits` 先按融合分、再按“标题命中优先”排序并合并重复片段（见下），纯关键词命中的片段 `distance` 为 `null`。
- 距离闸门默认用 `MAX_DISTANCE`（0.55），超过阈值的片段不进向量候选；`MAX_DISTANCE` 是在 RAGFlow 自己的语料上标定的，换到忆卡语料后需要按硬约束 24 重新标定。
- 集合不存在、没有匹配任务、全部超过阈值 → 返回 200 且 `hits: []`、`total: 0`（不建集合、不报错），由忆卡侧决定回退全文或拒答。
- 检索不写入任何内容，可并发调用。

### 混合检索（`YIKA_HYBRID_ENABLED`，2026-12-30）

- **开关**：环境变量 `YIKA_HYBRID_ENABLED`，默认 `0` 关闭；`1` 开启。不改请求/响应字段，忆卡 Java 侧零改动，请求的 `top_k`、`import_job_id` 语义不变。
- **向量路**：原有单探针检索 + `MAX_DISTANCE` 闸门，取候选池（`max(top_k, 50)`，不超过集合 chunk 数与 50）。
- **关键词路**：复用 `_keyword_scores`（中文 2/3-gram + 英文单词，剥离疑问词与停用词，按 `sqrt(长度)` 归一化），对同一集合 / 同一 `import_job_id` 下的全部 chunk 打分；只保留至少命中一个实义词的片段，取候选池前 `max(top_k, 50)` 个。纯符号、单字、纯数字等抽不出实义词的查询，关键词路为空、自动退化为纯向量结果（仍做下方去重与标题优先）。
- **融合**：RRF（倒数排名融合，`score = Σ 1/(RRF_K + rank)`，`RRF_K=60`），两路候选融合；两条路都靠前的片段排最前；同分按先向量后关键词的首次出现顺序，结果可重复。纯关键词命中的片段 `distance` 为 `null`，其余字段不变。
- **去重与标题优先（2027-01-01 新增）**：融合后先把去掉空白和标点后文本相同的片段合并（保留 RRF 名次最高的一份），再让“标题命中优先”的片段排在前面，最后截取 `top_k`。标题命中 = 问题的实义词（`extract_terms`）在片段第一条非空行的前 40 字中覆盖率 ≥ 60%。这样做是因为课件里“内容导航/目录”页常原样重复在多张幻灯片上，旧逻辑下它们会占满 `top_k`，把真正以考点为标题的内容页（如“操作系统的基本特征”）挤出上下文；候选池扩大后这些页才有机会进入排序。`YIKA_HYBRID_ENABLED=0` 时保持原单探针行为，不做上述处理。
- **隔离**：关键词路与向量路使用同一个 `where`（`import_job_id`），不会越过当前知识库集合或导入任务。
- **失败语义**：关键词路读取候选失败只记 WARNING 并退化为向量路；向量 `query` 失败仍按原语义记 WARNING 返回 `[]`。
- **延迟**：关键词打分是纯内存计算；对同一知识库集合每次查询多一次 `collection.get` 读取全部 chunk 文本；向量 `n_results` 从 `top_k` 扩大到候选池（最多 50）会多一些距离计算，但无需第二次 embedding 调用。

## POST /api/delete

删除整个 `yika_kb_*` 集合（知识库被删除时调用）。请求：

```json
{"collection": "yika_kb_1"}
```

响应：

```json
{"collection": "yika_kb_1", "deleted": true}
```

- 幂等：集合本来就不存在 → 200 且 `deleted: false`；集合已删除 → `deleted: true`。
- 与 `/api/index` 共用进程内写入锁，避免删除和并发索引互相踩踏；集合名仍限 `yika_kb_` 前缀，非法返回 400。

## curl 示例

```bash
# 写索引（宿主机端口 9090；AUTH_TOKEN 从 .env 取）
curl -u "yika:$AUTH_TOKEN" -H "Content-Type: application/json" \
  -d '{"collection":"yika_kb_1","import_job_id":12,"blocks":[{"document_block_id":101,"document_id":8,"block_order":1,"document_name":"计网.pptx","source_ref":"slide 3","text":"TCP 三次握手用于建立连接。"}]}' \
  http://127.0.0.1:9090/api/index

# 检索（限定导入任务 12，取 5 条）
curl -u "yika:$AUTH_TOKEN" -H "Content-Type: application/json" \
  -d '{"collection":"yika_kb_1","query":"TCP 握手","top_k":5,"import_job_id":12}' \
  http://127.0.0.1:9090/api/retrieve

# 删除整个知识库集合（幂等）
curl -u "yika:$AUTH_TOKEN" -H "Content-Type: application/json" \
  -d '{"collection":"yika_kb_1"}' \
  http://127.0.0.1:9090/api/delete
```
