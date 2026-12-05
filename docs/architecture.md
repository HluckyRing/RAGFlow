# 架构与实现现状

本文件收的是**「某个模块为什么这么写」**——从 `AGENTS.md` 搬过来的实现级设计决策。

分工：

- **`AGENTS.md`** = 必须遵守的硬约束（一行一条，违反会出事）
- **本文件** = 约束背后的实现现状与取舍（改相关代码前读对应小节）
- **`docs/retrieval-baseline-2026-10-06.md`** = 检索链路上每一轮实验的数字、口径、复现命令、负结果
- **`docs/session-log/`** = 每次改动的前因后果

> 约定：本文件**不记**"第几轮测出什么数字"（那是基线文档的事），只记**现在是怎样、为什么这样**。数字消失后仍然成立的结论才写在这里。

---

## 1. 检索与生成链路

### 数据流

上传 → `loaders.load_file()` 抽文本 → `pdf_ingestion.split_files()` 按页/工作表切分 → `pdf_ingestion.split_text()` 按段落切块 → ChromaDB 向量索引 → 提问 → `retrieval` HyDE 检索 → `scope` / `decompose` / `coverage` 调整范围 → `llm.retrieve_and_build_context()` 装配 context → `llm.stream_answer()` 流式生成 → `server` 推 SSE。

### HyDE

先让 LLM 生成一份"假设性答案"，用这份文本去做向量匹配，比直接用问题检索召回率更高。

**按需调用**：只有 `use_vector` 为真时才生成假设文本。关键词检索用**原始问题**——HyDE 生成的长段落不适合做词频匹配。

**退化处理**：HyDE 写不出内容、或假设文本等于原问题，自动只查一路，不白花第二次 embedding。

### 工程降级链

向量检索失败 → 自动切关键词匹配（中文 2/3-gram + 英文词打分，`sqrt(长度)` 归一化）。一条都没命中就返回空，由上层提示「未找到相关内容」，**不拿无关段落喂模型**。降级时不再调用 HyDE。

关键词兜底的切片走缓存：`retrieval._cached_pairs` 按「正文内容 + 切片参数」的 sha1 缓存 `(pairs, 小写正文)`，`PAIRS_CACHE_MAX=8` 条 LRU。缓存键是内容派生的，所以上传 / 删除文件后**天然失效**，不需要谁去主动清。

### 双路融合

`retrieval._probe_queries` 把**原问题**和 **HyDE 文本**各当一次向量探针，一次 `query(query_texts=[...])` 拿回两条候选，再用 RRF（`_rrf_fuse`，`RRF_K=60`）合并名次。

闸门 `FUSION_GATE` 两种口径都留着：

- `union` = 任一路近就算近（召回优先）
- `intersect` = **两路都得近**（默认，精度优先）

开了重排时闸门不预砍候选：候选池是融合排序后的全量，最终取舍交给跨编码器。

**副作用要记住**：闸门收窄后更多样本会落进关键词兜底，那部分分数是 2-gram 词面分，不是向量距离。

### 相关性阈值

向量结果按 l2 距离过滤（collection 未指定 `hnsw:space`，走 Chroma 默认 l2；BGE 是归一化向量，距离 = 2 − 2cos）。`MAX_DISTANCE=0.55` 是本项目语料上「相关查询 max ≈ 0.47、无关查询 min ≈ 0.62」取的中点。超阈值的块不进 context；全部超阈值则走关键词兜底。**换语料或换 embedding 模型必须重新标定。**

### 多轮指代消解

`llm.resolve_query()` 在问题 < 15 字且含指代词（它 / 它们 / 这个 / 该 / 上述……，刻意不含裸「这」「那」，含「其他」「其中」等也不算）时，从上一轮用户消息提取实义片段拼到当前问题前。

注意 `history` 是**不含当前提问**的快照，所以上一轮就是 `user_msgs[-1]`。

### reranker

`rerank.py` 用 `BAAI/bge-reranker-base`（MIT、278M、1.11GB、零新依赖，`sentence-transformers` 自带 `CrossEncoder`）对 query×块逐对打分。开了它就不再用 `MAX_DISTANCE` 预砍候选，而是取 `RERANK_CANDIDATES=20`、用**原问题**打分（不是 HyDE 文本——跨编码器的训练分布是 question→passage）、留 `score >= RERANK_MIN_SCORE=0.3` 的前 `RERANK_TOP_N=5`。

模型不可用 / 离线 / 打分抛错一律 WARNING + 退回距离阈值。国内下权重走 ModelScope 而不是 HF，拉到本地目录后把 `RERANK_MODEL` 指过去。

### 可答性判断

`answerability.py` 在检索出 context 之后、生成回答之前让模型判一次「这段材料能不能回答这个问题」，输出 `能：<原文依据>` 或 `不能`（`temperature=0`、`max_tokens=32`、关思考），判「不能」走拒答路径。

**默认关**，理由是：每条提问固定 +0.78 s，而缩短判定输入并不省时间（延迟来自 API 往返不是 prefill）；同时**生成那一次调用自己就会拒答**——`QA_SYSTEM_PROMPT_TEMPLATE` 第 1 条本来就要求「背景中没有答案就说没有提到」，实测拒答准确率与独立判定分毫不差却零额外调用。所以默认走 **inline 拒答**；要「硬 400 + 完全不生成」的严格口径才设 `ANSWERABILITY_CHECK=1`。

判定要保留的两条纪律：① 必须**逼模型给出原文依据**（只答「能 / 不能」会按字面判，误杀措辞不同但同义的正样本）；② 判定故障一律 `None` + WARNING、按老行为作答（fail-open）。

提示词是三档：完全没涉及 → 写 `REFUSAL_MARKER`；只答得了一部分 → 正常作答 + 另起一段说明缺口、**不许写标记**；能完整回答 → 正常回答。

### 拆问 / 分路 / 覆盖取样 / 范围词

这四个都是为了治「复合问、枚举问、点名范围的问」检索不全，实现分别在 `decompose.py`、`hits_merge.py`、`coverage.py`、`scope.py`。

**数字、口径、踩过的坑、负结果全部在 `docs/retrieval-baseline-2026-10-06.md`**，这里只记当前状态：

- 合并口径只有一份实现（`hits_merge.interleave_hits` / `hit_key`），线上与评测脚本共用——口径写两份必然漂。
- 拆问：只拆出一条时返回原问句；任何故障退回 `[question]` + WARNING（绝不退成拒答）；入口有廉价闸门 `looks_compound()`，**漏判比误判贵**。
- 覆盖取样两条路互斥：认出目标文件走文件内跨节，否则才跨文件。两个开关默认值见 `AGENTS.md` 第 5 节。
- 闸门措辞表外置在 `src/gates/zh.py`，`GATE_PACK` 选包；未知包退回 `zh` 并 WARNING、缺字段按空表、绝不 AttributeError。**失效必须看得见**（打 `闸门 xxx=hit|miss` 日志）。
- 范围词只认「第N章（的）+ 课件 / 讲义 / PPT / 材料」这几种写法；`那份课件`、`第二章那份材料` 之类不触发。定位认不准就不动手。

## 2. 索引与切片

### 按需建向量库

建对话时不创建 Chroma collection，推迟到首次上传时在 `_commit_upload` 里补建（不论对话是 API 建的还是上传时顺带建的），避免「建了对话没传文件」留下空集合。

### 多文件上传与单文件删除

上传用复数 `files` 字段一次提交整批（兼容旧的单数 `file`），`_commit_upload(sid, conv_id, [(name, text)])` **一次只重建一次索引** —— `_rebuild_collection` 是全量重写，逐文件提交会退化成 O(N²) 次重复嵌入。

删除走 `_delete_file_chunks` —— `collection.delete(where={"file_name": name})`，毫秒级。**但删完必须验两件事**：① 该文件名的 chunk 一条不剩；② `collection.count()` 等于「剩下文件重新切片」的块数（切片不花 embedding）。任一不满足就退回 `_rebuild_collection`。

为什么校验不能省：老索引的 metadatas 里没有 `file_name` 时，where 过滤会**静默删 0 条**（不抛错），后果是检索仍召回已删文件的内容。

`_rebuild_collection` 用批量 embedding（`EMBED_BATCH=64`），不是逐块调用。

**删光文件时派生 `full_text` 必须为空**，否则索引里会残留已删正文。

### 评测语料

语料目录里带页标记的那份是文本 spec（如 `tests/fixtures/eval_corpus/eval_pptx.json`），评测现场用 python-pptx 生成 pptx 再走真实 `loaders.load_pptx` 抽文本——**仓库不放 `.pptx` 二进制**。真实语料评测只读 `state/*.json` 的 `files[].file_text` + `chromadb.EphemeralClient` 临时库，不落文件、不打印正文。

## 3. 状态与会话

### 持久化

会话和对话数据按 session_id 隔离，存于 `state/<sha1(sid)>.json`。使用 atomic write（写唯一临时文件 → fsync → rename）。

状态只在会话首次访问时从磁盘加载一次，之后以内存为准；同一会话的「改内存 + 落盘」由每会话 RLock 串行化。缓存和锁都在进程内，因此只支持单 worker 部署。

### 旧数据迁移

首次遇到「客户端自带、服务端未见过的 sid」时，把旧版 `kb_state.json` 原子改名认领给它（保留为 `kb_state.json.migrated` 便于回滚）；`/api/session` 新发的 sid 不参与认领。

### 不存派生字段

磁盘上只存 `files[].file_text`；`full_text` 由 `server._conv_full_text()` 在运行时拼接、加载时重新派生。旧文件里带 `full_text` 也能无损读，但新写入不再把正文存两遍。

### 时间戳

`_append_message()` 给缺 `time` 的消息补服务器时间。时间戳只活在内存里的话，刷新就没了。

### 停止生成 / 重新生成

SSE 生成器 `_chat_stream()` 用 `try/finally` 落盘已生成的部分；客户端中断（生成器被 `close()` → `GeneratorExit`）时给消息标 `stopped=true`，前端显示「已停止生成」。抽成模块级函数是为了能直接测「客户端中途断开」这条路径。

重新生成不需要新接口：`truncate_to` 截到这条提问处 + 用同样的文字重发即可，服务端因此不会留下重复轮次。

## 4. 文件预览

### 抽取正文预览（只读）

`GET /api/conversations/{conv_id}/files/{file_name}` 返回 `{file_name, file_text, char_count}`，读的是 `loaders` 抽取的纯文本。只读：不落盘、不重建索引；按 `session_id` 会话隔离，对话 / 文件不存在分别 404。超过 `PREVIEW_MAX_CHARS=1000000` 字符截断并提示。

### 原件持久化

上传时把原字节写到 `UPLOAD_DIR`（默认项目根 `uploads/`；目录为 `sha1(session_id)/conv_id/<随机名><扩展名>`，`files[]` 记 `stored_name` 引用）。

`GET /api/conversations/{conv_id}/files/{file_name}/raw` 取原件：PDF / 文本 inline 且带 `nosniff`，Office 走 attachment。单文件删除 / 对话删除都要级联清理原件，重传同名文件替换旧原件。

### 前端渲染

抽屉默认「原文件」、可切「抽取文本」：

- Markdown → `toMd` 渲染（**先转义 HTML**）
- DOCX → `docx-preview`（options 必须是第 4 个参数、第 3 个 `styleContainer` 传 `null`）
- XLSX → SheetJS 自己建表
- PPTX → `@aiden0z/pptx-renderer` 浏览器 ESM bundle 动态 import

库都在 `src/templates/vendor/`，由**白名单路由** `/vendor/{name}` 提供（**不是 CDN**）。加载顺序 JSZip → docx-preview → SheetJS 不可反。PPTX 渲染失败回退「下载原件」；升级前无原件的旧文件回退抽取文本并标注「原件未保存」。

### 主题与响应式

配色收敛为 CSS 变量，深色值挂在 `html[data-theme="dark"]`。`<head>` 里的内联脚本在 CSS 生效前定主题（避免首屏闪白）：没手动选过就跟随 `prefers-color-scheme`，手动切换后写入 `localStorage.ragflow_theme` 并长期优先。≤820px 时侧边栏改为固定抽屉 + 遮罩，`syncSidebar()` 在断点变化时同步开合。

## 5. 运维脚本

| 脚本 | 说明 |
| --- | --- |
| `cleanup_orphan_collections.py` | 只删名字以 `kb_conv_` 开头且不被任何状态文件引用的集合。默认干跑，`--apply` 才真删；一个被引用的集合都没扫到就中止，`--force` 能越过 |
| `reindex_all.py` | 默认干跑，`--apply` 才真重建。`state/*.json` 先扫、优先保留，旧版 `kb_state.json(.migrated)` 只补 `state/` 里没有的对话 |
| `backup_data.py` | 定期跑一次——会话丢失这类事故就只是麻烦而不是损失 |
| `sync_readme.py` | 生成 README 里的测试条数 / 结构树 / 格式表，CI 用 `--check` 把关 |
| `check_release_notes.py` | 发版守卫：notes 缺失或短于 400 字符就 `::error::` 退出 |
| `analyze_real_questions.py` | 只读 `state/` 盘点真实提问分布，不写盘、不判对错 |
| `eval_retrieval.py` / `eval_real_corpus.py` / `eval_compound_retrieval.py` / `eval_decomposition.py` / `eval_scope_filter.py` / `measure_inline_abstention.py` | 评测入口，口径与命令见基线文档 |

## 6. 已知边界（不是待办，是当前限制）

- **只支持单 worker**：缓存、锁、限流、上传进度表全在进程内。
- **限流是进程内的**：重启即清零，多进程不共享。
- **没有多用户账号体系**：拿到 sid 就等于拿到那份会话的全部数据。
- **上传进度表 TTL 300 s**：极慢的大文件可能读到不确定态。
- **`MAX_CONTEXT_LENGTH` 装不下的整章**：等距取样必然跳页，只能靠【覆盖说明】诚实告知覆盖了多少。
- **闸门措辞表是中文的**：换语言靠 `GATE_PACK` 选包，默认包只有 `zh`。
- **老索引缺 metadatas**：来源标「来源未标注」，`where` 过滤查不到东西。
- **评测语料是合成 + 手写的**：真实用户复合问的线上收益仍未验证。
