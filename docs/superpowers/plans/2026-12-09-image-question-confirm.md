# 截图提问改造：识别后进入可编辑确认态 —— 实现计划

> **面向 AI 代理的工作者：** 必需子技能：使用 superpowers:subagent-driven-development（推荐）或 superpowers:executing-plans 逐任务实现此计划。步骤使用复选框（`- [ ]`）语法来跟踪进度。

**目标：** 把「选图即提问」拆成「识别 → 用户在输入框里编辑 → 点 ↑ 或按 Enter 才提交」两段，识别阶段不落盘、不提问。

**架构：** 新增 `POST /api/ask/image/recognize`（只读图、返回 JSON、**无写盘代码路径**）；改造 `POST /api/ask/image`（收必填表单字段 `question`、**删除读图调用**、落盘后走原回答链路）。前端新增按对话存的 `S.pending` 与识别中标记 `S.reading`，识别结果填进输入框 + 待定条，提交时把图一起发出去。孤儿图片从根上消除：图片只在提交那一刻落盘。

**技术栈：** FastAPI + SSE（后端）、零依赖原生 HTML/CSS/JS（前端）、pytest + Node 内置 `vm` 真渲染（测试）。

**规格：** `docs/superpowers/specs/2026-12-09-image-question-confirm-design.md`

---

## 执行前必读

三条来自 `AGENTS.md` 的硬约束，以及口径说明、工具约束与验证入口 —— 本计划每一步都受它们约束：

1. **第 13 条**：前端动态数据一律 `textContent` / `dataset` / `addEventListener`，**绝不 `innerHTML`、绝不内联事件处理器**。
2. **第 7 节**：会产出 DOM 的前端行为，守卫一律写成 `tests/test_frontend_render.py` 里的真渲染用例；`assert "某字符串" in src` 只许钉「接线还在」。**每条守卫必须做突变确认**（把实现改坏，守卫必须变红）。
3. **第 6 节**：**每个提交都必须能独立跑绿 pytest**（验证入口是 `scripts/verify.py`，见下方「验证命令」）。删代码与删/改它的守卫必须在**同一个提交**里，否则历史里会夹一个红提交。

4. **口径优先级**：规格 `2026-12-09-image-question-confirm-design.md` 已于同一轮修订对齐
   （`pendingImageNode` 改为「改名 `userBubbleNode` 保留」、§6.2 汇总表改成「删 5 改 5 保留 8」、
   §4.2 的删图路径改成两条、补上 `image is None` 与「读字节后二次大小校验」两步）。
   仍以**本计划的逐条清单为准** —— 规格是设计意图，本计划是逐行落地的口径。

**两条工具约束（踩了会浪费一整轮）：**

- `tests/test_frontend_render.py:25` 的 `_extract_function` 只认 `function <名字>(` / `async function <名字>(`
  这两种**函数声明**形式，靠花括号配对切源码，切不出来就 `AssertionError`。
  本计划新加的 `pendingOf` / `discardPending` / `savePendingText` / `restorePendingText` /
  `showPendingBar` / `hidePendingBar` / `dropPendingImage` / `userBubbleNode` / `recognizeImage` /
  `submitWithImage` / `onLeaveConversation` / `onEnterConversation` **一律写成函数声明**，
  写成 `const x = () => {…}` 会让守卫直接挂。函数体里的模板字符串 `${}` 也必须配平。
- `tests/test_frontend.py:28` 的 `_source_between(start, end)` 用 `html.index()` 找两个锚点并断言
  start < end，**锚点不存在抛 `ValueError`（不是返回空串）**。所以每个任务的静态守卫只能用
  **该任务结束时已经存在**的锚点 —— 任务 3 / 任务 4 的锚点就是按这条规则选的：
  `recognizeImage` 的 end 锚点用后面一直存在的 `function stopStream`，`submitWithImage` 的
  end 锚点也用 `function stopStream`（它插在 `recognizeImage` 与 `stopStream` 之间）。

**验证命令统一走 `scripts/verify.py`（2026-12-18 起，`9df1608` 加入；逐条勾选清单见
`docs/verification-checklist-2026-12-18-image-confirm.md`）：**

- **全量**（每任务收尾 / 提交前）：`.venv/Scripts/python.exe scripts/verify.py`
  —— 一条命令跑完 **环境自检（venv 依赖 + node 在不在）→ `sync_readme.py --check` → 全量 `pytest -q`**，
  三行全 PASS 且退出码 0 才算过；证据日志写 `%TEMP%/ragflow-verify/verify-<时间戳>.log`。
  没有 node 时它会 PASS 但打警告（`tests/test_frontend_render.py` 整组 skip）—— 看到警告**不要**声称前端验证过。
- **迭代中只跑指定文件**：`.venv/Scripts/python.exe scripts/verify.py --tests tests/x.py [tests/y.py ...] --no-readme-check`。
  `--tests` **只收文件/目录路径，不支持 `-k`**。要按关键字筛选用例（每一步的「验证失败」红灯那步）
  继续用 `.venv/Scripts/python.exe -m pytest ... -q -k "..."`；**绿步骤与全量一律回到 `verify.py`**。
- 不要用系统 `python`（3.14）跑测试或 `verify.py`（缺 fastapi / chromadb / openai）。
- 基线：**972 passed**（2026-12-18 实测：`963` 条 v1.3.0 基线 + `9` 条 `tests/test_verify_script.py`）。

另外：`tests/conftest.py` 已有 autouse 隔离（reranker / 拆问 / 覆盖开关 / 限流）。新增外部调用记得加同类隔离，否则单测会真去打大模型。

---

## 文件结构

| 文件 | 职责 | 本计划的改动 |
| --- | --- | --- |
| `src/server.py` | FastAPI 应用 | 新增 `_image_upload_guard` + `ask_image_recognize` 路由；改造 `ask_image` |
| `src/templates/index.html` | 前端全部逻辑 | 新增 `S.pending` / `S.reading` / `imageBar` / 识别与提交两个函数；改 `updateSend` / `handleKey` / `sendOrStop` / `switchConv` / `startEditMsg`；删 `setPendingImageText` / `removePendingImageBubble`，`pendingImageNode` 改名 `userBubbleNode` |
| `tests/test_image_question.py` | 后端图片端点守卫 | 按任务 1/2 重新裁定 + 新增 |
| `tests/test_frontend.py` | 前端静态「接线还在」守卫 | 任务 3 删 5 条、改 3 条；任务 4 再改剩下的 2 条并新增提交态守卫 |
| `tests/test_frontend_render.py` | 前端真渲染守卫 | 删 `rendered_caption` 组 3 条，改写成 `userBubbleNode` 定位守卫；新增 pending / 禁用矩阵 / `×` 移除 / 替换旧图 / 切对话 / 按键派发守卫 |
| `AGENTS.md` | 执行约定 | 第 47 行路由数 17 → 18 |
| `README.md` | 自动生成块 | `sync_readme.py --write` |

`src/vision.py` **不改**：`question_from_image` 语义（读图 → 问句 / `None` / 抛异常）完全不变。

---

## 任务 0：环境与基线

**文件：** 无代码改动（只确认环境，不建不改）

- [ ] **步骤 1：跑一键验证确认基线（含环境自检）**

运行：`.venv/Scripts/python.exe scripts/verify.py`

预期：退出码 0，三行 PASS：

```
[1/3] 环境自检  PASS（node v24.18.0）
[2/3] README 同步  PASS
[3/3] pytest      PASS（972 passed，… s）
```

`[1/3]` 同时确认了 `.venv` 依赖齐全与 node 可用；`[3/3]` 是基线条数 **972 passed**
（2026-12-18 实测：`963` + `9` 条 `tests/test_verify_script.py`，与 README 的 `AUTO:test-count` 一致）。
**不是绿的先停下来查**，不要在红基线上动代码。证据日志路径在最后一行。

- [ ] **步骤 2：环境自检 FAIL 时怎么修（不要重建 venv）**

`.venv` **已经存在**（2026-12-18 实测：Python 3.11.7，`fastapi` / `chromadb` / `openai` / `pytest` 均可导入）。
重建 venv 或往全局装依赖都是白费 1–2 GB（`sentence-transformers` 会拉 torch）。只在缺依赖时才补：

```bash
.venv/Scripts/python.exe -V
.venv/Scripts/python.exe -c "import fastapi, chromadb, openai, pytest; print('deps ok')"
.venv/Scripts/python.exe -m pip install -r requirements-dev.txt   # 仅当上一条报 ModuleNotFoundError
```

预期：打印 `Python 3.11.7` 与 `deps ok`。**系统 `python`（3.14.6）缺这三个包，不要用它跑测试或 `verify.py`。**
如果 `verify.py` 的 `[1/3]` 打了「没找到 node」警告：`tests/test_frontend_render.py` 会整组 skip，
本计划的前端真渲染守卫全废 —— 必须装好 node（本机实测 **v24.18.0**）再继续。

- [ ] **步骤 3：确认工作树干净**

运行：`git status --short`
预期：空输出（`.workbuddy/` 已被 `.gitignore` 忽略）。有别的改动先问用户。

---

## 任务 1：后端新增 recognize 端点（只读图、不落盘）

**文件：**
- 修改：`src/server.py`（在 `ask_image` 上方新增 `_image_upload_guard` 与 `ask_image_recognize`）
- 测试：`tests/test_image_question.py`

**交付：** `POST /api/ask/image/recognize` 可用，返回 `{"question": "..."}`，全程不写磁盘、不提问、不碰向量索引。本任务**不动** `ask_image`，所以现有 33 条 collected（24 个测试函数）用例全部照旧绿。

- [ ] **步骤 1：编写失败的测试**

在 `tests/test_image_question.py` 的 `_ask` 下方新增 `_recognize` 辅助函数：

```python
def _recognize(client, sid, conv_id, data=PNG, name="shot.png", mime="image/png", text=""):
    return client.post("/api/ask/image/recognize",
                       data={"session_id": sid, "conv_id": conv_id, "text": text},
                       files={"image": (name, io.BytesIO(data), mime)})
```

在文件末尾新增这一组用例：

```python
# ── 识别端点（2026-12-09）：只读图，不落盘、不提问 ──

def test_recognize_returns_the_question_without_asking(client, monkeypatch):
    """识别只回问句：会话里不许多出任何消息。"""
    monkeypatch.setattr(server, "question_from_image",
                        lambda data, mime, hint="": "什么是霍尔效应？")
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    r = _recognize(client, sid, conv_id)
    assert r.status_code == 200
    assert r.json() == {"question": "什么是霍尔效应？"}
    assert server.sessions[sid]["conversations"][conv_id]["messages"] == []


def test_recognize_never_writes_the_image_to_disk(client, monkeypatch):
    """识别阶段**结构性**不落盘：图片只在提交那一刻才写磁盘。

    这条是「孤儿文件不可能产生」的承重断言 —— 把端点里任何写盘调用加回来，本用例必须变红。
    """
    monkeypatch.setattr(server, "question_from_image",
                        lambda data, mime, hint="": "什么是霍尔效应？")
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    assert _recognize(client, sid, conv_id).status_code == 200
    d = _upload_dir(sid, conv_id)
    assert not d.exists() or not list(d.iterdir()), "识别阶段不许落盘"


def test_recognize_hint_reaches_the_reader(client, monkeypatch):
    seen = {}

    def fake_reader(data, mime, hint=""):
        seen["hint"] = hint
        return "这道题选哪个？"

    monkeypatch.setattr(server, "question_from_image", fake_reader)
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    _recognize(client, sid, conv_id, text="这题选哪个")
    assert seen["hint"] == "这题选哪个"


def test_recognize_unreadable_image_returns_400(client, monkeypatch):
    monkeypatch.setattr(server, "question_from_image", lambda data, mime, hint="": None)
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    r = _recognize(client, sid, conv_id)
    assert r.status_code == 400
    assert "没读到文字" in r.json()["error"]
    d = _upload_dir(sid, conv_id)
    assert not d.exists() or not list(d.iterdir())


def test_recognize_vision_failure_returns_502(client, monkeypatch):
    def boom(data, mime, hint=""):
        raise RuntimeError("网关 500")

    monkeypatch.setattr(server, "question_from_image", boom)
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    r = _recognize(client, sid, conv_id)
    assert r.status_code == 502
    assert "读图失败" in r.json()["error"]
    d = _upload_dir(sid, conv_id)
    assert not d.exists() or not list(d.iterdir())


@pytest.mark.parametrize("name,mime", [
    ("a.txt", "text/plain"),
    ("a.pdf", "application/pdf"),
    ("a.gif", "image/gif"),
    ("noext", "application/octet-stream"),
])
def test_recognize_rejects_non_image_formats_without_calling_the_model(
        client, monkeypatch, name, mime):
    called = []
    monkeypatch.setattr(server, "question_from_image",
                        lambda *a, **k: called.append(1) or "x")
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    r = _recognize(client, sid, conv_id, name=name, mime=mime)
    assert r.status_code == 400
    assert called == []


def test_recognize_rejects_oversized_images_at_the_door(client, monkeypatch):
    called = []
    monkeypatch.setattr(server, "question_from_image",
                        lambda *a, **k: called.append(1) or "x")
    monkeypatch.setattr(server, "IMAGE_MAX_BYTES", 10)
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    r = _recognize(client, sid, conv_id, data=b"\x89PNG" + b"0" * 100)
    assert r.status_code == 413
    assert called == []


def test_recognize_requires_a_knowledge_base(client, monkeypatch):
    monkeypatch.setattr(server, "question_from_image", lambda *a, **k: "x")
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid, with_files=False)

    r = _recognize(client, sid, conv_id)
    assert r.status_code == 400
    assert "请先上传文件" in r.json()["error"]


def test_recognize_checks_session_ownership(client, monkeypatch):
    monkeypatch.setattr(server, "question_from_image",
                        lambda data, mime, hint="": "什么是霍尔效应？")
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    other = TestClient(server.app)
    other.get("/api/session")
    r = _recognize(other, sid, conv_id)
    assert r.status_code == 403
    assert not _upload_dir(sid, conv_id).exists()


def test_recognize_shares_the_rate_limiter_with_text_chat(client, monkeypatch):
    monkeypatch.setattr(server, "question_from_image", lambda *a, **k: "什么是霍尔效应？")
    monkeypatch.setattr(server, "_chat_limiter", SlidingWindowLimiter(1, 60))
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    assert _recognize(client, sid, conv_id).status_code == 200
    second = _recognize(client, sid, conv_id)
    assert second.status_code == 429
    assert "Retry-After" in second.headers
```

- [ ] **步骤 2：运行测试验证失败**

运行：`.venv/Scripts/python.exe -m pytest tests/test_image_question.py -q -k recognize`
预期：新增的 recognize 用例全部 FAIL，404（路由还不存在）；原有 33 条仍 PASS。
（红步骤按关键字筛选用例，`verify.py --tests` 只收路径，所以这一步用 pytest 直接跑；
下面的绿步骤与全量都走 `verify.py`。）

- [ ] **步骤 3：实现 `_image_upload_guard`**

在 `src/server.py` 的 `_image_payload` 下方、`_with_question_event` 上方新增。**两个端点共用同一套校验** —— 抄一份的下场是两份迟早跑偏：

```python
async def _image_upload_guard(request, image, session_id, conv_id):
    """图片入口的公共校验：限流 → 格式 → 大小 → 归属 → 对话 → 知识库 → 读字节。

    返回 `(sid, sess, conv, data, ext)`；任何一步不过就返回 `JSONResponse`，
    调用方**原样 return**（`if isinstance(guarded, JSONResponse): return guarded`）。
    顺序照抄 v1.3.0 的 `ask_image`：限流必须在最前面（读图是一次真金白银的模型调用）。
    """
    if image is None:
        return JSONResponse({"error": "没有收到图片"}, status_code=400)

    client_key = request.client.host if request.client else "unknown"
    if not _chat_limiter.allow(client_key):
        wait = max(1, int(_chat_limiter.retry_after(client_key)))
        return JSONResponse(
            {"error": f"请求过于频繁，请 {wait} 秒后再试"
                      f"（每 {int(config.CHAT_RATE_WINDOW)} 秒最多 {config.CHAT_RATE_LIMIT} 次提问）"},
            status_code=429, headers={"Retry-After": str(wait)})

    ext = _image_ext(image)
    if not ext:
        return JSONResponse(
            {"error": f"不支持这种图片格式，只收 {_IMAGE_FORMAT_HINT}"}, status_code=400)
    size = _upload_size(image)
    if size is not None and size > IMAGE_MAX_BYTES:
        return JSONResponse(
            {"error": f"图片过大：{size / 1024 / 1024:.1f} MB，上限 {IMAGE_MAX_MB} MB"},
            status_code=413)

    sid, sess = await run_in_threadpool(_session_or_403, request, session_id)
    conv = sess.get("conversations", {}).get(conv_id)
    if not conv:
        return JSONResponse({"error": "对话不存在"}, status_code=400)
    if not conv.get("files"):
        return JSONResponse({"error": "请先上传文件"}, status_code=400)

    data = await image.read()
    if not data:
        return JSONResponse({"error": "图片是空的"}, status_code=400)
    if len(data) > IMAGE_MAX_BYTES:
        # _upload_size 在老版本 / 非 multipart 来源下可能拿不到，这条是双保险
        return JSONResponse(
            {"error": f"图片过大：上限 {IMAGE_MAX_MB} MB"}, status_code=413)

    return sid, sess, conv, data, ext
```

- [ ] **步骤 4：实现 `ask_image_recognize` 路由**

紧接 `_image_upload_guard` 下方：

```python
@app.post("/api/ask/image/recognize")
async def ask_image_recognize(request: Request,
                              image: UploadFile | None = File(None),
                              text: str = Form(""),
                              session_id: str = Form(""),
                              conv_id: str = Form("")):
    """一张图 → 一条问句。**只读图**：不落盘、不提问、不碰向量索引。

    图片在识别阶段没有写盘的代码路径 —— 不是「记得删」，是做不到。
    所以用户识别完却不提交时，不可能留下孤儿文件（提交时才落盘，见 `ask_image`）。
    """
    guarded = await _image_upload_guard(request, image, session_id, conv_id)
    if isinstance(guarded, JSONResponse):
        return guarded
    sid, sess, conv, data, ext = guarded

    try:
        question = await run_in_threadpool(
            question_from_image, data, _IMAGE_MEDIA[ext], (text or "").strip())
    except Exception as e:                                    # noqa: BLE001
        logger.warning("读图失败: %s", e)
        return JSONResponse(
            {"error": f"读图失败，请重试或直接打字提问：{e}"}, status_code=502)
    if not question:
        return JSONResponse(
            {"error": "图片里没读到文字，换一张更清晰的图，或者直接打字提问"},
            status_code=400)
    return JSONResponse({"question": question})
```

- [ ] **步骤 5：运行测试验证通过**

运行：`.venv/Scripts/python.exe scripts/verify.py --tests tests/test_image_question.py --no-readme-check`
预期：`[3/3] pytest PASS（46 passed）`。`tests/test_image_question.py` 从 **33 条 collected 变 46 条**
（现有 24 个测试函数、其中 9 条参数化展开共 33 条；新增 10 个函数，其中
`test_recognize_rejects_non_image_formats_without_calling_the_model` 参数化出 4 条，合计 **+13**）。

- [ ] **步骤 6：突变确认（每条守卫必须变红）**

逐条改坏实现、跑测试、确认变红、**改回来**：

| 变异 | 预期 |
| --- | --- |
| 把 `return JSONResponse({"question": question})` 改成落盘后再返回（加一行 `_store_original`） | `test_recognize_never_writes_the_image_to_disk` 红 |
| 删掉 `if not question:` 那段 | `test_recognize_unreadable_image_returns_400` 红 |
| 把 `except Exception` 改成 `except ValueError` | `test_recognize_vision_failure_returns_502` 红 |
| 删掉 `_image_upload_guard` 里的限流段 | `test_recognize_shares_the_rate_limiter_with_text_chat` 红 |
| 删掉 `_session_or_403` 那一行 | `test_recognize_checks_session_ownership` 红 |

- [ ] **步骤 7：全量验证（verify.py）**

运行：`.venv/Scripts/python.exe scripts/verify.py`
预期：退出码 0，三行全 PASS；`[3/3] pytest PASS（985 passed）`（972 + 13）。以实际输出为准，不要硬凑数字。

- [ ] **步骤 8：Commit**

```bash
git add src/server.py tests/test_image_question.py
git commit -m "feat(截图提问): 新增 /api/ask/image/recognize——只读图、不落盘、不提问

识别与提问拆成两段的第一步。两个端点共用 _image_upload_guard
（限流/格式/大小/归属/对话/知识库），识别端点没有写盘代码路径，
所以用户识别完不提交也不可能留下孤儿文件。"
```

---

## 任务 2：后端改造 `ask/image` 为「收 question、跳过读图」

**文件：**
- 修改：`src/server.py`（重写 `ask_image` 主体）
- 测试：`tests/test_image_question.py`（重新裁定 + 新增）

**交付：** 提交端点不再读图，问句来自必填表单字段 `question`；`text` 字段移除。
删图路径随之收敛为**两条**（`_answer_question` 抛异常 → 删图后重抛；返回非 `StreamingResponse` → 删图）。
原「读图失败」「没读到字」那两条属于被删掉的读图流程，已由任务 1 的 `recognize` 接管 ——
那里**根本没有图落盘**，所以没有可删的东西。

**同一个提交里必须改完所有受影响用例** —— 否则中间态是红的。

- [ ] **步骤 1：编写失败的测试**

先改辅助函数 `_ask`（`text` 换成 `question`），并新增 `_ask_without_question`：

```python
def _ask(client, sid, conv_id, data=PNG, name="shot.png", mime="image/png",
         question="什么是霍尔效应？"):
    return client.post("/api/ask/image",
                       data={"session_id": sid, "conv_id": conv_id, "question": question},
                       files={"image": (name, io.BytesIO(data), mime)})


def _ask_without_question(client, sid, conv_id, data=PNG, name="shot.png", mime="image/png"):
    return client.post("/api/ask/image",
                       data={"session_id": sid, "conv_id": conv_id},
                       files={"image": (name, io.BytesIO(data), mime)})
```

在文件末尾新增：

```python
# ── 提交端点（2026-12-09）：问句来自表单，不再读图 ──

def test_submit_requires_a_question(client, monkeypatch):
    """`question` 是必填：没有它就不知道要问什么。"""
    monkeypatch.setattr(server, "question_from_image",
                        lambda *a, **k: pytest.fail("提交端点不许读图"))
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    r = _ask_without_question(client, sid, conv_id)
    assert r.status_code == 400
    assert "question" in r.json()["error"]
    assert server.sessions[sid]["conversations"][conv_id]["messages"] == []
    d = _upload_dir(sid, conv_id)
    assert not d.exists() or not list(d.iterdir()), "被拒的提交不许落盘"


def test_submit_never_calls_the_vision_model(client, monkeypatch):
    """**承重断言**：提交端点的读图调用真的被删掉了。

    把 `question_from_image` 换成会炸的实现，提交仍然必须成功。
    这条红了就说明提交路径还在偷偷读图（或者有人把识别逻辑又抄回来了）。
    """
    def boom(*a, **k):
        raise AssertionError("提交端点不许读图")

    monkeypatch.setattr(server, "question_from_image", boom)
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    r = _ask(client, sid, conv_id, question="什么是霍尔效应？")
    assert r.status_code == 200
    events = _events(r)
    assert events[0]["type"] == "question"
    assert events[0]["content"] == "什么是霍尔效应？"


def test_submit_persists_the_edited_question(client, monkeypatch):
    """落盘的 user 消息里 `content` 必须是**用户提交的那句**，不是读图结果。"""
    monkeypatch.setattr(server, "question_from_image",
                        lambda *a, **k: pytest.fail("提交端点不许读图"))
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    assert _ask(client, sid, conv_id, question="改过的问句？").status_code == 200
    user = server.sessions[sid]["conversations"][conv_id]["messages"][0]
    assert user["content"] == "改过的问句？"
    assert user["image"]["mime"] == "image/png"
```

同时**重新裁定**这些既有用例（同一个提交里改）：

| 用例 | 改成 |
| --- | --- |
| `test_question_event_comes_before_the_first_token` | 删掉 `monkeypatch.setattr(server, "question_from_image", ...)` 那行（提交不再读图），其余断言不变 |
| `test_question_event_carries_the_stored_image` | 同上，删 monkeypatch 行 |
| `test_image_message_persists_question_and_attachment` | 同上，删 monkeypatch 行 |
| `test_hint_reaches_the_reader` | **删掉**（已由任务 1 的 `test_recognize_hint_reaches_the_reader` 接管） |
| `test_unreadable_image_returns_400_and_leaves_nothing_behind` | **删掉**（由 `test_recognize_unreadable_image_returns_400` 接管） |
| `test_vision_failure_returns_502_and_deletes_the_stored_image` | **删掉**（由 `test_recognize_vision_failure_returns_502` 接管） |
| `test_empty_retrieval_returns_400_and_deletes_the_stored_image` | 删 monkeypatch 行；其余不变（检索空仍要删图） |
| `test_answer_question_crash_deletes_the_stored_image_and_reraises` | 删 monkeypatch 行 |
| `test_rejects_non_image_formats_without_calling_the_model` | `called` 列表的 monkeypatch 保留（现在它顺便证明**没读图**），其余不变 |
| `test_rejects_oversized_images_at_the_door` | 同上 |
| `test_requires_a_knowledge_base` | 删 monkeypatch 行 |
| `test_shares_the_rate_limiter_with_text_chat` | 删 monkeypatch 行；改名 `test_submit_shares_the_rate_limiter_with_text_chat` |
| `_seed_image_message` | 删 monkeypatch 行（`_ask` 现在自带 `question`） |
| `test_ask_image_endpoint_checks_session_ownership` | 删 monkeypatch 行 |
| `test_text_chat_never_emits_the_question_event` / `test_serves_the_image_referenced_by_a_message` / `test_refuses_a_stored_name_no_message_references` / `test_image_endpoint_checks_session_ownership` / `test_path_traversal_*` / `test_deleting_the_conversation_deletes_the_image` / `test_a_tampered_stored_name_*` / `test_original_path_refuses_traversal_on_any_platform` / `test_dirty_messages_yield_404_not_500` / `test_edit_resend_keeps_the_thumbnail` / `test_chat_drops_illegal_image_payloads` | **不动** |

- [ ] **步骤 2：运行测试验证失败**

运行：`.venv/Scripts/python.exe scripts/verify.py --tests tests/test_image_question.py --no-readme-check`
预期：退出码 1（这一步**允许红**）；新增的 3 条 FAIL（端点还在读图 / 缺 question 不报 400）；
改过的用例因为端点没变而暂时 FAIL 或 PASS 混杂 —— 不用管，下一步一起修。

- [ ] **步骤 3：重写 `ask_image`**

把 `src/server.py` 里 `ask_image` 整个函数体替换成：

```python
@app.post("/api/ask/image")
async def ask_image(request: Request,
                    image: UploadFile | None = File(None),
                    question: str = Form(""),
                    session_id: str = Form(""),
                    conv_id: str = Form("")):
    """一张图 + 一条问句 = 一次提问。成功时返回与 /api/chat 完全同格式的 SSE 流。

    问句来自**表单字段 `question`**（用户可能已经在识别结果上改过），
    本端点**不读图** —— 读图在 `/api/ask/image/recognize` 里，用户确认要问之后才走到这里。
    图片在这一刻才落盘：它即将被这条消息引用，所以不可能变成没人引用的孤儿。
    """
    guarded = await _image_upload_guard(request, image, session_id, conv_id)
    if isinstance(guarded, JSONResponse):
        return guarded
    sid, sess, conv, data, ext = guarded

    question = (question or "").strip()
    if not question:
        return JSONResponse({"error": "缺少 question（要问什么）"}, status_code=400)

    stored = await run_in_threadpool(_store_original, sid, conv_id, "q" + ext, data)
    try:
        response = await _answer_question(
            sid, sess, conv_id, question,
            image={"stored": stored, "mime": _IMAGE_MEDIA[ext]}, emit_question=True)
    except Exception:
        # 检索 / 落盘任何一步抛了异常：这次提问肯定没入库（异常一定发生在 _append_message
        # 之前或之上），图片不能留成孤儿文件。异常照旧抛给 FastAPI 走 500，
        # 只是先把刚落盘的那张图删掉 —— 500 本身不丢人，攒孤儿文件才丢人。
        await run_in_threadpool(_delete_original, sid, conv_id, stored)
        raise
    if not isinstance(response, StreamingResponse):
        # 检索没命中 / 会话中途被删：这次提问没有入库，图片也不该留着
        await run_in_threadpool(_delete_original, sid, conv_id, stored)
    return response
```

- [ ] **步骤 4：运行测试验证通过**

运行：`.venv/Scripts/python.exe scripts/verify.py --tests tests/test_image_question.py --no-readme-check`
预期：`[3/3] pytest PASS（46 passed）`（删掉 hint / unreadable / vision_failure 3 条旧用例、新增 3 条 submit
用例，与任务 1 之后同为 46 条）。

- [ ] **步骤 5：突变确认**

| 变异 | 预期 |
| --- | --- |
| 在 `ask_image` 里加回 `question_from_image` 调用并用它覆盖 `question` | `test_submit_never_calls_the_vision_model` 红 |
| 删掉 `if not question:` 那段 | `test_submit_requires_a_question` 红 |
| 删掉 `if not isinstance(response, StreamingResponse)` 那段 | `test_empty_retrieval_returns_400_and_deletes_the_stored_image` 红 |
| 删掉 `except Exception` 里的 `_delete_original` | `test_answer_question_crash_deletes_the_stored_image_and_reraises` 红 |

- [ ] **步骤 6：全量验证（verify.py）**

运行：`.venv/Scripts/python.exe scripts/verify.py`
预期：退出码 0，三行全 PASS；`[3/3] pytest PASS（985 passed）`。

- [ ] **步骤 7：Commit**

```bash
git add src/server.py tests/test_image_question.py
git commit -m "feat(截图提问): /api/ask/image 改为收 question 表单字段、跳过读图

问句由用户在识别结果上编辑后提交，本端点不再调 question_from_image。
text 字段移除（hint 只在识别阶段有意义）。删图路径收敛为两条（异常 / 非流式），
图片只在提交这一刻落盘，孤儿文件从根上不可能产生。"
```

---

## 任务 3：前端识别态（状态 + 待定条 + 禁用矩阵 + 识别流程）

**文件：**
- 修改：`src/templates/index.html`
- 测试：`tests/test_frontend.py`（删 5 改 3）、`tests/test_frontend_render.py`（删 `rendered_caption` 组、改写定位守卫、新增 pending / × / 替换守卫）

**交付：** 选图 / 粘贴 / 拖入图片后**只识别**，结果填进输入框并显示待定条（含 `×` 移除），**不发起任何提问**。

**本任务故意不接提交**：`handleKey` / `sendOrStop` 这一步仍然只走 `sendMsg()`，`submitWithImage`
到任务 4 才存在。这样这一提交的页面**没有悬空引用**（否则待定图一在、按 Enter 就 `ReferenceError`，
而 harness 用 stub 挡着看不出来）；代价是中间态按 Enter 会把框里文字当普通提问发出去 ——
分支上的短暂状态，任务 4 立刻接上。

**同一个提交里必须删/改掉钉着待定气泡的守卫**，否则中间态是红的。

- [ ] **步骤 1：编写失败的真渲染测试**

在 `tests/test_frontend_render.py` 末尾新增 `PENDING_HARNESS` 与 fixture：

```python
# ── 待提交图片 + 禁用矩阵（2026-12-09）──
# `pendingOf` / `discardPending` / `savePendingText` / `restorePendingText` / `updateSend`
# / `handleKey` 全部抽真源码跑一遍：状态机写错（切走丢图、识别中还能提交、
# 丢弃时不回收 objectUrl）都是「代码里有这行」证明不了的。

PENDING_HARNESS = r"""
const results = {};
const revoked = [];
const URL = {
    revokeObjectURL(u) { revoked.push(u); },
    createObjectURL() { return 'blob:new'; },
};
const S = { pending: {}, reading: null, isStreaming: false, activeCid: 'c1' };

const els = {
    sendBtn: { disabled: false, textContent: '↑', title: '发送',
               classList: { add() {}, remove() {}, toggle() {} } },
    msgInput: { value: '' },
    imageBar: { classList: { add() {}, remove() {} } },
    imageBarThumb: { src: '' },
};
function $(id) { return els[id]; }
function autoResize() {}
const hidden = [];
function hidePendingBar() { hidden.push('hide'); }

const sent = [];
function sendMsg() { sent.push('text'); }
function stopStream() { sent.push('stop'); }

__FUNCTIONS__

S.pending.c1 = { blob: 'BLOB', text: '识别出来的问句', objectUrl: 'blob:old' };
S.pending.c2 = { blob: 'BLOB2', text: '另一个对话的问句', objectUrl: 'blob:c2' };

results.pendingOfC1 = pendingOf('c1') !== null;
results.pendingOfMissing = pendingOf('nope') === null;
results.saveOk = savePendingText('c1', '改过的问句');
results.savedText = S.pending.c1.text;
results.saveOnMissing = savePendingText('nope', 'x');
results.restoreC1 = restorePendingText('c1');
results.restoreMissing = restorePendingText('nope');
results.discardOk = discardPending('c1');
results.discardAgain = discardPending('c1');
results.revokedAfterDiscard = revoked.slice();
results.c1Gone = pendingOf('c1') === null;
results.c2Kept = pendingOf('c2') !== null;

// 禁用矩阵：识别中按钮必须**禁用**，且不能被 setSending 那套改成「停止」
S.reading = { cid: 'c1' };
els.msgInput.value = '有字';
updateSend();
results.readingDisabled = els.sendBtn.disabled;
results.readingStillArrow = els.sendBtn.textContent === '↑';

// 识别中按 Enter 不许提交
sent.length = 0;
handleKey({ key: 'Enter', shiftKey: false, preventDefault() {} });
results.enterWhileReading = sent.slice();

// 空闲 + 有字 → 可提交。本任务按 Enter **还只发文字**（submitWithImage 是任务 4 的交付），
// 所以这里断言的是「不崩、也不冒出一条带图提交」。
// **必须重新播种 c1**：上面 discardPending('c1') 已经把它丢掉了，
// 不播种的话这一步测的是一个没有 pending 的对话。
S.reading = null;
S.pending.c1 = { blob: 'B', text: 'x', objectUrl: 'blob:again' };
updateSend();
results.idleEnabled = els.sendBtn.disabled === false;
sent.length = 0;
handleKey({ key: 'Enter', shiftKey: false, preventDefault() {} });
results.enterBeforeSubmitWiring = sent.slice();

// 空闲 + 空框 → 禁用
els.msgInput.value = '   ';
updateSend();
results.emptyDisabled = els.sendBtn.disabled;

// Shift+Enter 不提交
els.msgInput.value = '有字';
sent.length = 0;
handleKey({ key: 'Enter', shiftKey: true, preventDefault() {} });
results.shiftEnter = sent.slice();

// `×` 移除：丢弃 + 回收 blob + 隐藏待定条 + 清空识别文字
S.pending.c1 = { blob: 'C', text: '识别文字', objectUrl: 'blob:x' };
els.msgInput.value = '识别文字';
revoked.length = 0; hidden.length = 0;
dropPendingImage();
results.dropRevoked = revoked.slice();
results.dropBox = els.msgInput.value;
results.dropGone = pendingOf('c1') === null;
results.dropHidden = hidden.indexOf('hide') >= 0;

// 没有待提交图时点 `×`：用户打的字一个字都不许动
els.msgInput.value = '随手打的字';
dropPendingImage();
results.dropWithoutPendingKeepsText = els.msgInput.value;

process.stdout.write(JSON.stringify(results));
"""


@pytest.fixture(scope="module")
def rendered_pending(tmp_path_factory):
    node = shutil.which("node")
    if node is None:
        pytest.skip("本机没有 node，跳过前端渲染测试（CI 的 ubuntu runner 自带 node）")
    source = INDEX.read_text(encoding="utf-8")
    functions = "\n\n".join([
        _extract_function(source, "pendingOf"),
        _extract_function(source, "discardPending"),
        _extract_function(source, "savePendingText"),
        _extract_function(source, "restorePendingText"),
        _extract_function(source, "dropPendingImage"),
        _extract_function(source, "updateSend"),
        _extract_function(source, "handleKey"),
    ])
    script = tmp_path_factory.mktemp("render-pending") / "harness.js"
    script.write_text(PENDING_HARNESS.replace("__FUNCTIONS__", functions), encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


def test_pending_is_kept_per_conversation(rendered_pending):
    """待提交图片按对话存：丢弃 c1 绝不能连 c2 一起丢掉。"""
    assert rendered_pending["pendingOfC1"] is True
    assert rendered_pending["pendingOfMissing"] is True, "没有就是没有，不能造一个"
    assert rendered_pending["c1Gone"] is True
    assert rendered_pending["c2Kept"] is True, "另一个对话的待提交图不许被连坐"


def test_pending_text_is_saved_and_restored(rendered_pending):
    assert rendered_pending["saveOk"] is True
    assert rendered_pending["savedText"] == "改过的问句"
    assert rendered_pending["saveOnMissing"] is False, "没有待提交图时不该凭空造一条"
    assert rendered_pending["restoreC1"] == "改过的问句"
    assert rendered_pending["restoreMissing"] is None


def test_discard_releases_the_object_url(rendered_pending):
    """丢弃必须 `revokeObjectURL` —— 泄漏 blob 会让页面内存一直涨。

    同时钉住「只回收一次」：重复丢弃不许再 revoke 一个已经失效的地址。
    """
    assert rendered_pending["discardOk"] is True
    assert rendered_pending["discardAgain"] is False, "第二次丢弃应该无事可做"
    assert rendered_pending["revokedAfterDiscard"] == ["blob:old"]


def test_reading_disables_send_without_turning_it_into_stop(rendered_pending):
    """识别中：↑ 必须禁用，且**不能**变成 ■ 停止 —— 此时没有流可停。"""
    assert rendered_pending["readingDisabled"] is True
    assert rendered_pending["readingStillArrow"] is True, "识别中不许把按钮改成停止态"


def test_enter_does_not_submit_while_reading(rendered_pending):
    assert rendered_pending["enterWhileReading"] == [], "识别中按回车不许提交"


def test_enter_sends_text_until_submit_is_wired_in_task_4(rendered_pending):
    """本任务还不接 submitWithImage：按 Enter 只发文字，且不许有悬空引用。

    真正的「有待提交图 → Enter 走带图那条」在任务 4 的按键派发守卫里钉。
    """
    assert rendered_pending["idleEnabled"] is True
    assert rendered_pending["enterBeforeSubmitWiring"] == ["text"]


def test_discard_button_clears_the_recognized_text(rendered_pending):
    """点 `×` 必须把识别出的文字一起清掉 —— 只丢图不清字，用户会对着一条「没有图的图片提问」发懵。

    变异确认：`dropPendingImage` 里删掉 `inp.value = ''`，本用例必须变红。
    """
    assert rendered_pending["dropRevoked"] == ["blob:x"], "丢弃时要回收 blob URL"
    assert rendered_pending["dropBox"] == "", "识别文字必须清空"
    assert rendered_pending["dropGone"] is True
    assert rendered_pending["dropHidden"] is True, "待定条要收起来"
    assert rendered_pending["dropWithoutPendingKeepsText"] == "随手打的字", \
        "没有待提交图时点 × 不许清用户正在打的字"


def test_empty_input_keeps_send_disabled(rendered_pending):
    assert rendered_pending["emptyDisabled"] is True


def test_shift_enter_never_submits(rendered_pending):
    assert rendered_pending["shiftEnter"] == []
```

再补一条**替换**的真渲染守卫（确认态再选一张图 → 旧 blob 必须回收）：

```python
# 确认态再选一张图 = 替换。守的是 recognizeImage 里「先 discardPending 再赋值」的顺序：
# 顺序反了，旧 objectUrl 永远没人回收（页面内存一直涨），而且不会有任何用例变红。
RECOGNIZE_HARNESS = r"""
const results = {};
const revoked = [];
const URL = {
    revokeObjectURL(u) { revoked.push(u); },
    createObjectURL() { return 'blob:new'; },
};
let nextFetch = null;
function fetch() { return nextFetch(); }
const shown = [];
const S = {
    sid: 'sid1', activeCid: 'c1', reading: null, isStreaming: false,
    convs: { c1: { files: ['a.pdf'], messages: [] } },
    pending: { c1: { blob: 'OLD', text: '旧问句', objectUrl: 'blob:old' } },
};
const els = { msgInput: { value: '', focus() {}, setSelectionRange() {} } };
function $(id) { return els[id]; }
function autoResize() {}
function isImageFile() { return true; }
function compressImage() { return Promise.resolve('BLOB'); }
function toast(m) { results.toast = m; }
function showPendingBar(cid) { shown.push(cid); }
function hidePendingBar() {}
function updateSend() {}
// node 的 FormData.append(name, value, filename) 要求 value 是 Blob（浏览器允许字符串）。
// 这里只验流程不验表单，直接换成空壳，否则 harness 会在 append 那行崩，红得莫名其妙。
class FormData { append() {} }

__FUNCTIONS__

(async () => {
    nextFetch = () => Promise.resolve({
        ok: true, json: () => Promise.resolve({ question: '新问句' }),
    });
    await recognizeImage('FILE');
    results.revokedOnReplace = revoked.slice();
    results.newObjectUrl = S.pending.c1.objectUrl;
    results.newText = S.pending.c1.text;
    results.boxText = els.msgInput.value;
    results.barShown = shown.slice();
    results.readingCleared = S.reading === null;
    process.stdout.write(JSON.stringify(results));
})();
"""


@pytest.fixture(scope="module")
def rendered_recognize(tmp_path_factory):
    node = shutil.which("node")
    if node is None:
        pytest.skip("本机没有 node，跳过前端渲染测试（CI 的 ubuntu runner 自带 node）")
    source = INDEX.read_text(encoding="utf-8")
    functions = "\n\n".join([
        _extract_function(source, "pendingOf"),
        _extract_function(source, "discardPending"),
        _extract_function(source, "recognizeImage"),
    ])
    script = tmp_path_factory.mktemp("render-recognize") / "harness.js"
    script.write_text(RECOGNIZE_HARNESS.replace("__FUNCTIONS__", functions), encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


def test_picking_another_image_replaces_the_pending_one(rendered_recognize):
    """确认态再选图 = 替换：旧 blob 回收、新记录覆盖同一对话、文字与待定条跟着更新。"""
    assert rendered_recognize["revokedOnReplace"] == ["blob:old"], "旧 blob 必须回收"
    assert rendered_recognize["newObjectUrl"] == "blob:new"
    assert rendered_recognize["newText"] == "新问句"
    assert rendered_recognize["boxText"] == "新问句"
    assert rendered_recognize["barShown"] == ["c1"]
    assert rendered_recognize["readingCleared"] is True, "识别结束必须清掉 reading 标记"
```

同时把 `rendered_caption` 那一组**改写**（三个函数里 `pendingImageNode` 保留为 `userBubbleNode`，另两个删掉）：

```python
# `userBubbleNode(对话, 消息下标)`：提交阶段定位「刚 push 的那条用户气泡」换缩略图地址。
# 原来叫 `pendingImageNode`，服务于读图期间的待定气泡；现在待定气泡没有了，
# 定位思路整体挪到提交阶段，**这条守卫必须留着** —— 它守的是 I1 那个真 bug：
# 按「最后一条用户气泡」找，用户切走对话后就会去动别人的 DOM。
BUBBLE_HARNESS = r"""
const results = {};
function createElement(tag) { return { tag: tag, className: '', children: [], parentNode: null }; }
const document = {
    querySelector(sel) {
        // 只认「本对话 + 本下标」这一种选择器，其余一律 null
        const m = /^#chatInner \.msg\.user\[data-idx="(\d+)"\]$/.exec(sel);
        if (!m) return null;
        const row = { _idx: m[1], removed: false, remove() { this.removed = true; } };
        return row;
    },
};
const S = { activeCid: 'c1' };

__FUNCTIONS__

results.sameConv = userBubbleNode('c1', 3) !== null;
results.switchedAway = userBubbleNode('c2', 3) === null;
process.stdout.write(JSON.stringify(results));
"""


@pytest.fixture(scope="module")
def rendered_bubble(tmp_path_factory):
    node = shutil.which("node")
    if node is None:
        pytest.skip("本机没有 node，跳过前端渲染测试（CI 的 ubuntu runner 自带 node）")
    source = INDEX.read_text(encoding="utf-8")
    functions = _extract_function(source, "userBubbleNode")
    script = tmp_path_factory.mktemp("render-bubble") / "harness.js"
    script.write_text(BUBBLE_HARNESS.replace("__FUNCTIONS__", functions), encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


def test_bubble_locator_finds_the_row_in_the_same_conversation(rendered_bubble):
    assert rendered_bubble["sameConv"] is True


def test_bubble_locator_refuses_a_switched_conversation(rendered_bubble):
    """切走对话后必须返回 null，不许去动别人的 DOM（2026-11-30 最终审查 I1）。"""
    assert rendered_bubble["switchedAway"] is True
```

**删除**这三条（连同旧 `rendered_caption` fixture 与它的 harness）：
`test_pending_caption_swap_keeps_the_thumbnail`、`test_pending_bubble_locator_refuses_a_switched_conversation`（旧版）、`test_remove_pending_bubble_takes_only_that_row_off`。

- [ ] **步骤 2：编写/修改静态「接线还在」守卫**

在 `tests/test_frontend.py` 里：

**删除**这 5 条（它们钉的符号没了）：
- `test_pending_image_bubble_is_addressed_by_conversation_and_index`
- `test_pending_image_text_only_replaces_the_caption_not_the_thumbnail`
- `test_image_question_failure_drops_the_reading_bubble`
- `test_aborted_image_question_does_not_keep_the_placeholder`
- `test_question_event_replaces_the_pending_bubble`

**改写**这 3 条（锚点用 `function stopStream` —— `submitWithImage` 要到任务 4 才存在，
`_source_between` 找不到锚点会直接 `ValueError`）：

```python
def test_image_question_shows_a_reading_state():
    """识别中要有可见的过渡态 —— 现在在待定条上，不在气泡里。

    变异确认：把 `S.reading = { cid }` 那行删掉，本用例必须变红。
    """
    html = (ROOT / "src" / "templates" / "index.html").read_text(encoding="utf-8")
    src = _source_between("async function recognizeImage", "function stopStream")
    assert "S.reading = { cid }" in src, "识别期间必须打上 reading 标记"
    assert 'id="imageBar"' in html, "待定条要在输入区里存在"


def test_image_compression_window_is_not_reentrant():
    """压缩要 150 ms 起，这期间必须已经算「在识别」：否则用户再拖一张图会起第二条识别。

    拦截条件从 `S.isStreaming` 换成 `S.reading` —— 识别阶段不再占用 isStreaming
    （它现在只表示「有一条回答流在跑」）。
    """
    src = _source_between("async function recognizeImage", "function stopStream")
    assert re.search(r"if\s*\(\s*S\.reading\s*\)", src), "识别中必须挡住第二次选图"


def test_image_question_keeps_the_captured_conversation_after_the_await():
    """await 回来后必须用**捕获的 cid** 写 pending，绝不再读一次 S.activeCid。

    读第二遍的后果：用户压缩那 150 ms 里切走了，图和识别文字就写进了新对话。
    """
    src = _source_between("async function recognizeImage", "function stopStream")
    assert re.search(r"const cid = S\.activeCid", src), "必须在 await 之前捕获 cid"
    assert re.search(r"S\.pending\[cid\]", src), "结果必须写进捕获的那个对话"
    assert not re.search(r"S\.pending\[S\.activeCid\]", src), "不许用 S.activeCid 当下标"
```

`test_question_event_swaps_the_thumbnail_to_the_stored_image_in_place` 与
`test_question_event_adopts_the_stored_image` 这两条**本任务先删掉**（它们钉的是
`submitWithImage` 的函数体，任务 4 才存在），任务 4 的步骤 1 会以同样的断言把它们加回来。

- [ ] **步骤 3：运行测试验证失败**

运行：`.venv/Scripts/python.exe scripts/verify.py --tests tests/test_frontend_render.py tests/test_frontend.py --no-readme-check`
预期：退出码 1（这一步**允许红**）；新增用例 FAIL（`pendingOf` 等函数还不存在 / `_extract_function` 抛 `AssertionError`）。

- [ ] **步骤 4：加状态字段与 pending 四个纯函数**

在 `src/templates/index.html` 的 `let S = {` 里，`editImage` 下方加两行：

```js
    pending: {},             // { [cid]: { blob, text, objectUrl } } 待提交图片，按对话存
    reading: null,           // null | { cid } 识别中标记（挡住 ↑ / Enter / 再选图）
```

在「图片提问」注释块下、`isImageFile` 上方新增：

```js
// 待提交图片按对话存：切走对话时它留在原对话，切回来还在（提交时才落盘，所以这里只有内存）。
function pendingOf(cid) { return (S.pending && S.pending[cid]) || null; }

// 丢弃待提交图片。**不删任何磁盘文件** —— 此时图片还没落盘。
function discardPending(cid) {
    const rec = pendingOf(cid);
    if (!rec) return false;
    if (rec.objectUrl) URL.revokeObjectURL(rec.objectUrl);
    delete S.pending[cid];
    return true;
}

// 切走对话时把框里（可能已被用户改过）的文字存回 pending；没有 pending 就什么都不做。
function savePendingText(cid, text) {
    const rec = pendingOf(cid);
    if (!rec) return false;
    rec.text = text;
    return true;
}

function restorePendingText(cid) {
    const rec = pendingOf(cid);
    return rec ? rec.text : null;
}
```

- [ ] **步骤 5：加 `imageBar` 的 HTML 与 CSS**

在 `editBar` 那个 `div` 下方新增：

```html
        <div class="edit-bar hidden" id="imageBar">
            <img id="imageBarThumb" class="ib-thumb" alt="待提交的截图">
            <span>图片已识别，可修改文字后提交</span>
            <button id="discardImageBtn" type="button" title="放弃这张图">×</button>
        </div>
```

在 `<style>` 里 `edit-bar` 相关规则旁新增：

```css
.ib-thumb { height: 28px; width: auto; border-radius: 4px; vertical-align: middle; margin-right: 8px; }
```

- [ ] **步骤 6：加待定条的显示/隐藏**

```js
function showPendingBar(cid) {
    const rec = pendingOf(cid);
    const bar = $('imageBar');
    if (!rec) { bar.classList.add('hidden'); return; }
    const im = $('imageBarThumb');
    im.src = rec.objectUrl;
    bar.classList.remove('hidden');
}

function hidePendingBar() { $('imageBar').classList.add('hidden'); }
```

- [ ] **步骤 7：改 `updateSend` 与 `handleKey`（禁用矩阵）**

`updateSend` 整段替换成：

```js
function updateSend() {
    const b = $('sendBtn');
    if (S.isStreaming) { b.classList.add('ok'); b.disabled = false; return; }
    // 识别中：没有流可停，按钮必须**不可点**，不能被 setSending 那套改成 ■ 停止
    if (S.reading) { b.classList.remove('ok'); b.disabled = true; return; }
    const has = $('msgInput').value.trim();
    b.classList.toggle('ok', !!has);
    b.disabled = !has;
}
```

`handleKey` 整段替换成（**仍然只发文字** —— 派发到 `submitWithImage` 是任务 4 的事，
本任务写下 `submitWithImage()` 就会在页面上留一个 `ReferenceError`）：

```js
// 流式输出中按 Enter 不打断回答（想停就点发送键或按 Esc），免得边打字边把回答掐了；
// 识别中按 Enter 同样不提交 —— 用户还没看到识别结果。
function handleKey(e) {
    if (e.key !== 'Enter' || e.shiftKey) return;
    e.preventDefault();
    if (S.isStreaming || S.reading) return;
    sendMsg();
}
```

`sendOrStop` **本任务不动**（保持 `if (S.isStreaming) stopStream(); else sendMsg();`），
任务 4 再把它和 `handleKey` 一起接到 `submitWithImage`。

- [ ] **步骤 8：把 `pendingImageNode` 改名为 `userBubbleNode`**

```js
// 提交阶段定位「刚 push 的那条用户气泡」：**对话 + 消息下标**（下标由 renderChat 写成 data-idx）。
// 切走了直接返回 null：那条气泡已经不在屏幕上，不许去动别人的 DOM
// （2026-11-30 最终审查 I1 的病根就是按「最后一条用户气泡」找）。
function userBubbleNode(cid, index) {
    if (S.activeCid !== cid) return null;
    return document.querySelector('#chatInner .msg.user[data-idx="' + index + '"]');
}
```

**删除** `setPendingImageText` 与 `removePendingImageBubble` 两个函数（连同它们的注释）。

- [ ] **步骤 9：实现 `recognizeImage`（只识别，不提问）**

把 `askWithImage` 整个函数替换成：

```js
// 选图 → 只识别 → 填进输入框。**绝不发起提问**：问句要等用户点 ↑ 或按 Enter。
async function recognizeImage(file) {
    if (S.reading) return toast('正在识别图片，请稍候');
    if (S.isStreaming || !isImageFile(file)) return;
    const cid = S.activeCid;              // 闭包里记下这次识别属于哪个对话
    const c = S.convs[cid];               // 同一份捕获：await 回来再读 S.activeCid 就可能读到别的对话
    if (!c || !(c.files||[]).length) return toast('请先上传文件', true);
    const inp = $('msgInput');
    const hint = inp.value.trim();

    S.reading = { cid };
    updateSend();
    let blob;
    try { blob = await compressImage(file); }
    catch(e) {
        S.reading = null; updateSend();
        return toast(e.message || '图片处理失败', true);
    }

    const form = new FormData();
    form.append('image', blob, 'shot.jpg');
    form.append('text', hint);
    form.append('session_id', S.sid);
    form.append('conv_id', cid);          // 必须用捕获的 cid，绝不再读一次 S.activeCid

    let question = null, err = null;
    try {
        const r = await fetch(API+'/api/ask/image/recognize', { method:'POST', body:form });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) err = d.error || '识别失败';
        else question = d.question;
    } catch(e) {
        err = e.message || '识别失败';
    } finally {
        S.reading = null;
    }
    if (err) { updateSend(); return toast(err, true); }   // 框内原有文字不动

    // 确认态再选一张 = 替换：先把旧的丢掉（连同它的 objectUrl）
    discardPending(cid);
    S.pending[cid] = { blob, text: question, objectUrl: URL.createObjectURL(blob) };
    // 识别期间用户可能切走了：结果照样写进原对话的 pending，切回来还在；
    // 但**不许**去动新对话的输入框。
    if (S.activeCid === cid) {
        inp.value = question;
        autoResize(inp);
        inp.focus();
        try { inp.setSelectionRange(question.length, question.length); } catch(e) {}
        showPendingBar(cid);
    }
    updateSend();
}
```

- [ ] **步骤 10：加 `dropPendingImage`（`×` 的行为），把三条入口改调 `recognizeImage`，并绑 `×`**

在 `recognizeImage` 下方新增 —— **必须写成具名函数**，`_extract_function` 切不出来内联箭头，
这条行为就没有真渲染守卫了：

```js
// 点 ×：丢弃待提交图 + 隐藏待定条 + 清空识别文字。此时图片还没落盘，所以不删任何文件。
// 没有待提交图时**一个字都不许动** —— 用户可能正在打一条普通提问。
function dropPendingImage() {
    const cid = S.activeCid;
    const had = discardPending(cid);
    hidePendingBar();
    if (!had) return;
    const inp = $('msgInput');
    inp.value = '';
    autoResize(inp);
    updateSend();
}
```

`bindEvents` 里：

```js
    $('imageInput').addEventListener('change', (e) => {
        const f = e.target.files && e.target.files[0];
        e.target.value = '';                      // 同一张图连选两次也要能触发
        if (f) recognizeImage(f);
    });
    $('discardImageBtn').addEventListener('click', dropPendingImage);
```

`onDrop` / `onPaste` 里两处 `askWithImage(img);` 改成 `recognizeImage(img);`。

- [ ] **步骤 11：运行测试验证通过**

运行：`.venv/Scripts/python.exe scripts/verify.py --tests tests/test_frontend_render.py tests/test_frontend.py --no-readme-check`
预期：`[3/3] pytest PASS（86 passed）` = `tests/test_frontend.py` 62（69 − 删 5 − 暂删 2 条 question_event）
+ `tests/test_frontend_render.py` 24（15 − 删 `rendered_caption` 组 3 + 新增 12）。
**`[1/3]` 必须显示 node v24.18.0** —— 前端真渲染守卫全靠它，没有 node 这组会 skip，PASS 是假的。

- [ ] **步骤 12：突变确认**

| 变异 | 预期 |
| --- | --- |
| `discardPending` 里删掉 `URL.revokeObjectURL` | `test_discard_releases_the_object_url` 红 |
| `discardPending` 里把 `delete S.pending[cid]` 写成 `S.pending = {}` | `test_pending_is_kept_per_conversation` 红 |
| `updateSend` 里删掉 `if (S.reading)` 分支 | `test_reading_disables_send_without_turning_it_into_stop` 红 |
| `handleKey` 里删掉 `S.reading` 早退 | `test_enter_does_not_submit_while_reading` 红 |
| `dropPendingImage` 里删掉 `inp.value = ''` | `test_discard_button_clears_the_recognized_text` 红 |
| `dropPendingImage` 里删掉 `if (!had) return;` | `test_discard_button_clears_the_recognized_text`（没有 pending 那条断言）红 |
| `recognizeImage` 里删掉赋值前的 `discardPending(cid)` | `test_picking_another_image_replaces_the_pending_one` 红 |
| `recognizeImage` 里把 `S.pending[cid]` 写成 `S.pending[S.activeCid]` | `test_image_question_keeps_the_captured_conversation_after_the_await` 红 |
| `userBubbleNode` 里删掉 `if (S.activeCid !== cid) return null;` | `test_bubble_locator_refuses_a_switched_conversation` 红 |

- [ ] **步骤 13：全量验证（verify.py）**

运行：`.venv/Scripts/python.exe scripts/verify.py`
预期：退出码 0，三行全 PASS；`[3/3] pytest PASS（987 passed）`（972 + 13 − 7 + 9）。

- [ ] **步骤 14：Commit**

```bash
git add src/templates/index.html tests/test_frontend.py tests/test_frontend_render.py
git commit -m "feat(截图提问): 前端识别态——只识别、填框、待定条，绝不自动提问

新增 S.pending（按对话存）/ S.reading（识别中标记）、imageBar 与 × 移除、
pendingOf / discardPending / savePendingText / restorePendingText / dropPendingImage。
禁用矩阵：识别中 ↑ 禁用且不变停止态、Enter 不提交、再选图被忽略。
待定气泡机制整体删除（pendingImageNode 改名 userBubbleNode 挪到提交阶段）。
提交态（submitWithImage）留到下一个提交，本提交 handleKey/sendOrStop 仍是纯文字发送，
所以页面上没有悬空引用。同时删 5 改 3 共 8 条钉着待定气泡的守卫，保证本提交独立绿。"
```

---

## 任务 4：前端提交态（带图提交 + 换地址 + 失败保留 pending）

**文件：**
- 修改：`src/templates/index.html`
- 测试：`tests/test_frontend.py`（改剩下的 2 条 `test_question_event_*` + 新增提交态守卫）、
  `tests/test_frontend_render.py`（新增按键派发守卫）

**交付：** 点 ↑ 或按 Enter 时把图和编辑后的文字一起提交；`question` 事件把缩略图换成取图端点；提交失败时**保留** pending 且**不销毁它的 blob URL**，用户改个措辞就能重试。

本任务同时把任务 3 故意留空的派发接上：`handleKey` / `sendOrStop` 改成「有待提交图就走 `submitWithImage`」。

- [ ] **步骤 1：编写失败的测试**

在 `tests/test_frontend.py` 末尾新增：

```python
def test_submit_never_touches_the_input_before_the_user_acts():
    """识别完成**不许**自动提交：这是本次改造的全部理由。

    变异确认：把 `recognizeImage` 里任何一行 `submitWithImage()` / `sendMsg()` 加回去，
    本用例必须变红。
    """
    src = _source_between("async function recognizeImage", "async function submitWithImage")
    assert "submitWithImage()" not in src, "识别完成不许自动提交"
    assert "sendMsg()" not in src, "识别完成不许自动发文字提问"
    assert "/api/ask/image/recognize" in src, "识别只打识别端点"
    assert "/api/chat" not in src, "识别阶段不许打提问端点"


def test_submit_failure_keeps_the_pending_image():
    """提交失败必须把图和文字还给用户 —— 否则改个措辞重试还要重走一遍读图。"""
    src = _source_between("async function submitWithImage", "function stopStream")
    assert re.search(r"S\.pending\[cid\]\s*=\s*rec", src), "失败时要把 pending 恢复回去"
    assert re.search(r"inp\.value\s*=\s*text", src), "失败时要把文字还回输入框"


def test_submit_transfers_object_url_ownership():
    """提交时 objectUrl 从 pending 交给那条消息：pending 记录删掉但**不许** revoke。

    提前 revoke 会让屏幕上那张缩略图立刻裂掉（服务端还没回话）。
    """
    src = _source_between("async function submitWithImage", "function stopStream")
    assert re.search(r"delete S\.pending\[cid\]", src), "提交后 pending 记录要清掉"
    before_event = src.split("d.type==='question'")[0]
    assert "revokeObjectURL" not in before_event, "question 事件之前不许回收 blob"


def test_failed_submit_does_not_revoke_the_restored_blob():
    """失败/中断后把 pending 还回去时，**不许**再把它的 objectUrl 回收掉。

    这条守的是 `finally` 里的 `if (!committed && !restored)`：少了 `!restored`，
    待定条会显示一张裂图，用户再点 ↑ 也是裂的。静态守卫只钉接线，
    语义正确性靠下面步骤 5 的突变确认。
    """
    src = _source_between("async function submitWithImage", "function stopStream")
    assert re.search(r"restored\s*=\s*true", src), "恢复 pending 时必须打 restored 标记"
    assert re.search(r"if\s*\(!committed\s*&&\s*!restored\)", src), \
        "finally 里回收 blob 必须排除「已还给用户」的情况"


def test_question_event_swaps_the_thumbnail_to_the_stored_image_in_place():
    """`question` 事件带回 {stored, mime} 后必须**就地**换地址，不许调 renderChat。

    renderChat 会把正在流式输出的 AI 气泡一起清掉。
    """
    src = _source_between("async function submitWithImage", "function stopStream")
    assert "userBubbleNode(cid," in src, "要按「对话 + 下标」定位那条气泡"
    assert "revokeObjectURL" in src, "换完地址要回收临时 blob"
    branch = _source_between("d.type==='question'", "d.type==='sources'")
    assert "renderChat()" not in branch, "流式期间不许调 renderChat"


def test_question_event_adopts_the_stored_image():
    """`question` 事件必须把 `{stored, mime}` 写进那条消息。

    留着 `{localUrl}` 的话「编辑重发一条图片提问」会过不了 `_image_payload` 白名单，图被静默丢掉。
    """
    src = _source_between("async function submitWithImage", "function stopStream")
    assert re.search(r"localMsg\.image\s*=\s*\{\s*stored:", src), \
        "必须换成 {stored, mime} 形状"
```

再在 `tests/test_frontend_render.py` 末尾补一条**按键派发**的真渲染守卫（任务 3 留给本任务的那半张矩阵）：

```python
# 有待提交图时，↑ 与 Enter 都必须走 submitWithImage ——「只有用户点了才提交」的另一半是
# 「点了要真的带图提交」。两个入口都钉，防只接了一个。
KEYS_HARNESS = r"""
const results = {};
const sent = [];
const S = { activeCid: 'c1', isStreaming: false, reading: null,
            pending: { c1: { blob: 'B', text: 'q', objectUrl: 'blob:1' } } };
function $(id) { return { value: '有字' }; }
function sendMsg() { sent.push('text'); }
function submitWithImage() { sent.push('image'); }
function stopStream() { sent.push('stop'); }

__FUNCTIONS__

handleKey({ key: 'Enter', shiftKey: false, preventDefault() {} });
results.enterWithPending = sent.slice();

sent.length = 0;
delete S.pending.c1;
handleKey({ key: 'Enter', shiftKey: false, preventDefault() {} });
results.enterWithoutPending = sent.slice();

sent.length = 0;
S.pending.c1 = { blob: 'B', text: 'q', objectUrl: 'blob:1' };
sendOrStop();
results.buttonWithPending = sent.slice();

sent.length = 0;
delete S.pending.c1;
sendOrStop();
results.buttonWithoutPending = sent.slice();

process.stdout.write(JSON.stringify(results));
"""


@pytest.fixture(scope="module")
def rendered_keys(tmp_path_factory):
    node = shutil.which("node")
    if node is None:
        pytest.skip("本机没有 node，跳过前端渲染测试（CI 的 ubuntu runner 自带 node）")
    source = INDEX.read_text(encoding="utf-8")
    functions = "\n\n".join([
        _extract_function(source, "pendingOf"),
        _extract_function(source, "handleKey"),
        _extract_function(source, "sendOrStop"),
    ])
    script = tmp_path_factory.mktemp("render-keys") / "harness.js"
    script.write_text(KEYS_HARNESS.replace("__FUNCTIONS__", functions), encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


def test_enter_submits_with_the_pending_image(rendered_keys):
    assert rendered_keys["enterWithPending"] == ["image"], \
        "有待提交图片时 Enter 必须走带图那条，不是纯文字那条"
    assert rendered_keys["enterWithoutPending"] == ["text"], "没有待提交图时 Enter 照常发文字"


def test_send_button_submits_with_the_pending_image(rendered_keys):
    assert rendered_keys["buttonWithPending"] == ["image"], \
        "有待提交图片时点 ↑ 必须带图提交"
    assert rendered_keys["buttonWithoutPending"] == ["text"]
```

- [ ] **步骤 2：运行测试验证失败**

运行：`.venv/Scripts/python.exe -m pytest tests/test_frontend.py -q -k "submit"`
预期：FAIL（`submitWithImage` 还不存在，`_source_between` 找不到起点会抛错）。
（红步骤用 `-k` 筛选用例，`verify.py --tests` 不支持 `-k`；绿步骤与全量走 `verify.py`。）

- [ ] **步骤 3：实现 `submitWithImage`**

在 `recognizeImage` 下方新增：

```js
// 点 ↑ / 按 Enter：有待提交图片就走这条 —— 把图和**用户改过的文字**一起提交。
async function submitWithImage() {
    const cid = S.activeCid;
    const rec = pendingOf(cid);
    const c = S.convs[cid];
    if (!rec || S.isStreaming || S.reading) return;
    if (!c || !(c.files||[]).length) return toast('请先上传文件', true);
    const inp = $('msgInput');
    const text = inp.value.trim();
    if (!text) return;

    // 图片提问之后不能再停在「编辑历史提问」状态：S.editIndex 还指着旧的那轮
    cancelEditMsg(true);

    S.isStreaming = true;
    const ac = new AbortController();
    S.activeStream = ac;
    setSending(true);

    // objectUrl 的所有权从 pending 转给这条消息：pending 记录删掉但**不** revoke，
    // 否则服务端还没回话时屏幕上那张缩略图就裂了。
    const localUrl = rec.objectUrl;
    delete S.pending[cid];
    const localMsg = { role:'user', content:text, time: Date.now()/1000,
                       image: { localUrl } };
    c.messages.push(localMsg);
    inp.value = ''; hidePendingBar(); updateSend(); autoResize(inp); renderChat();
    const idx = c.messages.length - 1;
    const node = userBubbleNode(cid, idx);

    const form = new FormData();
    form.append('image', rec.blob, 'shot.jpg');
    form.append('question', text);
    form.append('session_id', S.sid);
    form.append('conv_id', cid);

    const aib = appendStreamMsg();
    let full = '', aborted = false, refused = false, searchedFiles = 0;
    let sources = [], coverage = null, committed = false, restored = false;
    try {
        const r = await fetch(API+'/api/ask/image', { method:'POST', body:form, signal: ac.signal });
        if (!r.ok) {
            const e = await r.json().catch(()=>({}));
            const msg = e.error || '请求失败';
            const at = c.messages.indexOf(localMsg);
            if (at >= 0) c.messages.splice(at, 1);
            if (node) node.remove();
            aib.remove();
            // 提交没成立：把图和文字还给用户，改个措辞就能重试，不必重走一遍读图
            S.pending[cid] = rec;
            restored = true;              // 告诉 finally：这个 blob 还要用，别回收
            // 只有用户还停在原对话时才动输入框 —— 否则会把另一个对话的草稿覆盖掉
            if (S.activeCid === cid) {
                inp.value = text;
                showPendingBar(cid);
                autoResize(inp);
            }
            updateSend();
            toast(msg, true);
            return;
        }
        committed = true;
        const reader = r.body.getReader(); const dec = new TextDecoder(); let buf = '';
        while (true) {
            const {done, value} = await reader.read(); if (done) break;
            buf += dec.decode(value, {stream:true});
            const lines = buf.split('\n'); buf = lines.pop();
            for (const line of lines) {
                if (!line.startsWith('data: ')) continue;
                try { const d = JSON.parse(line.slice(6));
                    if (d.type==='question') {
                        // 服务端把这张图落盘后的 {stored, mime} 带回来了：就地换地址。
                        // 不许调 renderChat（会把正在输出的 AI 气泡一起清掉）。
                        if (d.image && typeof d.image.stored === 'string'
                            && typeof d.image.mime === 'string') {
                            localMsg.image = { stored: d.image.stored, mime: d.image.mime };
                            URL.revokeObjectURL(localUrl);
                            const link = node && node.querySelector('.msg-image');
                            if (link) {
                                const imgUrl = imageUrl(d.image.stored, cid);
                                link.href = imgUrl;
                                const im = link.querySelector('img');
                                if (im) im.src = imgUrl;
                            }
                        }
                    } else if (d.type==='sources') {
                        sources = Array.isArray(d.sources) ? d.sources : [];
                    } else if (d.type==='coverage') {
                        if (typeof d.covered === 'number' && typeof d.total === 'number') {
                            coverage = { file_name: d.file_name || '', covered: d.covered, total: d.total };
                            showCoverageTag(aib, coverage);
                            scrollDown();
                        }
                    } else if (d.type==='refused') {
                        refused = true;
                        if (typeof d.searched_files === 'number') searchedFiles = d.searched_files;
                        aib.innerHTML = toMd(full);
                        showRefusedTag(aib, searchedFiles);
                        scrollDown();
                    } else if (d.type==='token') {
                        full += d.content;
                        aib.innerHTML = toMd(full);
                        enhanceCodeBlocks(aib);
                        scrollDown();
                    }
                } catch(e) {}
            }
        }
    } catch(e) {
        if (e && e.name === 'AbortError') {
            aborted = true;
            // 中断也要把 pending 还给用户（下面 finally 之后那段），所以这里就先打标记：
            // 否则 finally 会把 localUrl 回收掉，接着还回去的就是个死地址（待定条裂图）。
            restored = true;
            if (full) { aib.innerHTML = toMd(full); enhanceCodeBlocks(aib); }
        } else {
            aib.innerHTML = '❌ ' + esc(e.message || '请求失败');
        }
    } finally {
        S.isStreaming = false;
        S.activeStream = null;
        setSending(false);
        // `!restored`：已经把 pending 还给用户了，这个 URL 还得继续显示待定条缩略图。
        // 少了它，失败后待定条就是一张裂图，用户再点 ↑ 也是裂的。
        if (!committed && !restored) URL.revokeObjectURL(localUrl);
    }

    if (aborted && !committed) {
        // 流没成立就被停掉：图和文字还给用户
        S.pending[cid] = rec;
        restored = true;
        if (S.activeCid === cid) {
            inp.value = text;
            showPendingBar(cid);
            autoResize(inp);
        }
        updateSend();
    }
    if (full.trim()) {
        const entry = { role:'assistant', content:full, time: Date.now()/1000 };
        if (aborted) entry.stopped = true;
        if (refused) { entry.refused = true; if (searchedFiles > 0) entry.searched_files = searchedFiles; }
        if (sources.length) entry.sources = sources;
        if (coverage) entry.coverage = coverage;
        c.messages.push(entry);
    }
    if (aborted) toast('已停止生成');
    renderChat();
}
```

接着把任务 3 故意留空的派发接上 —— `handleKey` 与 `sendOrStop` 整段替换成：

```js
// 流式输出中按 Enter 不打断回答（想停就点发送键或按 Esc），免得边打字边把回答掐了；
// 识别中按 Enter 同样不提交 —— 用户还没看到识别结果。
// 有待提交图片时走 submitWithImage：把图和用户改过的文字一起发出去。
function handleKey(e) {
    if (e.key !== 'Enter' || e.shiftKey) return;
    e.preventDefault();
    if (S.isStreaming || S.reading) return;
    if (pendingOf(S.activeCid)) submitWithImage(); else sendMsg();
}

function sendOrStop() {
    if (S.isStreaming) return stopStream();
    if (pendingOf(S.activeCid)) return submitWithImage();
    sendMsg();
}
```

- [ ] **步骤 4：运行测试验证通过**

运行：`.venv/Scripts/python.exe scripts/verify.py --tests tests/test_frontend_render.py tests/test_frontend.py --no-readme-check`
预期：`[3/3] pytest PASS（94 passed）` = `tests/test_frontend.py` 68（62 + 加回 2 条 question_event + 新增 4 条提交态）
+ `tests/test_frontend_render.py` 26（24 + 2 条按键派发）。

- [ ] **步骤 5：突变确认**

| 变异 | 预期 |
| --- | --- |
| 在 `recognizeImage` 末尾加一行 `submitWithImage();` | `test_submit_never_touches_the_input_before_the_user_acts` 红 |
| 把 `S.pending[cid] = rec;`（失败分支）删掉 | `test_submit_failure_keeps_the_pending_image` 红 |
| 把 `delete S.pending[cid];` 改成 `discardPending(cid);`（会提前 revoke） | `test_submit_transfers_object_url_ownership` 红 |
| 把 `if (!committed && !restored)` 改回 `if (!committed)` | `test_failed_submit_does_not_revoke_the_restored_blob` 红；再手动走一遍失败路径，确认待定条缩略图**没有**裂 |
| 删掉 `catch` 里 `AbortError` 分支的 `restored = true` | 手动走「提交后立刻点 ■ 停止」，确认待定条缩略图**没有**裂（`finally` 在恢复 pending **之前**跑，漏了这行只会表现在中断路径上） |
| `handleKey` 里把 `submitWithImage()` 写回 `sendMsg()` | `test_enter_submits_with_the_pending_image` 红 |
| `sendOrStop` 里把 `submitWithImage()` 删掉 | `test_send_button_submits_with_the_pending_image` 红 |
| 把 `userBubbleNode(cid, idx)` 换成按「最后一条用户气泡」找 | 手动验证：切走对话后提交会动别人的 DOM（真渲染守卫 `test_bubble_locator_refuses_a_switched_conversation` 已钉住定位函数本身） |

- [ ] **步骤 6：全量验证（verify.py）**

运行：`.venv/Scripts/python.exe scripts/verify.py`
预期：退出码 0，三行全 PASS；`[3/3] pytest PASS（995 passed）`（987 + 8）。

- [ ] **步骤 7：Commit**

```bash
git add src/templates/index.html tests/test_frontend.py
git commit -m "feat(截图提问): 提交态——点 ↑ 或按 Enter 才带图提交

submitWithImage 把图和用户改过的文字一起 POST /api/ask/image；
question 事件就地换缩略图地址（不调 renderChat）。
提交失败 / 被中断时把 pending 和文字还给用户，改个措辞就能重试，
不必重走一遍读图。objectUrl 所有权在提交时才从 pending 转给消息；
恢复 pending 时打 restored 标记，finally 不再误回收那个 blob（否则待定条裂图）。
handleKey / sendOrStop 接到 submitWithImage（任务 3 故意留空的派发）。"
```

---

## 任务 5：切对话交接 + 编辑历史互斥

**文件：**
- 修改：`src/templates/index.html`
- 测试：`tests/test_frontend_render.py`

**交付：** 切走对话时待提交图留在原对话（文字存回 pending、框清空），切回来恢复；无 pending 的对话**不受影响**（保住今天「草稿跨对话不丢」的现状）。点历史提问的「编辑」时丢弃 pending。

- [ ] **步骤 1：编写失败的真渲染测试**

在 `tests/test_frontend_render.py` 末尾新增：

```python
SWITCH_HARNESS = r"""
const results = {};
const revoked = [];
const URL = { revokeObjectURL(u) { revoked.push(u); } };
const S = {
    pending: {}, reading: null, isStreaming: false, activeCid: 'c1',
    editIndex: null, editImage: null,
    // startEditMsg 真源码会读 S.convs[S.activeCid].messages[index]，缺了直接抛
    convs: { c1: { messages: [{ role: 'user', content: '旧提问', image: null }] } },
};
const els = {
    msgInput: { value: '框里的字', focus() {} },
    editBar: { classList: { add() {}, remove() {} } },
    sendBtn: { disabled: false, classList: { add() {}, remove() {}, toggle() {} } },
};
function $(id) { return els[id]; }
function autoResize() {}
function updateSend() {}
const calls = [];
function showPendingBar(cid) { calls.push('show:' + cid); }
function hidePendingBar() { calls.push('hide'); }
function cancelEditMsg() { S.editIndex = null; }
function toast(m) { calls.push('toast:' + m); }

__FUNCTIONS__

// 有 pending：切走要存文字 + 清框
S.pending.c1 = { blob: 'B', text: '识别问句', objectUrl: 'blob:1' };
onLeaveConversation('c1');
results.savedText = S.pending.c1.text;
results.boxAfterLeave = els.msgInput.value;
results.hideCalled = calls.indexOf('hide') >= 0;

// 切回：恢复文字 + 显示待定条
onEnterConversation('c1');
results.boxAfterEnter = els.msgInput.value;
results.showCalled = calls.indexOf('show:c1') >= 0;

// 无 pending 的对话：框**不许被动**（保住草稿跨对话不丢的现状）
els.msgInput.value = 'B 对话的草稿';
onLeaveConversation('c2');
results.draftKeptOnLeave = els.msgInput.value;
onEnterConversation('c2');
results.draftKeptOnEnter = els.msgInput.value;

// 编辑历史提问：有 pending 就丢弃
S.pending.c1 = { blob: 'B', text: '识别问句', objectUrl: 'blob:2' };
revoked.length = 0;
calls.length = 0;
S.activeCid = 'c1';
startEditMsg(0);
results.pendingAfterEdit = pendingOf('c1') === null;
results.revokedOnEdit = revoked.slice();
results.toastOnEdit = calls.filter(c => c.indexOf('toast:') === 0);
results.editIndexSet = S.editIndex === 0;

process.stdout.write(JSON.stringify(results));
"""


@pytest.fixture(scope="module")
def rendered_switch(tmp_path_factory):
    node = shutil.which("node")
    if node is None:
        pytest.skip("本机没有 node，跳过前端渲染测试（CI 的 ubuntu runner 自带 node）")
    source = INDEX.read_text(encoding="utf-8")
    functions = "\n\n".join([
        _extract_function(source, "pendingOf"),
        _extract_function(source, "discardPending"),
        _extract_function(source, "savePendingText"),
        _extract_function(source, "restorePendingText"),
        _extract_function(source, "onLeaveConversation"),
        _extract_function(source, "onEnterConversation"),
        _extract_function(source, "startEditMsg"),
    ])
    script = tmp_path_factory.mktemp("render-switch") / "harness.js"
    script.write_text(SWITCH_HARNESS.replace("__FUNCTIONS__", functions), encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


def test_leaving_a_conversation_with_pending_saves_the_edited_text(rendered_switch):
    """切走时把框里（可能已被用户改过）的文字存回 pending，并清空框。"""
    assert rendered_switch["savedText"] == "框里的字"
    assert rendered_switch["boxAfterLeave"] == ""
    assert rendered_switch["hideCalled"] is True


def test_returning_restores_the_pending_text_and_bar(rendered_switch):
    assert rendered_switch["boxAfterEnter"] == "识别问句"
    assert rendered_switch["showCalled"] is True


def test_a_conversation_without_pending_keeps_its_draft(rendered_switch):
    """**不许制造回归**：今天草稿跨对话不丢，没有 pending 时一个字都不许动。"""
    assert rendered_switch["draftKeptOnLeave"] == "B 对话的草稿"
    assert rendered_switch["draftKeptOnEnter"] == "B 对话的草稿"


def test_editing_history_discards_the_pending_image(rendered_switch):
    """编辑历史提问与 pending 互斥：两者都要改写同一轮消息。"""
    assert rendered_switch["pendingAfterEdit"] is True
    assert rendered_switch["revokedOnEdit"] == ["blob:2"], "丢弃时必须回收 objectUrl"
    assert any("放弃" in t for t in rendered_switch["toastOnEdit"]), "要出声，不能静默丢"
    assert rendered_switch["editIndexSet"] is True, "编辑态本身必须照常建立"
```

- [ ] **步骤 2：运行测试验证失败**

运行：`.venv/Scripts/python.exe -m pytest tests/test_frontend_render.py -q -k "switch or pending or draft or history"`
预期：FAIL（`onLeaveConversation` / `onEnterConversation` 还不存在）。
（红步骤用 `-k` 筛选用例，`verify.py --tests` 不支持 `-k`；绿步骤与全量走 `verify.py`。）

- [ ] **步骤 3：实现两个交接函数**

在 `pendingOf` 那一组下方新增：

```js
// 切走对话：有 pending 就把框里（可能已改过）的文字存回去并清框；**没有 pending 就一个字都不动**
// （保住「草稿跨对话不丢」的现状，不制造回归）。
function onLeaveConversation(cid) {
    if (!pendingOf(cid)) return;
    savePendingText(cid, $('msgInput').value);
    $('msgInput').value = '';
    autoResize($('msgInput'));
    hidePendingBar();
}

// 切回对话：有 pending 就把文字和待定条恢复回来；没有就不动框。
function onEnterConversation(cid) {
    const text = restorePendingText(cid);
    if (text === null) return;
    const inp = $('msgInput');
    inp.value = text;
    autoResize(inp);
    showPendingBar(cid);
    updateSend();
}
```

- [ ] **步骤 4：接进 `switchConv`**

`switchConv` 里 `cancelEditMsg(true);` 之后、`S.activeCid = id;` 之前加一行：

```js
    onLeaveConversation(S.activeCid);
```

`S.activeCid = id;` 之后、加载会话数据之后加一行：

```js
    onEnterConversation(id);
```

- [ ] **步骤 5：`startEditMsg` 丢弃 pending**

先读现有 `startEditMsg`（`src/templates/index.html` 里 `function startEditMsg(index)`），把丢弃逻辑加在**编辑真正成立之后** —— 也就是 `if (!m || m.role !== 'user') return;` 那道早退**之后**、`S.editIndex = index;` **之前**：

```js
    // 编辑历史提问与待提交图片互斥：两者都要改写同一轮消息（truncate_to 截断 vs 新增一轮）。
    // 放在 m 的早退之后：点一条不存在 / 非用户消息的「编辑」不该白白丢掉 pending。
    const pendCid = S.activeCid;
    if (pendingOf(pendCid)) {
        discardPending(pendCid);
        hidePendingBar();
        toast('已放弃待提交的图片');
    }
```

注意：**不要**改 `startEditMsg` 的签名（harness 与既有守卫都按 `startEditMsg(index)` 调用）。

- [ ] **步骤 6：运行测试验证通过**

运行：`.venv/Scripts/python.exe scripts/verify.py --tests tests/test_frontend_render.py --no-readme-check`
预期：`[3/3] pytest PASS（30 passed）`（26 + 4）。

- [ ] **步骤 7：突变确认**

| 变异 | 预期 |
| --- | --- |
| `onLeaveConversation` 去掉 `if (!pendingOf(cid)) return;` 早退 | `test_a_conversation_without_pending_keeps_its_draft` 红 |
| `onLeaveConversation` 里不调 `savePendingText` | `test_leaving_a_conversation_with_pending_saves_the_edited_text` 红 |
| `onEnterConversation` 里不调 `showPendingBar` | `test_returning_restores_the_pending_text_and_bar` 红 |
| `startEditMsg` 里删掉 `discardPending(pendCid)` | `test_editing_history_discards_the_pending_image` 红 |
| `startEditMsg` 里删掉 `toast(...)` | `test_editing_history_discards_the_pending_image` 红 |

- [ ] **步骤 8：全量验证（verify.py）**

运行：`.venv/Scripts/python.exe scripts/verify.py`
预期：退出码 0，三行全 PASS；`[3/3] pytest PASS（999 passed）`（995 + 4）。

- [ ] **步骤 9：Commit**

```bash
git add src/templates/index.html tests/test_frontend_render.py
git commit -m "feat(截图提问): 切对话保留待提交图 + 编辑历史提问时丢弃

切走时把框内文字存回 pending[cid] 并清框，切回时恢复文字与待定条；
没有 pending 的对话一个字都不动（保住草稿跨对话不丢的现状）。
点历史提问的编辑时丢弃 pending 并出声——两者都要改写同一轮消息。"
```

---

## 任务 6：收尾（文档同步 + 全量验证）

**文件：**
- 修改：`AGENTS.md`（第 47 行）
- 修改：`README.md`（`sync_readme.py --write` 自动）
- 创建：`docs/session-log/<当天日期>-image-question-confirm.md` + 改 `docs/session-log/INDEX.md`
- 修改：`MEMORY.md`（现状 / 待办那两段）

- [ ] **步骤 1：改 `AGENTS.md` 路由数**

把第 47 行 `| \`server.py\` | FastAPI 应用：17 个路由 |` 改成：

```markdown
| `server.py` | FastAPI 应用：18 个路由 |
```

- [ ] **步骤 2：同步 README**

运行：`.venv/Scripts/python.exe scripts/sync_readme.py --write`
预期：打印同步了哪些块（测试条数会变）。

- [ ] **步骤 3：确认 README 同步守卫绿**

运行：`.venv/Scripts/python.exe scripts/sync_readme.py --check`
预期：退出码 0。

- [ ] **步骤 4：全量验证（verify.py）**

运行：`.venv/Scripts/python.exe scripts/verify.py`
预期：退出码 0，三行全 PASS（环境自检 / README 同步 / pytest），`[3/3] pytest PASS（999 passed）`。

条数**以实际输出为准**，别硬凑；预算（2026-12-18 基线 972）：

| 阶段 | 变化 | 累计 |
| --- | --- | --- |
| 基线 | — | 972 |
| 任务 1 | +13（新增 recognize：10 个函数，其中 1 个参数化出 4 条） | 985 |
| 任务 2 | 净 0（删 hint / unreadable / vision_failure 3 条，新增 submit 3 条） | 985 |
| 任务 3 | 净 +2（`test_frontend.py` −7：删 5 + 暂删 2 条 question_event；`test_frontend_render.py` +9：删 `rendered_caption` 组 3 + 新增 12） | 987 |
| 任务 4 | +8（`test_frontend.py` +6：加回 2 条 question_event + 新增 4 条提交态；`test_frontend_render.py` +2 条按键派发） | 995 |
| 任务 5 | +4（切对话交接 4 条） | 999 |

`scripts/sync_readme.py --write` 会把 **999** 写进 README 的 `AUTO:test-count`；写错或忘了同步，
`verify.py` 的 `[2/3] README 同步` 会 FAIL（等同 CI 的 `--check`）。

- [ ] **步骤 5：按规格 §8 逐条走一遍验收判据**

12 条判据逐条手动或用脚本确认，特别是这几条**只能手动**的：

- 判据 1：选图后会话里不出现气泡，Network 面板里 `/api/chat` 与 `/api/ask/image` 零请求
- 判据 3：识别中 ↑ 禁用且不是 `■`
- 判据 5：提交后刷新页面，缩略图仍可回看
- 判据 8：切走再切回，识别文字与待定图都还在

- [ ] **步骤 6：Commit**

```bash
git add AGENTS.md README.md
git commit -m "docs(截图提问): 路由数 17 → 18 + README 自动块同步"
```

- [ ] **步骤 7：归档（仓库惯例，别省）**

先跑 `Get-Date` 拿**今天**的日期（这个项目踩过「跨天续开按印象写日期」的坑，日期不能凭记忆写），
然后照上几轮的格式写归档篇：标题、轮次、改了什么、关键取舍（配额 2 次 / 不持久化 / 草稿覆盖的已知边界）、
**结束状态**（HEAD 哈希、`verify.py` 输出的 passed 条数、分支名）、以及"下一步"。同时更新 `docs/session-log/INDEX.md`
与仓库根 `MEMORY.md` 的现状/待办两段。

```bash
git add docs/session-log MEMORY.md
git commit -m "docs(截图提问): 会话日志归档——识别→确认→提交两段式"
```

---

## 完成后

按 `AGENTS.md` 第 6 节，合并前三件事顺序不能乱：① 在**合并结果**上重跑全量 `.venv/Scripts/python.exe scripts/verify.py`（退出码 0，含 README 同步检查）；② 再改 version + 写 release notes + 打标签发版；③ 回读 Release / 远端标签 / 附件。

**推送按用户当次的要求来 —— 本计划不包含 push。**
