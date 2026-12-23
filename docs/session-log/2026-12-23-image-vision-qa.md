# 2026-12-23 截图识图问答改造：图片作题面/辅助材料，知识库唯一依据

> 承接 v1.4.0/v1.4.1 的「截图提问两段式（识别 → 可编辑确认 → 提交）」——那版本质是
> OCR 输入法：先把图读成一条问句填进输入框，原图不参与回答，纯图表截图会走到「图片里没读到文字」。
> 本轮把图片改成真正的多模态输入，同时保持「本地知识库问答」定位：图片只提供题面/条件/图表等辅助信息，
> 最终回答严格以检索到的知识库材料为唯一依据。
>
> 规格：`docs/superpowers/specs/2026-12-23-image-vision-qa-design.md`（`b8f4e8a`）
> 计划：`docs/superpowers/plans/2026-12-23-image-vision-qa.md`（`02d2e61`）
> 分支：`feat/image-vision-qa`（从 `main@93c8f66` 切出）→ PR #6 合并（`26999cc`）→ **v1.5.0 发布（`0bc2470`）**；
> 功能分支已删除，最终状态见 §六。

## 一、改造结果

- **交互**：点 `🖼️` / 粘贴 / 拖入截图只做本地压缩（长边 1600、JPEG 0.85）并挂缩略图，
  **绝不把任何识别文字写进输入框**；可只发图，也可附图提问/提要求；`×` 只移除图片、不清用户文字；
  切对话保存/恢复 `pending.draft`；本轮 UI 上限 1 张（`MAX_PENDING_IMAGES=1`），底层数据结构/接口/渲染/导出按 `images[]` 多图建模。
- **接口**：删除 `POST /api/ask/image/recognize` 与 `question` 事件；路由 18 → 17。
  `POST /api/ask/image` 改为 multipart：`images[]`（可重复文件，与 `reuse_images` 至少一个）+ 可选 `text`
  + `session_id` + `conv_id` + 可选 `truncate_to` / `reuse_images`；一次请求计 1 次共享限流配额。
- **链路**：新图落盘 → `vision.understand_images(images, user_text)` 多图识图（关思考、JSON）产出
  `{question, search_query}` → 复用现有 `retrieve_and_build_context`（拆问/HyDE/范围/覆盖/可答性原样）→
  `llm.stream_answer(effective_question, context, history, images=全部本轮图)` 带图 + 知识库材料流式回答。
  识图失败：有用户文字则降级用文字检索并仍带图回答，无文字返回 502；检索为空返回 400 且删本次新图、不落消息。
- **知识库唯一依据**：新增 `IMAGE_QA_SYSTEM_PROMPT_TEMPLATE`，明确「图片只作题面与辅助信息」「必须严格基于【参考背景】」
  「绝不能用模型自身知识补答」；纯文字 `QA_SYSTEM_PROMPT_TEMPLATE` 一字未改。
- **数据与兼容**：新用户消息写 `{content, images:[{stored,mime}], derived_question?}`，`derived_question` 仅在正文为空时保存；
  旧消息 `image` 单字段只读兼容（取图、复用、前端渲染/导出/编辑/重新生成）；SSE 首事件为 `images`；
  截断重发后清理不再被引用的孤儿图并保留复用图；`/api/chat` 不再读取/透传 `image`。
- **配置**：`IMAGE_MAX_COUNT=4`、`IMAGE_VISION_MAX_TOKENS=400`、`IMAGE_MAX_MB=10`、`IMAGE_VISION_MODEL=""`；
  `.env.example` / README / AGENTS 路由数 / verification-map 同步；AGENTS 7,982 / 8,000 字符。

## 二、模型能力探测与人类裁定（任务 0）

- 开工前真实探测发现：本机 `.env` 实际配置 `MODEL_NAME=qwen-flash`，该模型接受 `image_url` 但**静默丢弃图片**
  （带图与纯文本 `prompt_tokens` 相同，纯图表答错）。`qwen3-vl-plus` 返回 403 `insufficient_quota`；
  `qwen3.8-omni-flash` 返回账户 `Arrearage`；`qwen3.5-omni-plus` 可通过但公开价高（¥7/¥40 每百万 tokens）。
- 继续探测发现 **`deepseek-v4.1-flash`**（阿里云百炼，原生多模态视觉理解）通过全部探测：
  流式单图、一条消息两图、关思考 `max_tokens=400` JSON 识图、纯图表 Q3 读数、数字读数、带图 prompt_tokens 明显增加；
  公开价（北京）忙时 ¥2/¥8、闲时 ¥1/¥4 每百万 tokens。
- **人类裁定（2026-12-23）**：用户自行把本地 `.env` 的 `MODEL_NAME` 改为 `deepseek-v4.1-flash`（`.env` 不入库）；
  并明确要求任务 2 处理该模型默认开思考的问题。实现为 `llm.stream_answer` 的模型调用（纯文字与带图两条路径）
  显式传 `extra_body={"thinking": {"type": "disabled"}}`（同时符合 AGENTS 约束 23），并加守卫固定。
- 任务 0 报告（含 qwen/deepseek 各候选对比）在 `.superpowers/sdd/2026-12-23-image-vision-qa/task-0-report.md`（已忽略，不入库）。

## 三、实现过程（子代理驱动，任务 1–6）

提交链（`main@93c8f66` 之后）：

| 提交 | 内容 |
| --- | --- |
| `b8f4e8a` | 设计规格（图片作辅助材料，知识库唯一依据） |
| `02d2e61` | 实现计划（6 个任务 + 任务 0 探测门） |
| `c8901f4` | 任务 1：`IMAGE_MAX_COUNT` / 预算 400 配置 + `vision.understand_images` 多图识图（关思考 + JSON + 回退） |
| `716e642` | 任务 2：`IMAGE_QA_SYSTEM_PROMPT_TEMPLATE` + `stream_answer(..., images=None)` 图片 blocks / 历史清洗 / `resolve_query` 兜底 / 显式关思考 |
| `d0c4732` | 任务 3：删除 recognize、重写 `/api/ask/image` 与 `_image_upload_guard`/`_answer_question`/`_chat_stream`，`images` 事件、清理与旧 `image` 兼容；删除任务 1 临时包装 |
| `4a3493c` | 任务 4：前端附件条/`S.pending`/`S.compressing`/`S.editImages`、提交/失败恢复/编辑复用/多图渲染/导出 |
| `ccff7e1` | 任务 4 审查修复：切对话后 `sendBtn` 重算、committed 流错误不被 `renderChat` 抹掉、失败守卫恢复、`userBubbleNode(cid, idx)` 守卫 |
| `dc34c97` | 任务 5：`.env.example` / `sync_readme.py` / README（含 AUTO 块）/ AGENTS 路由 17 / verification-map 同步 |
| `7f3baaa` | 最终审查修复波：复用图读盘走 `run_in_threadpool`、committed 流错误不落半截 `full`、纯文字模板精确守卫（+3 测试，README 1014→1017） |
| 本归档 | 仅新增本会话日志与 `docs/session-log/INDEX.md` 条目 |

关键过程裁定与发现：

- **任务 1 拆分冲突（控制器裁定）**：`tests/conftest.py` 无条件 `import src.server`，而旧 `server.py` 顶层仍
  `from src.vision import question_from_image`；任务 1 若直接删除该符号，全部 pytest 在 setup 阶段 ImportError。
  裁定：任务 1 在 `src/vision.py` 暂留 3 行兼容包装 `question_from_image`（委托 `understand_images`），任务 3 改 import 后删除；
  任务 3 已删净，`src/tests/scripts` 无残留。
- **任务 4 计划内部锚点冲突（控制器裁定）**：静态守卫要求 `_source_between("const IMAGE_MAX_EDGE", "function isImageFile")`
  内含 `compressImage` 的缩放/canvas/toBlob 代码，而计划给定函数顺序把 `isImageFile` 放在前面；裁定把 `isImageFile`
  移到 `compressImage` 之后、`userBubbleNode` 之前（函数声明提升，语义不变），所有原断言保留。
- **任务 4 首轮审查 4 条 Important**：切对话到无 pending 对话时发送键状态未按新 `activeCid` 重算；
  committed 流错误被末尾 `renderChat()` 抹掉；失败分支断言被删弱且砍掉切走场景回归；`images` 事件失去
  `userBubbleNode(cid, idx)` 守卫。修复轮（`ccff7e1`）全部解决并经定向复审通过。
- **最终整分支审查 3 条 Important**：async 端点里复用图 `isfile + open().read()` 同步阻塞事件循环（AGENTS 20）；
  已 committed 流中断且已有部分 token 时半截回答进状态但错误展示不重绘（状态/展示不一致）；
  `test_llm` 纯文字提示词守卫用共享短语断言导致假绿。修复波 `7f3baaa` 全部解决，定向复审「所有发现均已解决，
  无新的 Critical/Important 破坏」。

## 四、验证

### 1. 全量验证（最终代码 HEAD `7f3baaa`，工作树干净）

命令：`.venv/Scripts/python.exe scripts/verify.py`（2026-12-23 23:29:51）→ **退出码 0，三行全 PASS，1017 passed**：

```text
git     : feat/image-vision-qa@7f3baaa (dirty 0)
[1/3] 环境自检  PASS（node v24.18.0）
[2/3] README 同步  PASS（README 与仓库实际一致）
[3/3] pytest      PASS（1017 passed，207.5 s）
      1017 passed, 1 warning in 200.08s (0:03:20)
== 汇总 ==  全部通过
  PASS  环境自检       node v24.18.0
  PASS  README 同步  rc=0
  PASS  pytest     1017 passed rc=0
  总耗时 242.9 s；证据日志 -> D:\temp\dsh-win-bash-282300-ef51876c\ragflow-verify\verify-20261223-232951.log
```

- 唯一 warning 是既有的 chromadb `DeprecationWarning`（`tests/test_inline_abstention.py`），与本次改动无关。
- 测试条数：基线 1047 → 任务 1–4 重写图片相关旧测试后 1014（旧 OCR/确认态 53 条等被 29 条新契约用例替代）
  → 最终修复波 +3 → **1017**；`scripts/sync_readme.py --write` 同步 README AUTO 块，`--check` rc=0。
- `AGENTS.md` 7,982 / 8,000 字符；`src/server.py` 17 条 `@app.` 路由与文档一致；`src/tests/scripts` 无 `question_from_image`
  与旧 `ask/image/recognize` 残留（忽略目录 `build/lib` 除外）。

### 2. 任务 6 真实模型 + 隔离 uvicorn 人工验收（9/9 PASS）

环境：`MODEL_NAME=deepseek-v4.1-flash`、隔离 uvicorn `127.0.0.1:8099`（`AUTH_TOKEN=`、临时 STATE/UPLOAD/VECTOR_DB 目录）、
真实 Chromium Headless + CDP 驱动真实 DOM，全部临时夹具在 `D:\temp\ragflow-img-accept-20261223-224100\`（仓库外）。

| # | 验收项 | 结果与关键证据 |
| --- | --- | --- |
| 1 | 题干截图、不打字直接发 | PASS：选图后输入框空、仅缩略图、↑ 可用；发送后用户消息 `content="" + images[{stored,mime}]`（服务端落 `derived_question`），回答引用《kb.txt》带 sources；刷新缩略图 `naturalWidth=900`、GET 200 |
| 2 | 知识库未命中 | PASS：法国首都题图 + 用户文字 → 400「未找到相关内容」，消息数不变、无「巴黎」；pending 图与文字原样恢复；点 × 后输入文字仍在 |
| 3 | 纯图表截图 | PASS：无「图片里没读到文字」；回答列出 Q1 60 / Q2 110 / Q3 240 / Q4 150、先升后降、Q3 最高，引用《sales.txt》 |
| 4 | 图片 + 文字要求 | PASS：「请用三点总结霍尔效应。」→ 三点式回答，全部来自《kb.txt》并带来源 |
| 5 | 无知识库文件拦截 | PASS：新空对话下选图与粘贴图片均 toast「请先上传文件」，无 pending、附件条隐藏 |
| 6 | 编辑重发 / 重新生成 | PASS：请求命中 `/api/ask/image`，FormData 含 `reuse_images` + `truncate_to=2` + `text`，**无 images 文件字段**；原图保留且加载正常；消息截断后重建 |
| 7 | 删除对话清目录 | PASS：确认删除后 `uploads/<sha1(sid)>/<conv_id>` 目录消失 |
| 8 | 旧 `image` 单字段兼容 | PASS：手写旧版 state 重启后旧会话加载，缩略图 `naturalWidth=800`、GET 200；编辑时 `S.editImages` 自动归一化；无控制台错误 |
| 9 | 多图后端（API/httpx） | PASS：一次传 2 图 → SSE 首事件 `images` 2 条、两张都可取回；`sources` 同时含 `kb.txt`/`sales.txt`；回答结合霍尔效应与 Q3 图表数据；前端 UI 仍限 1 张 |

补充观察：首轮用**英文**题干图对中文知识库测试时，识图产出英文 `search_query`，检索/关键词兜底都未命中（400 并正确恢复 pending）；
按计划改用中文题干图后通过。说明检索链路不做跨语言翻译，属于后续可选增强，不是本次契约失败。

## 五、延后 Minor / 已知观察（最终审查已甄别，不阻塞合并）

- **服务端校验顺序**：`reuse_images="[]"` 仍按非空先耗限流/走归属校验；复用文件存在性在总数/新图读字节之后；
  `truncate_to` 区间校验在落盘+识图之后（无效区间会白花一次识图调用）——规格与计划参考代码本身不一致，影响仅错误优先级与配额。
- **防御性加固**：`understand_images` 返回非 dict 时 502/降级路径未防御（异常路径会漏删新图）；`get_conv_image` /
  `get_file_raw` async 端点仍有单次同步 `os.path.isfile`；`_message_image_refs` 未防御非 list `messages`。
- **前端既有/后续项**：纯文字 `sendMsg` 流错误仍会被末尾 `renderChat()` 覆盖（基线既有，建议与图片路径共用 `streamError` 方案）；
  committed 后 `images` 事件缺失/非法时 `localUrl` 与 blob 不回收；`renderChat` 在 `!c` 时不清 DOM；
  `compressImage`/`isImageFile` 真实逻辑只靠静态字符串断言，Node harness 中均 stub；`sendMsg`/`submit*` 三份 SSE 解析可抽公共 helper。
- **测试缺口**：`vision` 的 WARNING/300·120 截长/模型选择/空 bytes；`llm` 的「（图片提问）」兜底、`images=[]`、5 条窗口；
  `/api/chat` 断连 499 旧用例被删后无反替代；`_sanitize_messages` 清洗 `derived_question`、空 reuse、新旧混合顺序；
  前端「先收 token 再流错误」已在本波补两条，images 事件非法/部分 abort 仍缺。
- **LLM 历史细节**：`_history_for_llm` 先 `[-5:]` 再过滤角色（与简报参考代码一致，消息角色实际只有 user/assistant）；
  `src/decompose.py:history_digest` 未兼容 `derived_question`（图片-only 后续复合追问受影响有限）。
- **文档/文案**：`.env.example:99`、`src/config.py` 注释、`tests/test_config.py` 注释沿用了计划原文错字「截认识图」；
  `docs/verification-map.md` 取图路由用 `{cid}` 简写（代码参数是 `{conv_id}`，全表既有风格）；
  `AGENTS.md` 环境变量表未列 `IMAGE_MAX_COUNT`/`IMAGE_VISION_MAX_TOKENS`（已 7,982/8,000 字符，无空间）。
- **忽略产物**：`build/lib` 下旧构建副本可能仍引用 `question_from_image`，属 `.gitignore` 的 `build/`，发版前清理/重建即可。
- **未覆盖的真实面**：Basic 认证弹窗、Docker 容器真链路、真实 20/60s 限流配额面（沿用历史 C 组挂账）。

## 六、合并与 v1.5.0 发版（2026-12-24 追加）

| 项目 | 实测 |
| --- | --- |
| PR | **#6**（https://github.com/HluckyRing/RAGFlow/pull/6）MERGED；PR CI `test` pass 3m14s（run `51374319381`） |
| 合并提交 | **`26999cc`**（`Merge pull request #6 from HluckyRing/feat/image-vision-qa`，`2026-12-23T16:01:37Z`） |
| 合并结果验证（AGENTS §6 ①） | `main@26999cc` 干净树：`.venv/Scripts/python.exe scripts/verify.py` → 退出码 0，三行全 PASS，**1017 passed**（208.1 s）；main push CI `51376132655` success |
| 分支清理 | 本地 + 远端 `feat/image-vision-qa` 已删除；`git fetch --prune` 后 `main == origin/main == 26999cc` |
| 发版提交 | **`0bc2470`** `build(发布): v1.5.0——截图识图问答改造（多模态图片作辅助材料）`：`pyproject.toml` 1.4.1→1.5.0 + `docs/release-notes-1.5.0.md`（**4393 字符**） |
| 发版前预检 | `scripts/check_release_notes.py --tag v1.5.0` 通过（4393 字符）；本地 `python -m build --wheel` 得 `ragflow-1.5.0-py3-none-any.whl` 824,253 B / 38 entries / METADATA Version 1.5.0 / index.html 含 `imageBarThumbs`/`submitPendingImages`/`submitReuseImages`/`messageImages` 且无旧 recognize 端点；发版提交前全量 `verify.py` 三行 PASS / 1017 passed |
| 标签 | annotated tag **`v1.5.0`**（tag 对象 `92cfe33` → 提交 `0bc2470`），已推远端；`git ls-remote --tags` 核对 tag 与 peeled commit 一致 |
| Release workflow | run **`51379623888`**：success（20 s，`publish.yml`，ubuntu-latest） |
| GitHub Release | **Latest**（`gh release list` 首行）、非 draft、非 prerelease、`publishedAt 2026-12-23T16:18:20Z`、作者 `github-actions[bot]`；URL：https://github.com/HluckyRing/RAGFlow/releases/tag/v1.5.0 |
| Release 正文 | 与 `docs/release-notes-1.5.0.md` 逐字一致（body 4393 字符，`body_matches_notes=True`），不是 `Full Changelog` |
| 附件 | `ragflow-1.5.0-py3-none-any.whl` **823,838 字节**；实下载回读：38 entries、`METADATA` Version **1.5.0**、`src/templates/index.html` 含新图片交互符号且无 `/api/ask/image/recognize`、`src/vision.py` 含 `understand_images` 且无 `question_from_image` |
| main push CI | run **`51379587309`**：completed / **success**（2m48s） |
| 本归档 | 仅更新 `docs/session-log/2026-12-23-image-vision-qa.md` 与 `INDEX.md`（合并/发版记录），不改代码 |

- 升级注意：破坏性变更——删除 `POST /api/ask/image/recognize`、`POST /api/ask/image` 改收
  `images[] + text + reuse_images/truncate_to`、`/api/chat` 不再透传 `image`；需 Ctrl+F5 刷新前端 + 重建 Docker 镜像
  （`git pull && python scripts/update_deploy.py`）；回退 v1.4.1（注意新版写入的 `images[]` 消息不被旧版识别）。
  模型侧需使用支持图片输入且能关闭思考的模型（当前验证：阿里云百炼兼容端点 + `deepseek-v4.1-flash`）。
