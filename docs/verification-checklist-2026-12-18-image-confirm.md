# 验证清单 — 截图提问：识别 → 确认 → 提交（`feat/image-confirm`）

> 配套：规格 `docs/superpowers/specs/2026-12-09-image-question-confirm-design.md`
> ｜计划 `docs/superpowers/plans/2026-12-09-image-question-confirm.md`（逐行口径以计划为准）
> ｜功能地图 `docs/verification-map.md`
>
> **怎么用**：每完成一个任务，勾一行；「突变」列没勾 = 这条守卫可能是假绿（`AGENTS.md` §7：
> 把被守卫的那行实现改坏，守卫必须变红）。**测试条数不写死在这里**——以 `scripts/verify.py`
> 实际输出为准，README 的 AUTO 块由 `sync_readme.py --write` 生成。

---

## 0. 基线（任务 0）— 2026-12-18 已核

- [x] `.venv\Scripts\python.exe -V` → `Python 3.11.7`；`fastapi / chromadb / openai / pytest` 均可导入
- [x] `node --version` → `v24.18.0`（没有它 `test_frontend_render.py` 整组 skip）
- [x] `.venv\Scripts\python.exe scripts/verify.py` → 全绿：**972 passed**（pytest 88.2 s，总 106 s）
  - 972 = 963（v1.3.0 基线）+ 9（本次新增的 `tests/test_verify_script.py`）
- [x] 工作树干净（只有本次新增的 verify / 地图 / 清单等未提交改动）

---

## 1. 后端守卫（`tests/test_image_question.py`）

### 1.1 语义变化 6 组（规格 §6.1，重新裁定不是硬改）

| 现有用例 | 裁定 | 状态 |
| --- | --- | --- |
| `test_hint_reaches_the_reader` | 移到 recognize：`test_recognize_hint_reaches_the_reader` | [ ] |
| `test_unreadable_image_returns_400_and_leaves_nothing_behind` | 移到 recognize：`test_recognize_unreadable_image_returns_400`，断言「**从未落盘**」 | [ ] |
| `test_vision_failure_returns_502_and_deletes_the_stored_image` | 移到 recognize：`test_recognize_vision_failure_returns_502`，断言无文件产生 | [ ] |
| `test_rejects_non_image_formats…` / `test_rejects_oversized_images_at_the_door` / `test_requires_a_knowledge_base` | 拆成两条，**两个端点都校验** | [ ] |
| `test_shares_the_rate_limiter_with_text_chat` | 改成「recognize 与 submit 都与打字提问共用同一把 `_chat_limiter`」 | [ ] |
| `test_empty_retrieval_*` / `test_answer_question_crash_*` / `test_question_event_*` / `test_image_message_persists_*` / `test_edit_resend_keeps_the_thumbnail` / `test_chat_drops_illegal_image_payloads` | **保留在提交路径**，基本不动 | [ ] |

### 1.2 新增 recognize 用例（任务 1，10 条）

- [ ] `test_recognize_returns_the_question_without_asking` —— 只回 JSON，不发 SSE
- [ ] `test_recognize_never_writes_the_image_to_disk` —— **承重**：跑完扫上传目录断言零文件
- [ ] `test_recognize_hint_reaches_the_reader`
- [ ] `test_recognize_unreadable_image_returns_400`
- [ ] `test_recognize_vision_failure_returns_502`
- [ ] `test_recognize_rejects_non_image_formats_without_calling_the_model`
- [ ] `test_recognize_rejects_oversized_images_at_the_door`
- [ ] `test_recognize_requires_a_knowledge_base`
- [ ] `test_recognize_checks_session_ownership`
- [ ] `test_recognize_shares_the_rate_limiter_with_text_chat`

### 1.3 新增 submit 用例（任务 2，3 条）

- [ ] `test_submit_requires_a_question` —— 缺必填表单字段 `question` → 400
- [ ] `test_submit_never_calls_the_vision_model` —— **承重**：monkeypatch 让 `question_from_image` 抛错，提交仍成功
- [ ] `test_submit_persists_the_edited_question` —— 用户改过的文字原样进消息

---

## 2. 前端静态「接线还在」守卫（`tests/test_frontend.py`，18 条逐条裁定）

> 静态子串断言只钉接线；**行为**一律在 `tests/test_frontend_render.py` 里写真渲染用例（§3）。

### 2.1 删（5）— 钉的正是本次要删的机制

- [ ] `test_pending_image_bubble_is_addressed_by_conversation_and_index`（`pendingImageNode` 没了）
- [ ] `test_pending_image_text_only_replaces_the_caption_not_the_thumbnail`（`setPendingImageText` 没了）
- [ ] `test_image_question_failure_drops_the_reading_bubble`（`removePendingImageBubble` 没了）
- [ ] `test_aborted_image_question_does_not_keep_the_placeholder`（识别不再有 abort / 占位符）
- [ ] `test_question_event_replaces_the_pending_bubble`（气泡正文不再由 `question` 事件改写）

### 2.2 改（5）

- [ ] `test_image_question_shows_a_reading_state` —— 作废 `'🖼️ 正在读图…'`，改断言识别态在待定条上可见
- [ ] `test_image_compression_window_is_not_reentrant` —— 重入拦截从 `S.isStreaming` 换成 `S.reading`
- [ ] `test_image_question_keeps_the_captured_conversation_after_the_await` —— 归属保证：结果写进 `pending[cid]`
- [ ] `test_question_event_adopts_the_stored_image` —— 定位改到 `submitWithImage` 函数体
- [ ] `test_question_event_swaps_the_thumbnail_to_the_stored_image_in_place` —— 同上

### 2.3 保留（8，不该动）

- [ ] `test_image_question_entry_exists` ｜ `test_image_is_compressed_before_upload` ｜ `test_compress_image_always_settles` ｜ `test_paste_and_drop_split_images_from_files`
- [ ] `test_user_bubble_renders_the_attached_image` ｜ `test_image_url_is_built_from_the_session_and_stored_name` ｜ `test_existing_messages_without_image_still_render` ｜ `test_export_marks_the_original_image_without_embedding_base64`

### 2.4 新增（任务 4，`tests/test_frontend.py` 末尾 4 条）

- [ ] `test_submit_never_touches_the_input_before_the_user_acts`
- [ ] `test_submit_failure_keeps_the_pending_image` —— 提交失败保留待定状态
- [ ] `test_submit_transfers_object_url_ownership`
- [ ] `test_failed_submit_does_not_revoke_the_restored_blob`

---

## 3. 前端真渲染守卫（`tests/test_frontend_render.py`）

### 3.1 删（3）+ 删 `rendered_caption` fixture

- [ ] `test_pending_caption_swap_keeps_the_thumbnail`
- [ ] `test_pending_bubble_locator_refuses_a_switched_conversation`
- [ ] `test_remove_pending_bubble_takes_only_that_row_off`

### 3.2 任务 3 新增（12）

- [ ] `test_pending_is_kept_per_conversation`
- [ ] `test_pending_text_is_saved_and_restored`
- [ ] `test_discard_releases_the_object_url`
- [ ] `test_reading_disables_send_without_turning_it_into_stop` —— 识别中 ↑ 禁用且不是 `■`
- [ ] `test_enter_does_not_submit_while_reading`
- [ ] `test_enter_sends_text_until_submit_is_wired_in_task_4`
- [ ] `test_discard_button_clears_the_recognized_text` —— `×` 清空框内文字
- [ ] `test_empty_input_keeps_send_disabled`
- [ ] `test_shift_enter_never_submits`
- [ ] `test_picking_another_image_replaces_the_pending_one` —— 替换时旧 blob URL 被 `revokeObjectURL`
- [ ] `test_bubble_locator_finds_the_row_in_the_same_conversation` —— `userBubbleNode`（守 I1 那个真 bug）
- [ ] `test_bubble_locator_refuses_a_switched_conversation`

### 3.3 任务 4 新增（2）

- [ ] `test_enter_submits_with_the_pending_image`
- [ ] `test_send_button_submits_with_the_pending_image`

### 3.4 任务 5 新增（4）

- [ ] `test_leaving_a_conversation_with_pending_saves_the_edited_text`
- [ ] `test_returning_restores_the_pending_text_and_bar`
- [ ] `test_a_conversation_without_pending_keeps_its_draft`
- [ ] `test_editing_history_discards_the_pending_image`

### 3.5 突变确认记录（每条新守卫都要做）

- [ ] 任务 1：改坏 `ask_image_recognize` 的「不落盘」/ 校验顺序 → 对应用例变红
- [ ] 任务 2：把 `question_from_image` 调回去 → `test_submit_never_calls_the_vision_model` 变红
- [ ] 任务 3：把 `updateSend` 的 `S.reading` 早退删掉 → `test_reading_disables_send…` 变红；`revokeObjectURL` 挪到赋值后 → `test_discard_releases…` / `test_picking_another_image…` 变红
- [ ] 任务 4：`submitWithImage` 的失败分支里 revoke → `test_submit_failure_keeps_the_pending_image` 变红
- [ ] 任务 5：把 `startEditMsg` 的 `discardPending` 删掉 → `test_editing_history_discards_the_pending_image` 变红

---

## 4. 收尾（任务 6）

- [ ] `AGENTS.md` 路由数 **17 → 18**（`| server.py | FastAPI 应用：17 个路由 |`）；改完确认 `len(AGENTS.md) ≤ 8000`
- [ ] `.venv\Scripts\python.exe scripts/sync_readme.py --write`（测试条数 / 结构树自动更新）→ 看 `git diff README.md`
- [ ] `.venv\Scripts\python.exe scripts/verify.py` → 退出码 0（含 `sync_readme --check`）
- [ ] `docs/session-log/2026-12-18-image-question-confirm.md` + `docs/session-log/INDEX.md` + 根 `MEMORY.md` 现状/待办
- [ ] 合并回 `main` 后在**合并结果**上重跑 `verify.py`（`AGENTS.md` §6 顺序不能乱）
- [ ] 提交信息先给用户确认；推送按用户当次要求

---

## 5. 规格 §8 的 12 条验收判据 — 谁在守

| # | 判据 | 证据 | 方式 |
| --- | --- | --- | --- |
| 1 | 选图不发起提问：无气泡、`/api/chat` 与 `/api/ask/image` 零请求 | `test_recognize_returns_the_question_without_asking` + 手动看 Network 面板 | 自动 + **手动** |
| 2 | 识别结果填进输入框可编辑；待定条显示缩略图 | `test_pending_text_is_saved_and_restored` + 手动 | 自动 + **手动** |
| 3 | 识别中 ↑ 禁用且不是停止态；Enter 不提交；再选图被忽略 | `test_reading_disables_send_without_turning_it_into_stop`、`test_enter_does_not_submit_while_reading` | 自动 + **手动** |
| 4 | 改完文字点 ↑ / Enter → 提问发出，出现带缩略图的用户气泡 + 流式回答 | `test_enter_submits_with_the_pending_image`、`test_send_button_submits_with_the_pending_image` | 自动 + 手动 |
| 5 | 提交后刷新，缩略图仍可回看 | `GET .../images/{stored}` 单测 + 手动刷新 | 自动 + **手动** |
| 6 | 识别失败 / 读不到字：框内文字不丢，无孤儿文件 | `test_recognize_unreadable_image_returns_400`、`test_recognize_never_writes_the_image_to_disk` | 自动 |
| 7 | 提交失败（检索无命中）：待定状态保留，可改字重试 | `test_submit_failure_keeps_the_pending_image`、`test_empty_retrieval_returns_400_and_deletes_the_stored_image` | 自动 |
| 8 | 切走再切回：识别文字与待定图都在 | `test_leaving_a_conversation_with_pending_saves_the_edited_text`、`test_returning_restores_the_pending_text_and_bar` | 自动 + **手动** |
| 9 | `×` 移除：待定条收起、文字清空、blob 回收；再提交是不带图的普通提问 | `test_discard_button_clears_the_recognized_text`、`test_discard_releases_the_object_url` | 自动 |
| 10 | 确认态点历史「编辑」→ pending 丢弃并 toast | `test_editing_history_discards_the_pending_image` | 自动 |
| 11 | 识别与提交**各消耗一次**限流配额（20 次识别 → 429 + `Retry-After`） | `test_recognize_shares_the_rate_limiter_with_text_chat`、`test_chat_returns_429_after_the_limit` | 自动 |
| 12 | 全量 `verify.py` 绿；每条新守卫突变确认变红 | `scripts/verify.py` 退出码 0 + §3.5 记录 | 自动 |

---

## 6. 手测小抄（只能手动的 4 条）

1. 起服务：`.venv\Scripts\python.exe server.py` → `http://localhost:8080`
2. 开 DevTools → Network：选一张截图 → **应只有** `/api/ask/image/recognize` 一个请求；输入框出现文字；点 ↑ 后才出现 `/api/ask/image`（SSE）。
3. 识别中：↑ 是灰的、**不是** `■`；Enter 无反应；再选一张图弹 toast；切到别的对话再切回来，待定条和文字还在。
4. 取消（`×`）后直接打字发送 → 是一条不带图的普通提问；提交后 F5 → 缩略图仍能显示。

---

## 7. harness 三条已知坑（规格 §6.4，写测试前先看）

1. `_extract_function` 只认 `function <名字>(` / `async function <名字>(` 两种**函数声明**；`const x = () => {}` 会直接 `AssertionError`；模板字符串 `${}` 必须配平。
2. `_source_between(start, end)` 用 `html.index()` 找锚点，**锚点不存在抛 `ValueError`** —— 静态守卫的锚点必须是「任务结束时已存在」的函数（任务 3/4 用 `function stopStream` 作 end 锚点）。
3. Node 的 `FormData.append(name, value, filename)` 要求 `value` 是 `Blob`：harness 要跑 `recognizeImage` / `submitWithImage` 时，**必须把 `FormData` 换成空壳**。

> 另：新增外部调用（模型 / 读取用户文件）记得在 `tests/conftest.py` 加同类 autouse 隔离，否则单测会真去打大模型。
