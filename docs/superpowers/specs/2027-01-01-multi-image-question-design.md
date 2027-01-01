# 多图提问（前端放开多图）设计（2027-01-01）

> 起点：v1.5.0 的截图识图问答已把后端、接口、消息状态、渲染/导出/编辑/重新生成按 `images[]` 多图建模，但前端 UI 仍限 1 张（`MAX_PENDING_IMAGES = 1`）。本设计**只放开前端多图交互**，不改后端、接口与状态结构。
>
> 关联：`docs/superpowers/specs/2026-12-23-image-vision-qa-design.md`（多图底层建模）；`AGENTS.md` 第 4 节（约束 13 前端动态数据落地、约束 20 阻塞调用走线程池）。

---

## 1. 目标

1. 一次提问可附 1..4 张图片；`🖼️` 多选、粘贴、拖入都能一次加入多张。
2. 待提交附件条逐张展示缩略图，每张有独立移除 `×`，并显示当前数量 `N/4`。
3. 超出上限只收剩余名额并提示；已有 4 张时拒绝再附。
4. 不改变现有图片语义（只作题面/辅助信息、知识库唯一依据、识图失败降级、拒答、来源等），不改变后端行为。
5. 单图、编辑重发、重新生成、切换对话草稿、提交失败恢复在 1..4 张下都正确。

## 2. 非目标（YAGNI）

- 不改 `/api/ask/image`、`reuse_images`、`vision.py`、`llm.py`、`config.py` 与路由数。
- 不新增配置接口、不把 `IMAGE_MAX_COUNT` 下发到前端：前端常量 4 与后端默认一致，后端仍是最终权威；若部署时把后端上限调到更小，超限请求由后端返回 400，界面按现有失败恢复把整组图放回待提交区。
- 不做拖拽重排、单张点击放大预览、编辑时增删图、跨轮携带图片、超过 4 张。
- 不改图片压缩参数（长边 1600 / JPEG 0.85）、文件类型白名单、知识库文件前置校验。

## 3. 现状（已核实）

- 后端：`IMAGE_MAX_COUNT` 默认 4；`/api/ask/image` 接受 `images[]` 1..4 张；`vision.understand_images` 与 `llm.stream_answer(images=...)` 支持多图；SSE `images` 事件按顺序返回全部 `{stored,mime}`；`reuse_images` 支持多张。
- 前端 `src/templates/index.html`：
  - `MAX_PENDING_IMAGES = 1`；`S.pending[cid] = { images: [{blob, objectUrl}], draft }` 已是数组。
  - `imageInput` 无 `multiple`，change 只取 `files[0]`；`onDrop` / `onPaste` 只取 `imgs[0]` 并提示「多余的已忽略」。
  - `attachImage(file)` 是单张入口，压缩完成后 push 到 `rec.images`。
  - 附件条 `showPendingBar` 把每张图直接渲染为 `<img>`，所有图共用一个 `discardImageBtn` `×`，删除即整组清空。
  - 消息渲染/导出/编辑/重新生成已按 `images[]` 数组处理。

## 4. 已定口径

| # | 问题 | 决定 |
| --- | --- | --- |
| 1 | 上限 | 前端 `MAX_PENDING_IMAGES = 4`，等于后端默认 `IMAGE_MAX_COUNT`；后端仍最终校验 |
| 2 | 超限行为 | 只收前 `remaining` 张，忽略多余并提示「一次最多附 4 张图片，已忽略多余的 N 张」；`remaining = 0` 时提示「一次最多附 4 张图片」且不压缩 |
| 3 | 顺序 | 保持选择/粘贴/拖入顺序；逐张顺序压缩 |
| 4 | 压缩失败 | 单张失败 toast 该图错误，继续压缩后面的；已成功的保留 |
| 5 | 处理中 | `S.compressing` 置位期间发送禁用；再次附图提示「图片处理中，请稍候」；逐张移除被拦并提示 |
| 6 | 附件条 | 每张缩略图带独立 `×`（`title` / `aria-label`）；显示计数「N/4」；去掉原整组清空 `×` |
| 7 | 移除 | 只 splice 该张并 revoke 其 objectUrl；删空后隐藏附件条并 `updateSend()`；绝不动输入框文字 |
| 8 | 对话归属 | 图片落入批处理开始时捕获的 cid；切走后仍进原对话 pending，不显示到当前对话；对话被删则中止剩余压缩并回收已生成 blob 的 objectUrl |
| 9 | 失败恢复 | 提交失败/中断沿用 `restorePendingAfterFailure(cid, rec, text)`，整组图片与文字原样恢复 |

## 5. 交互与实现形状

### 5.1 入口

- `imageInput` 增加 `multiple`。
- 新增批处理入口 `attachImages(files)`：
  1. `S.isStreaming` 直接返回；`S.compressing` 时提示「图片处理中，请稍候」并返回；过滤出 `isImageFile` 的文件。
  2. 捕获 `cid = S.activeCid`，检查对话存在且已有知识库文件（否则提示「请先上传文件」）。
  3. 计算 `remaining = MAX_PENDING_IMAGES - pendingImageCount(cid)`：为 0 时提示上限并返回；文件数超过 `remaining` 时提示忽略张数，只取前 `remaining` 张。
  4. `cancelEditMsg(true)`；把 `S.compressing` 置为 `{cid}`、`updateSend()`；顺序对每张调用现有 `compressImage`；每张成功后 push 到 `S.pending[cid].images`（仅当该对话仍存在），仅当 `S.activeCid === cid` 时 `showPendingBar(cid)` 并聚焦输入框；单张压缩失败 toast 后继续。
  5. 批处理结束（含对话被删/全部失败）在 `finally` 中清除 `S.compressing`（仅当仍等于本批次的 `{cid}`）并 `updateSend()`；对话被删时回收已生成 blob 的 objectUrl。
- `attachImage(file)` 改为委托 `attachImages([file])`，不保留第二套压缩/守卫逻辑。
- `imageInput` change、`onPaste`、`onDrop` 都改为把**全部**图片文件交给 `attachImages`，删掉单张截断与「当前一次只能附一张图片」文案。图 + 其他文件混在一起的拆分入库逻辑保持不变。

### 5.2 附件条

- `showPendingBar(cid)`：清空容器，用 `document.createElement` 构建每一项，动态文本走 `textContent` / `title` / `aria-label`，点击走 `addEventListener`，不拼 `innerHTML`。每项含缩略图与移除按钮（「移除第 N 张图片」），点击调用 `removePendingImage(cid, index)`；旁边显示计数 `N/4`。
- `removePendingImage(cid, idx)`：若 `S.compressing` 则提示「图片处理中，请稍候」并返回；校验 `rec.images[idx]` 存在后 splice 并 revoke 该项 objectUrl；若 `S.activeCid === cid` 则按新数组重绘附件条（序号与计数重算，空则隐藏）并 `updateSend()`。
- 删除 `discardImageBtn` 元素及其事件绑定；`discardPending(cid)` 保留，用于切对话/删对话/整组清理。
- `hidePendingBar`、`onLeaveConversation` / `onEnterConversation`、`restorePendingAfterFailure` 逻辑不变。

### 5.3 提交与恢复（不改）

- `submitPendingImages` 已按 `rec.images.forEach(im => form.append('images', im.blob, 'shot.jpg'))` 顺序发送全部；`images` 事件按 `localImages.length` 校验数量并逐个替换 URL；这些逻辑保持不变，只扩测试。

## 6. 测试与验证

- 真渲染用例（`tests/test_frontend_render.py`，Node `vm` + DOM 替身）：
  1. 多选 2 张：2 个缩略图、计数「2/4」、发送键可用；提交 FormData 按顺序含 2 个 `images`。
  2. 粘贴 2 张 / 拖入 2 张：同样全部进入 pending。
  3. 超限：已有 3 张再附 2 张 → 只加 1 张且提示忽略 1 张；一次附 5 张 → 只收 4 张并提示；已满 4 张再附 → 提示且不调用压缩。
  4. 逐张移除：只删目标、只 revoke 其 objectUrl、计数更新；删空隐藏附件条，无文字时发送禁用；输入框文字保留。
  5. 压缩中：发送禁用、移除与再次附图被拦并提示；对话删除后结果不落盘、objectUrl 被回收。
  6. 切换对话：各对话 pending 多图互不串，切回后缩略图与计数恢复。
  7. 提交失败/中断：整组多图与文字恢复。
  8. 编辑重发 / 重新生成多图消息：`reuse_images` 带全部图（现有单图用例扩成 2 张）。
- 每条守卫按 AGENTS 做突变确认（改坏对应实现 → 测试变红）。
- 全量 `scripts/verify.py`；README 功能说明「前端本轮暂限 1 张」改为多图上限 4；`python scripts/sync_readme.py --write` 后 `--check` 通过。
- 可选人工验收：真实服务下选 4 张图 + 文字发送、刷新后缩略图与顺序保持、编辑重发。

## 7. 交付与分支

- 分支 `feat/multi-image-question`（从 `main@ff45d92` 切出）；规格、计划、实现同分支。
- 预计改动：`src/templates/index.html`、`tests/test_frontend_render.py`、`README.md`、`docs/verification-map.md`（补多图提问的验证条目）、本规格与计划。
