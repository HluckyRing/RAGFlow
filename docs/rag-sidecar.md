# 忆卡 RAG sidecar 接口（R1）

> 代码：`src/retrieval.py` 的 `yika_index_blocks` / `yika_retrieve`，路由在 `src/server.py`。
> 测试：`tests/test_yika_sidecar.py`（37 条）。
> 供忆卡 Java 后端（R3/R4）调用；与网页对话链路隔离。

## 通用约定

- 地址：宿主机 `http://127.0.0.1:9090`（容器内 8080）；三个接口都是 POST，请求体 `application/json`。
- 鉴权：与所有接口一样走 HTTP Basic（用户名随便填，密码 = `.env` 的 `AUTH_TOKEN`）；设了 token 时缺凭证返回 401，跨站写请求 403。
- 集合名：只能匹配 `yika_kb_` 前缀（字母/数字/下划线，总长 ≤128），例如 `yika_kb_1`。不合法返回 400；绝不接受 RAGFlow 自己的 `kb_*` 集合名。
- 错误形态：参数/校验失败 → 400 `{"error": "..."}`；向量模型/Chroma 等内部失败 → 503 `{"error": "..."}`（忆卡侧按“检索不可用”回退全文或拒答）。
- 三个接口都不读写会话状态、不调用 LLM（无 HyDE、无拆问、无覆盖取样、无关键词兜底）。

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

在指定集合里按原问题做单探针向量检索，可按导入任务过滤。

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

- `hits` 按 `distance` 升序；`distance` 是 Chroma 对归一化 BGE 向量的 L2 平方距离（越小越相关，取值范围 [0, 4]）。
- 距离闸门默认用 `MAX_DISTANCE`（0.55），超过阈值的片段不返回；`MAX_DISTANCE` 是在 RAGFlow 自己的语料上标定的，换到忆卡语料后需要按硬约束 24 重新标定。
- 集合不存在、没有匹配任务、全部超过阈值 → 返回 200 且 `hits: []`、`total: 0`（不建集合、不报错），由忆卡侧决定回退全文或拒答。
- 检索不写入任何内容，可并发调用。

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
