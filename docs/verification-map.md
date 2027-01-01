# 验证地图（功能地图）— RAGFlow

> 回答运行时验证的三个问题：**应用有哪些功能？用户怎么到达？什么证据能证明它可用？**
> 规矩（`AGENTS.md` 第 7 节）：会产出 DOM / 有行为的部分，证据必须是真渲染用例或手动走查；
> `assert "某字符串" in src` 只许钉「接线还在」，不算行为证明。
>
> 一次改造的勾选清单 → `docs/verification-checklist-<日期>-<主题>.md`
> （例：`docs/verification-checklist-2026-12-18-image-confirm.md`）。

---

## 1. 三条固定动作

| 时机 | 命令 | 通过标准 |
| --- | --- | --- |
| 开工前基线 | `.venv\Scripts\python.exe scripts/verify.py` | 退出码 0；pytest 全绿；证据日志写进 `%TEMP%\ragflow-verify\` |
| 迭代中 | `.venv\Scripts\python.exe scripts/verify.py --tests tests/test_x.py --no-readme-check` | 同上（只跑指定测试） |
| 收尾 | `.venv\Scripts\python.exe scripts/verify.py`（全量）；增删了测试/文件再跑 `scripts/sync_readme.py --write` | 退出码 0；`git diff` 里 README 只有自动块变化 |

- **没有 node 时 `tests/test_frontend_render.py` 整组 skip** —— `verify.py` 的环境自检会警告（不判失败），
  但此时「前端行为证据」是零，不要把它当绿。
- 验证没绿之前不说「完成」。改成「验证没跑通」的常见原因：用错 python（系统 3.14 没装依赖）、
  README 漂移、忘了 `--write`。

---

## 2. 功能地图（入口 → 证据）

测试文件后括号里是该文件的用例数（以 `pytest --collect-only -q` 为准，README 有自动生成的条数）。

| # | 功能 | 用户怎么到达（入口 / 路由） | 什么证据证明它可用 |
| --- | --- | --- | --- |
| 1 | 上传文档 → 解析 → 切块 → 建索引（PDF / Word / Excel / PPT / CSV / TXT / MD） | UI `📎` / 拖入 → `POST /api/upload`；进度 `GET /api/upload/progress` | `tests/test_upload.py`、`test_loaders.py`、`test_pdf_ingestion.py`、`test_upload_progress.py`、`test_delete_fast.py`、`test_reindex.py`；**手动**：传一份 PDF + 一份 PPTX，看进度条走完、随后提问能命中 |
| 2 | 文本提问 → 流式回答（SSE） | 输入框 + `↑` / Enter → `POST /api/chat` | `tests/test_chat_flow.py`、`test_llm.py`、`test_async_blocking.py`、`test_answerability.py`；**手动**：提问看逐字流式 + 引用标签 |
| 3 | 截图识图提问（2026-12-23：图片作题面/辅助材料，知识库唯一依据；2027-01-01：前端一次最多 4 张、多选/粘贴/拖入、逐张移除与计数） | 选图/粘贴/拖入 → 只挂缩略图 → `POST /api/ask/image`（`images[]` + 可选 `text`；`reuse_images` + `truncate_to` 编辑重发/重生成）→ `understand_images` → 检索 → 带图 + 知识库材料流式回答；取图 `GET /api/conversations/{cid}/images/{stored_name}` | `tests/test_vision.py`、`test_image_question.py`、`test_llm.py`、`test_frontend.py` / `test_frontend_render.py` 图片组；**手动**：题干截图（命中/未命中）、纯图表截图、图片+文字要求、无文件拦截、一次选 4 张发送、逐张移除、超限提示、刷新/删对话/旧图兼容 |
| 4 | 拒答与部分可答（`【无答案】` → `refused` 事件 + `searched_files` 计数） | 模型 → 服务端流式开头判定 → SSE `refused`；前端标签 | `tests/test_refusal.py`、`test_partial_answer.py`、`test_inline_abstention.py`；**手动**：问一个知识库里没有的问题，确认拒答不带来源、带计数 |
| 5 | 覆盖说明（整章枚举 + 覆盖账） | 点名整章提问 → context 头部【覆盖说明】+ SSE `coverage` | `tests/test_coverage.py`、`test_chat_flow.py`（`coverage` 推送/落盘）；**手动**：问「整理第2章」，看覆盖说明与取样来源 |
| 6 | 检索策略（HyDE / 双路融合 / 拆问 / 范围词 / rerank / 可答性判断） | `.env` 开关（默认值见 `src/config.py` 与 `AGENTS.md` §5） | 单测：`test_retrieval.py`、`test_scope.py`、`test_decompose.py`、`test_decompose_retrieval.py`、`test_rerank.py`、`test_gates.py`、`test_config.py`；离线评测：`test_eval_retrieval.py`、`test_eval_compound_retrieval.py`、`test_eval_real_corpus.py`（数字口径在 `docs/retrieval-baseline-2026-10-06.md`） |
| 7 | 会话管理（新建 / 切换 / 重命名 / 删除 / 导出、停止生成、编辑重发） | UI 侧栏与消息按钮 → `GET /api/session`、`/api/state`、`POST /api/conversations`、`.../switch`、`PUT`/`DELETE /api/conversations/{cid}` | `tests/test_state.py`、`test_server_state.py`、`test_chat_flow.py`、`test_delete_fast.py`；`test_frontend.py`（接线）、`test_frontend_render.py`（行为）；**手动**：新建 → 问 → 切走 → 切回 → 刷新 → 导出 |
| 8 | 文件预览：抽取正文 + 原件只读 | 点文件名 → `GET /api/conversations/{cid}/files/{file_name}`；原件 `.../files/{file_name}/raw` | `tests/test_file_preview.py`、`test_original_preview.py`、`test_frontend.py` 的 docx/xlsx/pptx 组；**手动**：上传 docx / xlsx / pptx 各点一次预览 |
| 9 | 安全：会话归属 cookie、Basic 认证、限流、同源、启动自检 | cookie `ragflow_owner`；`.env` 的 `HOST` / `AUTH_TOKEN`；`/api/chat` 限流 429 | `tests/test_auth.py`、`test_security_runtime.py`、`test_security.py`；**手动**：`HOST=0.0.0.0` 且无 `AUTH_TOKEN` → 拒绝启动；连续提问 → 429 + `Retry-After` |
| 10 | 部署与发版（Docker、更新、备份、Release notes 守卫、README 同步） | `Dockerfile` / `docker-compose.yml` / `scripts/update_deploy.py` / `scripts/backup_data.py` / `scripts/check_release_notes.py` / `scripts/sync_readme.py` | `tests/test_repo_hygiene.py`、`test_update_deploy.py`、`test_backup_data.py`、`test_cleanup_orphans.py` |

---

## 3. 改了哪里 → 必跑哪些守卫（影响面路由）

| 改了 | 单测（可 `--tests` 快速跑） | 还要 |
| --- | --- | --- |
| `src/server.py`（路由 / 契约 / SSE） | `test_chat_flow.py`、`test_image_question.py`、`test_refusal.py`、`test_auth.py`、`test_security_runtime.py`、`test_async_blocking.py`、`test_upload_progress.py` | 全量 `verify.py`；契约变了同步 `test_frontend*.py` |
| `src/templates/index.html`（前端） | `test_frontend.py`、`test_frontend_render.py` | **真渲染**过；`node` 必须在；手动走一遍 UI |
| `src/retrieval.py` / `scope.py` / `coverage.py` / `decompose.py` / `hits_merge.py` | `test_retrieval.py`、`test_scope.py`、`test_coverage.py`、`test_decompose*.py`、`test_delete_fast.py`、`test_reindex.py` | 动了默认值先过「误召回不降 + 延迟门」，写数字进基线 |
| `src/llm.py` / `prompts.py` / `answerability.py` / `vision.py` | `test_llm.py`、`test_answerability.py`、`test_partial_answer.py`、`test_refusal.py`、`test_vision.py`、`test_inline_abstention.py` | `tests/conftest.py` 里加同类隔离，别让单测真打大模型 |
| `src/state.py` / `security.py` / `auth` 相关 | `test_state.py`、`test_server_state.py`、`test_auth.py`、`test_security_runtime.py`、`test_delete_fast.py` | 手动验证 cookie 归属与旧会话绑定 |
| 增删 `src/` `scripts/` 文件、改测试条数 | — | `scripts/sync_readme.py --write`（`DESCRIPTIONS` 补一行，否则脚本报错）；`test_repo_hygiene.py` |
| `AGENTS.md` / `docs/` | `test_repo_hygiene.py` | `AGENTS.md` 硬上限 **8,000 字符**（`len(open(...).read())`） |

---

## 4. 只能手动的部分（自动化覆盖不到）

1. **真实模型链路**：读图质量、回答质量、拒答文案、延迟——单测全部用替身，不代表线上表现。
   `pyproject.toml` 里的 `API_KEY` / `BASE_URL` 必须真实可用，会花钱，别在循环里跑。
2. **浏览器观感与交互**：按钮禁用、toast、滚动、输入框焦点、草稿交接——`test_frontend_render.py`
   用的是 Node 内置 `vm` + 极小 DOM 替身，只能证明逻辑，不证明样式和真实事件。
3. **跨刷新 / 跨标签页**：cookie 归属、旧会话首次绑定、上传进度隔离 —— 需要真浏览器。
4. **Docker 部署与更新**：构建耗时几分钟，属发版动作，不在 `verify.py` 里。
5. **`ANSWER_THINKING_ENABLED` 开/关的质量 A/B（已登记待验证，暂缓）**：当前默认 `0`（关，行为同 v1.5.0），
   只有准备改默认值或推荐常开前才必须做。口径：10–20 条代表题（多跳 / 图表+知识库 / 计算 / 应拒答 / 部分可答），
   固定同一份检索 context，只切换 `ANSWER_THINKING_ENABLED=0/1`，对比答案正确率与完整性、拒答是否正确、来源引用、
   首字延迟、总耗时、reasoning+completion tokens；结论用于决定默认值或推荐场景，不改变接口契约。

---

## 5. 假绿风险清单（写守卫与看绿之前先读）

| 风险 | 现状与对策 |
| --- | --- |
| `assert "某字符串" in src` 当行为断言 | 只许钉接线；行为去 `test_frontend_render.py` 真渲染。改坏了守卫还绿 = 假绿，**每条新守卫必须做突变确认** |
| 没有 node | `test_frontend_render.py` 整组 skip —— `verify.py` 会警告，看到警告就别声称前端验证过 |
| `_extract_function` 只认 `function x(` / `async function x(` 声明 | 写成 `const x = () => {}` 会让守卫直接 `AssertionError`；模板字符串 `${}` 必须配平 |
| `_source_between(start, end)` 用 `html.index()` | 锚点不存在抛 `ValueError` —— 静态守卫的锚点必须是「任务完成时已存在」的函数名 |
| 单测真的去调大模型 | `tests/conftest.py` 的 autouse 隔离（reranker / 拆问 / 覆盖 / 限流）；新增外部调用必须加同类隔离 |
| README 里的数字手写 | 测试条数 / 结构树 / 格式表由 `sync_readme.py` 生成，CI 会 `--check` |

---

## 6. 维护这份地图

- 新增功能 / 新增路由 / 新增测试文件 → 在 §2 加一行，§3 补一句影响面。
- 这里**不写死测试条数**（会漂）；写死数字的地方只有 README 的 AUTO 块（脚本维护）。
- 改动前先读 `docs/architecture.md` 与 `AGENTS.md` §4 的硬约束——它们解释「为什么不能顺手改」。
