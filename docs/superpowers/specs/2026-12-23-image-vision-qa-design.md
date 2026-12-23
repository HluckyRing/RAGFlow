# 截图识图问答改造：图片作题面/辅助材料，知识库为唯一依据（2026-12-23）

> 起点：v1.4.0/v1.4.1 的截图提问是「OCR 输入法」——先把图读成一条检索问句填进输入框，用户确认后只把那串文字交给知识库问答；原图不参与回答，纯图表截图会走到「图片里没读到文字」，也不支持多图。
>
> 本设计把图片改成**真正的多模态输入**，同时保持「知识库问答系统」的定位：图片只提供题面、条件、图表/表格等辅助信息；模型必须结合图片理解问题，但最终回答必须由检索到的知识库材料支撑，不允许用模型自身知识补答案。
>
> 关联：`docs/superpowers/specs/2026-11-30-image-question-design.md`（初版）、`docs/superpowers/specs/2026-12-09-image-question-confirm-design.md`（确认态）、`AGENTS.md` 第 4 节硬约束。

---

## 1. 目标与非目标

### 目标

1. 选图/粘贴/拖入图片后只显示附件缩略图，**不再把任何识别文字写进输入框**；输入框完全由用户控制。
2. 用户可以只发图片、不打字；也可以附上自己的问题或要求（如「用三点总结」「这题选什么」）。
3. 模型**真正看到图片**：纯图表（柱状图/折线图/饼图等）、表格、示意图、题目截图都能被理解，不再依赖 OCR 是否读出文字。
4. 保持知识库口径：图片只作题面与辅助信息；最终回答必须基于检索到的知识库材料。检索为空或材料不足时拒答，**不用模型自身知识硬答**。
5. 图片提问与纯文字一致，要求对话里已有知识库文件。
6. 为多图做准备：接口、消息状态、前端 pending/渲染/导出全部按 `images` 数组建模；本轮 UI 仍只允许附 1 张图，后端接受 1..`IMAGE_MAX_COUNT` 张并可被自动化测试验证。

### 非目标（YAGNI）

- **本轮不做多图选择 UI**（只做底层与数组化建模，界面限 1 张）。
- **不跨轮保留上一轮图片**：每轮只把当前轮图片发给模型；追问旧图需要重新附上。
- **不把图片放进知识库当检索材料**：图片不进入 `/api/upload`、不参与向量索引。
- **不做本地 OCR / GIF / 视频 / 截图裁剪**。
- **知识库未命中时不用模型自身知识作答**（明确排除）。
- **不改纯文字提问的现有口径**：仍要求先有知识库文件、仍严格基于参考背景、仍沿用拒答与来源规则。
- 不做图片区域框选、多用户账号、共享限流存储等无关改造。

---

## 2. 已定口径

| # | 问题 | 决定 | 理由 |
| --- | --- | --- | --- |
| 1 | 图片与知识库的关系 | **图片只做题面/辅助信息；知识库是唯一答案依据** | 保持 RAG 定位；防止模型凭参数知识或图本身自由发挥 |
| 2 | 知识库未命中时 | 检索为空 → 400「未找到相关内容」；材料不足 → 模型输出 `【无答案】` 拒答 | 与纯文字链路一致 |
| 3 | 没有知识库文件时 | 图片提问也返回 400「请先上传文件」；前端选图/发送同样拦截 | 图片提问不是通用 AI 聊天入口 |
| 4 | 选图后的交互 | 只挂附件缩略图；不打字也能发送；不打字时后端自动从图中提取默认问题 | 像通用 AI 应用，但答不答由知识库决定 |
| 5 | 识图与检索的链路 | 先轻量识图产出「默认问题 + 检索词」，再检索知识库，最后带图 + 知识库材料流式回答 | 纯图表能被理解，检索仍用文字查询 |
| 6 | 多图范围 | 本轮 UI 只允许 1 张；后端/状态/渲染/导出按数组，后端上限 `IMAGE_MAX_COUNT=4` | 以后放开多选不需要跨前后端改 schema |
| 7 | 多轮图片 | 不继承上一轮图片；历史只传纯文本 | 控制 token 与实现复杂度 |
| 8 | 旧的识别确认态 | 整套移除：删除 `/api/ask/image/recognize`、输入框回填、待提交确认条 | 输入框不再承载“识别文字” |
| 9 | 识图失败 | 有用户文字 → 用用户文字继续检索并仍带图回答；无用户文字 → 502 | 不让识图抖动把可用请求全打死，也不静默伪装成功 |
| 10 | 限流 | 一次 `/api/ask/image` 请求计 1 次配额 | 旧版识别+提交两次已合并为一次请求；内部最多两次模型调用 |

---

## 3. 架构与数据流

```
选图 / 粘贴 / 拖入
   └─ 本地压缩（长边 1600 / JPEG 0.85）→ 附件缩略图（不写输入框）
             ↓ 用户可打字提问/提要求，也可不打字直接点发送
POST /api/ask/image  (multipart: images[] + text? + session_id + conv_id
                      [+ truncate_to + reuse_images])
   ├─ 校验：图片非空 → 限流 → 数量/格式/大小 → 会话归属 → 对话存在
   │        → 对话必须有知识库文件 → reuse_images 校验 → 读字节/二次大小
   ├─ 新图落盘（失败可清理）；复用图不复制
   ├─ 轻量识图：vision.understand_images(images, user_text)
   │      → {"question": 默认/整理后的问题, "search_query": 知识库检索词}
   ├─ 检索：用 search_query 走现有 retrieve_and_build_context
   │      （拆问 / HyDE / 范围过滤 / 覆盖取样 / 可答性判断原样复用）
   │      检索为空 → 400「未找到相关内容」，删本次新图，不落消息
   ├─ 落盘用户消息 {content: 用户文字(可空), images: [...], derived_question?}
   │      若带 truncate_to：截断与追加在同一把会话锁内；清理被截断的孤儿图
   └─ 流式回答：stream_answer(effective_question, context, history, images=本轮全部图片)
          → SSE: images 事件 → [sources/coverage] → token… → done
             （拒答时：images → refused → token… → done，不推 sources）
```

### 组件边界

| 位置 | 职责 | 不做什么 |
| --- | --- | --- |
| `src/vision.py` | `understand_images(images, user_text)`：多图 + 用户文字 → `{question, search_query}` | 不负责回答、不读知识库、不落盘 |
| `src/llm.py` | `stream_answer(..., images=None)`：带图片 content blocks 与图片版系统提示词；历史消息清洗 | 不决定是否检索、不处理落盘 |
| `src/prompts.py` | 新增图片版 QA 系统提示词；现有纯文字提示词不变 | 不拼 context、不做拒答标记判定 |
| `src/server.py` | `/api/ask/image` 校验、落盘、识图→检索→生成编排、SSE 事件、孤儿图清理、取图端点兼容 | 不直接调底层 SDK（走 `vision` / `llm`） |
| `src/templates/index.html` | 附件条、数组化 pending/渲染/导出、`images` 事件替换、编辑重发/重新生成复用图 | 不自行推断来源、不把模型理解结果写进输入框 |
| `src/config.py` / `.env.example` | `IMAGE_MAX_COUNT`、`IMAGE_VISION_MAX_TOKENS` 新默认 | 不改变其他检索/模型开关默认值 |

---

## 4. 前端交互与状态

### 4.1 `S.pending` 与本地状态

```js
S.pending = {
  [cid]: {
    images: [{ blob, objectUrl }],   // 本轮 UI 上限 1，但结构是数组
    draft: ''                        // 用户在该对话输入框里的草稿（切换对话时保存/恢复）
  }
}
S.compressing = null | { cid }       // 本地压缩中（不是远程识别等待态）
S.editImages = []                    // 编辑重发时原消息的图片数组（替代旧 S.editImage）
```

- **删除 `S.reading`**：不再有远程识别确认流程；仅在本地 `compressImage` 期间用 `S.compressing` 挡重复选图与发送。
- 待提交图按对话存；切走时若该对话有 pending，把输入框当前文字存入 `pending.draft` 并清空输入框；切回时恢复 `draft` 与附件条。没有 pending 时不动输入框（保持现有草稿跨对话不丢的规则）。
- 删除对话或 `discardPending(cid)` 时，回收该对话所有 `objectUrl`。

### 4.2 选图 / 粘贴 / 拖入

- 三个入口把图片交给 `attachImage(file)`（旧 `recognizeImage` 退役）；非图片文件继续走既有上传流程：
  1. 忽略流式中 / 正在压缩（非图片文件在分流阶段已被拦下，这里只做防御性判断）；
  2. 当前对话没有知识库文件 → toast「请先上传文件」并拒绝挂图；
  3. 已有待提交图片（本轮上限 `MAX_PENDING_IMAGES = 1`）→ toast「当前一次只能附一张图片」；
  4. 若处于编辑历史态 → `cancelEditMsg(true)` 静默退出（与旧行为一致）；
  5. 捕获当前 `cid`，本地压缩（`IMAGE_MAX_EDGE=1600`、`IMAGE_QUALITY=0.85`，沿用现有实现）；
  6. 成功后写入 `S.pending[cid].images`、生成 `objectUrl`、显示附件条；**绝不改写输入框**；若期间对话已删除，则回收 `objectUrl` 且不重建 pending；
  7. 压缩失败 → toast，不挂附件。
- 一次粘贴/拖入包含多张图片时：本轮只接收第一张，其余忽略并提示「当前一次只能附一张图片」；非图片文件继续走既有上传知识库流程。
- 附件条（原 `imageBar` 改造）：缩略图列表（单张也走列表容器，为多图预留）+ `×` 按钮；**删除原「正在识别图片…」「图片已识别，可修改文字后提交」等文案**。
- `×` 只丢弃待提交图片并隐藏附件条，**不清空输入框文字**（输入框现在是用户自己写的）。

### 4.3 发送与提交

- `updateSend()`：
  - 流式中 → 保持现有 `■` 停止态；
  - `S.compressing` → 禁用（`↑`，不可点）；
  - 否则：输入框有非空文字 **或** 当前对话有待提交图片 → 启用 `↑`；两者都没有 → 禁用。
- `handleKey` / `dispatchSend`：
  - 流式中 / 压缩中直接忽略；
  - 有待提交图片 → 走 `submitPendingImages()`（若快捷提问带了 `opts.text`，先把文字填进输入框再提交）；
  - 处于带图消息的编辑态（`S.editImages` 非空）→ 走 `submitReuseImages(S.editIndex, ...)`；
  - 否则 → 现有 `sendMsg(opts)` 纯文字链路。

#### `submitPendingImages()`（新图片提问）

1. 捕获 `cid`、pending 记录、对话对象；要求对话存在且有知识库文件。
2. 乐观写入用户消息：
   ```js
   { role:'user', content:text, time, images: rec.images.map(im => ({ localUrl: im.objectUrl })) }
   ```
   其中 `text` 允许为空字符串。先 `cancelEditMsg(true)`，清空输入框、删掉 pending 记录（**不 revoke**，所有权转给这条消息）、隐藏附件条、`renderChat()`，用 `userBubbleNode(cid, idx)` 定位新气泡。
3. `POST /api/ask/image`（multipart）：
   - 每个待提交图片追加为 `images` 字段（文件名 `shot.jpg`，与实际压缩后 JPEG 一致）；
   - `text` 表单字段（可为空）；
   - `session_id`、`conv_id`。
4. SSE 处理：
   - `images` 事件：把 `localMsg.images` 按顺序替换为 `{stored, mime}`；就地更新该气泡里每个缩略图的 `href/src` 为取图端点，并逐个 `URL.revokeObjectURL(localUrl)`（不调 `renderChat`，避免清掉正在输出的 AI 气泡）；
   - `sources` / `coverage` / `refused` / `token` / `done`：沿用现有逻辑；`refused` 文案保持「知识库里没有能回答这个问题的内容」，不新增图片专属文案（知识库是唯一依据）。
5. 失败与中断：
   - `!r.ok`、网络异常、或响应头前 `AbortError`：摘掉乐观用户消息与 AI 气泡，把 pending 图片记录（同一批 `blob/objectUrl`）和**用户文字**一起还给用户（仅当仍停在原对话时回填输入框与附件条），toast 错误，`renderChat()`；blob 不提前回收（否则待提交条裂图）。
   - 已 `committed` 后中断/失败：沿用现有行为（保留用户消息与已生成内容/错误展示），不恢复 pending。

#### 编辑重发 / 重新生成带图消息

- `startEditMsg(index)`：记录 `S.editIndex = index` 与 `S.editImages = normalizeImages(m)`（新 `m.images` 数组，或旧 `m.image` 包装成单元素数组）；输入框填入 `m.content || ''`（可以为空）；显示 editBar。
- `cancelEditMsg(...)`：清空 `S.editImages` 必须在 `editIndex === null` 早退之前（沿用旧 `S.editImage` 的清理顺序守卫）。
- `regenerateMsg(index)`：向前找到对应 user 消息 `ui`：
  - 若该消息有图片 → `submitReuseImages(ui, msgs[ui].content || '', images)`；
  - 否则 → 现有 `sendMsg({ text, truncateTo: ui })`。
- `submitReuseImages(ui, text, images)`：
  - 捕获 `cid` 并保存 `snapshot = c.messages.slice()`；
  - 本地把 `c.messages` 截到 `ui` 后 push 乐观用户消息（`content:text`，`images` 直接使用已落盘的 `{stored,mime}`）；
  - `POST /api/ask/image`（multipart）：`reuse_images = JSON.stringify(images)`、`truncate_to = ui`、`text`、`session_id`、`conv_id`；**不重新上传文件**；
  - 返回 `!r.ok` 或响应头前网络异常：恢复 `c.messages = snapshot`、移除 AI 气泡、toast 错误、`renderChat()`；已 committed 后行为沿用现有流式处理；
  - SSE 的 `images` 事件在此路径只需确认 `localMsg.images`（已是 stored 形态，无本地 blob 需替换；仍接受事件以保持契约一致）。
- 编辑/重新生成与待提交图片仍互斥：沿用现有规则，开始编辑/重新生成时若当前对话有 pending，则丢弃并 toast「已放弃待提交的图片」。
- 纯文字消息的编辑重发/重新生成仍走 `/api/chat`，行为不变。

### 4.4 历史渲染与导出

- `buildMessageImages(m, cid)`：优先读 `m.images` 数组，兼容旧 `m.image`（当单元素数组）；返回包含全部缩略图的容器（无可用地址返回 `null`）。每张图沿用现有 `a.msg-image > img` 结构与 `imageUrl(stored, cid)`；有 `localUrl` 时优先使用本地 blob。
- `renderChat()` 用户气泡：先渲染图片容器，再仅当 `m.content` 非空时渲染 `.msg-text`（`textContent`），不再画空文本块。
- 多张缩略图按数组顺序展示，容器自动换行；仍用 `createElement` + 属性赋值，绝不把动态数据拼进 `innerHTML`。
- `exportConv()`：先写 `m.content`（非空时），再对规范化后的每张图片写一行「（原图：`stored`）」；不内嵌 base64。

### 4.5 附件条 DOM 与事件绑定

- `#imageBar` 改为缩略图列表容器（例如 `#imageBarThumbs`）+ `#discardImageBtn`；不再有 `#imageBarText`/`#imageBarThumb` 单图绑定。
- `imageInput` 仍只接收 png/jpeg/webp；`change` 事件调用 `attachImage`。
- 拖入/粘贴分流：图片 → `attachImage`，其他文件 → 现有上传知识库流程。
- `#imageBtn` 仍只负责触发 `imageInput.click()`。

---

## 5. 后端契约

### 5.1 `POST /api/ask/image`

**请求**：`multipart/form-data`

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `images` | 是（与 `reuse_images` 至少有一个） | 可重复文件字段；允许 png/jpg/jpeg/webp，单张 ≤ `IMAGE_MAX_MB`（默认 10MB），非空；总张数 1..`IMAGE_MAX_COUNT`（默认 4） |
| `text` | 否 | 用户自己输入的问题/要求，可为空字符串；后端按 `strip()` 后判定是否为空（纯空白等价于空） |
| `session_id` | 是 | 会话 id；归属校验沿用 `_session_or_403` |
| `conv_id` | 是 | 对话 id |
| `truncate_to` | 否 | 编辑重发/重新生成用；非负整数，且 ≤ 当前消息数 |
| `reuse_images` | 否 | JSON 字符串：`[{"stored": "...", "mime": "image/png"}, ...]`；编辑重发/重新生成复用原落盘图，不重新上传 |

本端点不再接收旧的 `question` 表单字段（v1.4.x 的 `image + question` 契约作废）。

**校验顺序（固定，测试按此断言）**：

1. `images` 文件与 `reuse_images` 都为空 → 400「没有收到图片」；
2. 限流（与 `/api/chat` 共用 `_chat_limiter`）→ 429 + `Retry-After`；**一次请求计 1 次配额**；
3. 新图扩展名/格式不在白名单 → 400（文案从 `_IMAGE_MEDIA` 派生，保持唯一出处）；单张大小超限 → 413；
4. 会话归属 → 403；
5. 对话不存在 → 400「对话不存在」；
6. 对话没有知识库文件（`conv.files` 为空）→ 400「请先上传文件」；
7. 解析并校验 `reuse_images`：JSON 必须是数组；每项必须过 `_image_payload` 白名单（`stored` 匹配 `_STORED_NAME`、`mime` 在 `_IMAGE_MEDIA` 值域）；每个 `stored` 必须被本对话**已有消息**引用（`images[]` 或旧 `image`）；对应文件必须存在；任何一项不合法 → 400；
8. 总张数（新上传 + 复用）超出 `1..IMAGE_MAX_COUNT` → 400「一次最多上传 N 张图片」；
9. 读取新图片字节：空 → 400「图片是空的」；读后二次大小检查 → 413；
10. 新图落盘（每张沿用 `_store_original` 随机名）。

**顺序约定**：最终消息里的图片顺序 = 新上传 `images` 按表单顺序，随后 `reuse_images` 按数组顺序；SSE `images` 事件与之一致。

**响应**：

- 成功：`text/event-stream`，与 `/api/chat` 相同媒体类型；事件见 §5.2。
- 失败：JSON + 状态码，见 §8。
- 正常回答必须写入 `sources`（若检索命中）并通过 `sources` 事件下发；拒答不挂来源；`searched_files` 计数语义不变。

**旧端点**：删除 `POST /api/ask/image/recognize`。FastAPI 路由总数 18 → 17。

### 5.2 SSE 事件

- **`images`**（新增，仅图片轮次；流的最前面发出）：
  ```json
  {"type":"images","images":[{"stored":"<uuid>.png","mime":"image/png"}]}
  ```
  数组包含本次用户消息引用的全部图片（新上传 + 复用），顺序同 §5.1。前端据此替换本地缩略图地址。
- **`sources` / `coverage` / `refused` / `token` / `done`**：格式与语义完全沿用现状。
  - `sources` 只在判定为正常回答后推送；拒答不推。
  - `refused` 带 `searched_files`（不同文件名计数）；拒答不挂来源。
- 删除旧的 `question` 事件与 `_with_question_event`。
- **不新增** `kb_status` 事件：知识库未命中没有“仅依据图片作答”路径。

### 5.3 消息结构

**用户图片消息**（新写）：

```json
{
  "role": "user",
  "content": "用三点总结",
  "images": [{"stored": "<uuid>.png", "mime": "image/png"}],
  "time": 1796...
}
```

- `content`：用户输入的文字经 `strip()` 后原样保存（可为空字符串）。**不写入任何识图结果**。
- `images`：规范化数组；图片轮次非空。
- `derived_question`：**仅当 `content` 为空时**保存，值为识图产出的 `question`（用于多轮历史续接）。
- 纯文字消息不变（没有 `images` / `derived_question`）。
- 写盘前 `_sanitize_messages` 除 `content` 外，也要对字符串型 `derived_question` 做 `strip_surrogates`。
- 旧数据兼容：读取侧把消息的 `image: {stored,mime}` 视为单元素 `images`；新写入不再产生 `image` 字段。后端取图校验、前端渲染、导出、编辑重发/重新生成都必须兼容旧字段。

**助手消息**：沿用现有字段（`content` / `sources` / `refused` / `searched_files` / `coverage` / `stopped`），不新增字段。

### 5.4 历史消息与模型输入

- 传给 `stream_answer` / `resolve_query` 的历史消息只保留纯文本：
  - 仅取最近 5 条 `role` 为 `user`/`assistant` 的消息；
  - 每条映射为 `{"role": ..., "content": ...}`；
  - 用户图片消息 `content` 为空时，用 `derived_question` 兜底；仍为空则用「（图片提问）」；
  - **绝不把 `images` / `image` / `sources` / `time` / `derived_question` 等其他字段原样发给模型**（顺带修掉现有把整条 state dict 直接塞进 `messages` 的行为）。
- `resolve_query` 取上一轮用户实体时同样按 `content or derived_question or ""` 读取。

### 5.5 取图端点

`GET /api/conversations/{conv_id}/images/{stored_name}?session_id=...` 路径与响应格式不变：

- `used` 集合必须同时收集消息的 `images[]` 数组与旧 `image` 字段中的 `stored`；
- 对脏状态数据（非 dict 消息、非 list `images`、非 dict 元素、非 str `stored`）保持防御，一律当“未引用” → 404，不许 500；
- 只有被消息真正引用的图才发字节；`Cache-Control: private, max-age=86400` 等不变。

### 5.6 `/api/chat`

- 保持纯文字链路不变：请求仍是 JSON `{question, session_id, conv_id, truncate_to?}`；
- **不再读取/透传 `image` 字段**（客户端传了也不生效）；带图提问一律走 `/api/ask/image`；
- 纯文字仍要求对话有知识库文件，检索为空仍 400，拒答/来源逻辑不变。

### 5.7 图片落盘与清理

- 新上传图片在提交时落盘；以下任一情况删除**本次新落盘**的图片（复用图不删）：
  - `_answer_question` 过程中抛异常（删后重抛 → 500）；
  - `_answer_question` 返回非 `StreamingResponse`（检索为空 400、可答性拒绝 400、断连 499、对话不存在 400 等）。
- 复用图（`reuse_images`）一直属于历史消息，失败时不删除。
- 正常流式返回后不再删除图片（用户消息已持久化并引用它们）。
- **截断孤儿清理**：带 `truncate_to` 的请求在 `_append_message` 成功（截断+追加完成）后，收集被截断消息里引用的图片，减去当前全部消息仍引用的图片集合，对差集文件执行删除；`reuse_images` 因被新消息引用会自动保留。
- 删除对话沿用 `_delete_conv_uploads` 整目录清理。

---

## 6. 识图与生成口径

### 6.1 `vision.understand_images(images, user_text="")`

- **输入**：`images` 为有序列表 `[(data_bytes, mime), ...]`（至少一张，非空）；`user_text` 为用户输入的文字（可空）。
- **输出**：`{"question": str, "search_query": str}`（两个字段都非空、经 `strip`；具体长度上限见下）。
- **调用方式**：沿用同一 OpenAI 兼容客户端；模型 `IMAGE_VISION_MODEL or MODEL_NAME`；`temperature=0`；`max_tokens=IMAGE_VISION_MAX_TOKENS`（默认从 200 调到 400）；`extra_body={"thinking": {"type": "disabled"}}`（推理模型必须关思考）。
- **消息内容**：一个 user message，内容块 = 文本说明 + 每张图一个 `image_url`（base64 data URL），顺序与输入一致。
- **提示词要求**：
  1. 图片可能是一张或多张：可能是题目截图，也可能是图表/表格/示意图/补充条件；**必须读完所有图片再回答**；
  2. 不要解题、不要给答案、不要引用知识库；只输出 JSON；
  3. 纯图表就算没有可读文字也要正常理解：读出主题、坐标轴、图例、关键数值/趋势/指标，用于 `search_query`；
  4. 若用户给了文字要求，以用户要求为准；`question` 应体现用户要求 + 图中题目/内容；`search_query` 融合两者并保留实体、数字、公式符号、题号、选项要点与范围词（如「第2章」以保留 `scope` 过滤）；
  5. 若没有用户文字：图是问题/题目 → `question` 原样整理成可检索、可作答的问句；图是图表/内容 → `question` 生成一个针对该图内容的默认提问（例如「请解读这张图表的主要信息」）；
  6. 只输出 JSON 对象：`{"question": "...", "search_query": "..."}`，不要 markdown、不要解释。
- **解析与回退**：
  - 去掉代码围栏后解析 JSON；字段必须为字符串，`question` 截到 300 字、`search_query` 截到 120 字（超长截断）；
  - JSON 解析失败但原始输出非空：记录 WARNING，降级为 `question = 原始文本`，`search_query = (user_text or 原始文本)` 截到 120 字；
  - 解析成功但字段缺失时互相补：`question` 为空 → 用 `user_text` 或 `search_query`；`search_query` 为空 → 用 `user_text` 或 `question`；
  - 模型返回空内容，或补全后仍有字段为空：抛出 `ValueError`（视为识图失败）；未配置 API_KEY 抛 `RuntimeError`；API/网络异常原样上抛。本函数**不返回 None**，由 `server` 统一按异常处理；
  - 不再有 `NONE` 哨兵、不再有「图片里没读到文字」的 400。
- **失败语义（由 server 执行）**：
  - `understand_images` 抛错 + `user_text` 非空 → 用 `user_text` 作为检索词，继续走回答（仍带全部图片）；不返回 502；
  - `understand_images` 抛错 + `user_text` 为空 → 返回 502「识图失败，请重试或输入问题」；删除本次新落盘图。

### 6.2 检索与答案口径

- **检索词**：优先用识图产出的 `search_query`（已融合用户文字与图片条件）；若识图失败且 `user_text` 非空，用 `user_text`；两者都没有则不会走到检索。
- **检索链路**：直接复用 `retrieve_and_build_context`（含拆问 / HyDE / 融合 / `scope` 范围过滤 / 覆盖取样 / 历史参数）；不新增检索算法。图片轮次不额外对整句 `search_query` 调 `resolve_query`（识图阶段已结合图片与用户文字；历史仍传给拆问链路）。
- **可答性判断**：若 `ANSWERABILITY_CHECK` 开启，仍用同一检索词 + context 判定；判不能 → 400「未找到相关内容」（与纯文字一致）。
- **检索为空**：返回 400「未找到相关内容」，不生成回答、不落用户消息；删除本次新落盘图。
- **生成问题**（`effective_question`）：
  - `user_text` 非空 → 用 `user_text`；
  - `user_text` 为空 → 用识图产出的 `question`；
  - 两者都无（识图失败且无文字）→ 已提前 502。
- **最终生成输入**：`effective_question` + 本轮**全部图片**（按顺序作为 `image_url` content blocks）+ 检索到的知识库 context + 清洗后的纯文本历史。

### 6.3 图片版系统提示词（`prompts.IMAGE_QA_SYSTEM_PROMPT_TEMPLATE`）

纯文字继续使用现有 `QA_SYSTEM_PROMPT_TEMPLATE`，一个字不改。图片轮次使用新模板，必须包含以下硬要求：

1. 用户上传的图片只作为**题面与辅助信息**（题干、图表、表格、示意图、已知条件）；必须结合图片理解用户问的是什么。
2. **必须严格基于【参考背景】回答**。图片里的条件/数据可用于理解问题和推理，但回答所需的知识必须来自参考背景；**绝不能用模型自身知识补答**。
3. 参考背景不足以回答时，必须以 `【无答案】` 开头作答，并简述材料缺少什么；即使模型认为凭常识或图片本身就能得出答案，也必须拒答。
4. 部分可答时：先正常回答可答部分并注明来源，再说明哪部分材料没有；这种情况不写 `【无答案】` 标记（沿用现有规则）。
5. 引用来源仍直接用参考背景里的【来源：…】文件名/页码，不编造；多轮结合历史理解指代。

### 6.4 `llm.stream_answer(question, context, history, images=None)`

- `images` 为 `[(data_bytes, mime), ...]` 或 `None`。
- `images` 缺省/为空：与当前行为逐位一致（字符串 user content + 现有纯文字 system prompt）。
- `images` 非空：
  - 系统提示词改用 `IMAGE_QA_SYSTEM_PROMPT_TEMPLATE.format(context=context)`；
  - 最后一条 user 消息的 `content` 为数组：`[{"type":"text","text": question}, {"type":"image_url","image_url":{"url":"data:<mime>;base64,..."}}, ...]`，图片按传入顺序全部附上；
  - 其余调用参数保持不变（`model=MODEL_NAME`、`temperature=0.2`、`stream=True`），流式解析逻辑不变；
  - 历史消息按 §5.4 清洗（只留 `role/content`）。
- 若模型调用失败/流式异常：沿用现有 `LLMStreamError` 与首 token 前缓冲拒答判定，不新增分支。

---

## 7. 配置

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `IMAGE_MAX_COUNT` | `4` | 单次请求允许的图片总数（新上传 + 复用）；本轮前端 `MAX_PENDING_IMAGES=1` 只允许附 1 张，后端与测试可验证多图 |
| `IMAGE_MAX_MB` | `10` | 单张图片大小上限（不变） |
| `IMAGE_VISION_MAX_TOKENS` | `400` | 识图 JSON 的输出预算（原 200 不够容纳 JSON；文本上限见 §6.1） |
| `IMAGE_VISION_MODEL` | `""` | 空 = 沿用 `MODEL_NAME`（不变） |

- `.env.example` 同步注释：说明图片是题面/辅助信息、知识库是唯一答案依据；更新 429 文案相关说明（一次 `/api/ask/image` 计 1 次配额，不再有“识别与提交各计 1 次”）。
- `src/server.py` 里图片端点 429 文案中的「识别与提交各计 1 次」改为与 `/api/chat` 相同的单次请求口径（或写明「图片提问每次计 1 次」）。

---

## 8. 错误处理与边界

| 场景 | 后端行为 | 前端行为 |
| --- | --- | --- |
| 没收到图片（文件与复用都空） | 400「没有收到图片」 | 理论上不会触发；toast |
| 图片张数超 `IMAGE_MAX_COUNT` | 400「一次最多上传 N 张图片」 | toast |
| 非 png/jpg/jpeg/webp | 400（白名单提示） | 选图 accept 已限制；toast |
| 单张超 `IMAGE_MAX_MB` | 413；读字节后再查一次 → 413 | toast |
| 空图片字节 | 400「图片是空的」 | toast |
| 未授权/不属于该会话 | 403 | 现有 403 自愈逻辑 |
| 对话不存在 | 400「对话不存在」 | toast / 恢复 pending |
| 对话无知识库文件 | 400「请先上传文件」 | 选图/发送前置拦截 + 后端兜底 |
| 限流 | 429 + `Retry-After`，一次请求 1 次配额 | toast + 恢复 pending |
| `reuse_images` 非法/不属于本对话/文件缺失 | 400 | 编辑/重发生成失败：恢复快照 + toast |
| `truncate_to` 非法 | 400 | 恢复快照 + toast |
| 识图失败且无用户文字 | 502「识图失败，请重试或输入问题」；删本次新图 | 恢复 pending 图片与文字 + toast |
| 识图失败但有用户文字 | 用用户文字检索继续；检索为空才 400 | 命中则正常回答；否则按检索为空处理 |
| 检索为空 | 400「未找到相关内容」；删本次新图；不落消息 | 恢复 pending 图片与文字 + toast |
| 可答性判断拒绝（开关开启） | 400「未找到相关内容」；删本次新图 | 同上 |
| 客户端断连（检索完成前） | 499；删本次新图；不落消息 | 已中止，无操作 |
| 模型回答不足 | `refused` 事件 + `【无答案】` 剥离 + `searched_files`，不挂 `sources`；用户消息照常落盘 | 现有拒答标签展示 |
| 流式调用异常 | 沿用现有 `LLMStreamError`：错误文案推前端但不入历史，已生成部分照常落盘 | 现有错误展示 |
| 刷新页面 | pending 只在内存会丢（已接受） | 重新选图即可 |
| 旧消息 `image` 单字段 | 读兼容（取图/复用/渲染/导出） | 正常显示 |

**不变量**：

- 图片元数据（`stored`/`mime`）永远不信任客户端；只接受白名单形状，且 `stored` 必须是本对话已有消息引用过的名字。
- 图片字节不进状态文件、不进导出 Markdown，只以文件形式放在会话上传目录。
- 前端绝不自行推断 `sources`；拒答绝不挂 `sources`。
- 检索为空不生成回答；知识库是唯一答案依据，模型自身知识不得补答。
- SSE 生成器保持同步 `_chat_stream` 口径。

---

## 9. 兼容与文档同步

- **旧数据**：状态文件里已有 `messages[].image` 的会话继续可用（渲染、取图、导出、编辑重发/重新生成）；不做法定迁移，只读兼容；新消息一律写 `images` 数组。
- **旧接口破坏性变更**：
  - 删除 `POST /api/ask/image/recognize`；
  - `POST /api/ask/image` 改为收 `images[]` + 可选 `text`，不再收 `question`；
  - `/api/chat` 不再透传 `image`。
  - 升级需 Ctrl+F5 刷新前端 + 重建 Docker 镜像；在 release notes 里写明。
- **文档同步**：
  - `AGENTS.md`：路由数 18 → 17；模块表/开关表如有相关描述同步（注意 8,000 字符硬上限，加字必须减字）。
  - `.env.example`：新增 `IMAGE_MAX_COUNT`、更新 `IMAGE_VISION_MAX_TOKENS=400` 与图片提问说明。
  - `README.md`：更新截图提问功能描述（去掉“纯图表读不出来是已知边界”，写明图片作辅助材料、知识库为唯一依据、多图底层已就绪）；改完运行 `python scripts/sync_readme.py --write` 同步测试条数/结构块。
  - `docs/architecture.md` / `docs/verification-map.md`：若包含相关链路/功能地图，同步更新。
  - 归档阶段按仓库约定写 `docs/session-log/` 并更新索引。

---

## 10. 测试与验收

### 10.1 动手前的真实探测（临时脚本放 `%TEMP%`，不入库）

实现前先用真实 `deepseek-flash` 验证以下四项；任一关键项失败就回来更新本设计再继续：

1. 流式回答接口的 user `content` 支持 `image_url` content block 并正常出 token；
2. 一条 user 消息可传多张 `image_url`（至少 2 张）且两张都生效；
3. 关思考 + `max_tokens=400` 下识图 JSON 稳定可解析；
4. 纯图表（柱状图/折线图/饼图）能读出坐标轴、图例、关键数值/趋势；记录 prompt/completion tokens 与延迟。

> 若多图不被模型/接口接受：保留多图数据结构与校验，但把实现降级为逐图识图后汇总检索词、回答阶段只传首图或文字摘要，并先更新本设计。

### 10.2 自动化测试

按仓库纪律：会产出 DOM 的前端行为一律写成 `tests/test_frontend_render.py` 真渲染用例；`tests/test_frontend.py` 的字符串断言只钉接线；每条新守卫做突变确认。

| 测试文件 | 覆盖 |
| --- | --- |
| `tests/test_vision.py`（重写旧 OCR 用例） | 单图/多图都作为 base64 `image_url` 按序发送；文本块 + 图片块；关思考、temperature=0、`max_tokens=IMAGE_VISION_MAX_TOKENS`；JSON 解析与代码围栏；解析失败回退；空内容/缺字段失败；纯图表不再被 `NONE` 当“没文字”；无 API_KEY 报可读错误；API 异常上抛 |
| `tests/test_image_question.py`（重写旧两段式用例） | 旧 `/api/ask/image/recognize` 已删除；`images[]` 校验（无图/超数量/格式/大小/空字节/读后二次大小）；无知识库文件 400；限流一次配额 + 跨端点共享 + `Retry-After`；会话归属 403；识图失败无文字 502 且无孤儿；识图失败有文字降级成功；检索为空 400 且删新图、不落消息；成功落盘 `{content, images}`，且仅 `content` 为空时带 `derived_question`；SSE `images` 事件（首事件、含全部图片、顺序）；`sources`/`refused` 语义；2 张图后端跑通并都传给识图与回答；`reuse_images` 白名单/归属校验/缺失文件；`truncate_to` + 孤儿图清理；旧 `image` 消息取图/删除对话清图；`/api/chat` 不读取 `image` 字段 |
| `tests/test_llm.py` | 无图路径逐位不变；有图时 `content` 为 text + N 个 image_url blocks；图片版提示词含「仅基于参考背景/不得用自身知识/无答案」；历史清洗只留 `role/content`、不含 `images`/`sources`/`derived_question`；空 `content` 用 `derived_question` 兜底；`LLMStreamError` 行为不变 |
| `tests/test_config.py` | `IMAGE_MAX_COUNT=4`、`IMAGE_VISION_MAX_TOKENS=400` 默认值与 env 覆盖 |
| `tests/test_frontend_render.py`（重写/新增） | 选图不写输入框；空文字+图片可发送；`×` 移除图但保留输入文字；压缩中禁用发送；提交失败恢复图片与文字；多图渲染（`images` 2 张）与旧 `m.image` 兼容；`images` 事件就地替换全部缩略图并回收 blob；编辑重发/重新生成带 `reuse_images` + `truncate_to`；编辑失败恢复消息快照；导出多图；切对话保存/恢复 `draft` 与附件；空 `content` 不画文本节点；删除/丢弃 pending 回收全部 `objectUrl` |
| `tests/test_frontend.py`（重写相关静态接线守卫） | `attachImage` 三个入口接线；`imageInput` 绑定；`dispatchSend` 收口纯图发送与带图编辑；不再引用 `/api/ask/image/recognize`、`S.reading`、`S.editImage`、`showReadingBar`、`question` 事件；`sendMsg` 不含旧图片透传 |
| `tests/test_repo_hygiene.py` / `verify.py` | 全量 `.venv/Scripts/python.exe scripts/verify.py` 退出码 0；`sync_readme --check` 通过 |

### 10.3 真链路人工验收（真实模型 + 隔离 uvicorn）

1. 知识库有相关材料时，上传**题干截图**，不打字直接发送 → 正常回答、带知识库来源，回答不是 OCR 复述；
2. 上传**题干截图**但知识库无相关内容 → 明确「未找到相关内容」/拒答，**不凭模型知识硬答**；
3. 上传**纯图表截图** + 知识库有对应材料 → 能读懂图表（坐标轴/图例/数据/趋势），回答结合图内条件与知识库材料并带来源；不再出现“图片里没读到文字”；
4. 图片 + 文字要求（如「用三点总结」）→ 按用户要求回答，仍以知识库为依据；
5. 多图（后端接口/自动化验证；UI 放开前也可用接口手测）：题目图 + 图表图一起送，图表作为题目的辅助条件，答案仍以知识库材料为准；
6. 无知识库文件时选图/发送被拦截；刷新后缩略图从取图端点加载正常；删对话后图片文件消失；
7. 旧会话里的旧 `image` 消息仍能显示缩略图、取图、编辑重发/重新生成；
8. 带图消息的编辑重发/重新生成复用原图，不重新上传；旧消息被截断后其图片被清理。

### 10.4 突变确认（每条新守卫至少一项）

- 把 `stream_answer` 的 images 入参删掉 / 只传第一张 → 对应守卫变红；
- 把图片版提示词改成允许模型自由作答或删掉「严格基于参考背景」→ 提示词守卫变红；
- 把前端提交从 `/api/ask/image` 改回 `/api/chat` 或去掉 `reuse_images` → 前端守卫变红；
- 把 `×` 逻辑改回清空输入框 → 真渲染守卫变红；
- 删掉检索为空时的新图清理或截断孤儿清理 → 后端用例变红；
- 取图端点只认旧 `image` 不认 `images[]` → 多图/取图用例变红。

---

## 11. 风险与边界说明

- **模型视觉能力是外部依赖**：当前 `deepseek-flash` 已实测可读单图文字，但流式图片回答、多图输入和纯图表读数需先按 §10.1 探测；不过关先回设计。
- **识别成本与延迟**：图片提问每轮最多两次模型调用（识图 + 回答），高于纯文字一次；本轮不新增总开关（功能由用户显式发起），但需记录延迟与 token 供后续优化（例如有完整用户问句时跳过识图调用）——该优化不在本轮。
- **图表压缩清晰度**：沿用现有前端压缩（长边 1600 / JPEG 0.85）；若真链路验收发现小字图表被压糊，优先调整前端压缩参数或对图表保留 PNG，不改后端契约。
- **知识库唯一依据**：提示词只能降低模型自由发挥，最终仍由「检索为空 400 + 模型 `【无答案】` 拒答 + 产物验收」共同兜底；不接受“仅凭图片直接作答”的路径。
- **无状态迁移**：旧单图消息只读兼容；如果之后要把旧状态批量迁移为 `images`，另开任务。

---

## 12. 后续（不属于本轮）

- 放开前端多图选择/多张预览/多图粘贴，并用 `IMAGE_MAX_COUNT` 控制上限；
- 有完整用户问句时跳过轻量识图调用，优化延迟与成本；
- 跨轮图片上下文（显式开关）；
- 图片作为知识库材料入库（与当前“仅作题面/辅助信息”的定位不同，需单独评估）。
