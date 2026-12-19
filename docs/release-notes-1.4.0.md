# v1.4.0 — 截图提问两段式：识别 → 可编辑确认 → 点 ↑ 提交

> 一次**新功能 + 接口契约变更**发布：v1.3.0 的「选图即提问」拆成「先识别、用户检查/编辑、
> 再提交」两段，并附带一键验证脚本与两轮独立复审后的稳定化修复。
> **有接口契约变更**（见「升级注意」），回退：退到 v1.3.0。

## 亮点

### 先看清模型把图读成了什么，再决定要不要问

```
选图 / 粘贴 / 拖入
   └─ POST /api/ask/image/recognize   （只读图、不落盘、不提问）
        └─ 返回 {"question": "..."}  → 填入输入框 + 待定条（本地预览缩略图）
             └─ 用户检查 / 补充 / 修改文字
                  └─ 点 ↑ 或按 Enter
                       └─ POST /api/ask/image  （收必填 question，落盘 + 检索 + SSE 回答）
```

- **孤儿文件从结构上消失**：`recognize` 没有写盘代码路径；图片只在提交那一刻落盘，提交失败/响应头前中断时删图并保留待定状态。
- **提交端点不再读图**：`ask_image` 删掉 `question_from_image` 调用，问句来自用户在确认态里提交的 `question`。
- **识别中看得见**：待定条立刻显示本地预览 +「正在识别图片…」、`×` 禁用、↑ 禁用且保持 `↑`（不进入 `■` 停止）；重复选图 toast「正在识别图片，请稍候」且不发第二个请求；Enter / 编辑重发 / 重新生成 / 快捷提问都不会在识别中抢跑。
- **失败保留待定状态**：`restorePendingAfterFailure(cid, rec, text)` 统一处理 HTTP 错误、网络异常、响应头前中断——把**用户改过的文字**写回 pending，不回收 blob，不留空 AI 行、不产生重复气泡；已删对话只回收 blob、不重建 pending；已 committed 后流中断不恢复 pending（避免重试重复提问）。
- **切对话与互斥收口**：`activateConversation(id)` 统一 `switchConv` / `createNewConv` / `confirmDelete` / `uploadFiles` 的待定状态交接；删对话必回收 blob；编辑历史/重新生成与待定图互斥。

### 后端与验证基建

- 新增 `POST /api/ask/image/recognize`（公共 `_image_upload_guard`：限流 → 格式 → 大小 → 归属 → 对话 → 知识库 → 读字节；读不到字 400、读图异常 502；全程不落盘）。
- 改造 `POST /api/ask/image`：表单字段 `question` 必填（`text` 移除），成功返回与 `/api/chat` 同格式 SSE，`question` 事件带 `{stored, mime}` 供前端就地替换缩略图地址。
- `_answer_question` 增加落盘前 `await request.is_disconnected()` 检查（断连返回 499 且不落盘；`/api/chat` 与 `/api/ask/image` 同口径，请求/响应契约不变）；`ask_image` 借此在断连时删掉刚落盘的图。
- 限流：两个图片端点各计 1 次配额，与打字提问共用同一把 `_chat_limiter`（`CHAT_RATE_LIMIT=20 / 60s` 实际变成 10 次图片提问/60s，属已确认接受的副作用）。
- 新增 `scripts/verify.py` 一键验证：环境自检（venv 依赖 + node）→ `sync_readme.py --check` → 全量 pytest → 证据日志写 `%TEMP%/ragflow-verify`；配套 `docs/verification-map.md` 与 `docs/verification-checklist-2026-12-18-image-confirm.md`。

## 验证

- **测试**：`pytest` **963 → 1040 passed**（`test_image_question.py` 48、`test_frontend.py` 73、`test_frontend_render.py` 62、`test_verify_script.py` 11 + 既有用例）。
- **合并结果上实跑**：`python scripts/verify.py` → 退出码 0，三行全 PASS（环境自检 node v24.18.0 / README 同步 / **1040 passed**）；`sync_readme.py --check` 退出码 0；`tests/test_repo_hygiene.py` 28 passed。
- **突变确认**：逐任务 5/4/9/8+4/5，最终整分支审查 19/19，代码审查修复 22/22，定向复审修复 2/2——逐条改坏→守卫变红→改回。
- **独立审查**：逐任务审查 + 最终整分支审查 + `/code-review-and-quality`（R1–R5 全修）+ 两轮独立定向复审（最后一轮结论 **Approve**）。
- **浏览器冒烟**（真实 Chromium/CDP + 本地隔离服务 + 真实 DeepSeek 读图/问答 API）：选图后仅 `POST /api/ask/image/recognize` 200、无气泡；识别中待定条可见/× 禁用/↑ 禁用非 ■/Enter 不提交/重复选图 toast；确认态改字→切走→切回恢复；真实点击 ↑ → `POST /api/ask/image` 200 SSE、带缩略图用户气泡与来源回答；F5 后取图 200 且 `naturalWidth=1000`；`×` 后纯文字仅 `POST /api/chat`；空白图 400 且输入框原文字保留。
- **CI**：PR #4（`feat/image-confirm` → `main`，merge commit `1cfef49`）的 GitHub Actions `test`（ubuntu-latest，`pytest` + `sync_readme --check`）pass 2m45s。

## 接口与变更

| 接口 | 变化 |
| --- | --- |
| `POST /api/ask/image/recognize` | **新增**。multipart：`image` 必填 / `text`（可选 hint）/ `session_id` / `conv_id`；返回 `200 {"question": "..."}`；读不到字 400、读图异常 502；不落盘、不提问 |
| `POST /api/ask/image` | **契约变更**：新增必填 `question`，移除 `text`；不再读图；成功仍返回与 `/api/chat` 同格式 SSE（首事件 `question` 带 `{stored, mime}`） |
| `POST /api/chat` | 请求/响应契约不变；仅透传 `request`，检索期间断连不落盘并返回 499 |
| 路由数 | 17 → 18（`AGENTS.md` 同步） |

无新增配置项；`IMAGE_MAX_MB` / `IMAGE_VISION_MAX_TOKENS` / `IMAGE_VISION_MODEL` 等沿用 v1.3.0。

## 升级注意

1. `git pull && python scripts/update_deploy.py`（Docker 用户会重建镜像）；
2. **浏览器 Ctrl+F5 硬刷新**（前端有改动）；
3. **直接调用 `POST /api/ask/image` 的外部客户端需要适配**：该端点现在要求表单字段 `question`（`text` 已移除）。要保留「图片转问句」能力请先调 `POST /api/ask/image/recognize` 拿到 `question` 再提交；网页前端已在新版本内一起更新。旧版页面在升级窗口内会收到 400「缺少 question」，刷新页面即恢复；
4. 回退：退到 `v1.3.0` 标签/旧镜像即可（数据格式无 schema 迁移；`pending` 只在内存）。

## 已知限制与延后项

- **一次只收一张图**（多图会让「哪张是关键」变成新问题）；`pending` 只在内存、刷新即丢；识别中无 AbortController。
- 已知边界（沿用 v1.3.0）：纯图表/公式密集截图读不出字（400）；切回有 pending 的对话会覆盖当前草稿（按对话存草稿是另一件事）。
- 真实截图批次未做：v1.3.0 遗留的 10–15 张真实截图实测仍缺（本次浏览器冒烟用 1 张合成截图 + 1 张空白图）。
- 浏览器冒烟未覆盖：Basic 认证弹窗（回环冒烟实例 `AUTH_TOKEN` 置空）、Docker 部署、真实 `20/60s` 配额面。
- 延后 Minor：`sendMsg` 与 `submitWithImage` 约 45 行 SSE 解析重复（后续抽 `consumeSSE`）；`committed` 后、`question` 事件前中止的极短窗口 blob 回收；429 文案未说明图片提问占 2 次配额；502 回显上游异常文本（v1.3.0 既有）；部分静态守卫锚点偏宽 / 若干未使用 `monkeypatch` 形参。
