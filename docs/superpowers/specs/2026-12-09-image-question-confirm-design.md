# 截图提问改造：识别后进入可编辑确认态（2026-12-09）

> 起点：v1.3.0 的截图提问是**一次性**的——选图即发起提问，用户没有机会检查模型把图读成了什么。
> 本设计把它拆成「识别」和「提问」两段，中间插一段用户可编辑的确认态。
>
> 关联：`docs/superpowers/specs/2026-11-30-image-question-design.md`（v1.3.0 原始设计）、
> `docs/session-log/2026-11-30-image-question.md`、`AGENTS.md` 第 4 节硬约束。

---

## 1. 目标与非目标

### 目标

1. 图片识别完成后**不自动发起提问**。
2. 识别结果填入可编辑的提问文本框并**保持在编辑状态**，用户可检查、补充、修改。
3. 只有用户**点击 ↑ 按钮或按 Enter** 才发送问题。
4. 上传 / 识别过程中**不可能误触发提问**（按钮禁用条件与提交逻辑一并调整）。

### 非目标（YAGNI）

- **不做多图**。后端消息模型里 `image` 是单数（`entry["image"]` / `_image_payload` / `body.image` /
  `S.editImage` / 导出 / `buildMessageImage`），多图是一次跨前后端的 schema 改动，不在本次范围。
  本设计只保证**待定状态按对话存**，将来加多图时这一层不必返工。
- 不做识别结果的历史记录 / 草稿持久化。`pending` 只在内存，刷新即丢。
- **`/api/chat` 请求/响应契约不变**：它本来就收 `image: {stored, mime}`（给「编辑重发」用）；
  仅把 `request` 透传进 `_answer_question`，在检索期间客户端断连时**不落盘并返回 499**
  （同一口径也用于 `/api/ask/image`，见 §4.5）。

---

## 2. 架构总览

```
今天： 选图 → POST /api/ask/image ──(读图 + 落盘 + 检索 + 回答)──> SSE 流

改后： 选图 → POST /api/ask/image/recognize ──(只读图，不落盘)──> {"question": "..."}
              ↓
        填入输入框 + 待定条（缩略图）  ← 用户检查 / 补充 / 修改
              ↓  点 ↑ 或按 Enter
        POST /api/ask/image  ──(落盘 + 检索 + 回答，跳过读图)──> SSE 流
```

两个端点职责正交，靠**结构性保证**而不是纪律：

- `recognize` **没有写盘的代码路径**（不是"记得删"，是做不到）。
- `ask/image` **没有读图的代码路径**（新增必填表单字段 `question`，`question_from_image` 调用整段删除）。

**孤儿文件因此不可能产生**：图片只在它即将被消息引用的那一刻（提交时）落盘。

---

## 3. 前端状态

新增两个字段，与现有 `S.isStreaming` / `S.editIndex` 并列：

| 字段 | 形状 | 作用 |
| --- | --- | --- |
| `S.pending` | `{ [cid]: { blob, text, objectUrl } }` | 按对话存的待提交图片 + 识别文字 |
| `S.reading` | `null \| { cid, previewUrl }` | 识别中标记，用来挡入口；`previewUrl` 是识别条的本地预览，结束时必须 `revokeObjectURL` |

两处刻意的精简（避免写进去就变死代码）：

- `pending` **不带 `mime`**：服务端 `_image_ext` 先信文件名，提交时仍按今天的约定
  `form.append('image', blob, 'shot.jpg')` 传，扩展名由服务端推。
- `reading` **不带 `AbortController`**：识别只有 150 ms~3 s 且被 `LLM_TIMEOUT=60` 兜住，
  本次不给它停止能力。今天那套 abort 是为「读图 + 回答」整条流服务的，拆开后回答流仍由
  `S.activeStream` 管，识别这一段不需要。

`S.isStreaming` **不再**被识别阶段占用——它回到字面语义「有一条回答流在跑」。
识别中**不得**调用 `setSending(true)`：那会把 ↑ 变成 `■ 停止`，而此时没有流可停。

### 3.1 按钮与入口禁用矩阵

| 状态 | ↑ 按钮 | Enter | 🖼️ / 拖入 / 粘贴 | 上传文件 | 切对话 |
| --- | --- | --- | --- | --- | --- |
| 空闲 | 有文字才可用 | 可提交 | 可选图 | 可 | 可 |
| **识别中** | **禁用**（不是停止态） | **不提交** | **忽略 + toast** | 可 | 可，结果写进 `pending[cid]` |
| **确认态** | 有文字才可用 | 照常提交 | **替换**旧图 | 可 | 保存 / 恢复框内文字 |
| 流式中 | `■` 停止（现状） | 不提交 | 忽略 | 不可（现状） | 现状 |

三条入口（`imageInput` change / `onDrop` / `onPaste`）都直接调 `recognizeImage`
（`imageBtn` 只负责触发 `imageInput.click()`）；识别中重入拦截统一在 `recognizeImage` 开头。

**每格由谁执行**（避免实现时靠猜）：

- 识别中 ↑ 禁用 → `updateSend()` 里加 `S.reading` 早退分支，**不动** `setSending`
- 识别中 Enter 不提交 → `handleKey` 里 `S.reading` 早退（与现有 `S.isStreaming` 早退并列）
- 识别中选图被忽略 → `recognizeImage` 开头 `if (S.reading) return toast(...)`
- 确认态替换 → 识别成功后 `discardPending(cid)` 再写新 pending（识别失败保留旧 pending）
- 识别中上传文件**不挡**（现状 `uploadFiles` 只挡 `S.isStreaming`）→ 上传成功后走
  `activateConversation` 切到新对话：识别条/待定条按 cid 交接，识别结果仍写进原 cid 的
  `pending[cid]`；原对话若在识别期间被删，成功回来时不重建 pending

### 3.2 确认态的呈现

输入区加一条 `imageBar`，仿现有 `editBar` 的位置与样式：

```
┌─────────────────────────────────────────────┐
│ [缩略图] 图片已识别，可修改文字后提交    [×] │
├─────────────────────────────────────────────┤
│ [textarea: 识别出的问句，可编辑]  🖼️ 📎 ↑   │
└─────────────────────────────────────────────┘
```

- 识别完成 → 框内填入识别结果、`autoResize`、光标移到末尾、待定条显示缩略图（`URL.createObjectURL(blob)`）。
- **不再往 `c.messages` push 任何东西**：今天那条 `🖼️ 正在读图…` 待定气泡整段消失，
  会话在提交前是干净的。随之**删除** `setPendingImageText` / `removePendingImageBubble`
  两个只服务于待定气泡的函数；`pendingImageNode` 不删，**改名 `userBubbleNode`** 挪到提交阶段
  ——定位「本对话 + 本下标」这条能力还要用（2026-11-30 最终审查 I1：按「最后一条用户气泡」找，
  切走对话后会去动别人的 DOM）。它们钉住的测试见 §6.2。
- 提交时：先按普通发送路径 push 用户气泡（`image: { localUrl }`），**再**用
  「本对话 + 消息下标」定位那条气泡的节点——也就是把今天 `pendingImageNode` 的定位思路
  整体挪到提交阶段，而不是原样保留（提交前屏幕上并没有那条气泡）。
- 提交后走今天的 SSE 处理：`question` 事件带回 `{stored, mime}`，把缩略图从 blob URL 换成取图端点，
  并 `revokeObjectURL`。服务端问句来自表单，所以事件里的 `content` 必然等于用户提交的文本，
  前端不必再改气泡正文（但仍要处理 `image` 字段的换地址）。

### 3.3 切对话的框内文字交接

`switchConv` 今天**不动输入框**（草稿跨对话不丢）。为了不制造回归，只在有 pending 时介入：

- 切走时：若 `pending[oldCid]` 存在 → 把框内当前文字存进 `pending[oldCid].text`，清空框。
- 切回时：若 `pending[newCid]` 存在 → 从它恢复框内文字与待定条；**不存在则不动框**。

已知边界（接受）：A 有 pending 时切到 B、在 B 打了草稿、再切回 A → 框被 A 的 pending 文字覆盖，B 的草稿丢。
不在本次解决（需要按对话存草稿，属于另一件事）。

### 3.4 三条互斥与移除规则

1. **`×` 移除控件**（本次新增）：丢弃 `pending[cid]`、`revokeObjectURL`、清空框内识别文字、隐藏待定条。
   **不删任何磁盘文件**——此时还没有文件。
2. **编辑历史提问 vs pending 互斥**：`startEditMsg` 时若当前对话有 pending → 丢弃 pending 并
   toast「已放弃待提交的图片」。理由：两者都要改写同一轮消息（`truncate_to` 截断 vs 新增一轮），语义冲突。
3. **确认态再选图 = 替换**：丢弃旧 pending（`revokeObjectURL`）后走完整识别流程。

---

## 4. 后端契约

### 4.1 新增 `POST /api/ask/image/recognize`

- **入参**（multipart）：`image`（必填）、`text`（hint，可选）、`session_id`、`conv_id`
- **校验顺序**照抄今天的 `ask_image`（`src/server.py:1013-1048`）：没收到图片 → 400 / 限流 → 429 /
  格式 → 400 / 大小 → 413 / 会话归属 → 403 / 对话不存在 → 400 / 对话无文件 → 400 /
  读字节后「图片是空的」→ 400 / 读字节后**再查一次大小** → 413（`_upload_size` 拿不到大小时的双保险）
- **不落盘**，直接 `question_from_image(data, mime, hint)`
- **返回** `200 {"question": "..."}`
- 读不到字 → `400 {"error": "图片里没读到文字，换一张更清晰的图，或者直接打字提问"}`
- 读图抛异常 → `502`，文案沿用今天（今天还要删图，现在无图可删）

### 4.2 改造 `POST /api/ask/image`

- 新增**必填**表单字段 `question`；`text` 字段移除（hint 只在识别阶段有意义）
- **校验**：同上（共用 `_image_upload_guard`），之后 `question` 非空（空则 400）
- **删除 `question_from_image` 调用**，直接用表单问句
- 落盘 → `_answer_question(..., image={stored, mime}, emit_question=True)`
- 失败删图路径**收敛为两条**（原「读图失败」「没读到字」两条随读图流程一起删除——
  识别阶段根本不落盘，没有可删的东西）：
  `_answer_question` 抛异常 → 删图后重抛 → 500；返回非 `StreamingResponse` → 删图
  （覆盖检索没命中 400 与会话中途被删）
- 仍返回与 `/api/chat` 同格式的 SSE

### 4.3 限流

两个端点**各算 1 次配额**，与打字提问共用同一把 `_chat_limiter`。

**副作用（已确认接受）**：一次图片提问从 1 次配额变成 2 次，`CHAT_RATE_LIMIT=20 / 60s`
实际变成 10 次图片提问 / 60 秒。不这么算的话，识别就成了一个不受限的付费模型调用口——
而限流存在的理由正是「每问一次都要花钱调大模型，被刷就是真金白银」。

### 4.4 路由数

`17 → 18`。`AGENTS.md:47` 的「FastAPI 应用：17 个路由」需同步改（该数字非 `sync_readme.py` 生成，手工维护）。

### 4.5 `/api/chat` 断连同口径（最终审查 I1 回写）

`/api/chat` 的请求 / 响应契约不变（仍收 `question` / `session_id` / `conv_id` / 可选
`truncate_to` / `image`）。`chat()` 把 `request` 透传给 `_answer_question`：检索完成后、
`_append_message` 之前 `await request.is_disconnected()`，断连返回
`499 {"error": "客户端已断开"}` 且**不落盘、不生成回答**。
`/api/ask/image` 同口径；它见到非 `StreamingResponse` 走既有删图路径，因此断连也不留孤儿文件。

---

## 5. 错误处理

| 场景 | 行为 |
| --- | --- |
| 识别读不到字（400） | 无图落盘；**框内保留用户原有文字**（不清空）；toast 报错；用户可直接打字提问 |
| 读图失败（502） | 同上，toast「读图失败，请重试或直接打字提问」 |
| 识别中用户点 ↑ / 按 Enter | 静默不提交（按钮本身禁用，Enter 走早退） |
| 识别中再选一张图 | 忽略 + toast「正在识别图片，请稍候」 |
| 识别中切走对话 | **不取消**；结果写入 `pending[cid]`，切回时可见（比今天"切走即取消"更宽松） |
| 提交时检索无命中（400） | 删掉刚落盘的图；**待定状态保留**（用户可改文字重试，不必重新选图） |
| 提交时网络异常 / 响应头前中断（未 committed） | 服务端未成立则删图；**待定状态保留**（含用户改过的文字，写回 `pending[cid]`）；仅仍停在原对话时回填输入框与待定条；toast |
| 已 committed 后流中断 | 提问已入库；**不恢复待定状态**（不删已落盘的图）；保持用户气泡 + 已生成内容 / 错误展示 |
| 识别后刷新页面 | `pending` 只在内存，丢失；用户重新选图即可（已接受的代价） |

**关键一条：提交失败时保留待定状态。** 今天失败就整条气泡从会话里摘掉；改后图片还没进会话，
保留它才能让用户改个措辞重试，而不是重走一遍读图。

---

## 6. 测试与守卫

### 6.1 现有后端 24 条里语义要变的（重新裁定，不是硬改）

| 用例 | 变化 |
| --- | --- |
| `test_hint_reaches_the_reader` | 移到 recognize 端点 |
| `test_unreadable_image_returns_400_and_leaves_nothing_behind` | 移到 recognize；「不留痕迹」变成「**从未落盘**」 |
| `test_vision_failure_returns_502_and_deletes_the_stored_image` | 移到 recognize；断言无文件产生 |
| `test_rejects_non_image_formats / oversized / requires_a_knowledge_base` | 拆成两条，两个端点都校验 |
| `test_shares_the_rate_limiter_with_text_chat` | 改成「两个端点都与打字提问共用」 |
| `test_empty_retrieval / answer_question_crash / question_event / persists / edit_resend / chat_drops_illegal` | **保留在提交路径**，基本不动 |

### 6.2 现有前端守卫：删掉待定气泡会连带失效的一批

`tests/test_frontend.py` 506 行起的注释块里有一整块（18 条，首条用例在 527 行）图片提问静态守卫，
`tests/test_frontend_render.py` 有 `rendered_caption` fixture + 3 条真渲染用例。
它们钉的正是本次要删的机制，**必须逐条重新裁定**（实现时必须整块重审，不能只改报错的那几条）：

| 用例 | 处置 |
| --- | --- |
| `test_pending_image_bubble_is_addressed_by_conversation_and_index` | **删**（`pendingImageNode` 没了） |
| `test_pending_image_text_only_replaces_the_caption_not_the_thumbnail` | **删**（`setPendingImageText` 没了） |
| `test_image_question_failure_drops_the_reading_bubble` | **删**（`removePendingImageBubble` 没了） |
| `test_image_question_shows_a_reading_state` | **改**：断言 `'🖼️ 正在读图…'` 的那条作废；改成断言识别态在待定条上可见 |
| `test_aborted_image_question_does_not_keep_the_placeholder` | **删**（识别不再有 abort，也没有占位符） |
| `test_question_event_replaces_the_pending_bubble` | **删**（气泡正文不再由 question 事件改写；「只换缩略图地址」由下面两条接管） |
| `test_question_event_adopts_the_stored_image` / `test_question_event_swaps_the_thumbnail_to_the_stored_image_in_place` | **改**：断言基本不变，但定位改到 `submitWithImage` 的函数体（换地址逻辑挪到提交阶段） |
| `test_image_question_keeps_the_captured_conversation_after_the_await` | **改**：归属保证从「气泡推进哪个对话」变成「结果写进 `pending[cid]`」 |
| `test_image_compression_window_is_not_reentrant` | **改**：重入拦截从 `S.isStreaming` 换成 `S.reading` |
| `test_image_question_entry_exists` / `image_is_compressed_before_upload` / `compress_image_always_settles` / `paste_and_drop_split_images_from_files` / `user_bubble_renders_the_attached_image` / `image_url_is_built_from_the_session_and_stored_name` / `existing_messages_without_image_still_render` / `export_marks_the_original_image_without_embedding_base64` | **保留**（与待定气泡无关） |
| `rendered_caption` fixture + `test_pending_caption_swap_keeps_the_thumbnail` / `test_pending_bubble_locator_refuses_a_switched_conversation` / `test_remove_pending_bubble_takes_only_that_row_off` | **删**（三个函数都没了） |

合计 **删 5 / 改 5 / 保留 8 = 18**（`rendered_caption` 那 3 条在另一个文件，不计入这 18）。

`AGENTS.md` 第 7 节：静态子串守卫只许钉「接线还在」。**接线被删，守卫跟着删**；
需要继续保证的行为一律改写成 §6.4 的真渲染用例，不许用子串断言顶替。

### 6.3 新增后端用例

- `recognize` **不落盘**：跑完扫上传目录断言零文件
- submit 缺 `question` → 400
- submit **跳过读图**：monkeypatch 让 `question_from_image` 抛错，提交仍成功
  ——这条是"读图调用真被删掉"的承重断言

### 6.4 新增前端真渲染用例

写在 `tests/test_frontend_render.py`（`AGENTS.md` 第 7 节：不许用 `assert "某字符串" in src` 当行为断言）：

- **禁用矩阵**：识别中 ↑ 禁用且 `textContent` 不是 `■`；Enter 不触发提交
- **按键派发**：有待提交图时 ↑ 与 Enter 都必须走 `submitWithImage`，没有时照常发文字
- **切对话**：保存与恢复框内文字；无 pending 的对话不受影响
- **替换**：确认态再选图，旧 blob URL 被 `revokeObjectURL`
- **`×` 移除**：pending 清空、objectUrl 被回收、框内文字清空

**每条守卫必须做突变确认**：把被守卫的那行实现改坏，守卫必须变红。

**harness 注意（三条都是踩过才知道的）：**

1. `_extract_function` 只认 `function <名字>(` / `async function <名字>(` 这两种**函数声明**，
   靠花括号配对切源码；写成 `const x = () => {…}` 会直接 `AssertionError`，
   函数体里的模板字符串 `${}` 也必须配平（安全失败，不是假绿）。
2. `_source_between(start, end)` 用 `html.index()` 找锚点，**锚点不存在抛 `ValueError`**，
   所以守卫的锚点必须是**该任务结束时已经存在**的函数。
3. node 的 `FormData.append(name, value, filename)` 要求 `value` 是 `Blob`（浏览器允许字符串），
   凡是 harness 要跑 `recognizeImage`/`submitWithImage` 的，**必须把 `FormData` 换成空壳**，
   否则会在 `append` 那行崩掉，红得莫名其妙。

### 6.5 收尾

- 全量 `pytest`（用项目 venv 的 python）
- `python scripts/sync_readme.py --write`（测试条数是自动生成块，CI 会 `--check`）
- `AGENTS.md:47` 路由数 17 → 18

---

## 7. 变更文件清单

| 文件 | 改动 |
| --- | --- |
| `src/server.py` | 新增 `ask_image_recognize` 路由；改造 `ask_image`（`question` 字段、删读图）；`text` 字段移除 |
| `src/templates/index.html` | `S.pending` / `S.reading`；`askWithImage` 拆成 `recognizeImage` + `submitWithImage`；`imageBar` + `×`（`dropPendingImage`）；禁用矩阵；切对话交接；删 `setPendingImageText` / `removePendingImageBubble`，`pendingImageNode` 改名 `userBubbleNode` |
| `tests/test_image_question.py` | 按 §6.1 重新裁定 + §6.3 新增 |
| `tests/test_frontend.py` | 按 §6.2 逐条重新裁定（删 5 条 / 改 5 条 / 保留 8 条） |
| `tests/test_frontend_render.py` | 按 §6.2 删 `rendered_caption` 一组 3 条 + §6.4 新增真渲染用例 |
| `AGENTS.md` | 路由数 17 → 18 |
| `README.md` | 测试条数（`sync_readme.py --write` 自动） |

`src/vision.py` **不改**：`question_from_image` 的语义（读图 → 问句 / `None` / 抛异常）完全不变，
只是调用方从「识别+提问」变成「只识别」。

---

## 8. 验收判据

1. 选图 / 粘贴 / 拖入图片后，**不发起任何提问**：会话里不出现气泡，`/api/chat` 与 `/api/ask/image` 零请求。
2. 识别结果出现在输入框且可编辑；待定条显示缩略图。
3. 识别中：↑ 禁用且不是停止态、Enter 不提交、再选图被忽略。
4. 改完文字点 ↑ 或按 Enter → 提问发出，会话里出现带缩略图的用户气泡 + 流式回答。
5. 提交后刷新页面，缩略图仍可回看（原图已落盘）。
6. 识别失败 / 读不到字：框内原有文字不丢，无孤儿文件（扫上传目录断言）。
7. 提交失败（检索无命中）：待定状态保留，可改文字重试。
8. 切走再切回：识别文字与待定图都还在。
9. `×` 移除后：待定条收起、框内识别文字清空、blob URL 被回收；此时再输入并提交，是一条**不带图**的普通文字提问。
10. 确认态下点某条历史提问的「编辑」→ pending 被丢弃并 toast，不会出现「既截断旧轮次又带新图」。
11. 识别与提交**各消耗一次限流配额**（连续 20 次识别会触发 429 + `Retry-After`）。
12. 全量 `pytest` 绿；`sync_readme.py --check` 绿；每条新守卫突变确认变红。

---

## 9. 延后项

| 项 | 说明 |
| --- | --- |
| 多图上传 | 见 §1 非目标。待定状态已按对话存，将来不必返工这一层；门槛在后端消息模型的 `image` 单数 |
| 识别结果持久化 | 刷新即丢。要做需要把 blob 落盘或存 sessionStorage，后者有大小上限问题 |
| 真实截图批次实测 | v1.3.0 遗留：实测用的是 12 张 Pillow 合成图，设计要求 10~15 张真实截图。本次不涉及 |
| 按对话存输入框草稿 | §3.3 已知边界：切回有 pending 的对话会覆盖当前草稿 |
