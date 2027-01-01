# 2027-01-01 多图提问：前端放开到一次 4 张（多选/粘贴/拖入 + 逐张移除）

> 规格：`docs/superpowers/specs/2027-01-01-multi-image-question-design.md`（`56617ee`）
> 计划：`docs/superpowers/plans/2027-01-01-multi-image-question.md`（`1f4230a`）
> 分支：`feat/multi-image-question`（从 `main@ff45d92` 切出）→ **PR #11（OPEN，未合并/未发版）**
> 实现：`0188e6d`

## 一、结果

- **范围**：只放开前端 UI。后端、接口、状态结构零改动——`/api/ask/image`、`IMAGE_MAX_COUNT=4`、
  `vision.understand_images`、`llm.stream_answer(images=...)`、`reuse_images` 以及消息/渲染/导出/编辑重发/重新生成
  此前已按 `images[]` 多图建模（v1.5.0 截图识图改造）；`tests/test_frontend_render.py` 的 `SUBMIT_HARNESS` 本就覆盖 2 张提交。
- **前端改动**（`src/templates/index.html`）：
  - `MAX_PENDING_IMAGES = 4`（与后端默认一致；后端仍是最终权威，超限由后端 400 + 现有失败恢复兜底）；
  - 新增 `attachImages(files)` 批处理入口（`attachImage` 委托它）：`imageInput` 加 `multiple`，change / paste / drop 都传全部图片；
  - 只收剩余名额，超出忽略并 toast「一次最多附 4 张图片，已忽略多余的 N 张」；满额直接提示且不压缩；
  - 逐张顺序压缩（长边 1600 / JPEG 0.85 不变）；单张失败 toast 后继续；整批压完前发送键禁用；
  - 批处理按开始时的 cid 落图；对话被删就中止剩余并回收已生成的 objectUrl；
  - 附件条每张缩略图带独立移除 `×`（含 `aria-label`），只删该项并只 revoke 它的 objectUrl；显示 `N/4` 计数；
    删空隐藏附件条并重算发送键；移除原整组清空按钮与 `dropPendingImage`；动态 DOM 走 `createElement`/`textContent`/`addEventListener`；
  - `onDrop`/`onPaste` 改为 `return attachImages(imgs)`（返回 Promise，测试可 await；行为不变）。
- **测试**：`tests/test_frontend.py` 静态接线迁移到多图口径；`tests/test_frontend_render.py` 新增多图录入、超限截取、
  粘贴/拖入全收、逐张移除、压缩中拦截、批量进度、删对话中止、单张失败继续、多图编辑复用、重新生成多图等真渲染用例；
  `SWITCH_HARNESS` / `CONVERSATION_HARNESS` 适配新附件条 DOM，切回恢复多图 + 计数；3 个 harness 改用真实
  `MAX_PENDING_IMAGES` 常量（`_extract_const`）。
- **文档**：README 功能说明、`docs/verification-map.md` 更新；README AUTO 块由 `sync_readme.py --write` 同步。

## 二、过程

1. brainstorming：核实后端/接口/状态/渲染/导出/编辑/重新生成均已支持 `images[]`；用户选定「只放开前端 UI」。
2. 设计确认 → 写规格 → 用户审查通过 → `writing-plans` 写计划 → 用户选「内联执行 executing-plans」。
3. 按计划 9 步：测试先红（**6 failed + 31 errors**，缺 `attachImages`/`removePendingImage` 等）→ 实现 `index.html` →
   定向 `tests/test_frontend.py tests/test_frontend_render.py` **142 passed**。
4. 10 条突变确认全部变红并还原：
   - M1 上限 4→1（静态 + 多图渲染变红；注意批量场景在上限 1 时 harness 会等不到第二次压缩而超时，也是红）
   - M2 超限不截断；M3 去掉忽略提示；M4 移除变成清空；M5 不 revoke；M6 去掉压缩中移除守卫；
   - M7 删空不删 pending；M8 粘贴/拖入只取第一张；M9 压缩顺序倒置；M10 删对话后不中止。
5. 文档同步 → `verify.py` → 提交 `0188e6d` → 推送分支 → PR #11。

## 三、验证

- `.venv/Scripts/python.exe scripts/verify.py` → 三行全 PASS，**1075 passed**（基线 1065，+10），
  node v24.18.0；日志 `D:\temp\dsh-win-bash-303840-a369262f\ragflow-verify\verify-20270101-204812.log`。
- 定向测试：`tests/test_frontend.py tests/test_frontend_render.py` → **142 passed**。
- 未做：真实浏览器手工验收（计划中的可选项）；PR 尚未合并，未在合并结果上重跑全量。

## 四、坑与教训

1. **harness 常量假绿**：`ATTACH_HARNESS` 原先把 `MAX_PENDING_IMAGES` 写死，改 `index.html` 的上限时渲染测试不会变红。
   已加 `_extract_const(source, "MAX_PENDING_IMAGES")` 注入真实声明（ATTACH/SWITCH/CONVERSATION 三个 harness），
   并保留静态断言 `const MAX_PENDING_IMAGES = 4;`。
2. **onDrop/onPaste 不 return Promise**：测试 `await onPaste()` 提前返回，异步批次串到下一场景（表现为 count=1、
   后面场景多出图片）。源码改为 `return attachImages(imgs)` 后确定性恢复。
3. **附件条 DOM 变化**：由「容器直接挂 `<img>`」变成「`.ib-item` 包 `img + button.ib-remove`」，其它 harness 读缩略图要取
   `children[0].children[0].src`；新 `showPendingBar` 依赖 `imageBarCount`，SWITCH/CONVERSATION harness 的 `els` 需补。
4. **删空后发送键**：场景里输入框仍有文字时发送键本就该可用；测试要先把输入框清空，再断言「无文字无图 → 禁用」。
5. **工作树是 CRLF**：用 bytes 做突变替换/还原，避免整文件换行被改写；突变脚本用 `\r\n` 匹配带换行的片段。
6. `removePendingImage`/`showPendingBar` 必须紧邻（`showPendingBar` → `removePendingImage` → `hidePendingBar`），
   静态测试按这个边界切片，否则会切进 `onLeaveConversation` 的 `inp.value` 造成误报。

## 五、待办 / 下一步

- PR #11 待 review/合并；合并后按 AGENTS 在合并结果上重跑 `verify.py`（未发版）。
- 可选：真实浏览器验收（多选 4 张发送、刷新后缩略图与顺序保持、逐张移除、编辑重发）。
- 明确未做：拖拽重排、点击放大预览、编辑时增删图、超过 4 张、后端 `IMAGE_MAX_COUNT` 下发前端（当前前端常量 4 与后端默认一致；部署若把后端上限调小，超限由后端 400 + 失败恢复兜底）。
