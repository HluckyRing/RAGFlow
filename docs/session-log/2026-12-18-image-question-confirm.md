# 2026-12-18 截图提问改造：识别 → 可编辑确认 → 点 ↑ 提交（`feat/image-confirm`）

> 起点：v1.3.0 的截图提问是**一次性**的——选图即读图 + 提问，用户没有机会检查模型把图读成了什么。
> 本次把它拆成「识别 → 用户编辑确认 → 点 ↑ 提交」两段：`POST /api/ask/image/recognize` 只读图、不落盘、
> 不提问；识别结果填进输入框并显示待定缩略图；只有点 ↑ 或按 Enter 才 `POST /api/ask/image` 提交。
> 规格：`docs/superpowers/specs/2026-12-09-image-question-confirm-design.md`；计划：
> `docs/superpowers/plans/2026-12-09-image-question-confirm.md`；勾选清单：
> `docs/verification-checklist-2026-12-18-image-confirm.md`。任务 1–6 一条龙，由子代理逐个实现并过审。

| 项 | 值 |
| --- | --- |
| 轮次 | 截图提问两段式改造（规格/计划 2026-12-09；实施 2026-12-18），任务 1–6 |
| 分支 | `feat/image-confirm` |
| 起点 | `cd8410d`（任务 1 的 BASE；之前 `9df1608` 验证基建 + `cd8410d` 计划校准） |
| 实现终点 | `9173a4c`（任务 5；任务 1–5 共 6 个提交） |
| 收尾提交 | `ecce146`（`docs(截图提问): 路由数 17 → 18 + README 自动块同步`）+ 归档 `4893efc` |
| 最终审查修复波 | `6ec4fe3`（I1–I7 代码+测试）+ 条数/归档同步提交 |
| 代码审查修复波 | `f362192`（R1–R5 + O1/O2 代码/测试/规格/README）+ 归档提交（本文件更新） |
| 全量验证 | `.venv\Scripts\python.exe scripts\verify.py` → **退出码 0，三行全 PASS，1040 passed**（定向复审修复后；代码审查修复波后为 1038） |
| 合并 / 发布 | PR #4 合入 `main`（merge `1cfef49`）→ 合并结果 `verify.py` 1040 passed → **v1.4.0 已发布**（发版提交 `8a40851`，tag `v1.4.0`；见 `2026-12-19-v1.4.0-release.md`） |

---

## 一、提交链（任务 1–5 + 收尾）

| 任务 | 提交 | 内容 |
| --- | --- | --- |
| 起点 | `cd8410d` | `docs(plan): 验证命令统一到 scripts/verify.py + 基线 972 / 条数预算重算` |
| 任务 1 | `1d27fc8` | `feat(截图提问): 新增 /api/ask/image/recognize——只读图、不落盘、不提问` |
| 任务 2 | `4e362c1` | `feat(截图提问): /api/ask/image 改为收 question 表单字段、跳过读图` |
| 任务 3 | `91b4e3f` | `feat(截图提问): 前端识别态——只识别、填框、待定条，绝不自动提问` |
| 任务 4 | `ebe4178` | `feat(截图提问): 提交态——点 ↑ 或按 Enter 才带图提交` |
| 任务 4 修复轮 | `de8afa0` | `fix(截图提问): 提交网络异常/响应前中断也保留待定图且不留重复气泡` |
| 任务 5 | `9173a4c` | `feat(截图提问): 切对话保留待提交图 + 编辑历史提问时丢弃` |
| 任务 6 | `ecce146` | `docs(截图提问): 路由数 17 → 18 + README 自动块同步` |
| 任务 6 归档 | 本文件所在提交 | `docs(截图提问): 会话日志归档——识别→确认→提交两段式`（归档后的 HEAD 哈希见任务 6 报告与本地 `MEMORY.md`） |
| 最终审查修复波 | `6ec4fe3` | `fix(截图提问): 最终审查修复波——断连不落盘、切对话收口、失败不留空 AI 行、编辑态退出、接线守卫、verify 编码` |
| 代码审查修复波 | `f362192` | `fix(截图提问): 代码审查修复——识别可见态、失败保留编辑文字、发送/编辑入口收口、规格回写` |
| 代码审查修复波归档 | 本文件所在提交 | `docs(截图提问): 代码审查修复归档——验证清单与会话日志（1038 passed）` |

---

## 二、改了什么

### 后端（`src/server.py`）

- 新增 `POST /api/ask/image/recognize`（`ask_image_recognize`）：共用 `_image_upload_guard`（限流 → 格式 →
  大小 → 会话归属 → 对话存在 → 知识库 → 读字节/空图/字节上限）→ `run_in_threadpool(question_from_image, …)`
  → 只返回 `{"question": ...}`（或 400 / 502）。**没有任何写盘路径**，不调 `_answer_question`，不碰向量索引。
- `POST /api/ask/image`（`ask_image`）重写为提交端点：新增必填表单字段 `question`，删除 `text` 字段与
  `question_from_image` 调用（提交时不再读图）；校验通过后才 `_store_original` 落盘；失败删图路径收敛为两条
  （`_answer_question` 抛异常 / 返回非 `StreamingResponse`）。`src/vision.py` 一行未改。
- 路由数 **17 → 18**（`AGENTS.md` 第 47 行同步；改后全文 7,982 / 8,000 字符）。

### 前端（`src/templates/index.html`）

- 状态：`S.pending = { [cid]: { blob, text, objectUrl } }`（按对话存）与 `S.reading = null | { cid, previewUrl }`。
  `S.isStreaming` 不再被识别占用。
- `askWithImage` 拆成 `recognizeImage(file)`（识别）+ `submitWithImage()`（提交）；三条入口
  （`imageBtn` / `onDrop` / `onPaste`）都改调 `recognizeImage`，**不再自动提问**。
- 待定条 `#imageBar`（缩略图 + `×`）；`dropPendingImage` 清空 pending、`revokeObjectURL`、清框、收起待定条。
- 禁用矩阵：识别中 ↑ 禁用且**不是** `■`（`updateSend` 的 `S.reading` 分支不改按钮文字/不进停止态）；
  Enter 早退；再选图被 `if (S.reading)` 拦截并 toast；切对话不取消识别，结果写回 `pending[cid]`。
- 提交态：`handleKey` / `sendOrStop` 在有待提交图时走 `submitWithImage`；提交时 objectUrl 所有权转移
  （不提前 revoke，`question` 事件返回 `{stored, mime}` 后就地换地址并回收）；失败/网络异常/响应前中断恢复
  pending 与输入框文字、不 revoke blob、不留重复气泡；`userBubbleNode(cid, idx)` 按「对话 + 下标」定位。
- 切对话交接：`switchConv` 里先 `onLeaveConversation(oldCid)`（有 pending 才保存框内文字并清框），
  加载后 `onEnterConversation(newCid)`（有 pending 才回填文字 + 显示待定条 + `updateSend`）；无 pending
  对话一个字不动。`startEditMsg` 时若当前对话有 pending → `discardPending` + toast（编辑历史与待定图互斥）。

### 测试与文档

- 后端 `tests/test_image_question.py`：46 条（任务 1 新增 recognize 10 个函数 / 13 条参数化用例；
  任务 2 重新裁定旧用例并新增 submit 3 条）。
- 静态接线 `tests/test_frontend.py`：68 条（删 5、改 5、保留 8 + 任务 4 新增 4 + 恢复 2 条 question_event）。
- 真渲染 `tests/test_frontend_render.py`：34 条（删旧 `rendered_caption` 3 条；任务 3 +12、任务 4 +2、
  任务 4 修复轮 +4 `SUBMIT_HARNESS`、任务 5 +4 `SWITCH_HARNESS`；另含既有拒答/覆盖/图片渲染 12 条）。
- 全量条数：**972 → 1003**（任务 1 +13 → 985；任务 2 净 0 → 985；任务 3 +2 → 987；任务 4 +8 → 995；
  **任务 4 修复轮 +4 → 999**；任务 5 +4 → **1003**）。
- `scripts/sync_readme.py --write`：README 两处 `AUTO:test-count` 972 → **1003**（`AUTO:docs-lines` 仍 2953，
  结构树无变化）；`--check` 退出码 0。
- `docs/verification-checklist-2026-12-18-image-confirm.md`：任务 1–5 条目、任务 4 修复轮 4 条、§3.5 突变记录
  按事实勾选，补注实际条数。

### 最终审查修复波（`6ec4fe3`）

- 后端：`_answer_question` 新增可选 `request`，在 `_append_message` **之前**检查
  `await request.is_disconnected()` → `JSONResponse({"error": "客户端已断开"}, status_code=499)`；
  `ask_image` 与 `/api/chat` 都透传 `request`。`ask_image` 见到非 `StreamingResponse` 走既有删图分支，
  断连不再留孤儿图片。
- 前端：
  - 新增 `activateConversation(id)`（离开旧 → 赋值 → 进入新），`createNewConv` / `switchConv` /
    `confirmDelete` / `uploadFiles` 全部收口到它；`S.activeCid` 只允许 `loadState` 与 helper 写；
    `confirmDelete` 无论是否当前对话都 `discardPending(id)`（回收 blob）；`onLeaveConversation` 清框后
    补 `updateSend()`。
  - `submitWithImage` 的 `!r.ok` 与 `!committed` 两条 `return` 路径在状态恢复后补 `renderChat()`，
    不再留下只剩 AI 头像的空行。
  - `recognizeImage` 入口守卫后补 `cancelEditMsg(true)`：编辑历史提问时选图静默退出编辑态。
- 验证脚本：`scripts/verify.py` 4 处 `subprocess.run` 统一 `text=True, encoding="utf-8",
  errors="replace"`（Python 子进程另带 `PYTHONIOENCODING=utf-8`）；`rc=0` 但没解析到 `passed` 时判失败。
- 测试：**1003 → 1018**（+15 = `test_image_question.py` 46→48、`test_frontend.py` 68→70、
  `test_frontend_render.py` 34→43、`test_verify_script.py` 9→11）；突变确认 **19/19 红**。

### 代码审查修复波（`f362192`，R1–R5 + O1/O2）

- **R1 识别可见过渡态**：`imageBar` 文案 span 加 `id="imageBarText"`，新增 `showReadingBar(cid, previewUrl)`
  与 `S.reading = { cid, previewUrl }`：`recognizeImage` 一进入识别就显示待定条（本地预览、文案
  「正在识别图片…」、`discardImageBtn.disabled = true`），`dropPendingImage` 在 `S.reading` 时直接 return；
  确认态 `showPendingBar` 恢复 `rec.objectUrl` / 「图片已识别，可修改文字后提交」/ 启用 ×。
  压缩失败 / 网络或 HTTP 失败 / 成功 / 切对话完成都由同一路径 `revokeObjectURL(previewUrl)`；
  `onLeaveConversation` / `onEnterConversation` 处理「正在识别的 cid」：切走收条、切回恢复，
  无 pending 且无识别时仍一个字都不动；识别完成时若 `S.activeCid !== cid` 只写 `pending[cid]`。
- **O1**：识别成功校验 `typeof d.question === 'string' && d.question.trim()`，非法按失败走；
  写 pending 前若 `!S.convs[cid]`（识别期间对话被删）直接返回，不创建 pending / 新 objectUrl。
- **R2 提交失败保留编辑文字 + O2**：抽具名 `restorePendingAfterFailure(cid, rec, text)` 供
  `!r.ok` / 非 AbortError 网络异常 / `aborted && !committed` 三处共用：先 `rec.text = text`
  （用户改过的文字不再被旧 OCR 文本覆盖），对话已删则 `revokeObjectURL(rec.objectUrl)` 且不重建 pending；
  否则写回 pending，仅 `S.activeCid === cid` 时回填输入框 / 待定条；`finally` 的
  `if (!committed && !restored)` 不误回收（已删对话显式回收、调用方仍置 `restored = true` 防重复）。
- **R3**：`sendMsg` 入口加 `S.reading` 早退（带 toast；`handleKey` 自己的 reading 早退保持 Enter 静默）；
  `startEditMsg` / `regenerateMsg` 在 `S.isStreaming` 判断旁加 `if (S.reading) return toast('正在识别图片，请稍候')`。
- **R4**：新增具名 `dispatchSend(opts)` 作为统一发送入口（流式/识别中忽略；有 pending 时先把
  `opts.text` 填进输入框再 `submitWithImage()`；否则 `sendMsg(opts)`）；`handleKey` 去掉自己的 pending
  分支、`sendOrStop` 都走它；快捷提问改 `() => dispatchSend({ text: q })`；`regenerateMsg` 有 pending 时
  `discardPending` + `hidePendingBar` + 清框 + `updateSend()` + toast「已放弃待提交的图片」，再走原 `sendMsg`。
- **R5 规格 / 文档口径**：spec §1 非目标改为「`/api/chat` 契约不变，仅透传 request 断连不落盘并返回 499」；
  §3 `S.reading` 补 `previewUrl`；§3.1「流式中上传文件」改「不可（现状）」并更新识别中上传理由句；
  §4.5 补 `/api/chat` 断连同口径；§5 拆分「响应头前中断（保留待定、含改过的文字）」与「已 committed 后
  流中断（不恢复待定）」两行。README:62 去掉与 1018 不同次测量的 `94.76 s`；AUTO 块 1018 → **1038**。
  同步陈旧注释：`index.html` 消息下标 / `.msg-text` / 图片提问 / `compressImage`；`src/vision.py`；
  `tests/test_frontend.py`；`tests/test_image_question.py` 顶部 docstring；`server.py`
  `_image_upload_guard` docstring 首步 `image is None` 与 `ask_image_recognize` 未用变量 `_sid/_sess/_conv`。
  清掉清单 / 本日志中指向已删除 SDD 分任务报告目录的路径引用（改注「已随收尾清理」）。
- **测试与突变**：**1018 → 1038**（+20 = `test_frontend.py` 70→73、`test_frontend_render.py` 43→60；
  `test_image_question.py` 48 与 `test_verify_script.py` 11 不变）。22 条突变（R1 7、O1 2、R2/O2 3、
  R3 3、R4 7）逐条实做 **22/22 红**，改回后聚焦 181 passed、全量 `verify.py` 三行 PASS
  （环境自检 node v24.18.0 / README 同步 / **1038 passed**，pytest 约 184–188 s，多次运行有波动）。
- **定向复审修复（2026-12-19，`e927005` 后）**：独立定向复审（范围 `84c5e8c..e927005`）判
  Request changes——R1–R5 + O1/O2 均 ADDRESSED，但发现 1 条 Important 回归与若干 Minor：
  `onEnterConversation` 的 reading 分支跳过旧 pending 文字恢复（旧 pending + 识别中切走→切回→失败会空框，
  再切走会把空框/别的对话草稿写回 `pending[cid].text`）；`dropPendingImage` 用全局 `S.reading` 导致
  后台识别时别的对话 × 可用但无效；spec/注释残留 `askWithImage` 与 `{ cid }`、耗时口径不一。
  已修：reading 分支先 `restorePendingText(cid)` 回填输入框（仅 pending 存在时）再 `showReadingBar`；
  `dropPendingImage` 只挡 `S.reading && S.reading.cid === S.activeCid`；同步 spec/注释/耗时；
  `tests/test_frontend_render.py` 60→62（+2 真渲染守卫：`test_returning_while_reading_restores_the_old_pending_text`、
  `test_discard_still_works_in_another_conversation_while_background_is_reading`），2/2 突变确认红；
  README `AUTO:test-count` 1038 → **1040**；全量 `verify.py` 三行 PASS、**1040 passed**。

---

## 三、关键取舍（都写进了规格并被接受）

1. **限流两个端点各算 1 次配额**：`recognize` 与提交都与打字提问共用同一把 `_chat_limiter`。
   `CHAT_RATE_LIMIT=20 / 60s` 因此实际变成 **10 次图片提问 / 60 秒**。理由：识别本身是一次付费模型调用，
   不限额等于开了一个不受限的付费口；副作用（一次图片提问吃 2 次配额）已确认接受。
2. **`pending` 只存内存，刷新即丢**：识别结果不持久化。要持久化得把 blob 落盘或进 `sessionStorage`
   （有大小上限问题）；用户重新选图即可。多图也不做（后端消息模型 `image` 是单数）。
   `pending` 按对话存，将来加多图不必返工这一层。
3. **§3.3 已知边界（接受）**：A 对话有 pending 时切到 B、在 B 打了草稿、再切回 A → 框内文字被 A 的
   pending 文字覆盖，B 的草稿丢。无 pending 的对话切走/切回不动框（保住既有「草稿跨对话不丢」语义）。
4. **提交失败保留待定状态**：检索无命中（400）、网络异常、响应头回来前点 ■ 中断，都把 pending 与
   编辑过的文字还给用户（仅在仍处于同一对话时动输入框），不 revoke blob，重试不必重读图。
5. **任务 4 修复轮（`de8afa0`）**：第 1 轮审查抓出两条 Important 并修复——
   ① 非 AbortError 网络异常（`!committed`）原先未恢复 pending 且 `finally` 回收 blob；
   ② 响应前点 ■ 的 `aborted && !committed` 分支未移除 `localMsg` / 气泡 / AI 占位，`renderChat` 会留重复气泡。
   修法：catch 增加 `else if (!committed)` 恢复分支、abort 分支先从 state 与 DOM 摘除 localMsg/aib，
   `restored = true` 保护 blob；补 **4 条 `SUBMIT_HARNESS` 真渲染用例**（`test_frontend_render.py` 26→30）。
   另有一处极短窗口（`committed = true` 后、`question` 事件前点 ■）按本轮裁定保持现状。
6. **SSE 解析重复块留最终审查**：`sendMsg` 的 SSE 解析约 45 行被逐字复制进 `submitWithImage`
   （两处各一份，任务 4 修复轮按用户裁定**不动**），留给最终审查统一抽函数。
7. **任务 5 计划测试笔误**：`SWITCH_HARNESS` 原断言 `boxAfterEnter == "识别问句"`，与
   「`onLeaveConversation` 把框内当前编辑文字存回 `pending`、`onEnterConversation` 按它恢复」的语义矛盾。
   lead 裁定方案 A：改为断言 `"框里的字"`（保留 `showCalled` 断言），**不改实现**、不在 onEnter 前重置
   pending.text（避免把真实路径测没）。
8. **识别中切走不取消**：结果写进 `pending[cid]`，切回可见——比 v1.3.0「切走即取消」更宽松，代码更简单。

---

## 四、验证（任务 6 实跑）

- `AGENTS.md`：第 47 行 `17 个路由` → `18 个路由`；`len(AGENTS.md) = 7982 ≤ 8000`。
- `scripts/sync_readme.py --write`：`git diff README.md` **只有**两处 `AUTO:test-count` 972 → 1003
  （`docs-lines` 2953 不变，结构树无变化）；`scripts/sync_readme.py --check` → **退出码 0**。
- `.venv\Scripts\python.exe scripts/verify.py`（`feat/image-confirm@9173a4c (dirty 2)`，即提交前）：

```text
[1/3] 环境自检  PASS（node v24.18.0）
[2/3] README 同步  PASS
      README 与仓库实际一致。
[3/3] pytest      PASS（1003 passed，170.6 s）

== 汇总 ==  全部通过
  PASS  环境自检       node v24.18.0
  PASS  README 同步  rc=0
  PASS  pytest     1003 passed rc=0
```

  退出码 0；证据日志 `D:\temp\dsh-win-bash-214768-bd61ee28\ragflow-verify\verify-20261218-222817.log`
  （唯一 warning 为既有 chromadb `DeprecationWarning`）。

- 12 条验收判据（规格 §8）：**自动守卫全绿**（任务 6 时全量 1003 passed，最终审查修复波后
  **1018 passed**，代码审查修复波后 **1038 passed**，定向复审修复后 **1040 passed**；
  §3.5/§3.6/§3.7/§3.8 突变确认逐条真做，任务 1 5/5、任务 2 4/4、任务 3 9/9、
  任务 4 M1–M8 + 修复轮 4/4、任务 5 5/5、最终审查修复波 19/19 红、代码审查修复波 22/22 红、
  定向复审修复 2/2 红）。**浏览器冒烟（2026-12-19）已执行**：
  真实 Chromium（CDP 驱动）打开本地隔离服务（`127.0.0.1:8099`、临时数据目录、回环 `AUTH_TOKEN` 置空），
  读图与问答走真实 DeepSeek API；判据 1/2/3/4/5/8 的「手动」部分已验证（识别中待定条预览/禁用矩阵/仅 recognize、
  确认态、改字后切走再切回、真实点击 ↑ 提交、F5 后缩略图 200 且 naturalWidth=1000、`×` 后纯文字 `/api/chat`、
  空白图 400 保留输入；详见 verification-checklist §6）。仍未验证：Basic 认证弹窗、Docker 部署、真实 20/60s 配额面
  （判据 11 的自动用例只验证注入 `_chat_limiter` 后第二次识别 429 + `Retry-After` 头）。

**坑（本轮新增）**

- 任务 4 首版逐字测试对失败分支是**假绿**（失败分支与中断分支含相同的 `S.pending[cid] = rec` 两行，
  删掉失败分支那一处仍绿）→ 把断言圈定到 `if (!r.ok)` 分支后才变红。
- 任务 1–5 的全量验证都用 `verify.py --no-readme-check`（按 lead 裁定 README/AGENTS/docs 同步留到任务 6），
  任务 6 才跑完整三行；计划任务 6 里写的 999 是任务 4 修复轮之前的预算，**实际 1003**。
- ~~Windows 上跑 `verify.py` 不要外加 `PYTHONIOENCODING=utf-8`~~（最终审查 I6 已修）：4 处
  `subprocess.run` 统一按 UTF-8 解码 + `errors="replace"`，Python 子进程强制 `PYTHONIOENCODING=utf-8`；
  `PYTHONIOENCODING=utf-8 .venv\Scripts\python.exe scripts\verify.py --tests tests\test_verify_script.py
  --no-readme-check` 实测 **退出码 0、11 passed rc=0**，不再误报 `0 passed rc=1`。

---

## 五、结束状态

- **分支**：`feat/image-confirm` 已合并（PR #4，merge `1cfef49`）；`main == origin/main`；本地/远端分支仍在。
- **提交**：起点 `cd8410d` → 实现任务 1–5 `1d27fc8` / `4e362c1` / `91b4e3f` / `ebe4178` / `de8afa0` / `9173a4c`
  → 收尾 `ecce146`（路由数 + README）→ 归档 `4893efc` → 最终审查修复波 `6ec4fe3`
  → **代码审查修复波 `f362192`（R1–R5 + O1/O2）** → 归档提交（本文件所在提交）。
- **验证**：`scripts/verify.py` → 退出码 0，环境自检 / README 同步 / pytest 三行全 PASS，**1040 passed**
  （定向复审修复后；pytest 约 190–205 s，多次运行有波动）；`sync_readme.py --check` 退出码 0；
  README `AUTO:test-count` = **1040**；`AGENTS.md` 7,982 / 8,000 字符。
- **工作树**：干净（只余被 git 忽略的 `.superpowers/`）。`MEMORY.md` 在 `.gitignore` 内、按约定不入库，
  本次只更新磁盘（现状/待办已改为本次改造完成、已合并并发布 v1.4.0）。
- **验证清单**：`docs/verification-checklist-2026-12-18-image-confirm.md` 已同步勾选任务 1–5、§3.5
  、最终审查修复波（I1–I7，19/19 突变红）、代码审查修复波（R1–R5 + O1/O2，22/22 突变红）
  与定向复审修复（+2 条真渲染守卫，2/2 突变红），
  并记录 2026-12-19 浏览器冒烟（判据 1/2/3/4/5/8 手动部分已验证；Basic 弹窗/Docker/真实限流面仍未验）。

---

## 六、已知延后项 / 尾巴

- **浏览器冒烟已执行（2026-12-19）**：真实 Chromium/CDP + 本地隔离服务 + 真实 DeepSeek API 跑通 §6；
  未覆盖 Basic 认证弹窗、Docker 部署、真实 20/60s 配额面。
- **已合并并发布**：PR #4 → `main` `1cfef49`；合并结果 `verify.py` 1040 passed；v1.4.0 已发布（见 `2026-12-19-v1.4.0-release.md`）。
- **SSE 解析重复块**（任务 4 搁置至最终审查）：`sendMsg` 与 `submitWithImage` 两份逐字相同的解析代码。
- **多图上传**：后端消息模型 `image` 是单数，跨前后端 schema 改动，本次非目标。
- **识别结果持久化 / 按对话存输入框草稿**：前者刷新即丢，后者见 §3.3 已知边界（切回有 pending 的对话覆盖草稿）。
- **任务 4 尾巴**：`committed = true` 后、`question` 事件前点 ■ 的极短窗口（本地气泡暂时裂图，刷新后正常）；
  `committed` 后流中断且全文非空时，catch 写的 ❌ 可能被末尾 `renderChat` 覆盖（与 `sendMsg` 既有模式一致）。
- **最终审查修复波已结清**：I1–I7 全部修复并补真渲染/行为守卫 + 静态接线守卫（`6ec4fe3`）。
  `onLeaveConversation` 补 `updateSend()`；`createNewConv` / `confirmDelete` / `uploadFiles` 全部收口到
  `activateConversation`；删对话必 `discardPending`；`showPendingBar`/`hidePendingBar` 有真渲染守卫；
  `verify.py` 的编码假失败已修。
- **代码审查修复波已结清 R1–R5 + O1/O2**（`f362192`）：识别条可见态、失败保留改过的文字、
  `S.reading` 挡三入口、快捷提问/重新生成收口 `dispatchSend`、规格/文档/陈旧注释回写、
  `question` 类型校验与已删对话防泄漏。22/22 突变红。
- **仍延后的 Minor**（SDD 分任务报告已随收尾清理）：若干未使用的 `monkeypatch` 形参；超限用例不能区分
  读字节前/后两次大小检查；限流用例未真调 `/api/chat`、未断言 `Retry-After` 数值；静态守卫 end 锚点
  `function stopStream` 把 `dropPendingImage` 也切进 slice；`question` 事件改 `.msg-image` 缺真渲染用例。
- **真实截图批次**（v1.3.0 遗留）：实测仍用 12 张 Pillow 合成图，设计要求 10~15 张真实截图，本次不涉及。

---

## 七、下一步

1. ~~最终审查~~：已完成（最终整分支审查 + `/code-review-and-quality` + 两轮独立定向复审，最后一轮 Approve）。
2. ~~合并~~：已完成 —— PR #4 → `main` `1cfef49`；合并结果上 `.venv\Scripts\python.exe scripts/verify.py` 1040 passed。
3. ~~推送 / 发版~~：已完成 —— `main` 已推、annotated tag `v1.4.0` 已推、Release Latest + wheel 829,586 B 已回读
   （见 `docs/session-log/2026-12-19-v1.4.0-release.md`）。
4. **另开项**：多图、识别结果持久化、按对话草稿，等有需求再开；本次一次性 CDP 冒烟脚本未入库，
   若要长期回归可考虑把浏览器自动化纳入 CI（需可访问真实模型的受控环境或替身）。
