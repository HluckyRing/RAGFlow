# AGENTS.md

本文件是给在本仓库工作的 AI agent / 开发者的**执行约定**，不是架构史，也不是变更记录。

为什么这么设计 → `docs/architecture.md`；数字怎么量出来的 → `docs/retrieval-baseline-2026-10-06.md`；事故怎么收的 → `docs/session-log/INDEX.md`。

**硬上限 8,000 字符。** 写不下就说明该进 `docs/`，不要在这里追加历史。

---

## 1. 这是什么

RAGFlow —— 本地知识库问答系统。上传多格式文档（PDF/Word/Excel/PPT/CSV/TXT/MD）→ 切块 → 向量索引 → 检索 → 流式回答。FastAPI + SSE，前端零依赖原生 HTML/CSS/JS。

**数据流**：`loaders` 抽文本 → `pdf_ingestion` 切片 → `retrieval` 建索引 / HyDE 检索（失败降级关键词）→ `scope` / `decompose` / `coverage` 调整检索范围 → `llm` 流式生成 → `server` 推 SSE。

## 2. 命令

```bash
pip install -r requirements.txt

python server.py           # 从项目根执行（推荐）
python -m src.server       # 等价写法
# 服务运行在 http://localhost:8080
```

- **`python src/server.py` 不可用**：以脚本方式运行时 `sys.path[0]` 变成 `src/`，`import src.xxx` 直接 ModuleNotFoundError。它只能被当模块导入。
- **测试**：`pip install -r requirements-dev.txt`，然后 `.venv\Scripts\python.exe -m pytest tests -v`（用项目 venv 的 python）。无 lint / format 配置。
- **手动回归**：起服务 → 上传文件 → 提问 → 看引用标签与覆盖说明。

## 3. 目录与模块

```
src/ 全部业务逻辑 · src/templates/ 前端 · tests/ · scripts/ · docs/ · legacy/
uploads/ 上传原件 · state/ 会话状态 · chroma_db/ 向量库   ← 后三者 gitignore
```

| 文件 | 职责 |
| --- | --- |
| `config.py` | 环境变量、OpenAI 客户端、全部常量与 `PROJECT_ROOT` |
| `loaders.py` / `pdf_ingestion.py` / `text_utils.py` | 多格式加载（多编码回退）→ 按页/节切分 → 中文处理与 2/3-gram |
| `retrieval.py` | ChromaDB 管理、双路融合 HyDE 检索、距离闸门、关键词降级 |
| `rerank.py` / `scope.py` / `decompose.py` / `coverage.py` / `hits_merge.py` | 精排（默认关）、范围词过滤、拆问、覆盖取样、分路合并 |
| `llm.py` / `prompts.py` / `answerability.py` / `vision.py` | 指代消解、context 装配、SSE 生成、提示词、可答性判断、图片提问 |
| `security.py` | 启动自检、Basic 认证、限流、同源校验 |
| `state.py` | 会话状态持久化（每 session 一个 JSON，进程内缓存 + 锁 + 原子写） |
| `server.py` | FastAPI 应用：17 个路由 |

## 4. 不可违反的硬约束

以下每一条都是「违反了会静默出事、且代码不会替你把关」的。改相关代码前先读这一节。

### 数据与安全

1. 状态文件名由 `sha1(session_id)` 派生，客户端传什么都写不出 `STATE_DIR`。不要改成路径拼接。
2. 会话归属：`/api/session` 下发 HttpOnly cookie `ragflow_owner`（值 `sid.token`），状态里只存 `sha256(token)`，其余接口走 `_session_or_403`。**`/api/session` 里 cookie 优先于 `session_id` 参数** —— 浏览器还捏着别的会话 cookie 时，改 localStorage 完全无效。
3. 「旧会话首次绑定」是**一次性名额**：任何一个持有该 sid 的客户端请求成功，会话就归它。**绝不能用 `curl` 去试探那条 URL**，找回只能让用户自己的浏览器完成。
4. `HOST` 非回环且 `AUTH_TOKEN` 为空 → 启动自检直接拒绝启动并打印中文原因。设了 token 后每个请求都要 HTTP Basic，写操作跨站 `Origin` 一律 403。
5. `/api/chat` 有滑动窗口限流，按**客户端 IP** 计数（默认 20 次 / 60 秒，超限 429 + `Retry-After`）。`session_id` 是客户端生成的，不能当限流 key。
6. `uploads/` `state/` `data/` `chroma_db/` `.agents/` 都不许入库 —— `.agents/` 里是**用户上传文件的解析正文**，一次 `git add -A` 就会泄出去。
7. 评测与基线只记数字：真实正文不进仓库、不进日志、不打印。

### 前后端接口契约

8. 引用唯一数据源是后端推的 `sources` 事件。**前端不得自己推断来源**，没有来源就什么都不显示。
9. 拒答：模型按 `prompts.REFUSAL_MARKER`（`【无答案】`）开头作答；服务端在流式**开头缓冲**判定（标记可能被拆在两个 token 里），判成拒答推 `{"type":"refused"}`、剥掉标记、落盘 `refused: true`。前端只认事件/字段，不猜文案。
10. **拒答不挂来源**，但要带 `searched_files`（按文件名去重，只给计数、不给文件名）—— 材料答不了这个问题，贴来源只会让人以为那是答案出处。
11. 覆盖说明：`retrieve_and_build_context` 在 context **最前面**插【覆盖说明】（全覆盖不插），`server` 推 `coverage` 事件并随消息落盘；拒答时不推也不落盘。
12. 流式失败不入历史：`stream_answer` 失败抛 `LLMStreamError`，错误文案**绝不**进 `messages`；客户端中断时落盘已生成的部分并标 `stopped=true`。
13. 前端动态数据（对话名 / 文件名）一律 `textContent` / `dataset` 落地，事件用 `addEventListener`。**绝不 `innerHTML`、绝不内联事件处理器** —— 一个单引号就能闭合字符串执行任意 JS。
14. `truncate_to` 语义是「先把 `messages` 截到该长度，再追加本次提问」，且必须与追加在**同一把会话锁内**完成。

### 检索正确性（最容易被"顺手优化"掉的三条）

15. `_rebuild_collection` **必须先加后删**。反过来 add 一旦抛错（脏字符 / 模型挂 / 磁盘满）就会把一份原本可用的索引清空。
16. 入库前必须 `text_utils.strip_surrogates()` 剥掉孤立代理字符（pypdf 会产出）。不清会 embedding 抛 `TypeError`、`json.dump` 抛 `UnicodeEncodeError`，后者被 `try` 包住 → **静默保存失败**。
17. 块永不跨页 / 跨节。页码来自 loader 的结构标记，来源不许编造；没有 metadatas 的老索引标「来源未标注」。

### 并发与运行时

18. SSE 的 `_chat_stream()` 必须是**同步**生成器。写成 `async def` 会在事件循环上迭代，把全服务卡死。
19. 缓存与锁都在进程内 → **只支持单 worker 部署**。
20. 所有可能阻塞的调用（解析 / embedding / LLM 请求 / 写盘）一律走 `run_in_threadpool`。
21. 相对路径一律由 `config.resolve_path()` 锚定 `PROJECT_ROOT`，从任何目录启动都不会各自生出一份。

### 易踩的反直觉点

22. 不要把 `.ppt` 塞进 `LOADERS` —— 报错里的「支持: …」由 `LOADERS.keys()` 生成，塞进去等于把不支持的格式列成支持。
23. 调推理模型必须显式关思考（`extra_body={"thinking": {"type": "disabled"}}`）并检查 `content` 非空。否则 `max_tokens` 被 reasoning 吃光、content 返回空串，还会被 `or question` 悄悄兜底。
24. 换语料或换 embedding 模型，必须**重新标定 `MAX_DISTANCE`**（默认 0.55 是本项目语料的中点）。
25. `scripts/cleanup_orphan_collections.py` / `reindex_all.py` 默认**干跑**，要 `--apply` 才真动；扫不到任何状态文件就中止（防路径指错）。reindex 同一个 conv_id 只重建一次，否则旧快照会覆盖线上索引。

### 删除与清理（不可逆操作）

26. **删除一律按不可逆操作对待。** 任何删除（`git clean` / `rm` / `os.remove` / 清临时文件 / 清缓存目录）都必须：① 先打印**完整**目标清单；② 核对数量与预期一致，不符立即中止；③ 才执行。**绝不用通配符一次删**。`.agents/` `uploads/` `state/` `chroma_db/` 都在 gitignore 里 —— 删了 git 查不到、回收站也没有。临时文件写 `%TEMP%` 下的独立目录，不要写进仓库。

### 发版

27. 改 `pyproject.toml` 的 `version` 与新标签一致 → 构建 + 全量 pytest → 推 `main` → `git tag -a vX.Y.Z` 并推标签。
28. Release 正文**必须**来自手写的 `docs/release-notes-<版本>.md`（短于 400 字符守卫会拦）。**不要先在网页 UI 手动建同名 Release**，工作流的 `gh release create` 会因重名失败。
29. `package-data` 必须覆盖 `templates/vendor/*` —— 漏了 wheel 里就没有 JSZip / docx-preview / SheetJS / PPTX bundle，装完原文件预览全缺。

## 5. 开关默认值

以 `src/config.py` 为准；全部变量见 `.env.example`，必填只有 `API_KEY` 与 `BASE_URL`。

| 变量 | 默认 | 备注 |
| --- | --- | --- |
| `MODEL_NAME` | `deepseek-flash` | 推理模型，见约束 23 |
| 切片与上下文 | `CHUNK_SIZE=480` `CHUNK_OVERLAP=100` `TOP_K=10` `MAX_CONTEXT_LENGTH=8000` | |
| `MAX_DISTANCE` | 0.55 | 换语料必须重标定 |
| `FUSION_ENABLED` / `FUSION_GATE` / `RRF_K` | 1 / `intersect` / 60 | 双路融合 |
| `FUSION_CANDIDATES` | 0 | 放大候选池，默认关 |
| `DECOMPOSE_ENABLED` | 1 | `=0` 时行为与改造前逐位一致 |
| `COVERAGE_INTRA_FILE` | 1 | 同文件跨节取样（点名章号才触发） |
| `COVERAGE_CROSS_FILE` | 0 | 线上预算下实测 no-op |
| `SCOPE_FILTER` | 1 | 范围词转文件过滤 |
| `RERANK_ENABLED` | 0 | CPU 3.9 s/次，没过延迟门 |
| `ANSWERABILITY_CHECK` | 0 | 默认走生成内联拒答，零额外调用 |
| `AUTH_TOKEN` / `HOST` / `PORT` | 空 / `127.0.0.1` / 8080 | 见约束 4 |
| `CHAT_RATE_LIMIT` / `CHAT_RATE_WINDOW` | 20 / 60 | 见约束 5 |
| `MAX_UPLOAD_MB` / `IMAGE_MAX_MB` | 20 / 10 | |

**默认值决策纪律**：新行为默认关；过了「误召回不降 + 延迟门」才谈默认开（双路融合过了，reranker 3.9 s 没过）。
`COVERAGE_SAMPLING` 是 `COVERAGE_CROSS_FILE` + `COVERAGE_INTRA_FILE` 的兼容别名，显式写了就以它为准。

## 6. 分支 · 提交 · 发版

- **大改开分支，小改直推 `main`。** 判据：改动 **> 200 行** 或 **> 5 个文件**、动了**接口 / 状态结构 / 默认值**、或者想借 CI 验 Linux 行为 → 开分支 + PR；改一两行、修文档、写 release notes、补一条守卫 → 直推。
- `spec` / `plan` / 设计文档**跟功能走同一个分支**，不要先提到 `main` 再建分支。
- 合并之后三件事，顺序不能乱：① 在**合并结果**上重跑全量 pytest（只跑分支不算）；② 再改 version + 写 notes + 打标签发版；③ 回读 Release / 远端标签 / 附件。
- 提交信息先给用户确认；推送按用户当次的要求来。

## 7. 测试与验证纪律

- **会产出 DOM 的前端行为，守卫一律写成 `tests/test_frontend_render.py` 里的真渲染用例**（Node 内置 `vm` + 极小 DOM 替身，无 npm 依赖；本机没 `node` 时整组 skip）。`assert "某字符串" in src` 只许用来钉「接线还在」，不许当行为断言。
- **每条守卫都必须做突变确认**：把被守卫的那行实现改坏，守卫必须变红；改坏了还绿的就是假绿守卫，等于没写。
- 声称完成前必须真跑验证命令并看输出。
- 拆多个提交时，push 前对**每个提交** `git checkout` 跑一遍 pytest；提交按**依赖闭包**拆（README 的自动生成块依赖脚本，拆错会让历史里夹一个红提交）。
- 改完跑 `python scripts/sync_readme.py --write` —— README 里的测试条数 / 结构树由它生成，CI 会 `--check`，不写就红。
- `tests/conftest.py` 已有 autouse 隔离（reranker / 拆问 / 覆盖开关 / 限流）。新增外部调用记得加同类隔离，否则单测会真去打大模型。

## 8. Skill 路由

20 个项目级 skills 在 `.agents/skills/`（Claude Code 读 `.claude/skills/`，两份内容相同）。用 `skill_search` 找、`skill_load` 加载，**不要直接 Read SKILL.md**。

动手前先 `skill_search` 一次；命中就 load 并遵循其流程。

| 场景 | Skill |
| --- | --- |
| 需求模糊、要先探意图 | `brainstorming` |
| 需求明确、要正式方案 | `writing-plans` → `executing-plans` |
| 写实现 / 修 bug | `test-driven-development` |
| 遇到 bug、测试失败 | `systematic-debugging` |
| 审别人的 diff / PR | `requesting-code-review` |
| 收到审查反馈 | `receiving-code-review` |
| 声称完成之前 | `verification-before-completion` |
| 分支收尾 / 合并 | `finishing-a-development-branch` |
| 并行独立任务 | `dispatching-parallel-agents` |

四个 `chinese-*` skill **仅显式调用**，不按中文上下文自动触发。默认中文输出。

## 9. 子代理派发

- **第一行标任务性质**：`[机械]`（简报里已给全代码，主要是抄写 + 跑测试）或 `[判断]`（要读代码、做取舍、补缺口、查假绿）。`[机械]` 不该自我怀疑、不该顺手重构、不该发明新抽象；`[判断]` 才值得多花几步核实。
- **同一条数据通道的任务不许拆开**。判据：后一个任务是否需要回头改前一个任务（或更早任务）的接口。纯重构必须单独成任务，判据是「现有测试通过集合一条都不许变」。

## 10. 指针

| 想知道 | 看 |
| --- | --- |
| 某模块为什么这么写 | `docs/architecture.md` |
| 检索实验的数字 / 口径 / 复现命令 / 负结果 | `docs/retrieval-baseline-2026-10-06.md` |
| 某次改动的前因后果 | `docs/session-log/INDEX.md` |
| 审查清单与整改状态 | `docs/code-review-2026-10-01.md` |
| 对外说明 | `README.md`（测试条数由脚本生成，勿手改） |
