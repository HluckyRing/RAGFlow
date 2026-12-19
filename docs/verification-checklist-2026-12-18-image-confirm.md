# 验证清单 — 截图提问：识别 → 确认 → 提交（`feat/image-confirm`）

> 配套：规格 `docs/superpowers/specs/2026-12-09-image-question-confirm-design.md`
> ｜计划 `docs/superpowers/plans/2026-12-09-image-question-confirm.md`（逐行口径以计划为准）
> ｜功能地图 `docs/verification-map.md`
>
> **怎么用**：每完成一个任务，勾一行；「突变」列没勾 = 这条守卫可能是假绿（`AGENTS.md` §7：
> 把被守卫的那行实现改坏，守卫必须变红）。**测试条数不写死在这里**——以 `scripts/verify.py`
> 实际输出为准，README 的 AUTO 块由 `sync_readme.py --write` 生成。
>
> **任务 6 + 最终审查修复波 + 代码审查修复波 + 定向复审修复核实（2026-12-19）**：最终全量 **1040 passed**
> （`tests/test_image_question.py` 48 + `tests/test_frontend.py` 73 + `tests/test_frontend_render.py` 60 +
> `tests/test_verify_script.py` 11，其余 846 为既有用例）；
> 条数链 = 972 → 任务 1 +13 = 985 → 任务 2 净 0 = 985 → 任务 3 +2 = 987 → 任务 4 +8 = 995 →
> **任务 4 第 1 轮修复 +4（`test_frontend_render.py` 26→30）= 999** → 任务 5 +4 = 1003（任务 6 口径）
> → **最终审查修复波 +15 = 1018**（`image_question` 46→48、`frontend` 68→70、
> `frontend_render` 34→43、`verify_script` 9→11）→ **代码审查修复波 R1–R5 +20 = 1038**
> （`frontend` 70→73、`frontend_render` 43→60；`image_question` / `verify_script` 不变）
> → **定向复审修复 +2 = 1040**（`frontend_render` 60→62；`frontend` 73 / `image_question` 48 / `verify_script` 11 不变）。
> `scripts/verify.py` 三行全 PASS（环境自检 node v24.18.0 / README 同步 / 1040 passed，pytest 约 190–205 s，多次运行有波动）。
> **浏览器冒烟（2026-12-19）已执行**（真实 Chromium/CDP + 本地隔离服务 + 真实 DeepSeek 读图/问答 API；
> 细节与未覆盖面见 §6）。判据 1/2/3/4/5/8 的「手动」部分已验证；Basic 认证弹窗、Docker 部署、
> 真实 20/60s 配额面仍未验证。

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
| `test_hint_reaches_the_reader` | 移到 recognize：`test_recognize_hint_reaches_the_reader` | [x] 已移（旧名已删） |
| `test_unreadable_image_returns_400_and_leaves_nothing_behind` | 移到 recognize：`test_recognize_unreadable_image_returns_400`，断言「**从未落盘**」 | [x] 已移（旧名已删） |
| `test_vision_failure_returns_502_and_deletes_the_stored_image` | 移到 recognize：`test_recognize_vision_failure_returns_502`，断言无文件产生 | [x] 已移（旧名已删） |
| `test_rejects_non_image_formats…` / `test_rejects_oversized_images_at_the_door` / `test_requires_a_knowledge_base` | 拆成两条，**两个端点都校验** | [x] 提交路径 3 条保留 + recognize 侧 3 个同名 `test_recognize_*` |
| `test_shares_the_rate_limiter_with_text_chat` | 改成「recognize 与 submit 都与打字提问共用同一把 `_chat_limiter`」 | [x] `test_submit_shares_the_rate_limiter_with_text_chat` + `test_recognize_shares_the_rate_limiter_with_text_chat` |
| `test_empty_retrieval_*` / `test_answer_question_crash_*` / `test_question_event_*` / `test_image_message_persists_*` / `test_edit_resend_keeps_the_thumbnail` / `test_chat_drops_illegal_image_payloads` | **保留在提交路径**，基本不动 | [x] 6 组均在 |

### 1.2 新增 recognize 用例（任务 1，10 个函数 / 参数化展开 13 条）

- [x] `test_recognize_returns_the_question_without_asking` —— 只回 JSON，不发 SSE
- [x] `test_recognize_never_writes_the_image_to_disk` —— **承重**：跑完扫上传目录断言零文件
- [x] `test_recognize_hint_reaches_the_reader`
- [x] `test_recognize_unreadable_image_returns_400`
- [x] `test_recognize_vision_failure_returns_502`
- [x] `test_recognize_rejects_non_image_formats_without_calling_the_model`（4 条参数化）
- [x] `test_recognize_rejects_oversized_images_at_the_door`
- [x] `test_recognize_requires_a_knowledge_base`
- [x] `test_recognize_checks_session_ownership`
- [x] `test_recognize_shares_the_rate_limiter_with_text_chat`

### 1.3 新增 submit 用例（任务 2，3 条）

- [x] `test_submit_requires_a_question` —— 缺必填表单字段 `question` → 400
- [x] `test_submit_never_calls_the_vision_model` —— **承重**：monkeypatch 让 `question_from_image` 抛错，提交仍成功
- [x] `test_submit_persists_the_edited_question` —— 用户改过的文字原样进消息

---

## 2. 前端静态「接线还在」守卫（`tests/test_frontend.py`，18 条逐条裁定）

> 静态子串断言只钉接线；**行为**一律在 `tests/test_frontend_render.py` 里写真渲染用例（§3）。

### 2.1 删（5）— 钉的正是本次要删的机制

- [x] `test_pending_image_bubble_is_addressed_by_conversation_and_index`（`pendingImageNode` 没了）
- [x] `test_pending_image_text_only_replaces_the_caption_not_the_thumbnail`（`setPendingImageText` 没了）
- [x] `test_image_question_failure_drops_the_reading_bubble`（`removePendingImageBubble` 没了）
- [x] `test_aborted_image_question_does_not_keep_the_placeholder`（识别不再有 abort / 占位符）
- [x] `test_question_event_replaces_the_pending_bubble`（气泡正文不再由 `question` 事件改写）

### 2.2 改（5）

- [x] `test_image_question_shows_a_reading_state` —— 作废 `'🖼️ 正在读图…'`，改断言识别态在待定条上可见
- [x] `test_image_compression_window_is_not_reentrant` —— 重入拦截从 `S.isStreaming` 换成 `S.reading`
- [x] `test_image_question_keeps_the_captured_conversation_after_the_await` —— 归属保证：结果写进 `pending[cid]`
- [x] `test_question_event_adopts_the_stored_image` —— 定位改到 `submitWithImage` 函数体
- [x] `test_question_event_swaps_the_thumbnail_to_the_stored_image_in_place` —— 同上

### 2.3 保留（8，不该动）

- [x] `test_image_question_entry_exists` ｜ `test_image_is_compressed_before_upload` ｜ `test_compress_image_always_settles` ｜ `test_paste_and_drop_split_images_from_files`
- [x] `test_user_bubble_renders_the_attached_image` ｜ `test_image_url_is_built_from_the_session_and_stored_name` ｜ `test_existing_messages_without_image_still_render` ｜ `test_export_marks_the_original_image_without_embedding_base64`

### 2.4 新增（任务 4，`tests/test_frontend.py` 末尾 4 条）

- [x] `test_submit_never_touches_the_input_before_the_user_acts`
- [x] `test_submit_failure_keeps_the_pending_image` —— 提交失败保留待定状态
- [x] `test_submit_transfers_object_url_ownership`
- [x] `test_failed_submit_does_not_revoke_the_restored_blob`

---

## 3. 前端真渲染守卫（`tests/test_frontend_render.py`）

### 3.1 删（3）+ 删 `rendered_caption` fixture

- [x] `test_pending_caption_swap_keeps_the_thumbnail`
- [x] `test_pending_bubble_locator_refuses_a_switched_conversation`
- [x] `test_remove_pending_bubble_takes_only_that_row_off`

### 3.2 任务 3 新增（12）

- [x] `test_pending_is_kept_per_conversation`
- [x] `test_pending_text_is_saved_and_restored`
- [x] `test_discard_releases_the_object_url`
- [x] `test_reading_disables_send_without_turning_it_into_stop` —— 识别中 ↑ 禁用且不是 `■`
- [x] `test_enter_does_not_submit_while_reading`
- [x] `test_enter_sends_text_until_submit_is_wired_in_task_4` —— 任务 4 接上派发后改名为 `test_enter_uses_the_pending_image_after_dispatch_is_wired`（断言改为走带图提交）
- [x] `test_discard_button_clears_the_recognized_text` —— `×` 清空框内文字
- [x] `test_empty_input_keeps_send_disabled`
- [x] `test_shift_enter_never_submits`
- [x] `test_picking_another_image_replaces_the_pending_one` —— 替换时旧 blob URL 被 `revokeObjectURL`
- [x] `test_bubble_locator_finds_the_row_in_the_same_conversation` —— `userBubbleNode`（守 I1 那个真 bug）
- [x] `test_bubble_locator_refuses_a_switched_conversation`

### 3.3 任务 4 新增（2）

- [x] `test_enter_submits_with_the_pending_image`
- [x] `test_send_button_submits_with_the_pending_image`

### 3.3b 任务 4 第 1 轮修复新增（4，`SUBMIT_HARNESS` 真渲染）

> 第 1 轮审查修复（`de8afa0`）针对「网络异常/响应前中断丢待定图」与「响应前中断留重复气泡」新增，
> `tests/test_frontend_render.py` 26 → **30**，全量 995 → **999**。

- [x] `test_network_error_restores_pending_and_removes_the_optimistic_message`
- [x] `test_abort_before_headers_restores_pending_without_a_duplicate_bubble`
- [x] `test_stream_error_after_commit_keeps_the_error_and_does_not_restore_pending`
- [x] `test_network_error_after_switching_conversation_leaves_the_other_draft_alone`

### 3.4 任务 5 新增（4）

- [x] `test_leaving_a_conversation_with_pending_saves_the_edited_text`
- [x] `test_returning_restores_the_pending_text_and_bar`（按 lead 裁定 A：断言框内文字为 `框里的字`，计划原文 `识别问句` 为笔误）
- [x] `test_a_conversation_without_pending_keeps_its_draft`
- [x] `test_editing_history_discards_the_pending_image`

### 3.5 突变确认记录（每条新守卫都要做）

- [x] 任务 1：**5/5 红**（`ask_image_recognize` 落盘 / 400 分支 / 502 捕获 / 限流段 / 会话归属；SDD 分任务报告已随收尾清理）
- [x] 任务 2：**4/4 红**（含把 `question_from_image` 调回去 → `test_submit_never_calls_the_vision_model` 红；另 3 条：缺 question / 非流式响应删图 / 异常删图；SDD 分任务报告已随收尾清理）
- [x] 任务 3：**9/9 红**（`discardPending` 回收 / 按对话隔离 / `updateSend` 的 `S.reading` 早退 / `handleKey` 的 `S.reading` 早退 / `×` 清框 / `×` 无 pending 不动字 / 替换回收旧 blob / `S.pending[cid]` / `userBubbleNode` 切对话拒绝；SDD 分任务报告已随收尾清理）
- [x] 任务 4：**M1–M8 红 + 修复轮 4/4 红**（M2 首版逐字测试假绿，已把断言圈定 `!r.ok` 分支后复测变红；修复轮 4 条 `SUBMIT_HARNESS` 守护：网络异常不 revoke / committed 后不恢复 pending / 切对话不踩草稿 / abort 不 splice；SDD 分任务报告已随收尾清理）
- [x] 任务 5：**5/5 红**（`onLeaveConversation` 的无 pending 早退与保存文字 / `onEnterConversation` 恢复待定条 / `startEditMsg` 的 `discardPending` 与 toast；SDD 分任务报告已随收尾清理）
- [x] 最终审查修复波：**19/19 红**（见 §3.6）

### 3.6 最终审查修复波新增守卫（I1–I7，`6ec4fe3`，+15）

> 最终整分支审查的 7 条 Important 一次修完。测试条数 1003 → **1018**；
> 突变确认逐条实做（19/19 红）；SDD 的 `final-fix-report` 已随收尾清理，记录并入本清单与会话日志。

#### I1 断连不落盘（`tests/test_image_question.py` +2 → 48）

- [x] `test_disconnected_client_never_persists_the_question_or_leaves_the_image` —— 带 `http.disconnect` 的
  Request 走 `ask_image`：`_answer_question` 在 `_append_message` 前返回 499 JSONResponse、消息不落盘、
  `ask_image` 删掉刚落盘的图
- [x] `test_text_chat_also_skips_persisting_when_the_client_disconnected` —— `/api/chat` 同样透传 `request`

#### I2 切对话收口（`tests/test_frontend_render.py` +6 `CONVERSATION_HARNESS`、`tests/test_frontend.py` +1）

- [x] `test_new_conversation_hands_off_pending_and_keeps_it_out_of_the_next_one` —— 复现①：新建→上传→切回，
  改过的文字不丢、图不带错对话、`updateSend` 被调用
- [x] `test_deleting_the_active_conversation_discards_its_pending_and_blob` —— 复现②：删当前对话回收 blob、收条
- [x] `test_deleting_another_conversation_still_discards_its_pending_and_blob` —— 非当前对话也回收
- [x] `test_upload_switching_conversations_runs_the_pending_handoff` —— `uploadFiles` 换对话也走交接
- [x] `test_switch_conversation_without_pending_keeps_the_draft` —— 无 pending 草稿不动（不回归）
- [x] `test_switch_conversation_with_pending_saves_and_restores` —— 有 pending 存改过的文字并恢复
- [x] `test_conversation_activation_hands_off_pending_in_every_entry` —— 静态收口（四个入口 + helper 两行 +
  `discardPending(id)` + `S.activeCid` 只许两处写入）

#### I3 失败路径不留空 AI 行（`tests/test_frontend_render.py` +1 → 43，`SUBMIT_HARNESS` 升级）

- [x] `test_http_error_restores_pending_and_leaves_no_empty_assistant_row` —— `!r.ok` 分支 return 前重绘、无空行
- [x] `SUBMIT_HARNESS` 的 `appendStreamMsg` 改为「行 + 子节点」DOM 模型；网络异常 / 响应前中断 / 切走用例
  追加 `renders >= 1` 与 `emptyAssistantRows == 0` 断言

#### I4 编辑历史时选图退出编辑态（`tests/test_frontend_render.py` +1）

- [x] `test_picking_an_image_leaves_history_edit_mode` —— `S.editIndex` / `S.editImage` 清空、`editBar` 隐藏

#### I5 接线守卫（`tests/test_frontend.py` +1 → 70）

- [x] `test_image_input_and_discard_button_are_wired_in_bind_events` —— `discardImageBtn` → `dropPendingImage`、
  `imageBtn` → `imageInput` → `recognizeImage(f)`

#### I6 `verify.py` 编码与 0 passed 守卫（`tests/test_verify_script.py` +2 → 11）

- [x] `test_every_subprocess_call_pins_utf8_decoding` —— 4 处 `subprocess.run` 都带
  `encoding="utf-8"` + `errors="replace"`；两个 Python 子进程带 `PYTHONIOENCODING=utf-8`
- [x] `test_zero_parsed_passed_with_exit_code_zero_is_failed` —— `rc=0` 但 `passed=0` 判失败

#### I7 待定条真渲染守卫（`tests/test_frontend_render.py` +1）

- [x] `test_pending_bar_really_shows_the_thumbnail_and_toggles_hidden` —— `PENDING_HARNESS` 抽真
  `showPendingBar` / `hidePendingBar`：写 `imageBarThumb.src`、移除/加回 `hidden`

#### 突变确认（19/19 红）

- I1：删断连检查 → 2 条断连用例红；删 `/api/chat` 透传 → chat 用例红
- I2：删 helper 的 `onLeaveConversation`（4 红）/ `onEnterConversation`（3 红）；删 `discardPending(id)`（3 红）；
  `uploadFiles` / `createNewConv` / `switchConv` 绕过 helper（各 2 红）；删 `onLeaveConversation` 的 `updateSend`（1 红）
- I3：删 `!r.ok` 分支 `renderChat()`（1 红）；删 `!committed` 分支 `renderChat()`（1 红）
- I4：删 `recognizeImage` 的 `cancelEditMsg(true)`（1 红）
- I5：删 `discardImageBtn` 绑定（1 红）；删 `recognizeImage(f)`（1 红）
- I6：去掉 pytest 子进程的 `encoding="utf-8"`（1 红）；关掉 zero-passed 判失败（1 红）
- I7：删 `im.src = rec.objectUrl`、删 `bar.classList.remove('hidden')`、清空 `hidePendingBar`（各 1 红）

### 3.7 代码审查修复波（R1–R5 + O1/O2，`f362192`，+20）

> 代码审查后的 Required R1–R5 与顺手项 O1/O2。测试条数 1018 → **1038**
> （`test_frontend.py` 70→73、`test_frontend_render.py` 43→60）；22/22 突变确认变红；
> 最终全量 `.venv\Scripts\python.exe scripts\verify.py` 三行 PASS、**1038 passed**（约 184–188 s，多次运行有波动）。

#### R1 识别可见过渡态（`imageBar` 识别条）

- [x] `test_reading_bar_is_visible_with_preview_and_disabled_discard` —— `showReadingBar` 去掉 `hidden`、文案含「识别」、缩略图用本地预览、× 禁用；`showPendingBar` 恢复确认文案 / `rec.objectUrl` / 启用 ×
- [x] `test_discard_is_ignored_while_reading` —— 识别中 `dropPendingImage` 直接 return（pending / 输入框 / blob 都不动）
- [x] `test_recognize_shows_a_visible_reading_bar_while_waiting` —— `S.reading` 置位时 bar 可见、文案含「识别」、× 不可用；成功后切确认态并回收预览
- [x] `test_recognize_failure_restores_old_pending_bar_and_keeps_input` / `test_recognize_failure_without_pending_hides_bar_and_keeps_input`（含网络异常）—— 失败恢复旧待定条或收起，输入框原文字不动，预览回收
- [x] `test_recognize_compress_failure_revokes_preview_and_restores_bar` —— 压缩失败同样回收预览并恢复旧条
- [x] `test_recognize_handles_switching_conversations_while_reading` / `test_switching_conversations_while_reading_hides_and_restores_the_reading_bar` —— 切走收条、切回恢复识别条；识别完成时在别处只写 `pending[cid]`，不碰当前对话
- [x] O1：`test_recognize_rejects_non_string_or_blank_question_as_failure` / `test_recognize_does_not_recreate_pending_for_a_deleted_conversation` —— 非法 question 按失败；识别期间对话被删不重建 pending / 不建新 objectUrl

#### R2 提交失败保留改过的文字 + O2 已删对话防泄漏

- [x] `restorePendingAfterFailure(cid, rec, text)` 统一三处失败恢复出口（`!r.ok` / 网络异常 / 响应前中断），`rec.text = text` 无条件写回；对话已删则 `revokeObjectURL` 且不重建 pending
- [x] `test_network_error_restores_pending...` / `test_abort_before_headers...` / `test_network_error_after_switching_conversation...` / `test_http_error_restores_pending...` 均断言 `pendingText == "改过的问句"`；切走用例确认新对话草稿与 `pending.c2` 不被覆盖
- [x] `test_http_error_after_deleting_conversation_revokes_blob_without_recreating_pending` / `test_network_error_after_deleting_conversation_revokes_blob_without_recreating_pending` —— O2：不重建 pending，blob 显式回收一次

#### R3 `S.reading` 挡住 `sendMsg` / `startEditMsg` / `regenerateMsg`

- [x] `test_reading_blocks_send_edit_and_regenerate_without_touching_state` —— 抽真三个入口：识别中调用不改 `isStreaming` / `editIndex` / `messages` / pending，且 toast 可见
- [x] `test_reading_blocks_send_edit_and_regenerate_wiring` —— 静态接线（sendMsg/startEditMsg/regenerateMsg 均有 `S.reading` 守卫）

#### R4 快捷提问 / 重新生成收口 pending 状态机

- [x] `dispatchSend(opts)` 为统一发送入口：`handleKey`（去掉 pending 分支）与 `sendOrStop` 都走它；快捷提问改 `dispatchSend({ text: q })`
- [x] `test_dispatch_send_routes_quick_prompt_to_pending_image_submit` / `test_dispatch_send_without_pending_keeps_plain_send_behavior` —— 有 pending 时快捷提问走 `submitWithImage` 并先填输入框；无 pending 时仍走 `sendMsg`；识别中/流式中忽略
- [x] `test_regenerate_discards_pending_and_does_not_carry_it_into_the_request` / `test_regenerate_without_pending_keeps_original_behavior` —— 有 pending 时丢弃 + 回收 blob + 清框 + toast + 不把 pending 带进截断请求
- [x] `test_quick_prompts_route_through_dispatch_send` / `test_send_entry_points_route_through_dispatch_send` —— 静态接线

#### R5 规格 / 文档口径回写

- [x] `docs/superpowers/specs/2026-12-09-image-question-confirm-design.md`：§1 非目标改为「`/api/chat` 契约不变，仅透传 request 断连不落盘返回 499」；§3 `S.reading` 补 `previewUrl`；§3.1「流式中上传文件」改「不可（现状）」、识别中上传理由句更新；§4.5 补 `/api/chat` 断连同口径；§5 拆成「响应头前中断（保留待定、含编辑文字）」与「已 committed 后流中断（不恢复待定）」两行
- [x] `README.md:62` 去掉与 1018 不同次测量的 `94.76 s`，改为「耗时随机器与语料而定，不是硬指标」；AUTO 块由 `sync_readme.py --write` 更新 1018 → **1038**
- [x] 陈旧注释更新：`index.html` 消息下标 / `.msg-text` / 图片提问 / compressImage 注释；`src/vision.py` 502 注释；`tests/test_frontend.py` 两处旧契约注释；`test_image_question.py` 顶部 docstring；`server.py` `_image_upload_guard` docstring 首步 `image is None` 与 `ask_image_recognize` 未用变量改 `_sid/_sess/_conv`
- [x] 清掉本清单与会话日志里指向已删除 SDD 分任务报告目录的路径引用（改注「已随收尾清理」）

#### 突变确认（22/22 红）

- R1：删 `showReadingBar` 调用 / 删识别条 `im.src` / 删失败分支 `showPendingBar` / 删成功与压缩失败预览回收 / 删 `dropPendingImage` 的 reading 守卫 / 删 `showPendingBar` 的 `im.src = rec.objectUrl`（7 红）
- O1：删 question 非空字符串校验 / 删 `!S.convs[cid]` 删除防护（2 红）
- R2/O2：删 `rec.text = text` / 删已删对话防护（重建 pending）/ `!r.ok` 分支绕开恢复函数（3 红）
- R3：分别删 `sendMsg` / `startEditMsg` / `regenerateMsg` 的 reading 守卫（3 红）
- R4：快捷提问绕开 `dispatchSend` / 删 `dispatchSend` 填输入框 / pending 分支改走 `sendMsg` / 删流式与识别守卫 / 删 `regenerateMsg` 丢弃 pending 块 / `handleKey` 绕过 `dispatchSend` / `sendOrStop` 绕过 `dispatchSend`（7 红）

### 3.8 定向复审修复（`e927005` 后，+2）

> 独立定向复审（范围 `84c5e8c..e927005`）结论 Request changes：R1–R5 + O1/O2 均 ADDRESSED，
> 但发现 1 条 Important 回归 + 若干 Minor，已修复并补守卫：
> - **Important**：`onEnterConversation` 的 reading 分支跳过旧 pending 文字恢复（旧 pending + 识别中切走→切回→失败会空框，
>   再切走会把空框/别的对话草稿写回 `pending[cid].text`）→ 进入 reading 分支先 `restorePendingText(cid)` 回填输入框（仅 pending 存在时）
>   再 `showReadingBar`；新增 `test_returning_while_reading_restores_the_old_pending_text`
> - **Minor**：`dropPendingImage` 守卫收窄为 `S.reading && S.reading.cid === S.activeCid`（别的对话在后台识别时当前对话仍可 ×）；
>   新增 `test_discard_still_works_in_another_conversation_while_background_is_reading`
> - **Minor**：spec §3.1 三入口/函数名更新为 `recognizeImage`；`S.reading` 注释/日志补 `previewUrl`；耗时统一为「约 184–188 s，多次运行有波动」
> - `tests/test_frontend_render.py` 60→62；两条新守卫的突变确认均红（删恢复块 / 改回全局 `if (S.reading) return` 各 1 红）；
>   全量 `.venv\Scripts\python.exe scripts/verify.py` → 退出码 0、三行全 PASS、**1040 passed**

---

## 4. 收尾（任务 6）

- [x] `AGENTS.md` 路由数 **17 → 18**（`| server.py | FastAPI 应用：17 个路由 |`）；改完确认 `len(AGENTS.md) ≤ 8000` —— 实测 **7,982 / 8,000 字符**
- [x] `.venv\Scripts\python.exe scripts/sync_readme.py --write`（测试条数 / 结构树自动更新）→ `git diff README.md` **只有 `AUTO:test-count` 972 → 1003（两处）**；`docs-lines` 仍 2953
- [x] `.venv\Scripts\python.exe scripts/verify.py` → **退出码 0**，三行全 PASS（环境自检 node v24.18.0 / README 同步 / **1003 passed**，170.6 s）
- [x] `docs/session-log/2026-12-18-image-question-confirm.md` + `docs/session-log/INDEX.md` + 根 `MEMORY.md` 现状/待办（注：`MEMORY.md` 在 `.gitignore` 内、按约定不入库，只更新磁盘）
- [x] 最终审查修复波（`6ec4fe3` + 文档同步提交）：I1–I7 全修、+15 条守卫、19/19 突变红；
  README `AUTO:test-count` 1003 → **1018**（`--check` 退出码 0）；提交②后完整 `scripts/verify.py`
  退出码 0、三行全 PASS、**1018 passed**
- [x] 代码审查修复波（R1–R5 + O1/O2，`f362192` + 归档提交）：+20 条守卫（1018 → **1038**）、22/22 突变红；
  `sync_readme.py --write` 更新 README `AUTO:test-count` → **1038**；最终 HEAD 完整 `scripts/verify.py`
  退出码 0、三行全 PASS、**1038 passed**（约 184–188 s，多次运行有波动）
- [x] 定向复审修复（`e927005` 后）：+2 条守卫（1038 → **1040**：`frontend_render` 60→62）、2/2 突变红；
  README `AUTO:test-count` → **1040**；完整 `scripts/verify.py` 退出码 0、三行全 PASS、**1040 passed**
- [x] 合并回 `main` 后在**合并结果**上重跑 `verify.py`（`AGENTS.md` §6 顺序不能乱）—— PR #4 merge `1cfef49`；合并结果 `verify.py` 退出码 0、三行 PASS、**1040 passed**
- [x] 提交信息确认后推送 / 发版 —— `main` 已推；annotated tag `v1.4.0`（`5f78200` → `8a40851`）已推；GitHub Release **Latest**、附件 `ragflow-1.4.0-py3-none-any.whl` 829,586 B 已回读（见 `docs/session-log/2026-12-19-v1.4.0-release.md`）

---

## 5. 规格 §8 的 12 条验收判据 — 谁在守

| # | 判据 | 证据 | 方式 |
| --- | --- | --- | --- |
| 1 | 选图不发起提问：无气泡、`/api/chat` 与 `/api/ask/image` 零请求 | `test_recognize_returns_the_question_without_asking` + 浏览器冒烟（Network 只有一条 recognize） | 自动 + 手动 ✅ |
| 2 | 识别结果填进输入框可编辑；待定条显示缩略图 | `test_pending_text_is_saved_and_restored` + 浏览器冒烟（识别条预览与确认态缩略图） | 自动 + 手动 ✅ |
| 3 | 识别中 ↑ 禁用且不是停止态；Enter 不提交；再选图被忽略 | `test_reading_disables_send_without_turning_it_into_stop`、`test_enter_does_not_submit_while_reading` + 浏览器冒烟 | 自动 + 手动 ✅ |
| 4 | 改完文字点 ↑ / Enter → 提问发出，出现带缩略图的用户气泡 + 流式回答 | `test_enter_submits_with_the_pending_image`、`test_send_button_submits_with_the_pending_image` + 浏览器冒烟（真实点击 ↑、POST /api/ask/image SSE） | 自动 + 手动 ✅ |
| 5 | 提交后刷新，缩略图仍可回看 | `GET .../images/{stored}` 单测 + 浏览器冒烟（F5 后 GET 200、naturalWidth=1000） | 自动 + 手动 ✅ |
| 6 | 识别失败 / 读不到字：框内文字不丢，无孤儿文件 | `test_recognize_unreadable_image_returns_400`、`test_recognize_never_writes_the_image_to_disk` | 自动 |
| 7 | 提交失败（检索无命中）：待定状态保留，可改字重试 | `test_submit_failure_keeps_the_pending_image`、`test_empty_retrieval_returns_400_and_deletes_the_stored_image` | 自动 |
| 8 | 切走再切回：识别文字与待定图都在 | `test_leaving_a_conversation_with_pending_saves_the_edited_text`、`test_returning_restores_the_pending_text_and_bar` + 浏览器冒烟（新建对话→切回恢复改过的文字与待定条） | 自动 + 手动 ✅ |
| 9 | `×` 移除：待定条收起、文字清空、blob 回收；再提交是不带图的普通提问 | `test_discard_button_clears_the_recognized_text`、`test_discard_releases_the_object_url` | 自动 |
| 10 | 确认态点历史「编辑」→ pending 丢弃并 toast | `test_editing_history_discards_the_pending_image` | 自动 |
| 11 | 识别与提交**各消耗一次**限流配额（20 次识别 → 429 + `Retry-After`） | `test_recognize_shares_the_rate_limiter_with_text_chat`、`test_chat_returns_429_after_the_limit` | 自动 |
| 12 | 全量 `verify.py` 绿；每条新守卫突变确认变红 | `scripts/verify.py` 退出码 0 + §3.5 记录 | 自动 |

> **任务 6 + 最终审查修复波 + 代码审查修复波 + 浏览器冒烟（2026-12-19）**：判据 1–12 的**自动守卫**已在全量
> `verify.py`（最终 **1040 passed**，退出码 0；任务 6 时为 1003，最终审查修复波后 1018，代码审查修复波后 1038）中全绿；
> §3.5/§3.6/§3.7 的突变确认已逐条实做（SDD 分任务报告已随收尾清理，摘要见本清单与会话日志）。
> 浏览器冒烟（真实 Chromium/CDP + 本地隔离服务 + 真实 DeepSeek API）已执行，判据 1/2/3/4/5/8 的「手动」部分
> 已验证（详见 §6）。仍未验证：Basic 认证弹窗、Docker 部署、真实 20/60s 配额面（判据 11 的自动用例只验证
> 「共用同一把限流器 + 连续两次识别第二次 429」）。

---

## 6. 手测小抄（只能手动的 4 条）

> **执行记录（2026-12-19，HEAD `b1842b5`）：已执行。** 方式：真实 Chromium（CDP 驱动，脚本在 `D:\temp\smoke\smoke_cdp.py`，
> 临时目录不入库）打开本地隔离的 `.venv\Scripts\python.exe server.py`（`127.0.0.1:8099`，
> `STATE_DIR`/`UPLOAD_DIR`/`VECTOR_DB_PATH` 指向 `%TEMP%` 临时目录，回环 `AUTH_TOKEN` 置空），
> 读图与问答走真实 DeepSeek API；测试文件 `hall.txt` 1 个，截图 `question.png`（文字「霍尔效应是什么？请用一句话解释。」）。
> 结果：① 识别中待定条可见（本地预览、「正在识别图片…」、× 禁用、↑ 禁用且仍为 ↑）、Network 只有一条
> `POST /api/ask/image/recognize`（200）；重复选图 toast「正在识别图片，请稍候」且无第二条请求；Enter 不提交；
> 聊天区无新气泡。② 识别完成：输入框填入问句、待定条切「图片已识别，可修改文字后提交」、× 可用。
> ③ 改字「（已改）」→ 新建对话（待定条收起、不带走）→ 切回原对话：改过的文字与待定条都恢复。
> ④ 真实点击 ↑：`POST /api/ask/image` 200（SSE），用户气泡带缩略图、assistant 回答带来源；F5 后
> `GET .../images/{stored}` 200 且 `naturalWidth=1000`。⑤ `×` 后 pending 清空、条收起、输入清空；随后普通提问只发
> `POST /api/chat`（200，无 image）。⑥ 空白图：`recognize` 400，toast「图片里没读到文字…」，输入框「保留文字」不动、
> 无 pending/待定条。**未覆盖**：识别中切走再切回的真实窗口（自动渲染用例已覆盖）、Basic 认证弹窗、Docker 部署、
> 真实 20/60s 配额面。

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
