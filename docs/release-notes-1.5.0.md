# v1.5.0 — 截图识图问答改造：多模态图片作题面/辅助材料，知识库唯一依据

> **破坏性接口版本**：截图提问从「OCR 读成问句填进输入框」升级为真正的多模态问答。
> 删除 `POST /api/ask/image/recognize`；`POST /api/ask/image` 改收 `images[] + 可选 text + reuse_images/truncate_to`；
> `/api/chat` 不再读取/透传 `image`。升级需 **Ctrl+F5 刷新前端 + 重建 Docker 镜像**；回退：退到 `v1.4.1`。

## 亮点

### 图片不再是「OCR 输入法」，而是题面与辅助材料

- 点 `🖼️` 或粘贴/拖入截图后只挂缩略图，**不再往输入框写任何识别文字**；可直接发图，也可附图提问或提要求。
- 图片只作为题面、条件、图表、表格、示意图等辅助信息；最终回答仍**必须严格基于知识库【参考背景】**，
  绝不能用模型自身知识补答；检索未命中仍 400「未找到相关内容」，材料不足仍走 `【无答案】` 拒答。
- 纯图表也能读：不再有「图片里没读到文字」的 400。识图阶段读图产出 `{question, search_query}`，再复用现有
  拆问/HyDE/范围过滤/覆盖取样/可答性链路检索，最后把本轮全部图片 + 知识库材料一起交给模型流式回答。

### 图片交互与状态

- `×` 只丢弃待提交图片，**不清空用户正在输入的文字**；切对话保存/恢复 `pending.draft`；
  提交失败/网络异常/响应头前中断会把同一批图片与用户文字还给用户（不提前回收 blob，不留空 AI 行）。
- 发送键与 Enter 收口：有文字/待提交图/编辑图即可发送；压缩中禁用；流式中保持停止键语义。
- 编辑重发与重新生成带图消息走 `reuse_images + truncate_to`，**不重新上传文件**，原图留在气泡里；
  截断旧消息后清理不再被引用的孤儿图，被复用的图保留。
- 刷新后原图仍从会话取图端点加载；删除对话会清空该对话上传目录；旧数据中的单字段 `image` 只读兼容
  （显示、取图、导出、编辑重发、重新生成）。

### 多图底层就绪，本轮 UI 暂限 1 张

- 配置新增 `IMAGE_MAX_COUNT`（默认 4）：后端 `/api/ask/image` 接受 1..4 张（新上传 + 复用），
  消息结构、SSE `images` 事件、取图/清理、前端 pending/渲染/导出都按数组建模；前端本轮 `MAX_PENDING_IMAGES=1`。
- 本轮不跨轮继承图片：每轮只把当前轮图片发给模型；追问旧图需重新附上。

### 模型要求与显式关思考

- 图片问答要求所配置的模型**支持图像输入**。任务 0 真实探测发现原先的 `qwen-flash` 会接受 `image_url` 但静默丢弃图片；
  本次真实验收使用阿里云百炼兼容端点 + `deepseek-v4.1-flash`（原生视觉，多图/纯图表/关思考 JSON 识图均通过）。
- `IMAGE_VISION_MODEL` 为空时沿用 `MODEL_NAME`；识图与最终带图回答共用 `MODEL_NAME`，因此 `MODEL_NAME` 也必须具备视觉能力。
- `vision.understand_images` 与 `llm.stream_answer` 的模型调用都显式传
  `extra_body={"thinking": {"type": "disabled"}}`（`deepseek-v4.1-flash` 默认开思考，关思考后输出预算稳定）。
- 配置默认值：`IMAGE_MAX_MB=10`、`IMAGE_MAX_COUNT=4`、`IMAGE_VISION_MAX_TOKENS=400`、`IMAGE_VISION_MODEL=""`。
  旧 `IMAGE_VISION_MAX_TOKENS=200` 只够写一条短问句，已调到 400 容纳 JSON。

## 接口与变更

| 位置 | 变化 |
| --- | --- |
| `POST /api/ask/image/recognize` | **删除**（路由总数 18 → 17） |
| `POST /api/ask/image` | multipart：重复 `images` 文件 + 可选 `text`（可空）+ `session_id` + `conv_id` + 可选 `truncate_to` / `reuse_images`；不再收 `question`；一次请求计 1 次共享限流配额 |
| SSE | 图片轮次流最前新增 `{"type":"images","images":[{stored,mime},...]}`；删除旧 `question` 事件；`sources`/`coverage`/`refused`/`token`/`done` 语义不变 |
| 消息结构 | 新图片用户消息写 `{role:"user", content, images:[{stored,mime}], derived_question?}`；`derived_question` 仅正文为空时保存；旧 `image` 单字段只读兼容 |
| `/api/chat` | 保持纯文字链路不变；**不再读取/透传 `image`**，不再产生图片事件 |
| 前端 | `#imageBar` 改为缩略图列表 + `×`；删除识别确认条与 `S.reading`/`recognizeImage`/`S.editImage`；新增 `S.pending[cid]={images,draft}`、`S.compressing`、`S.editImages`、`messageImages`/`buildMessageImages`/`attachImage`/`submitPendingImages`/`submitReuseImages` |
| 文档/脚本 | `.env.example`、`scripts/sync_readme.py`、README、`docs/verification-map.md` 同步；AGENTS 路由数 18 → 17（7,982/8,000 字符） |

## 验证

- 合并结果 `main@26999cc`（PR #6）：`.venv/Scripts/python.exe scripts/verify.py` → 退出码 0，三行全 PASS，
  **1017 passed**（环境自检 node v24.18.0 / README 同步 rc=0 / pytest 1017 passed；仅 1 条既有 chromadb DeprecationWarning）。
- 测试条数 1047 → 1017：旧识别确认态/OCR 相关测试随接口契约重写（如 `test_image_question.py` 53 → 30，
  `test_vision.py` 21 → 12），并新增多图/图片版生成/前端真渲染守卫；最终审查修复波再 +3。
- 真实链路验收（真实 `deepseek-v4.1-flash` + 隔离 uvicorn `127.0.0.1:8099` + 真实 Chromium/CDP，临时目录隔离）**9/9 PASS**：
  题干截图不发字直接问、知识库未命中拒答且恢复待提交图文、纯图表读数并引用知识库、图片+文字三点总结、
  无知识库文件拦截、编辑重发/重新生成复用原图、删除对话清图片目录、旧 `image` 兼容、后端一次两图。
- 子代理驱动逐任务审查 + 最终整分支审查；最终 3 条 Important（复用图读盘未走线程池、committed 流错误半截状态不一致、
  纯文字模板假绿守卫）经修复波 `7f3baaa` 修复并定向复审确认全部解决。
- PR #6 CI `test` pass 3m14s；main push CI success。

## 升级注意

1. `git pull && python scripts/update_deploy.py`（Docker 用户重建镜像），浏览器 **Ctrl+F5** 刷新前端。
2. **模型**：确认 `.env` 的 `MODEL_NAME`（及可选 `IMAGE_VISION_MODEL`）指向支持图片输入且能关闭思考的视觉模型；
   本次验证组合为阿里云百炼兼容端点 + `deepseek-v4.1-flash`。若仍用 `qwen-flash` 等纯文本模型，图片会被忽略或行为不可预期。
3. **旧数据兼容**：旧状态里的 `image` 单字段可继续显示、取图、编辑复用；新消息只写 `images[]`，不做批量迁移。
4. **回退提示**：新版本写入的 `images[]` 消息不被 v1.4.1 前端/后端识别；若需回退到 `v1.4.1`，建议先备份数据卷，
   并注意新图片消息可能无法在旧版显示。

## 已知限制与延后项

- 不跨轮继承图片；本轮 UI 仍只允许附 1 张（后端/状态/渲染已按多图数组就绪）。
- 识图/检索不做跨语言翻译：实测英文题干图对中文知识库可能产英文检索词而未命中（返回 400 并恢复待提交图文）；
  中文题干/中文库正常，属于后续可选增强。
- 不把图片作为知识库材料入库、不做本地 OCR / 截图裁剪 / 视频。
- 最终审查留档的 Minor（不阻塞合并）：纯文字 `sendMsg` 流错误展示与图片路径统一、committed 后 `images` 事件异常时的 blob 回收、
  `reuse_images="[]"`/`truncate_to` 校验顺序前移、`understand_images` 返回非 dict 防御、SSE 解析去重、
  `decompose.history_digest` 兼容 `derived_question`、若干测试补缺等，详见 `docs/session-log/2026-12-23-image-vision-qa.md` §五。
- 真实链路未覆盖：Basic 认证弹窗、Docker 容器内真链路、真实 20/60s 限流配额面。
