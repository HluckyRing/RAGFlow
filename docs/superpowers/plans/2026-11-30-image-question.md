# 截图提问（图片当提问输入）实现计划

> **面向 AI 代理的工作者：** 必需子技能：使用 superpowers:subagent-driven-development（推荐）或 superpowers:executing-plans 逐任务实现此计划。步骤使用复选框（`- [ ]`）语法来跟踪进度。

**目标：** 用户点 `🖼️` 或粘贴/拖进一张截图，图片被读成一条检索问句，之后走与打字提问**完全相同**的检索、拒答、来源、SSE 链路。

**架构：** 新增 `src/vision.py` 承担唯一的新能力（图 → 问句，一次关思考的视觉调用）。`server.chat()` 里「检索 → 拒答 → 落盘 → SSE」那一段抽成 `_answer_question()`，由 `/api/chat` 与新增的 `/api/ask/image` 共用。图片落进会话自己的上传目录，消息上带 `image` 字段，历史气泡按需取回缩略图。设计文档见 `docs/superpowers/specs/2026-11-30-image-question-design.md`。

**技术栈：** FastAPI + `openai` 客户端（`image_url` 走 base64 data URL）+ 原生 JS（canvas 压缩）+ pytest（`TestClient` + `SimpleNamespace` 假客户端）。

**两条实现期澄清（设计文档没写死、这里定下来）：**

1. **SSE 新增一条 `question` 事件**，只在图片提问时推、且**先于任何 token**。理由：气泡正文要显示服务端转写出的问句，而前端在流开始前并不知道它是什么。不推这条事件就得在流结束后重新拉一次会话，多一次往返且会和流式气泡打架。
2. **`/api/chat` 的 `image` 字段必须严格白名单校验**（`stored` 必须匹配 `_STORED_NAME`、`mime` 必须是允许的三种之一），否则客户端可以在状态文件里塞任意字符串。非法值一律丢弃、不落盘。

---

## 文件结构

| 文件 | 职责 | 动作 |
| --- | --- | --- |
| `src/vision.py` | **唯一的新能力**：一张图 → 一条检索问句。不含任何路由、不碰状态 | 创建 |
| `src/config.py` | 三个新配置项（图片上限、读图预算、读图模型） | 修改（`build_client` 之前） |
| `src/server.py` | 抽出 `_answer_question()`；新增 `/api/ask/image`、`GET …/images/{stored}`；`/api/chat` 接受 `image` 透传 | 修改 |
| `src/templates/index.html` | 🖼️ 按钮、压缩、提交、读图态、缩略图、`question` 事件、导出 | 修改 |
| `.env.example` | 三个新变量 | 修改 |
| `tests/test_vision.py` | 读图单元（9 条纪律 / 13 个用例） | 创建 |
| `tests/test_image_question.py` | 图片提问端点的成功/失败/越权/限流 | 创建 |
| `tests/test_frontend.py` | 前端静态守卫（沿用现有风格） | 修改 |

`src/server.py` 已经 1230 行，但本次只往里加两个端点 + 抽一个函数，**不做拆分**——拆分是另一件事，混进来会让这次改动没法单独 review。

---

## 任务 1：配置项 + 读图能力（`src/vision.py`）

**文件：**
- 创建：`src/vision.py`
- 修改：`src/config.py`（在 `def build_client(...)` 之前加一段）
- 修改：`.env.example:97`（`# LLM_TIMEOUT=60` 之后）
- 测试：`tests/test_vision.py`

- [ ] **步骤 1：编写失败的测试**

```python
# -*- coding: utf-8 -*-
"""读图能力的纪律（2026-11-30）。

这个文件守四件事：
1. 图必须走 base64 data URL 进 `image_url`，不是文本、不是文件路径；
2. **必须关思考**——`deepseek-flash` 是推理模型，不关思考时小 `max_tokens`
   会被 `reasoning_content` 吃光、`content` 返回空串（2026-11-30 实测：
   max_tokens=64 时零字符输出）；
3. 读不到字必须返回 `None`，不许把 `NONE`、空串、一串标点当成问句传下去；
4. 异常一律上抛——由端点转成 502。读图失败绝不许悄悄退化成空问句。
"""
from types import SimpleNamespace

import pytest

import src.vision as vision


def _fake_client(monkeypatch, content="什么是霍尔效应？", boom=False):
    completions = SimpleNamespace(calls=[])

    def create(**kwargs):
        completions.calls.append(kwargs)
        if boom:
            raise RuntimeError("网关 500")
        return SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content=content))])

    completions.create = create
    monkeypatch.setattr(vision, "client", SimpleNamespace(
        chat=SimpleNamespace(completions=completions)))
    return completions


PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


def test_reads_a_question_out_of_the_image(monkeypatch):
    _fake_client(monkeypatch, "什么是霍尔效应？")
    assert vision.question_from_image(PNG, "image/png") == "什么是霍尔效应？"


def test_image_rides_as_a_base64_data_url(monkeypatch):
    completions = _fake_client(monkeypatch)
    vision.question_from_image(PNG, "image/png")
    content = completions.calls[0]["messages"][0]["content"]
    assert content[0]["type"] == "text"
    assert content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_thinking_is_disabled_and_the_budget_is_small(monkeypatch):
    completions = _fake_client(monkeypatch)
    vision.question_from_image(PNG, "image/png")
    call = completions.calls[0]
    assert call["extra_body"] == {"thinking": {"type": "disabled"}}
    assert call["max_tokens"] == vision.IMAGE_VISION_MAX_TOKENS
    assert call["temperature"] == 0


def test_none_sentinel_means_no_text(monkeypatch):
    _fake_client(monkeypatch, "NONE")
    assert vision.question_from_image(PNG, "image/png") is None


@pytest.mark.parametrize("raw", ["", "   ", "。、！", "*NONE*", "```"])
def test_blank_or_punctuation_only_returns_none(monkeypatch, raw):
    _fake_client(monkeypatch, raw)
    assert vision.question_from_image(PNG, "image/png") is None


def test_the_hint_is_folded_into_the_prompt(monkeypatch):
    completions = _fake_client(monkeypatch)
    vision.question_from_image(PNG, "image/png", hint="这题选哪个")
    prompt = completions.calls[0]["messages"][0]["content"][0]["text"]
    assert "这题选哪个" in prompt


def test_empty_image_short_circuits_without_calling_the_model(monkeypatch):
    completions = _fake_client(monkeypatch)
    assert vision.question_from_image(b"", "image/png") is None
    assert completions.calls == []


def test_errors_propagate(monkeypatch):
    _fake_client(monkeypatch, boom=True)
    with pytest.raises(RuntimeError):
        vision.question_from_image(PNG, "image/png")


def test_missing_api_key_raises_a_readable_error(monkeypatch):
    monkeypatch.setattr(vision, "client", None)
    with pytest.raises(RuntimeError):
        vision.question_from_image(PNG, "image/png")
```

- [ ] **步骤 2：运行测试验证失败**

运行：`.venv\Scripts\python.exe -m pytest tests/test_vision.py -v`
预期：全部 FAIL，报 `ModuleNotFoundError: No module named 'src.vision'`

- [ ] **步骤 3：写最少实现**

在 `src/config.py` 的 `def build_client(api_key, base_url, timeout):` **之前**插入：

```python
# 截图提问（2026-11-30）：图片只是一种「输入法」——读成一条问句后走原链路。
# 读图用的是同一个 OpenAI 兼容客户端，2026-11-30 实测 `deepseek-flash` 直接吃
# `image_url`（base64 data URL）并正确读出图内文字，所以没有第二个厂商、没有本地 OCR。
IMAGE_MAX_MB = int(os.getenv("IMAGE_MAX_MB", "10"))
IMAGE_MAX_BYTES = IMAGE_MAX_MB * 1024 * 1024
# 读图是「抽取」不是「创作」：关思考 + 小预算（仓库里 answerability / decompose 同口径）。
# 200 是够写一条完整问句的余量，比这更小的值会被 reasoning 之外的尾巴挤掉。
IMAGE_VISION_MAX_TOKENS = int(os.getenv("IMAGE_VISION_MAX_TOKENS", "200"))
# 留一个换模型的口子，空 = 沿用 MODEL_NAME（问答与读图用同一个模型）
IMAGE_VISION_MODEL = os.getenv("IMAGE_VISION_MODEL", "").strip()
```

创建 `src/vision.py`：

```python
# -*- coding: utf-8 -*-
"""把一张截图读成一条可用于检索的问句。

只做这一件事。图片不进知识库、不参与检索 —— 它只是「打字」之外的另一种输入法，
之后整条链路（拆问 / HyDE / 融合 / 范围过滤 / 拒答）与打字提问逐位相同。

**为什么必须关思考**（2026-11-30 实测）：`deepseek-flash` 是推理模型，不关思考时
`max_tokens` 会先被 `reasoning_content` 吃掉 —— 实测 `max_tokens=64` 时 `content`
是空串，64 个 token 全花在思考上。仓库里 `answerability.py` / `retrieval.py` /
`decompose.py` 早就是这个口径。

**为什么用 `NONE` 哨兵而不是空串**：读不到字必须能**明确**区分于「模型返回了个空」。
靠猜空串会把一堆退化情况混成一种，日志里查不出到底是哪种。
"""
import base64
import logging

from src.config import (client, MODEL_NAME, IMAGE_VISION_MAX_TOKENS,
                        IMAGE_VISION_MODEL)

logger = logging.getLogger("ai_rag.vision")

# 图里读不到任何文字时，模型只输出这个词
NO_TEXT = "NONE"

_VISION_PROMPT = """这张图里有用户的提问。请把它整理成一句可以直接拿去检索知识库的提问。

规则：
- 图里是问题：原样保留实体、数字、公式符号、题号与选项要点，不要自己加解释、不要改数字。
- 图里不是问题（只是一段内容）：把它转成一个针对这段内容的具体提问。
- 只输出提问本身，不要加「问题是」「图片显示」这类前缀，不要用 markdown。
- 图里读不到任何文字：只输出 NONE。"""


def _has_readable_text(text):
    """去掉标点后还有没有实义字符（中文、字母、数字都算）。"""
    return any(ch.isalnum() for ch in text)


def question_from_image(data, mime, hint=""):
    """一张图 → 一条检索问句。读不到字返回 None，调用失败直接抛异常。

    异常刻意不在这里吞掉：端点要据此回 502 并删掉已经落盘的图片，
    悄悄返回空串会把「读图失败」伪装成「图片里没有字」。
    """
    if client is None:
        raise RuntimeError("未配置 API_KEY：读图需要大模型")
    if not data:
        return None

    prompt = _VISION_PROMPT
    if hint and hint.strip():
        prompt += f"\n\n用户的补充说明（要一并体现进提问里）：{hint.strip()}"

    data_url = "data:%s;base64,%s" % (mime, base64.b64encode(data).decode("ascii"))
    response = client.chat.completions.create(
        model=IMAGE_VISION_MODEL or MODEL_NAME,
        messages=[{"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": data_url}},
        ]}],
        temperature=0,
        max_tokens=IMAGE_VISION_MAX_TOKENS,
        extra_body={"thinking": {"type": "disabled"}},
    )
    raw = (response.choices[0].message.content or "").strip()
    cleaned = raw.strip("*`").strip()
    if not cleaned or cleaned.upper() == NO_TEXT or not _has_readable_text(cleaned):
        logger.info("读图没读到可用文字（原始返回 %r）", raw[:60])
        return None
    return cleaned
```

在 `.env.example` 第 97 行（`# LLM_TIMEOUT=60`）**之后**插入：

```
# 截图提问：单张图片的大小上限（MB，默认 10）。与 MAX_UPLOAD_MB 不同 ——
# 那个是「一次上传文档的整批上限」，这个是「一张提问截图」的上限。
# IMAGE_MAX_MB=10
# 读图调用的输出预算（默认 200）。读图走「关思考」口径，这点预算够写一条完整问句。
# IMAGE_VISION_MAX_TOKENS=200
# 读图用的模型（默认空 = 沿用 MODEL_NAME）。问答与读图用同一个模型即可。
# IMAGE_VISION_MODEL=""
```

- [ ] **步骤 4：运行测试验证通过**

运行：`.venv\Scripts\python.exe -m pytest tests/test_vision.py -v`
预期：13 passed

- [ ] **步骤 5：跑一遍仓库守卫**

运行：`.venv\Scripts\python.exe -m pytest tests/test_repo_hygiene.py tests/test_config.py -v`
预期：全 PASS（`test_repo_hygiene` 会检查「`.env.example` 里每个变量都真的有人读」）

- [ ] **步骤 6：Commit**

```bash
git add src/vision.py src/config.py .env.example tests/test_vision.py
git commit -m "feat(截图提问): 读图能力——一张图读成一条检索问句（关思考 + NONE 哨兵）"
```

---

## 任务 2：把「问句 → 回答」抽成共享函数（纯重构，行为不变）

**文件：**
- 修改：`src/server.py:1136-1229`（`async def chat(...)` 的函数体）
- 测试：`tests/test_chat_flow.py`（只跑，不改）

这个任务**不新增任何行为**：抽完之后 `/api/chat` 的每一个响应都要与抽之前逐位相同。判据就是现有 `tests/test_chat_flow.py` 与 `tests/test_refusal.py` 全绿。

- [ ] **步骤 1：先跑一遍基线，确认现在是绿的**

运行：`.venv\Scripts\python.exe -m pytest tests/test_chat_flow.py tests/test_refusal.py tests/test_partial_answer.py -v`
预期：全 PASS（这是重构的对照基线，重构后必须一模一样）

- [ ] **步骤 2：在 `async def chat(...)` 之前插入共享函数**

```python
async def _answer_question(sid, sess, conv_id, question, image=None, truncate_to=None):
    """问句 → 检索 → 拒答判定 → 落盘 → SSE 流。

    打字提问与图片提问共用这一段，唯一差别是 `question` 从哪来（输入框 / 读图）。
    抽出来是为了让「图片提问」不可能悄悄漏掉某一步——复制一份的下场是两份迟早跑偏，
    改了一个阈值只改了一边。

    `image` 只是**落盘用**的元信息（{"stored": ..., "mime": ...}），这里不读图。
    """
    conv = sess.get("conversations", {}).get(conv_id)
    if not conv:
        return JSONResponse({"error": "对话不存在"}, status_code=400)
    if not conv.get("files"):
        return JSONResponse({"error": "请先上传文件"}, status_code=400)

    stored = list(conv.get("messages", []))
    if truncate_to is not None:
        if truncate_to < 0 or truncate_to > len(stored):
            return JSONResponse(
                {"error": f"truncate_to 超出消息范围（0-{len(stored)}）"}, status_code=400)
        stored = stored[:truncate_to]

    # 取快照：此刻【不含】当前提问，所以 resolve_query 里的上一轮就是 [-1]。
    history = list(stored)
    search_query = resolve_query(question, history)
    file_count = len(conv.get("files", []))
    dynamic_top_k = max(10, file_count * 3)
    files = [(f.get("file_name", ""), f.get("file_text", ""))
             for f in (conv.get("files") or [])]
    coverage_report = {}
    context, used = await run_in_threadpool(
        retrieve_and_build_context, search_query, _conv_full_text(conv),
        conv["collection"], conv["use_vector"], dynamic_top_k, files,
        _decomposer(), history, coverage_report,
    )
    if not context:
        return JSONResponse({"error": "未找到相关内容"}, status_code=400)
    if answerability.ANSWERABILITY_ENABLED:
        verdict = await run_in_threadpool(
            answerability.judge_answerable, search_query, context)
        if verdict is False:
            logger.info("可答性判断：材料不足以回答，按「未找到相关内容」拒答（问题=%s）",
                        search_query[:40])
            return JSONResponse({"error": "未找到相关内容"}, status_code=400)

    # 来源只从前端拿到的东西里来（去重后的文件+页），前端不自己推断
    sources = source_list(used)
    searched_files = len({item.get("file_name") for item in (used or [])
                          if isinstance(item, dict) and item.get("file_name")})

    # 检索成功才把提问写进历史（带 truncate_to 时同时覆盖旧轮次），
    # 所以「没检索到内容」的提问依然不会入库。
    entry = {"role": "user", "content": question}
    if image:
        entry["image"] = image
    if not await run_in_threadpool(_append_message, sid, conv_id, entry, truncate_to):
        return JSONResponse({"error": "对话不存在"}, status_code=400)

    return StreamingResponse(
        _chat_stream(sid, conv_id, question, context, history, sources, searched_files,
                     coverage_report or None),
        media_type="text/event-stream")
```

- [ ] **步骤 3：把 `chat()` 的函数体改成「校验 + 调用」**

`async def chat(request: Request):` 的整个函数体替换为：

```python
async def chat(request: Request):
    data = await request.json()
    question = data.get("question", "").strip()
    session_id = data.get("session_id", "")
    conv_id = data.get("conv_id", "")
    truncate_to = data.get("truncate_to")
    if not question or not session_id:
        return JSONResponse({"error": "缺少参数"}, status_code=400)

    # 限流放在最前面（早于任何检索/落盘/模型调用）：被刷时连 embedding 都不该跑
    client_key = request.client.host if request.client else "unknown"
    if not _chat_limiter.allow(client_key):
        wait = max(1, int(_chat_limiter.retry_after(client_key)))
        return JSONResponse(
            {"error": f"请求过于频繁，请 {wait} 秒后再试"
                      f"（每 {int(config.CHAT_RATE_WINDOW)} 秒最多 {config.CHAT_RATE_LIMIT} 次提问）"},
            status_code=429, headers={"Retry-After": str(wait)})
    if truncate_to is not None and (isinstance(truncate_to, bool) or not isinstance(truncate_to, int)):
        return JSONResponse({"error": "truncate_to 必须是整数"}, status_code=400)

    sid, sess = await run_in_threadpool(_session_or_403, request, session_id)
    return await _answer_question(sid, sess, conv_id, question,
                                  truncate_to=truncate_to)
```

- [ ] **步骤 4：跑基线，确认逐位不变**

运行：`.venv\Scripts\python.exe -m pytest tests/test_chat_flow.py tests/test_refusal.py tests/test_partial_answer.py tests/test_server_state.py -v`
预期：与步骤 1 完全相同的通过集合（一个都不许变）

> 这一步**只搬代码、不加任何新东西**：`image` 参数此时还没人传，任务 5 才接上。留一个恒返回 `None` 的空函数反而会让审查者把它当缺陷——所以不引入它。

- [ ] **步骤 5：Commit**

```bash
git add src/server.py
git commit -m "refactor(问答): 抽出 _answer_question——打字与图片提问共用同一段检索/拒答/SSE"
```

---

## 任务 3：`POST /api/ask/image`

**文件：**
- 修改：`src/server.py`（在 `@app.post("/api/upload")` 那个端点之后加）
- 测试：`tests/test_image_question.py`

- [ ] **步骤 1：编写失败的测试**

```python
# -*- coding: utf-8 -*-
"""图片提问端点（2026-11-30）。

钉住五条纪律：
1. 图片只是一种提问方式 —— 成功后落盘的 user 消息里 `content` 是**读出来的问句**，
   `image` 字段只是附件元信息，两者缺一不可；
2. **读不出字 = 400 且什么都没留下**（不落消息、不留图片文件）；
3. **读图失败 = 502 且不留孤儿文件**（图片已经落盘了，必须删掉）；
4. 限流跟打字提问**共用同一把锁**（一次读图就是一次真金白银的 API 调用）；
5. 图片提问**绝不碰向量索引**（不走 /api/upload 那条会 _rebuild_collection 的路）。
"""
import hashlib
import io
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import src.server as server
import src.state as state
from src.security import SlidingWindowLimiter

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(state, "LEGACY_STATE_FILE", tmp_path / "kb_state.json")
    state._cache.clear()
    state._locks.clear()
    server.sessions.clear()
    monkeypatch.setattr(server, "init_vector_store", lambda name=None: (None, False))
    monkeypatch.setattr(server, "retrieve_and_build_context",
                        lambda *a, **k: ("背景：霍尔效应是……",
                                         [{"text": "背景", "file_name": "a.txt"}]))
    monkeypatch.setattr(server, "stream_answer",
                        lambda q, c, h: iter(["霍尔效应", "是……"]))
    # 索引重建是禁止的：真发生就该让用例炸掉
    monkeypatch.setattr(server, "_rebuild_collection",
                        lambda *a, **k: pytest.fail("图片提问不该重建索引"))
    yield TestClient(server.app)
    server.sessions.clear()
    state._cache.clear()
    state._locks.clear()


def _prepare(client, sid, with_files=True):
    conv_id = client.post("/api/conversations",
                          json={"session_id": sid, "name": "T"}).json()["id"]
    conv = server.sessions[sid]["conversations"][conv_id]
    if with_files:
        conv["files"] = [{"file_name": "a.txt", "file_text": "x"}]
        conv["full_text"] = "x"
    return conv_id


def _ask(client, sid, conv_id, data=PNG, name="shot.png", mime="image/png", text=""):
    return client.post("/api/ask/image",
                       data={"session_id": sid, "conv_id": conv_id, "text": text},
                       files={"image": (name, io.BytesIO(data), mime)})


def _events(resp):
    return [json.loads(line[6:]) for line in resp.text.split("\n")
            if line.startswith("data: ")]


def _upload_dir(sid, conv_id):
    """会话的上传目录（与 server._conv_upload_dir 同一套算法）。"""
    safe = hashlib.sha1(sid.encode("utf-8")).hexdigest()[:32]
    return Path(server.UPLOAD_DIR) / safe / conv_id


def test_question_event_comes_before_the_first_token(client, monkeypatch):
    monkeypatch.setattr(server, "question_from_image",
                        lambda data, mime, hint="": "什么是霍尔效应？")
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    r = _ask(client, sid, conv_id)
    assert r.status_code == 200
    events = _events(r)
    types = [e["type"] for e in events]
    assert types[0] == "question", f"必须先告诉前端问了什么：{types}"
    assert events[0]["content"] == "什么是霍尔效应？"
    assert "token" in types and types[-1] == "done"


def test_image_message_persists_question_and_attachment(client, monkeypatch):
    monkeypatch.setattr(server, "question_from_image",
                        lambda data, mime, hint="": "什么是霍尔效应？")
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    assert _ask(client, sid, conv_id).status_code == 200

    msgs = server.sessions[sid]["conversations"][conv_id]["messages"]
    user = msgs[0]
    assert user["role"] == "user"
    assert user["content"] == "什么是霍尔效应？"          # 存问句，不存占位
    assert user["image"]["mime"] == "image/png"
    assert user["image"]["stored"].endswith(".png")
    assert msgs[1]["role"] == "assistant"
    assert "霍尔效应" in msgs[1]["content"]


def test_hint_reaches_the_reader(client, monkeypatch):
    seen = {}

    def fake_reader(data, mime, hint=""):
        seen["hint"] = hint
        return "这道题选哪个？"

    monkeypatch.setattr(server, "question_from_image", fake_reader)
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    _ask(client, sid, conv_id, text="这题选哪个")
    assert seen["hint"] == "这题选哪个"


def test_unreadable_image_returns_400_and_leaves_nothing_behind(client, monkeypatch):
    monkeypatch.setattr(server, "question_from_image", lambda data, mime, hint="": None)
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    r = _ask(client, sid, conv_id)
    assert r.status_code == 400
    assert "没读到文字" in r.json()["error"]
    assert server.sessions[sid]["conversations"][conv_id]["messages"] == []
    d = _upload_dir(sid, conv_id)
    assert not d.exists() or not list(d.iterdir())


def test_vision_failure_returns_502_and_deletes_the_stored_image(client, monkeypatch):
    def boom(data, mime, hint=""):
        raise RuntimeError("网关 500")

    monkeypatch.setattr(server, "question_from_image", boom)
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    r = _ask(client, sid, conv_id)
    assert r.status_code == 502
    assert server.sessions[sid]["conversations"][conv_id]["messages"] == []
    d = _upload_dir(sid, conv_id)
    leftovers = list(d.iterdir()) if d.exists() else []
    assert leftovers == [], f"读图失败留下了孤儿文件：{leftovers}"


@pytest.mark.parametrize("name,mime", [
    ("a.txt", "text/plain"),
    ("a.pdf", "application/pdf"),
    ("a.gif", "image/gif"),
    ("noext", "application/octet-stream"),
])
def test_rejects_non_image_formats_without_calling_the_model(client, monkeypatch, name, mime):
    called = []
    monkeypatch.setattr(server, "question_from_image",
                        lambda *a, **k: called.append(1) or "x")
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    r = _ask(client, sid, conv_id, name=name, mime=mime)
    assert r.status_code == 400
    assert called == []


def test_rejects_oversized_images_at_the_door(client, monkeypatch):
    called = []
    monkeypatch.setattr(server, "question_from_image",
                        lambda *a, **k: called.append(1) or "x")
    monkeypatch.setattr(server, "IMAGE_MAX_BYTES", 10)
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    r = _ask(client, sid, conv_id, data=b"\x89PNG" + b"0" * 100)
    assert r.status_code == 413
    assert called == []


def test_requires_a_knowledge_base(client, monkeypatch):
    monkeypatch.setattr(server, "question_from_image", lambda *a, **k: "x")
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid, with_files=False)

    r = _ask(client, sid, conv_id)
    assert r.status_code == 400
    assert "请先上传文件" in r.json()["error"]


def test_shares_the_rate_limiter_with_text_chat(client, monkeypatch):
    monkeypatch.setattr(server, "question_from_image", lambda *a, **k: "什么是霍尔效应？")
    monkeypatch.setattr(server, "_chat_limiter", SlidingWindowLimiter(1, 60))
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    assert _ask(client, sid, conv_id).status_code == 200
    second = _ask(client, sid, conv_id)
    assert second.status_code == 429
    assert "Retry-After" in second.headers
```

- [ ] **步骤 2：运行测试验证失败**

运行：`.venv\Scripts\python.exe -m pytest tests/test_image_question.py -v`
预期：全部 FAIL，`404 Not Found`（端点还不存在）

- [ ] **步骤 3：写实现**

在 `src/server.py` 顶部 import 区加两处：

```python
from src.config import (logger, MAX_UPLOAD_BYTES, MAX_UPLOAD_MB, HOST, PORT,
                        UPLOAD_DIR, IMAGE_MAX_BYTES, IMAGE_MAX_MB)
```

```python
from src.vision import question_from_image
```

改 `_answer_question` 的签名与结尾（**只有这两处**，其余不动）：

```python
async def _answer_question(sid, sess, conv_id, question, image=None,
                          truncate_to=None, emit_question=False):
```

```python
    stream = _chat_stream(sid, conv_id, question, context, history, sources,
                          searched_files, coverage_report or None)
    if emit_question:
        stream = _with_question_event(question, stream)
    return StreamingResponse(stream, media_type="text/event-stream")
```

在 `@app.get("/api/upload/progress")` 之前（即上传端点那一组附近）加：

```python
# ── 截图提问（2026-11-30）─────────────────────────────────────────────
# 图片只是一种输入方式：读成一条问句后走 _answer_question，与打字提问逐位相同。
# 刻意**不走 /api/upload** —— 那条路会 _rebuild_collection，为一张提问截图重建
# 整个向量索引是荒唐的。这条路全程不碰索引。
_IMAGE_MEDIA = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


def _image_ext(upload):
    """图片扩展名：优先信文件名，没有就按 content-type 猜。都不认识返回空串。"""
    ext = _safe_ext(upload.filename or "")
    if ext in _IMAGE_MEDIA:
        return ext
    guess = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
    return guess.get((upload.content_type or "").lower(), "")


def _with_question_event(question, stream):
    """在流的最前面插一条 `question` 事件（同步生成器，与 _chat_stream 同类型）。

    前端要先知道「这张图被读成了什么问句」才能把气泡正文换成真话；
    不插这一条，就只能等流结束后再拉一次会话，多一次往返还跟流式气泡打架。
    写成同步生成器是因为 `_chat_stream` 也是同步的 —— StreamingResponse 会把整条
    一起丢进线程池迭代（写成 async 再 `yield from` 会踩「异步迭代同步生成器」的坑）。
    """
    yield _sse_event({"type": "question", "content": question})
    yield from stream


@app.post("/api/ask/image")
async def ask_image(request: Request,
                    image: UploadFile | None = File(None),
                    text: str = Form(""),
                    session_id: str = Form(""),
                    conv_id: str = Form("")):
    """一张图 = 一次提问。成功时返回与 /api/chat 完全同格式的 SSE 流。"""
    if image is None:
        return JSONResponse({"error": "没有收到图片"}, status_code=400)

    # 限流放在最前面：读图是一次真金白银的模型调用，跟打字提问共用同一把锁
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
            {"error": "不支持这种图片格式，只收 png / jpeg / webp"}, status_code=400)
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

    # 先落盘再读图：读图期间用户刷新也能看到这张图被记下来了；失败要删干净
    stored = await run_in_threadpool(_store_original, sid, conv_id, "q" + ext, data)
    try:
        question = await run_in_threadpool(
            question_from_image, data, _IMAGE_MEDIA[ext], (text or "").strip())
    except Exception as e:                                    # noqa: BLE001
        await run_in_threadpool(_delete_original, sid, conv_id, stored)
        logger.warning("读图失败，已删除刚落盘的图片: %s", e)
        return JSONResponse(
            {"error": f"读图失败，请重试或直接打字提问：{e}"}, status_code=502)
    if not question:
        await run_in_threadpool(_delete_original, sid, conv_id, stored)
        return JSONResponse(
            {"error": "图片里没读到文字，换一张更清晰的图，或者直接打字提问"},
            status_code=400)

    response = await _answer_question(
        sid, sess, conv_id, question,
        image={"stored": stored, "mime": _IMAGE_MEDIA[ext]}, emit_question=True)
    if not isinstance(response, StreamingResponse):
        # 检索没命中 / 会话中途被删：这次提问没有入库，图片也不该留着
        await run_in_threadpool(_delete_original, sid, conv_id, stored)
    return response
```

- [ ] **步骤 4：运行测试验证通过**

运行：`.venv\Scripts\python.exe -m pytest tests/test_image_question.py -v`
预期：12 passed

- [ ] **步骤 5：回归打字提问那条路**

运行：`.venv\Scripts\python.exe -m pytest tests/test_chat_flow.py tests/test_refusal.py -v`
预期：全 PASS（抽函数 + 新端点不许影响原路径）

- [ ] **步骤 6：Commit**

```bash
git add src/server.py tests/test_image_question.py
git commit -m "feat(截图提问): POST /api/ask/image——读图后走原链路，读不出字 400、读图失败 502 且不留孤儿文件"
```

---

## 任务 4：取图端点 `GET /api/conversations/{conv_id}/images/{stored_name}`

**文件：**
- 修改：`src/server.py`（加在 `get_file_raw` 之后）
- 测试：`tests/test_image_question.py`（追加）

- [ ] **步骤 1：编写失败的测试**

追加到 `tests/test_image_question.py`：

```python
def _seed_image_message(client, monkeypatch, sid, conv_id):
    """造一条真的图片提问消息，返回它的 stored_name。"""
    monkeypatch.setattr(server, "question_from_image",
                        lambda data, mime, hint="": "什么是霍尔效应？")
    assert _ask(client, sid, conv_id).status_code == 200
    user = server.sessions[sid]["conversations"][conv_id]["messages"][0]
    return user["image"]["stored"]


def test_serves_the_image_referenced_by_a_message(client, monkeypatch):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    stored = _seed_image_message(client, monkeypatch, sid, conv_id)

    r = client.get(f"/api/conversations/{conv_id}/images/{stored}?session_id={sid}")
    assert r.status_code == 200
    assert r.content == PNG
    assert r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "private" in r.headers["cache-control"]


def test_refuses_a_stored_name_no_message_references(client, monkeypatch):
    """不能凭 stored_name 就发字节 —— 状态文件被改过也不许越出「这条对话引用过的图」。"""
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    _seed_image_message(client, monkeypatch, sid, conv_id)

    r = client.get(f"/api/conversations/{conv_id}/images/deadbeef.png?session_id={sid}")
    assert r.status_code == 404


def test_image_endpoint_checks_session_ownership(client, monkeypatch):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    stored = _seed_image_message(client, monkeypatch, sid, conv_id)

    # 另一台「浏览器」：新会话 cookie，拿别人的 conv_id 来取图
    other = TestClient(server.app)
    other.get("/api/session")
    r = other.get(f"/api/conversations/{conv_id}/images/{stored}?session_id={sid}")
    assert r.status_code == 403


def test_path_traversal_names_are_refused(client, monkeypatch):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    stored = _seed_image_message(client, monkeypatch, sid, conv_id)
    r = client.get(f"/api/conversations/{conv_id}/images/..%2f{stored}?session_id={sid}")
    assert r.status_code == 404


def test_deleting_the_conversation_deletes_the_image(client, monkeypatch):
    """图片落在会话自己的上传目录里，删会话必须连带删掉 —— 不能只靠「应该会」。"""
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    _seed_image_message(client, monkeypatch, sid, conv_id)
    d = _upload_dir(sid, conv_id)
    assert d.exists() and list(d.iterdir())

    r = client.delete(f"/api/conversations/{conv_id}?session_id={sid}")
    assert r.status_code == 200
    assert not d.exists(), "删会话后提问原图还在，用户以为删干净了其实没有"
```

- [ ] **步骤 2：运行测试验证失败**

运行：`.venv\Scripts\python.exe -m pytest tests/test_image_question.py -k "image_endpoint or serves_the_image or refuses_a_stored or path_traversal or deleting_the_conversation" -v`
预期：5 FAIL（4 个 404「端点不存在」，`deleting_the_conversation` 因为图片还没落盘而失败）

- [ ] **步骤 3：写实现**

在 `get_file_raw(...)` 函数之后插入：

```python
@app.get("/api/conversations/{conv_id}/images/{stored_name}")
async def get_conv_image(request: Request, conv_id: str, stored_name: str,
                         session_id: str):
    """返回这条对话里某条提问附带的原图（历史气泡的缩略图）。

    与 `/raw` 的区别：那个按「知识库文件名」取归档原件，这个按「会话内图片存储名」取。
    **只发这条对话的消息里真的引用过的图** —— 光靠 stored_name 合法就发字节，
    等于给了个按名字猜文件的越权口子。
    """
    sid, sess = await run_in_threadpool(_session_or_403, request, session_id)
    conv = sess.get("conversations", {}).get(conv_id)
    if not conv:
        return JSONResponse({"error": "对话不存在"}, status_code=404)
    used = {m.get("image", {}).get("stored")
            for m in conv.get("messages", []) if isinstance(m.get("image"), dict)}
    if stored_name not in used:
        return JSONResponse({"error": "图片不存在"}, status_code=404)
    path = _original_path(sid, conv_id, stored_name)
    if not path or not os.path.isfile(path):
        return JSONResponse({"error": "图片不存在"}, status_code=404)
    media_type = _IMAGE_MEDIA.get(_safe_ext(stored_name), "application/octet-stream")
    return FileResponse(
        path,
        media_type=media_type,
        headers={"X-Content-Type-Options": "nosniff",
                 "Cache-Control": "private, max-age=86400"},
    )
```

- [ ] **步骤 4：运行测试验证通过**

运行：`.venv\Scripts\python.exe -m pytest tests/test_image_question.py -v`
预期：17 passed

- [ ] **步骤 5：Commit**

```bash
git add src/server.py tests/test_image_question.py
git commit -m "feat(截图提问): 取图端点——只发消息里引用过的图，越权与路径穿越一律 404"
```

---

## 任务 5：`/api/chat` 的 `image` 透传（编辑重发不丢缩略图）

**文件：**
- 修改：`src/server.py`（把任务 2 留下的 `_image_payload` 空实现换成真的）
- 修改：`src/templates/index.html`（`regenerateMsg` / `sendMsg` 带上 `image`）
- 测试：`tests/test_image_question.py`（追加）

- [ ] **步骤 1：编写失败的测试**

追加到 `tests/test_image_question.py`：

```python
def test_edit_resend_keeps_the_thumbnail(client, monkeypatch):
    """编辑重发时前端把 image 带回来，缩略图不能因为截断而凭空消失。"""
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    stored = _seed_image_message(client, monkeypatch, sid, conv_id)

    r = client.post("/api/chat", json={
        "question": "霍尔效应的定义是什么？", "session_id": sid, "conv_id": conv_id,
        "truncate_to": 0, "image": {"stored": stored, "mime": "image/png"}})
    assert r.status_code == 200
    user = server.sessions[sid]["conversations"][conv_id]["messages"][0]
    assert user["content"] == "霍尔效应的定义是什么？"
    assert user["image"] == {"stored": stored, "mime": "image/png"}


@pytest.mark.parametrize("bad", [
    {"stored": "../../etc/passwd", "mime": "image/png"},
    {"stored": "deadbeef.png", "mime": "text/html"},
    {"stored": 123, "mime": "image/png"},
    {"stored": "deadbeef.png"},
    "not-a-dict",
    [],
])
def test_chat_drops_illegal_image_payloads(client, bad):
    """客户端能塞任何东西进 JSON：非法图片元信息一律丢弃，绝不落盘。"""
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    r = client.post("/api/chat", json={
        "question": "ROE 是什么", "session_id": sid, "conv_id": conv_id, "image": bad})
    assert r.status_code == 200
    user = server.sessions[sid]["conversations"][conv_id]["messages"][0]
    assert "image" not in user
```

- [ ] **步骤 2：运行测试验证失败**

运行：`.venv\Scripts\python.exe -m pytest tests/test_image_question.py -k "edit_resend or illegal_image" -v`
预期：`edit_resend` FAIL（image 丢字段）；`illegal_image` 全 PASS（空实现本来就返回 None，先让它绿着也行，但实现后必须仍然绿）

- [ ] **步骤 3：新增 `_image_payload` 并接上 `chat()`**

```python
def _image_payload(raw):
    """客户端带来的图片元信息：严格白名单校验，非法一律丢弃。

    这两个字段会原样进状态文件、再由取图端点拼路径，所以不能信客户端：
    `stored` 必须长得像 `_store_original` 生成的随机名，`mime` 必须是三种允许值之一。
    """
    if not isinstance(raw, dict):
        return None
    stored = raw.get("stored")
    mime = raw.get("mime")
    if not isinstance(stored, str) or not _STORED_NAME.match(stored):
        return None
    if mime not in _IMAGE_MEDIA.values():
        return None
    return {"stored": stored, "mime": mime}
```

然后把 `chat()` 结尾那两行改成：

```python
    sid, sess = await run_in_threadpool(_session_or_403, request, session_id)
    # image 只在「编辑重发一条图片提问」时由前端带回来：纯透传落盘，这里绝不读图。
    image = _image_payload(data.get("image"))
    return await _answer_question(sid, sess, conv_id, question,
                                  image=image, truncate_to=truncate_to)
```

- [ ] **步骤 4：前端把 `image` 带回去**

`index.html` 的 `sendMsg(opts)` 里，`c.messages.push({ role:'user', content:text, ... })` 改成：

```js
    const localMsg = { role:'user', content:text, time: Date.now()/1000 };
    if (o.image) localMsg.image = o.image;        // 编辑重发时把原图一起带回来
    c.messages.push(localMsg);
```

请求体那一行改成：

```js
        const body = { question:text, session_id:S.sid, conv_id:S.activeCid };
        if (typeof target === 'number') body.truncate_to = target;
        if (o.image) body.image = o.image;
```

`regenerateMsg(index)` 改成把原消息的 `image` 传下去：

```js
    sendMsg({ text: msgs[ui].content, truncateTo: ui, image: msgs[ui].image });
```

- [ ] **步骤 5：运行测试验证通过**

运行：`.venv\Scripts\python.exe -m pytest tests/test_image_question.py tests/test_frontend.py -v`
预期：全 PASS

- [ ] **步骤 6：Commit**

```bash
git add src/server.py src/templates/index.html tests/test_image_question.py
git commit -m "feat(截图提问): image 元信息透传——编辑重发不丢缩略图，非法值一律丢弃"
```

---

## 任务 6：前端入口（🖼️ 按钮 + 压缩 + 提交 + 读图态）

**文件：**
- 修改：`src/templates/index.html`（输入行 313-318、`onPaste`/`onDrop` 1631-1633、`bindEvents` 1641-1662、新增 `askWithImage`）
- 测试：`tests/test_frontend.py`（追加）

- [ ] **步骤 1：编写失败的测试**

追加到 `tests/test_frontend.py`：

```python
def test_image_question_entry_exists():
    """🖼️ 与 📎 是两个意图：一个提问、一个入库，各占一个按钮位。"""
    html = _html()
    assert re.search(r'<button[^>]*id="imageBtn"', html), "缺少用图片提问的按钮"
    tag = re.search(r'<input[^>]*id="imageInput"[^>]*>', html).group(0)
    assert "image/png" in tag and "image/jpeg" in tag and "image/webp" in tag
    assert "multiple" not in tag, "一次只收一张图"


def test_image_is_compressed_before_upload():
    """手机原图 4000×3000 会把读图的 token 与延迟打爆：前端先缩到长边 1600。"""
    src = _source_between("const IMAGE_MAX_EDGE", "function askWithImage")
    assert "1600" in src, "长边上限必须是 1600"
    assert "0.85" in src, "JPEG 质量必须是 0.85"
    assert "canvas" in src and "toBlob" in src, "压缩要用 canvas.toBlob"


def test_paste_and_drop_split_images_from_files():
    """粘贴/拖拽要分流：图片走提问，其他文件仍走入库。"""
    src = _source_between("function onPaste", "function bindEvents")
    assert "isImageFile" in src, "粘贴与拖拽都要先判是不是图片"
    assert "askWithImage" in src, "图片应该走提问那条路"
    assert "uploadFiles" in src, "非图片文件仍走入库"


def test_image_question_shows_a_reading_state():
    """读图有 1~3 秒静默期，必须有可见状态（2026-11-26 上传进度那次的教训）。"""
    html = _html()
    assert "正在读图" in html


def test_question_event_replaces_the_pending_bubble():
    """服务端转写出的问句要落进本地气泡，且**流式期间不许重绘整个列表**。"""
    src = _source_between("async function askWithImage", "function stopStream")
    branch = re.search(r"d\.type===['\"]question['\"].*?setPendingImageText\(question\)",
                       src, re.S)
    assert branch, "question 事件必须把转写结果写进那条待定气泡"
    assert "renderChat" not in branch.group(0), \
        "流式期间调 renderChat 会把正在输出的 AI 气泡一起清掉"
```

- [ ] **步骤 2：运行测试验证失败**

运行：`.venv\Scripts\python.exe -m pytest tests/test_frontend.py -k image -v`
预期：5 FAIL（按钮、压缩、分流、读图态、question 事件都还不存在）

- [ ] **步骤 3：写实现**

**3a. 输入行**（在 `<textarea id="msgInput" ...>` 之后、`uploadBtn` 之前插入按钮，并在输入行外加入隐藏 input）：

```html
        <button class="ubtn" id="imageBtn" type="button" title="用图片提问">🖼️</button>
```

```html
<input type="file" id="imageInput" accept="image/png,image/jpeg,image/webp" hidden>
```

**3b. 压缩与提交**（放在 `function stopStream()` 之前）：

```js
// ── 图片提问（2026-11-30）──
// 图片只是一种输入方式：压一下 → POST /api/ask/image → 服务端读成问句后走原链路。
// 压缩放前端是因为手机拍的 4000×3000 原图会让读图的 token 与首字延迟失控。
const IMAGE_MAX_EDGE = 1600;
const IMAGE_QUALITY = 0.85;

function isImageFile(file) {
    return !!file && typeof file.type === 'string' && file.type.startsWith('image/');
}

function compressImage(file) {
    return new Promise((resolve, reject) => {
        const url = URL.createObjectURL(file);
        const img = new Image();
        img.onload = () => {
            URL.revokeObjectURL(url);
            const longEdge = Math.max(img.naturalWidth, img.naturalHeight);
            const scale = longEdge > IMAGE_MAX_EDGE ? IMAGE_MAX_EDGE / longEdge : 1;
            const w = Math.max(1, Math.round(img.naturalWidth * scale));
            const h = Math.max(1, Math.round(img.naturalHeight * scale));
            const cv = document.createElement('canvas');
            cv.width = w;
            cv.height = h;
            cv.getContext('2d').drawImage(img, 0, 0, w, h);
            cv.toBlob(b => b ? resolve(b) : reject(new Error('图片压缩失败')),
                      'image/jpeg', IMAGE_QUALITY);
        };
        img.onerror = () => { URL.revokeObjectURL(url); reject(new Error('这张图片读不出来')); };
        img.src = url;
    });
}

// 读图期间只改这一条气泡的文本，绝不调 renderChat —— 那会把正在输出的 AI 气泡一起清掉
function setPendingImageText(text) {
    const bubs = document.querySelectorAll('#chatInner .msg.user .bub');
    const last = bubs[bubs.length - 1];
    if (last) last.textContent = text;
}

async function askWithImage(file) {
    if (S.isStreaming || !isImageFile(file)) return;
    const c = S.convs[S.activeCid];
    if (!c || !(c.files||[]).length) return toast('请先上传文件', true);
    const inp = $('msgInput');
    const hint = inp.value.trim();

    let blob;
    try { blob = await compressImage(file); }
    catch(e) { return toast(e.message || '图片处理失败', true); }

    S.isStreaming = true;
    const ac = new AbortController();
    S.activeStream = ac;

    const localUrl = URL.createObjectURL(blob);
    c.messages.push({ role:'user', content:'🖼️ 正在读图…', time: Date.now()/1000,
                     image: { localUrl } });
    if (hint) inp.value = '';
    updateSend(); autoResize(inp); renderChat(); setSending(true);

    const form = new FormData();
    form.append('image', blob, 'shot.jpg');
    form.append('text', hint);
    form.append('session_id', S.sid);
    form.append('conv_id', S.activeCid);

    const aib = appendStreamMsg();
    let full = '';
    let aborted = false;
    let sources = [];
    let refused = false;
    let searchedFiles = 0;
    let coverage = null;
    let question = '';
    try {
        const r = await fetch(API+'/api/ask/image', { method:'POST', body:form, signal: ac.signal });
        if (!r.ok) {
            const e = await r.json().catch(()=>({}));
            const msg = e.error || '请求失败';
            c.messages.pop();                       // 这次提问根本没成立，本地气泡也别留
            aib.innerHTML = '❌ ' + esc(msg);
            toast(msg, true);
            return;
        }
        const reader = r.body.getReader(); const dec = new TextDecoder(); let buf='';
        while(true) {
            const {done,value} = await reader.read(); if (done) break;
            buf += dec.decode(value,{stream:true});
            const lines = buf.split('\n'); buf = lines.pop();
            for (const line of lines) {
                if (!line.startsWith('data: ')) continue;
                try { const d = JSON.parse(line.slice(6));
                    if (d.type==='question' && typeof d.content === 'string') {
                        question = d.content;
                        const last = c.messages[c.messages.length-1];
                        if (last) last.content = question;
                        setPendingImageText(question);
                    } else if (d.type==='sources') {
                        sources = Array.isArray(d.sources) ? d.sources : [];
                    } else if (d.type==='coverage') {
                        if (d && typeof d.covered === 'number' && typeof d.total === 'number') {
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
            if (full) { aib.innerHTML = toMd(full); enhanceCodeBlocks(aib); }
        } else {
            aib.innerHTML = '❌ ' + esc(e.message || '请求失败');
        }
    } finally {
        S.isStreaming = false;
        S.activeStream = null;
        setSending(false);
        URL.revokeObjectURL(localUrl);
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

**3c. 粘贴/拖拽分流**（替换现有 `onDrop` / `onPaste`）：

```js
function onDrop(e) {
    e.preventDefault();
    const files = Array.from(e.dataTransfer?.files || []);
    if (!files.length) return;
    const img = files.find(isImageFile);
    if (img) return askWithImage(img);          // 拖一张图进来 = 用图提问
    uploadFiles(files);                          // 其余文件仍走入库
}
function onPaste(e) {
    const files = [];
    for (const item of e.clipboardData?.items || []) {
        if (item.kind === 'file') { const f = item.getAsFile(); if (f) files.push(f); }
    }
    if (!files.length) return;
    e.preventDefault();
    const img = files.find(isImageFile);
    if (img) return askWithImage(img);           // 截图粘贴 = 提问，不再误当成入库文件
    uploadFiles(files);
}
```

**3d. 绑定**（`bindEvents` 里 `uploadBtn` 那一行之后）：

```js
    $('imageBtn').addEventListener('click', () => $('imageInput').click());
    $('imageInput').addEventListener('change', (e) => {
        const f = e.target.files && e.target.files[0];
        e.target.value = '';                      // 同一张图连选两次也要能触发
        if (f) askWithImage(f);
    });
```

- [ ] **步骤 4：运行测试验证通过**

运行：`.venv\Scripts\python.exe -m pytest tests/test_frontend.py -v`
预期：全 PASS

- [ ] **步骤 5：手工冒烟（真链路）**

启动：`.venv\Scripts\python.exe src/server.py`，浏览器打开 `http://127.0.0.1:8080`，上传一份文档后：
1. 点 🖼️ 选一张带文字的截图 → 气泡先显示「🖼️ 正在读图…」，随后变成识别出的问句，再出回答与来源；
2. 直接把一张截图粘进输入框 → 走的是提问而不是「不支持的文件格式: .png」；
3. 拖动一个 `.pdf` 进来 → 仍然入库（这条不能回归）。

- [ ] **步骤 6：Commit**

```bash
git add src/templates/index.html tests/test_frontend.py
git commit -m "feat(截图提问): 🖼️ 入口——前端压缩到长边 1600、粘贴/拖拽分流、读图过渡态"
```

---

## 任务 7：气泡缩略图 + 点击放大 + 导出 Markdown

**文件：**
- 修改：`src/templates/index.html`（`renderChat` 的 user 分支约 671-690、`exportConv` 约 1585-1605）
- 测试：`tests/test_frontend.py`（追加）

- [ ] **步骤 1：编写失败的测试**

追加到 `tests/test_frontend.py`：

```python
def test_user_bubble_renders_the_attached_image():
    src = _source_between("function renderChat", "const QUICK_PROMPTS")
    assert "m.image" in src, "renderChat 要认 image 字段"
    assert "buildMessageImage" in src
    assert "textContent" in src, "正文仍要 textContent 写入，不拼 HTML"


def test_image_url_is_built_from_the_session_and_stored_name():
    src = _source_between("function buildMessageImage", "function renderChat")
    assert "/images/" in src, "缩略图要打取图端点"
    assert "encodeURIComponent(S.sid)" in src, "session_id 必须转义后带上"
    assert "nosniff" not in src


def test_existing_messages_without_image_still_render():
    """老数据没有 image 字段：不许因此报错或画出空 img。"""
    src = _source_between("function buildMessageImage", "function renderChat")
    assert "if (!img)" in src or "if (!img ||" in src


def test_export_marks_the_original_image_without_embedding_base64():
    src = _source_between("function exportConv", "// ── 事件绑定")
    assert "原图" in src
    assert "base64" not in src, "导出不许内嵌 base64"
```

- [ ] **步骤 2：运行测试验证失败**

运行：`.venv\Scripts\python.exe -m pytest tests/test_frontend.py -k "bubble_renders or image_url_is_built or without_image or export_marks" -v`
预期：4 FAIL

- [ ] **步骤 3：写实现**

**3a. 缩略图构建器**（放在 `function renderChat()` 之前）：

```js
// 图片提问的原图：本地刚选的那张用 blob URL，历史消息用取图端点。
// 一律 createElement + 属性赋值，文件名与 URL 都不进 innerHTML。
function buildMessageImage(img, convId) {
    if (!img || typeof img !== 'object') return null;
    let src = '';
    if (typeof img.localUrl === 'string' && img.localUrl) src = img.localUrl;
    else if (typeof img.stored === 'string' && img.stored) {
        src = API + '/api/conversations/' + encodeURIComponent(convId) +
              '/images/' + encodeURIComponent(img.stored) +
              '?session_id=' + encodeURIComponent(S.sid);
    }
    if (!src) return null;
    const a = document.createElement('a');
    a.href = src;
    a.target = '_blank';
    a.rel = 'noopener';
    a.className = 'msg-image';
    const el = document.createElement('img');
    el.src = src;
    el.alt = '提问截图';
    el.loading = 'lazy';
    a.appendChild(el);
    return a;
}
```

**3b. 放进 user 气泡**（`renderChat` 里 `if (m.role === 'user') { b.textContent = m.content || ''; }` 那一段）：

```js
        if (m.role === 'user') {
            const shot = buildMessageImage(m.image, S.activeCid);
            if (shot) b.appendChild(shot);          // 图在上
            const txt = document.createElement('div');
            txt.textContent = m.content || '';      // 正文仍用 textContent
            b.appendChild(txt);
        } else {
```

**3c. 样式**（紧跟在 `.bub{max-width:100%;word-break:break-word}` 那一行之后）：

```css
.bub .msg-image{display:block;margin-bottom:6px}
.bub .msg-image img{max-width:240px;max-height:180px;border-radius:8px;border:1px solid var(--border);display:block}
```

**3d. 导出**（`exportConv` 的消息循环里，在 `out += '## ' + ... + '\n\n'` 之后）：

```js
        if (m.role === 'user' && m.image && m.image.stored) {
            out += '（原图：' + m.image.stored + '）\n\n';   // 只写文件名，不内嵌 base64
        }
```

- [ ] **步骤 4：运行测试验证通过**

运行：`.venv\Scripts\python.exe -m pytest tests/test_frontend.py -v`
预期：全 PASS

- [ ] **步骤 5：手工确认两种来源都显示**

刷新页面后历史里的图片提问仍显示缩略图（走取图端点）；刚发的那张也显示（走 blob URL）。点缩略图能在新标签打开原图。

- [ ] **步骤 6：Commit**

```bash
git add src/templates/index.html tests/test_frontend.py
git commit -m "feat(截图提问): 气泡缩略图 + 点击看原图 + 导出只记文件名"
```

---

## 任务 8：全量回归、实测记录与归档

**文件：**
- 创建：`docs/session-log/2026-11-30-image-question.md`
- 修改：`docs/session-log/INDEX.md`
- 修改：`README.md`（「核心亮点」列表末尾追加一条）

- [ ] **步骤 1：全量回归**

运行：`.venv\Scripts\python.exe -m pytest tests -q`
预期：全 PASS（`882 + 新增` 条）。任何一条红都不许往下走。

- [ ] **步骤 2：跑 README 同步检查**

运行：`.venv\Scripts\python.exe scripts/sync_readme.py --check`
预期：退出码 0。若不是（测试条数变了），运行 `--write` 再检查一次。

- [ ] **步骤 3：真链路实测并记录**（这一条不许跳过，也不许编数字）

用 10~15 张真实截图（题干、PPT 页、表格、公式、手写各若干）逐张走真服务，记录：

| 要记录的 | 记法 |
| --- | --- |
| 读图耗时 | 每张图从请求发出到 `question` 事件到达的毫秒数 |
| 首 token 延迟 | `question` 事件到第一个 `token` 事件的毫秒数 |
| 每张图的 `prompt_tokens` | 从响应 `usage` 读，或从服务端日志取 |
| 转写保真 | 人工核对：关键实体、数字、公式符号、选项要点是否都在 |
| **失败的图** | 点名写清「长什么样、错在哪」——不设百分比目标，但每一条失败都要有名字 |

- [ ] **步骤 4：写会话日志**

新建 `docs/session-log/2026-11-30-image-question.md`，至少包含：做了什么、上面那张实测表、踩到的坑、以及「纯图表截图在方案 X 下读不出来」这条已知边界。然后把它加进 `docs/session-log/INDEX.md` 的索引。

- [ ] **步骤 5：给 README 加一条亮点**

在 `README.md` 的「✅ 核心亮点」列表**末尾**追加（别动任何 `<!-- AUTO:... -->` 区块）：

```markdown
- 🖼️ **截图提问**：点 `🖼️` 或直接把截图粘/拖进输入框，图片先被读成一条检索问句，之后与打字提问**走同一条链路**（拆问 / HyDE / 范围过滤 / 拒答 / 来源一个不少）。读不到字就明说读不到，不硬猜；图片存进会话，刷新后还能看回原图。纯图表截图读不出来是已知边界（见 `docs/superpowers/specs/2026-11-30-image-question-design.md`）
```

- [ ] **步骤 6：Commit**

```bash
git add docs/session-log/ README.md
git commit -m "docs(截图提问): 会话日志——转写保真度与读图代价实测，纯图表边界点名"
```

---

## 完成判据

- [ ] `pytest tests -q` 全绿
- [ ] 点 🖼️ / 粘贴 / 拖入截图都能提问，且提问后照常出 `sources`
- [ ] 粘贴截图**不再**报「不支持的文件格式: .png」；粘非图片文件仍走入库
- [ ] 读不出字 → 400 且不落消息、不留文件；读图失败 → 502 且不留孤儿文件
- [ ] 历史里的图片提问刷新后仍显示缩略图；编辑重发后缩略图还在
- [ ] 纯图表截图读不出时，提示是明确的中文，不是空回答
