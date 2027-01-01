# 🚀 RAGFlow — 多格式知识库问答系统

[![CI](https://github.com/HluckyRing/RAGFlow/actions/workflows/ci.yml/badge.svg)](https://github.com/HluckyRing/RAGFlow/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)

**本地优先（local-first）的知识库问答**：把 PDF / Word / Excel / PPT / CSV / Markdown 放进自己的机器，用自然语言提问，得到带**可核验来源**的流式回答。检索侧集成了 HyDE、双路融合、问句拆解、每问分路检索与范围词文件过滤；**所有默认值都由实测决定**，不是拍脑袋的。

> **Local-first RAG Q&A over your own documents.** Multi-format ingestion, verifiable citations on
> every answer, SSE streaming. FastAPI + ChromaDB + bge-small-zh embeddings, dependency-free vanilla
> HTML/CSS/JS frontend, fully self-hostable and offline-friendly; the LLM endpoint is
> OpenAI-compatible. Compound questions keep **81.1%** of sub-questions in context vs **45.9%** for
> single-query retrieval at the same context budget.

**为什么不是又一个 RAG demo**：同名项目很多（比如 `infiniflow/ragflow`）。这里的差异是**每个默认值都有可复现的实测依据**：[`docs/retrieval-baseline-2026-10-06.md`](docs/retrieval-baseline-2026-10-06.md) 有 <!-- AUTO:docs-lines -->2953<!-- /AUTO:docs-lines --> 行逐条记录，`tests/` 有 <!-- AUTO:test-count -->1075<!-- /AUTO:test-count --> 条测试，`docs/session-log/` 连「哪些想法被证伪了」都留着（比如「把 `TOP_K` 调大」实测 +0.0pp，直接否掉）。

## 🚀 快速开始

**1. 配置**：在项目根目录建 `.env`（不入库）。必填三项，其余全有默认值；完整清单与每个默认值的理由见 [`.env.example`](.env.example)（权威版本）。

```
API_KEY="sk-你的密钥"
BASE_URL="https://api.deepseek.com"
MODEL_NAME="deepseek-flash"
```

最常调的开关：`DECOMPOSE_ENABLED` / `SCOPE_FILTER` / `COVERAGE_INTRA_FILE` / `FUSION_ENABLED`（默认都开）、`RERANK_ENABLED`（默认关，CPU 3.9 s/问）、`YIKA_HYBRID_ENABLED`（忆卡混合检索，默认关）、`HOST` + `AUTH_TOKEN`（对外监听必填，见「安全与边界」一节）。

**2. 安装并启动**：

```bash
git clone https://github.com/HluckyRing/RAGFlow
cd RAGFlow
pip install -r requirements.txt
python server.py
```

打开 `http://localhost:8080`。几个要点：

- **别用 `python src/server.py`**：`sys.path[0]` 会变成 `src/`，`import src.xxx` 报 `ModuleNotFoundError`；要在 `src/` 里跑入口请用 `python -m src.server`。
- **换端口**：`.env` 写 `PORT=9090` 后重启（端口只在启动时读一次；先确认旧进程已退出：`netstat -ano | findstr 8080`）。
- **默认只监听 `127.0.0.1`**，同网段其他机器访问不到；对外提供见「安全与边界」一节。
- 缺 `API_KEY` 时服务照常启动，只降级并给中文提示；向量检索不可用时自动切关键词匹配（中文 2/3-gram 打分），且降级时不再浪费一次 HyDE 调用。

## ✨ 能干什么

- 🧩 **复合问题拆开查**（默认开）：一句话问了几件事，自动拆成子问题各自检索再合并——同一份 5 块上下文下，命中的子问题 **45.9% → 81.1%**；带省略指代的追问（"那这个规定还有效吗？"）会先补全主语。
- 🎯 **问到哪一章就只查哪一章**（`SCOPE_FILTER`，默认开）：问题点名章号（"结合第2章课件，…"）且唯一匹配到一份文件时，检索只在这份文件里找，并把"结合第2章课件"这类范围短语从检索问句里去掉——同一条提问从"只捞到 1 块、老实拒答"变成命中第 2 章 p91 并答对（要点命中 **11/14 → 13/14**，无关题误召回不变，多花 11 ms）。没点名章号时行为不变；过滤后一个都搜不到会自动退回全库。
- 📚 **整理整章不漏内容 + 覆盖说明**（默认开）：问"帮我整理第 N 章"时把那份文件整份枚举再按节均匀取样，要点覆盖 PPT **29/30（97%）**、机器学习 PDF **14/15（93%）**；摘不全时明说"本次只摘录了 43/110 段"并点名哪些页没读到（如"8.1 文件和文件系统、8.1.4 文件操作… 等 16 个"，按真实页标题算，不猜小节编号）——模型和用户看到的是同一本账。
- 🙅 **会明确拒答，不硬编**：资料答不了时前端显示「⚠️ 知识库里没有能回答这个问题的内容（已检索 N 个文件）」，**拒答不挂来源**；只答得了一部分时正常作答并单独点明缺口。
- 🔍 **HyDE + 双路融合**（默认开）：先让 AI 写一段"假设性答案"再去向量库匹配，并与原始问题的结果双路合并、取交集压误召回——复杂问题的命中率明显更高。
- 📄 **多格式 + 多文件**：PDF / Word / Excel / PPT / CSV / TXT / Markdown 自动抽文本（见「支持格式」一节）；可一次选或拖多个文件（一次请求、只重建一次索引），也能单独移除某个文件并自动重建索引。
- 🖼️ **截图识图提问**：点 `🖼️` 或把截图粘/拖进输入框只挂缩略图，**不往输入框写识别文字**；可直接发图，也可附图提问或提要求。一次提问最多可附 4 张图（可多选/粘贴/拖入），附件条可逐张移除并显示计数。模型会先识图理解题目与图表（纯图表也能读），再严格依据知识库材料回答并标来源；知识库未命中仍拒答，不用模型自身知识补答。图片存进会话，刷新后仍可看原图；底层多图契约见 [`docs/superpowers/specs/2026-12-23-image-vision-qa-design.md`](docs/superpowers/specs/2026-12-23-image-vision-qa-design.md)。
- 👁 **原文件预览**：上传原件会持久化，右侧抽屉默认看原件、可切到抽取文本；PDF 用浏览器原生渲染，Markdown 用内置渲染器，DOCX / XLSX / PPTX 用本地内置渲染库（docx-preview / SheetJS / @aiden0z-pptx-renderer），渲染失败回退下载原件；全程可离线。
- 💬 **多轮对话 + 持久化 + 会话隔离**：短问题里的指代词（"它""这个"）自动接上上一轮；对话和文件自动保存，重启不丢；每个浏览器会话独立存储，互不可见。
- 🎛 **交互与主题**：深色模式（跟随系统，手动切换后记住）、移动端抽屉侧边栏、消息级操作（重新生成 / 编辑重发 / 停止生成 / 复制）、对话搜索（Ctrl/Cmd+K）、导出 Markdown、表格/列表/代码块渲染与消息时间戳。
- ✅ **测试覆盖**：`pytest tests -v` 覆盖状态隔离、并发保存、旧数据迁移、指代消解、关键词降级、多编码导入、路径锚定、多文件上传/单文件删除、历史截断、拆问与分路检索、拒答契约，以及前端注入/主题/交互守卫；CI 在 push/PR 上自动跑。

## 📊 实测数据（默认值都是量出来的）

逐条表格与测量方法在 [`docs/retrieval-baseline-2026-10-06.md`](docs/retrieval-baseline-2026-10-06.md)：

| 测的问题 | 结论 | 怎么测的 |
| --- | --- | --- |
| 一句问了几件事，该怎么查 | **每个子问题分开查**：同一份 5 块上下文下命中 **45.9% → 81.1%**；分开查只用 2 块就赢整句用 5 块 | 真实语料 35 条样本 / 37 个可用子问题，2/3/5/10 块预算扫描 |
| 把 `TOP_K` 调大是不是就行 | **不是**：取 5 块与取 10 块覆盖率一样（**+0.0pp**） | 没命中的子问题，其目标片段名次是双峰的（第 1 附近或 20 名开外，6–10 名一条都没有） |
| 拆问值不值那一次模型调用 | **值**：端到端只差 0–2.7pp，首字延迟反而降 **0.55 s**（省掉的 HyDE 比拆问贵） | 判据先写死，开/关两个服务交替发 52 次请求配对比较 |
| 多轮追问的主语怎么补 | 拆出的**每条子问再过一遍指代消解**：省略式那一半 12.5% → **75.0%** | 四组对照（含「不消解」控制组） |
| 问题里带「第2章课件」会不会更准 | **不会，反而更差**：这 5 个字把答案页从第 8 名挤到第 16 名（距离 0.40 ≪ 阈值 0.55，不是阈值的问题）→ 改成「章号当文件过滤器」后要点命中 **11/14 → 13/14**、整条答对 **10/12 → 11/12**，逐条无回归 | 12 条带范围词提问 / 257 块语料 / 真 HyDE |
| 「整理第 N 章」怎么不漏章尾 | **整章枚举 + 按字符预算定块数**：PPT **29/30（97%）**、机器学习 PDF **14/15（93%）**；整章答全 0/6→5/6、0/3→2/3 | 6 条「整理第N章」gold / 30 个要点，真 HyDE |
| HyDE 该不该开 | 开，但**误召回会涨**（远域 11/15），靠 `intersect` 过滤压回 2/15 | 23 条无关题样本 |
| 要不要再单独判一次「能不能答」 | **多余**：每条固定 **+0.78 s**，而生成那次调用自己就会拒答（域内无关题 8/8、远域 2/2 正确拒答，正常题 0/36 误拒） | 59 条语料对照，零额外调用 |
| 重排模型（reranker）为什么默认关 | CPU **3.9 s/问**，没过「中位 ≤1.5 s」这条线 | 实测 |
| 并发扛得住吗 | embedding 是**排队不是并行**（8 并发只 ×1.3 吞吐），但它不是瓶颈；20 并发请求零错误 | 进程内基准 + 真实 uvicorn 压测 |

`pytest tests -q` → **<!-- AUTO:test-count -->1075<!-- /AUTO:test-count --> passed**（耗时随机器与语料而定，不是硬指标）。

## 🔐 安全与边界

- **默认只监听 `127.0.0.1`。** 需要局域网 / 容器访问时在 `.env` 里加 `HOST="0.0.0.0"`，**并且必须配 `AUTH_TOKEN`**——否则服务**拒绝启动**（退出码 2，故意的 fail-closed，不是 bug）。
- **配了 `AUTH_TOKEN` 后，每个请求都要带 HTTP Basic 凭证**：用户名随便填、密码就是 `AUTH_TOKEN`。浏览器第一次访问会弹一次框，之后同源请求（含 SSE 与图片预览）自动带凭证，前端无需配置。无凭证 401；写操作跨站（`Origin` 与 Host 不一致）403。
- **限流**：`/api/chat` 按客户端 IP 计数，默认 20 次 / 60 s，超限 429 + `Retry-After`。
- **会话归属**：`/api/session` 下发一个 `HttpOnly` cookie（值 `sid.token`），服务端状态里只存 `sha256(token)`；之后所有接口都要求 cookie 与 `session_id` 对得上，**光有 sid 读不到任何东西**（403）。
- **边界**：这还**不是身份体系**——`AUTH_TOKEN` 是一把共享钥匙（谁拿到都是同一个「用户」），没有账号、没有权限分离、没有审计；`session_id` 由客户端生成。旧会话会在浏览器首次访问时被「绑定」（一次性迁移），泄漏过的旧 sid 仍有被抢先绑定的窗口——想彻底干净就删掉旧状态文件重开（或设 `SESSION_BIND_LEGACY=0`）。
- **对外必须套 HTTPS**：Basic 凭证是 base64 明文传输，别用裸 HTTP 把 token 发出去（反代或隧道）。
- **入口防护**：单次上传默认上限 20 MB（按整批总字节数判断，超限在入口直接拒绝、不进解析）；大模型调用默认 60 秒超时（`MAX_UPLOAD_MB` / `LLM_TIMEOUT`）。
- **部署形态**：缓存与锁都在进程内，只支持单 worker 部署。

## 🐳 Docker 部署

`Dockerfile` + `docker-compose.yml` 随仓库提供。镜像里**已经烤进了向量模型**（`bge-small-zh-v1.5`，93 MB），**运行时不需要联网下载模型**。

```bash
# 1) 配 .env：至少 API_KEY，再加一个够长的随机令牌（容器必然对外监听，没有它启动不了）
python -c "import secrets; print(secrets.token_hex(16))"   # 生成一个

# 2) 起服务（首次构建约 5–10 分钟，主要耗时在装 torch / chromadb）
docker compose up -d --build

# 3) 打开 http://127.0.0.1:8080 —— 浏览器弹 Basic 认证框：用户名随便填、密码填 AUTH_TOKEN
docker compose logs -f          # 看日志
docker compose down             # 停掉（数据在 volume 里，不会丢）
```

三个必须知道的点：

| 事项 | 说明 |
|---|---|
| **`AUTH_TOKEN` 是硬要求** | 容器内必须 `HOST=0.0.0.0` 才能被端口映射接住，而绑非回环 + 无 token 会**拒绝启动**（退出码非 0） |
| **数据在 volume 里** | `state/`（会话）、`uploads/`（原件）、`chroma_db/`（向量库）都映射到 `/data`，compose 用命名卷 `ragflow-data`。**只删容器不删卷 = 数据还在**；`docker compose down -v` 才会一起删 |
| **重排模型没烤进镜像** | `RERANK_ENABLED` 默认 0，重排模型（`bge-reranker-base`，1.1 GB）不占镜像体积。要在容器里开重排，得让容器能访问 HF（或自己把模型挂进 `/opt/models`） |

**换端口**：在 `.env` 里写 `HOST_PORT=9090`（不写默认 8080），再 `docker compose up -d`（不需要 `--build`），访问 `http://127.0.0.1:9090`。别去改 compose 里的 `environment.PORT`（那是**容器内**端口，健康检查与 `scripts/update_deploy.py` 都按 8080 走）；`.env` 里的 `PORT` 对 Docker 不生效（会被 compose 的 `PORT: 8080` 覆盖），只对本地 `python server.py` 有用。

镜像构成（实测）：`python:3.11-slim` + **CPU 版 torch**（不带 CUDA，省约 2 GB）+ 依赖 + 烤好的模型 = **2.82 GB**。容器以非 root（uid 10001）运行，健康检查打 `/api/session`（设了 token 时 401 也算活着），`docker compose ps` 显示 `healthy`。推送镜像到自己的 registry 时注意：**`.env` 不会进镜像**（`.dockerignore` 挡着），API Key 仍在运行时注入。

## 🔌 忆卡 RAG sidecar（POST /api/index、POST /api/retrieve、POST /api/delete）

给忆卡 Java 后端用的检索接口，与网页对话链路隔开：

- `POST /api/index`：按导入任务把文档块写入/重建 `yika_kb_*` 向量集合（`blocks=[]` 清空该任务）；
- `POST /api/retrieve`：在当前知识库的 `yika_kb_*` 集合里检索片段，可按 `import_job_id` 限定导入任务，返回原文、距离和来源元数据。
- `POST /api/delete`：删除整个 `yika_kb_*` 集合（忆卡删除知识库时调用；幂等）。

默认只走原问题的单探针向量检索，不调 LLM/HyDE；设 `YIKA_HYBRID_ENABLED=1` 后 `POST /api/retrieve` 额外走本机关键词路径（中文 2/3-gram）并与向量路做 RRF 融合（`distance=null` 表示纯关键词命中），扩大候选池后合并重复片段、标题命中优先再取 `top_k`。同样受 `AUTH_TOKEN` 保护。集合名只接受 `yika_kb_` 前缀，碰不到网页对话自己的集合。字段、语义与示例见 [`docs/rag-sidecar.md`](docs/rag-sidecar.md)。

### 更新部署（Docker 不会自己更新）

⚠️ **`git pull` 之后容器还跑着旧代码**——`docker compose up -d` 不会因为源码变了就重建镜像（`build:` 只在镜像不存在时构建）。源码是构建镜像时拷进去的，「拉完代码就以为更新好了」是个静默陷阱。

```bash
python scripts/update_deploy.py              # 推荐：拉代码 → 重建 → 等真健康
python scripts/update_deploy.py --backup     # 顺手把数据卷备份到 backups/
python scripts/update_deploy.py --no-pull    # 本地改完代码，只重建不拉取
python scripts/update_deploy.py --dry-run    # 只做前置检查（不动任何东西）
```

脚本做四件事：**前置检查**（Docker 在跑 / `.env` 有 `AUTH_TOKEN`）→ `git pull --ff-only`（工作区脏就中止，不替你 stash）→ `docker compose up -d --build`（层缓存热时约 **20 s**）→ **轮询到 `healthy` 才算成功**（容器退出会立刻打日志报错，而不是傻等超时）。

| 场景 | 命令 |
|---|---|
| 手动更新（不想用脚本） | `git pull && docker compose up -d --build` |
| 只重启、不重建 | `docker compose restart` |
| 回滚到旧版本 | `git checkout <旧提交> && python scripts/update_deploy.py --no-pull` |
| 备份数据 | `python scripts/backup_data.py`（见下） |
| 彻底删掉（含数据） | `docker compose down -v` ⚠️ 数据卷一起删，先备份 |

### 备份与恢复

⚠️ **数据全在命名卷里，删了卷就是真的没了**（Windows 上它躺在 Docker Desktop 的 WSL2 虚拟磁盘里，不是能直接复制的文件夹）。`docker compose down` 安全，`docker compose down -v` **连卷一起删、没有回收站**。

```bash
python scripts/backup_data.py              # 停容器 → 打包 → 启容器 → 只留最近 7 份
python scripts/backup_data.py --keep 30    # 留 30 份
python scripts/backup_data.py --no-stop    # 不停容器（有写入时不建议）
python scripts/backup_data.py --out D:/bak # 换输出目录（建议放到另一块盘）
```

产物：`backups/ragflow-data-<YYYYmmdd-HHMMSS>.tar.gz`（实测 140 MB 数据 → 约 123 MB 压缩包），里面是 `/data` 全量：`state/`（会话）+ `uploads/`（上传原件）+ `chroma/`（向量库）。两个刻意的设计：① **先停容器再打包**——向量库是 SQLite，运行中边写边打包可能拿到写了一半的页；② **保留最近 7 份**——不然一天一次就是无限增长。`backups/` 已被 `.gitignore` / `.dockerignore` 挡住（用户数据既不进仓库也不进镜像）。

**恢复**（⚠️ 会覆盖当前 `/data`，先确认文件名）：

```bash
docker compose stop
docker run --rm -v ai_rag_project_ragflow-data:/data \
    -v "D:/Python/ai_rag_project/backups:/backup" alpine \
    sh -c "rm -rf /data/*; tar xzf /backup/ragflow-data-20261126-204621.tar.gz -C /data"
docker compose start
```

**定时备份**：Windows 用任务计划程序，Linux 一行 cron：

```powershell
schtasks /Create /TN "RAGFlow 备份" /SC DAILY /ST 23:30 /TR ^
  "D:\Python\ai_rag_project\.venv\Scripts\python.exe D:\Python\ai_rag_project\scripts\backup_data.py --out D:\ragflow-backups"
```

```bash
30 23 * * * cd /srv/RAGFlow && ./.venv/bin/python scripts/backup_data.py --out /backups
```

**真·自动更新**还没做：需要先把镜像推到 registry（如 GHCR），再用 cron / systemd timer / Watchtower 执行 `docker compose pull && docker compose up -d`；本地 `build:` 出的 `ragflow:local` 镜像 Watchtower 管不了（它只跟踪 registry 镜像），目前 `publish.yml` 只发 wheel，构建并推送镜像还是没做的一环。

## 📋 支持格式

<!-- AUTO:formats -->
| 格式 | 扩展名 | 依赖 |
|------|--------|------|
| PDF | `.pdf` | pypdf |
| Word | `.docx` | python-docx |
| Excel | `.xlsx` | openpyxl |
| PPT | `.pptx` `.pptm` | python-pptx |
| CSV | `.csv` | 标准库 |
| 文本 | `.txt` `.md` | 无 |
<!-- /AUTO:formats -->

## 🛠 技术栈

- **语言**：Python <!-- AUTO:python-min -->3.11<!-- /AUTO:python-min -->+
- **大模型**：DeepSeek API（兼容 OpenAI 格式）
- **向量引擎**：ChromaDB + BAAI/bge-small-zh-v1.5（中文 Embedding）
- **后端**：FastAPI + SSE 流式输出
- **前端**：原生 HTML/CSS/JS（无框架、无 CDN；Office 预览用本地 vendor 的 docx-preview / SheetJS / @aiden0z-pptx-renderer，仍可离线；CSS 变量主题，含深色模式与移动端响应式）

## 📁 项目结构

<!-- AUTO:structure -->
```text
RAGFlow/
├── src/
│   ├── answerability.py    # 可答性判断（严格模式；默认由生成侧自己拒答）
│   ├── config.py           # 环境配置、日志、OpenAI 客户端
│   ├── coverage.py         # 覆盖取样（跨文件 / 文件内跨节）+ 覆盖账与【覆盖说明】
│   ├── decompose.py        # 问句拆解（廉价闸门 + JSON 解析 + 任一故障退回原问句）
│   ├── hits_merge.py       # 多路检索结果的合并口径（线上与评测共用同一份实现）
│   ├── llm.py              # 指代消解 + 多轮对话 + 每问分路编排 + 流式答案生成
│   ├── loaders.py          # 多格式文件加载器
│   ├── pdf_ingestion.py    # 文本切片
│   ├── prompts.py          # Prompt 模板（HyDE / 拆问 / 可答性 / QA）
│   ├── rerank.py           # 跨编码器精排（默认关：CPU 3.9 s/问）
│   ├── retrieval.py        # 向量检索 + 关键词回退 + HyDE + 双路融合 + 候选池
│   ├── scope.py            # 范围词 → 文件过滤器（"结合第2章课件，…" → where=file_name）
│   ├── security.py         # 对外监听 fail-closed（无 AUTH_TOKEN 拒绝启动）+ /api/chat 限流
│   ├── server.py           # FastAPI 应用定义（用 python server.py 启动）
│   ├── state.py            # 会话状态持久化（按 session_id 隔离）
│   ├── text_utils.py       # 疑问词剥离 + 2/3-gram 抽词（检索与指代消解共用）
│   ├── vision.py           # 截图识图：多图 → 默认问题 + 知识库检索词（关思考 + JSON）
│   ├── gates/              # 闸门措辞表（GATE_PACK 可插拔，失效可见）
│   │   ├── __init__.py    # 闸门措辞包的选择入口（GATE_PACK 决定用哪一套）
│   │   └── zh.py          # 闸门措辞表：中文包（默认）
│   └── templates/          # 前端界面（vendor/ 为本地内置的 Office 预览库）
├── scripts/
│   ├── analyze_real_questions.py        # 盘真实提问（只读 state/）：闸门触发率、复合问占比
│   ├── backup_data.py                   # Docker 数据卷备份（停容器打包 + 保留最近 N 份）
│   ├── check_release_notes.py           # 发版守卫：标签必须有对应的 docs/release-notes-<版本>.md（缺了让工作流红）
│   ├── cleanup_orphan_collections.py    # 孤儿向量集合清理（默认干跑）
│   ├── eval_compound_retrieval.py       # 复合问句检索覆盖 + 分路对照（含模型拆问臂）
│   ├── eval_decomposition.py            # 拆问本身的结构测量（闸门/延迟/条数/误拆）
│   ├── eval_real_corpus.py              # 真实语料基线（只读、只记数字：切窗 + 距离带）
│   ├── eval_retrieval.py                # 合成语料检索评测（recall/MRR/归属，默认不花额度）
│   ├── eval_scope_filter.py             # 范围词 / 候选池四臂对照（事实核离线校验）
│   ├── measure_inline_abstention.py     # 拒答与部分可答的端到端测量
│   ├── reindex_all.py                   # 按当前切片重建所有对话索引（默认干跑）
│   ├── rejudge_abstention.py            # 用存下来的回答离线重算判定口径
│   ├── sync_readme.py                   # README 的机械部分生成 / 校验（本文件）
│   ├── update_deploy.py                 # Docker 部署更新：git pull → 重建镜像 → 等健康检查
│   └── verify.py                        # 一键验证：环境自检 + README 同步检查 + pytest + 证据日志
├── tests/                # pytest 测试（pytest -q 全绿才算完）
├── docs/
│   ├── retrieval-baseline-2026-10-06.md # 逐条实测基线，所有默认值的依据
│   ├── session-log/      # 每一轮开发的复盘（数字、决策、踩过的坑）
│   └── code-review-2026-10-01.md       # 2026-10-01 代码审查原始清单
├── .github/workflows/    # CI（pytest + README 同步校验）与 Release
├── state/                # 会话状态，每个会话一个 JSON 文件（gitignore）
├── uploads/              # 上传原件，按会话/对话分目录存放（gitignore）
├── legacy/               # 历史版本归档
├── requirements.txt
├── requirements-dev.txt
└── pyproject.toml
```
<!-- /AUTO:structure -->

## 🧹 维护

### 文档同步（README 的数字不是手写的）

README 里「能从仓库算出来」的部分由脚本生成：测试条数与基线行数、Python 版本、项目结构树、支持格式表。改了代码 / 加了测试之后跑：

```bash
python scripts/sync_readme.py --write    # 重写 README 里的自动块，然后看 git diff 再提交
python scripts/sync_readme.py --check    # 只比对，不一致退出码 1（CI 已经这么用）
```

脚本只改 `<!-- AUTO:xxx -->…<!-- /AUTO:xxx -->` 之间的内容，**块外的散文一个字都不碰**；新增 `src/` 或 `scripts/` 下的文件却没写说明时，脚本会直接报错——逼着人补一句，而不是让 README 悄悄漏掉它。

### 孤儿向量集合

删对话会级联删掉它的向量集合，但如果状态文件丢过、换过 `session_id`、或手工删过 `state/`，`chroma_db` 里就会留下没人引用的「孤儿集合」，只增不减。对账并清理：

```bash
python scripts/cleanup_orphan_collections.py            # 干跑：只打印计划，不删任何东西
python scripts/cleanup_orphan_collections.py --apply    # 确认计划后再执行
```

脚本只删名字以 `kb_conv_` 开头、且不被任何状态文件引用的集合；如果它一个被引用的集合都没扫到（通常是路径指错了），会直接中止而不是把库删空。

上传原件在删除单个文件 / 整个对话时会一并清理，不会只增不减；若手工删过 `state/`，`uploads/` 也可能留下无人引用的孤儿目录，可按目录名与状态文件对照后清理。
