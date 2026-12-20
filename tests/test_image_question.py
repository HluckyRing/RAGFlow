# -*- coding: utf-8 -*-
"""图片提问端点（2026-11-30；2026-12-09 起拆成「识别 + 提交」两段）。

钉住五条纪律：
1. 识别端点只读图、不落盘、不提问（`/api/ask/image/recognize` + 提交端点 `/api/ask/image`）；
2. 提交端点收必填 `question`（用户可编辑），落盘的 user 消息 `content` 就是它，
   `image` 字段只是附件元信息，两者缺一不可；
3. **读不出字 = 400 / 读图失败 = 502，且从未落盘**（识别阶段没有写盘路径）；
4. 两个端点与打字提问**共用同一把限流器**（一次读图就是一次真金白银的 API 调用）；
5. 图片提问**绝不碰向量索引**（不走 /api/upload 那条会 _rebuild_collection 的路）。
"""
import asyncio
import io
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.datastructures import Headers, UploadFile
from starlette.requests import Request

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


def _ask(client, sid, conv_id, data=PNG, name="shot.png", mime="image/png",
         question="什么是霍尔效应？"):
    return client.post("/api/ask/image",
                       data={"session_id": sid, "conv_id": conv_id, "question": question},
                       files={"image": (name, io.BytesIO(data), mime)})


def _ask_without_question(client, sid, conv_id, data=PNG, name="shot.png", mime="image/png"):
    return client.post("/api/ask/image",
                       data={"session_id": sid, "conv_id": conv_id},
                       files={"image": (name, io.BytesIO(data), mime)})


def _recognize(client, sid, conv_id, data=PNG, name="shot.png", mime="image/png", text=""):
    return client.post("/api/ask/image/recognize",
                       data={"session_id": sid, "conv_id": conv_id, "text": text},
                       files={"image": (name, io.BytesIO(data), mime)})


def _events(resp):
    return [json.loads(line[6:]) for line in resp.text.split("\n")
            if line.startswith("data: ")]


def _upload_dir(sid, conv_id):
    """会话的上传目录。

    直接调 `server._conv_upload_dir`，不在测试里抄第二份算法 —— 抄一份就是两个
    事实来源，服务端改目录规则（比如换 conv_id 的清洗规则）时测试会照样绿。
    """
    return Path(server._conv_upload_dir(sid, conv_id))


def test_question_event_comes_before_the_first_token(client):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    r = _ask(client, sid, conv_id)
    assert r.status_code == 200
    events = _events(r)
    types = [e["type"] for e in events]
    assert types[0] == "question", f"必须先告诉前端问了什么：{types}"
    assert events[0]["content"] == "什么是霍尔效应？"
    assert "token" in types and types[-1] == "done"


def test_question_event_carries_the_stored_image(client):
    """首事件要顺带把落盘后的 image 元信息带回来。

    前端那条气泡里原来只有临时 `{localUrl}`，而「编辑重发」会把 `body.image` 交给
    `_image_payload` 白名单校验 —— `{localUrl}` 过不了，图会被静默丢掉。
    所以这里必须给前端一份**跟落盘消息同一个形状**的 `{stored, mime}`。
    """
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    events = _events(_ask(client, sid, conv_id))
    image = events[0].get("image")
    assert image, "question 事件必须带上这张图落盘后的元信息"
    assert image["mime"] == "image/png"
    assert image["stored"].endswith(".png")
    # 只给白名单那两项，别把服务端内部字段漏出去
    assert set(image) == {"stored", "mime"}
    # 与落盘消息里的那份逐字一致：前端写回去就能直接拿去编辑重发
    msgs = server.sessions[sid]["conversations"][conv_id]["messages"]
    assert image == msgs[0]["image"]


def test_image_message_persists_question_and_attachment(client):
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


def test_empty_retrieval_returns_400_and_deletes_the_stored_image(client, monkeypatch):
    """检索没命中时 `_answer_question` 返回 400（不是流），这次提问没入库 —— 图片必须删掉。

    这条是简报明确列出的删图分支之一，也是「缺陷存在时测试仍然通过」的高危点：
    把端点里 `if not isinstance(response, StreamingResponse)` 那段删掉，本用例必须变红。
    """
    monkeypatch.setattr(server, "retrieve_and_build_context", lambda *a, **k: ("", []))
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    r = _ask(client, sid, conv_id)
    assert r.status_code == 400
    assert r.json()["error"] == "未找到相关内容"
    assert server.sessions[sid]["conversations"][conv_id]["messages"] == []
    d = _upload_dir(sid, conv_id)
    leftovers = list(d.iterdir()) if d.exists() else []
    assert leftovers == [], f"检索没命中却留下了孤儿文件：{leftovers}"


def test_disconnected_client_never_persists_the_question_or_leaves_the_image(client):
    """客户端在检索那几秒里断开：**不许落盘**，刚落盘的图也要删掉。

    检索（HyDE + embedding + Chroma）要 1–3 秒。用户点 ■ 或网络断在响应头之前时，
    Starlette 不会取消端点协程，`_append_message` 照样会把提问写进历史；而前端已经把
    那条气泡摘掉、把文字还给用户 —— 重试就在历史里叠出两条，刷新还会把「藏起来」的
    那条拉回来。修法是在 `_append_message` 之前检查 `request.is_disconnected()`，
    返回非 StreamingResponse（499）让 `ask_image` 走既有的删图路径。
    """
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    owner = client.cookies.get(server.OWNER_COOKIE)
    assert owner, "前置：/api/session 必须已经下发归属 cookie"

    async def _disconnecting_receive():
        return {"type": "http.disconnect"}

    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": "POST", "scheme": "http", "path": "/api/ask/image",
        "raw_path": b"/api/ask/image", "query_string": b"", "root_path": "",
        "headers": [(b"cookie", f"{server.OWNER_COOKIE}={owner}".encode())],
        "client": ("127.0.0.1", 12345), "server": ("testserver", 80),
    }
    request = Request(scope, _disconnecting_receive)
    image = UploadFile(file=io.BytesIO(PNG), filename="shot.png",
                       headers=Headers({"content-type": "image/png"}))

    async def _call():
        return await server.ask_image(
            request=request, image=image, question="什么是霍尔效应？",
            session_id=sid, conv_id=conv_id)

    response = asyncio.run(_call())
    assert not hasattr(response, "body_iterator"), "断连必须返回普通响应，不是 SSE 流"
    assert response.status_code == 499
    assert json.loads(response.body)["error"] == "客户端已断开"
    assert server.sessions[sid]["conversations"][conv_id]["messages"] == [], \
        "客户端已断开还落盘 = 前端藏起的提问会在下次刷新时冒出来"
    d = _upload_dir(sid, conv_id)
    leftovers = list(d.iterdir()) if d.exists() else []
    assert leftovers == [], f"断连路径留下了孤儿图片：{leftovers}"


def test_text_chat_also_skips_persisting_when_the_client_disconnected(client):
    """`/api/chat` 同样把 `request` 透传进 `_answer_question`：断连也不许落盘。"""
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    owner = client.cookies.get(server.OWNER_COOKIE)
    assert owner

    class _DisconnectedRequest:
        cookies = {server.OWNER_COOKIE: owner}
        client = type("_C", (), {"host": "127.0.0.1"})()

        async def json(self):
            return {"question": "什么是霍尔效应？", "session_id": sid, "conv_id": conv_id}

        async def is_disconnected(self):
            return True

    response = asyncio.run(server.chat(_DisconnectedRequest()))
    assert response.status_code == 499
    assert json.loads(response.body)["error"] == "客户端已断开"
    assert server.sessions[sid]["conversations"][conv_id]["messages"] == []


def test_answer_question_crash_deletes_the_stored_image_and_reraises(client, monkeypatch):
    """检索/落盘阶段直接抛异常时也不许留孤儿文件，异常本身照旧往上抛（FastAPI 记 500）。

    与上一条同一个病根：只要「图片已经落盘」之后的任何一条出口漏了 `_delete_original`，
    线上就会攒孤儿文件，而 12 条用例照样全绿。
    """
    async def boom(*args, **kwargs):
        raise RuntimeError("检索炸了")

    monkeypatch.setattr(server, "_answer_question", boom)
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    with pytest.raises(RuntimeError, match="检索炸了"):
        _ask(client, sid, conv_id)
    assert server.sessions[sid]["conversations"][conv_id]["messages"] == []
    d = _upload_dir(sid, conv_id)
    leftovers = list(d.iterdir()) if d.exists() else []
    assert leftovers == [], f"异常路径留下了孤儿文件：{leftovers}"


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


def test_requires_a_knowledge_base(client):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid, with_files=False)

    r = _ask(client, sid, conv_id)
    assert r.status_code == 400
    assert "请先上传文件" in r.json()["error"]


def test_submit_shares_the_rate_limiter_with_text_chat(client, monkeypatch):
    monkeypatch.setattr(server, "_chat_limiter", SlidingWindowLimiter(1, 60))
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    first = client.post("/api/chat", json={"question": "什么是霍尔效应？",
                                           "session_id": sid, "conv_id": conv_id})
    assert first.status_code == 200, "第一次打字提问不被限流"
    second = _ask(client, sid, conv_id)
    assert second.status_code == 429, "打字提问耗掉的配额必须挡住图片提交（共用一把限流器）"
    retry_after = int(second.headers["Retry-After"])
    assert 1 <= retry_after <= 60, f"Retry-After 必须是窗口内剩余秒数：{retry_after}"


def _seed_image_message(client, monkeypatch, sid, conv_id):
    """造一条真的图片提问消息，返回它的 stored_name。"""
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
    """不能凭 stored_name 就发字节 —— 状态文件被改过也不许越出「这条对话引用过的图」。

    必须在会话上传目录里放一张**真实存在**、名字也合法（落在 `_STORED_NAME` 接受范围内）
    的图片：只请求一个盘上没有的名字时，404 可能只来自 `os.path.isfile`，把引用校验
    整段删掉用例照样绿，那就成了假绿。这里把 `used` 过滤去掉，请求会 200 发出字节。
    """
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    _seed_image_message(client, monkeypatch, sid, conv_id)
    stray = _upload_dir(sid, conv_id) / "deadbeef.png"
    stray.write_bytes(PNG)

    r = client.get(f"/api/conversations/{conv_id}/images/deadbeef.png?session_id={sid}")
    assert r.status_code == 404
    # 是处理函数自己拒的（请求没匹配到路由时返回的是 {"detail": "Not Found"}）
    assert r.json()["error"] == "图片不存在"
    assert r.content != PNG


def test_image_endpoint_checks_session_ownership(client, monkeypatch):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    stored = _seed_image_message(client, monkeypatch, sid, conv_id)

    # 另一台「浏览器」：新会话 cookie，拿别人的 conv_id 来取图
    other = TestClient(server.app)
    other.get("/api/session")
    r = other.get(f"/api/conversations/{conv_id}/images/{stored}?session_id={sid}")
    assert r.status_code == 403


def test_ask_image_endpoint_checks_session_ownership(client):
    """设计 §11.1 明列「`/api/ask/image` 未授权 403」（2026-11-30 最终审查 M8）。

    在此之前唯一的 403 用例守的是**取图**端点。提问端点自己那道 `_session_or_403`
    被整段删掉时没有任何用例会红 —— 那等于谁都能拿别人的 session_id 往别人的对话里提问，
    读图花的是别人的 API 额度，消息也落到别人的历史里。
    """
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    other = TestClient(server.app)          # 另一台「浏览器」：自己的 cookie
    other.get("/api/session")
    r = _ask(other, sid, conv_id)           # 拿别人的 session_id 提问
    assert r.status_code == 403
    # 归属校验在**落盘之前**：被拒的请求不许在别人的目录里留下图片
    assert not _upload_dir(sid, conv_id).exists(), "403 之前不许把图落盘"


def test_text_chat_never_emits_the_question_event(client):
    """`question` 事件是图片路径独有的（2026-11-30 最终审查 M8）。

    打字提问要是也推它，前端会拿 `content` 再刷一遍用户气泡（还会走进 `d.image`
    那条只有读图才有意义的分支）。`_with_question_event` 只该被 `/api/ask/image` 用。
    """
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    r = client.post("/api/chat", json={"question": "霍尔效应是什么？",
                                      "session_id": sid, "conv_id": conv_id})
    assert r.status_code == 200
    types = [e["type"] for e in _events(r)]
    # 保险丝：先确认真的走了 SSE 流，否则「没有 question」可以靠空响应假绿
    assert "token" in types and "done" in types, f"应当是一次正常的流式响应：{types}"
    assert "question" not in types, f"打字路径不该推 question 事件：{types}"


def test_path_traversal_names_are_refused(client, monkeypatch):
    """URL 路径里夹带穿越段的取图请求，必须由**取图端点自己**拒掉。

    `..%5C<stored>` 解码后是**一个**路径段（反斜杠不是 URL 分隔符），所以它真的会进到
    `get_conv_image`；`error == "图片不存在"` 就是「是取图端点拒的」的证据 —— 路由压根
    不匹配时回来的是 `{"detail": "Not Found"}`（用 `..%2f` 就是这么假绿的）。
    这种名字也永远不可能出现在 `messages[].image.stored` 里，所以它死在引用门；
    `_original_path` 那道守卫由 test_a_tampered_stored_name_cannot_escape_the_conversation_dir 钉。
    """
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    stored = _seed_image_message(client, monkeypatch, sid, conv_id)
    r = client.get(f"/api/conversations/{conv_id}/images/..%5C{stored}?session_id={sid}")
    assert r.status_code == 404
    assert r.json()["error"] == "图片不存在"
    assert r.content != PNG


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


def test_a_tampered_stored_name_cannot_escape_the_conversation_dir(client, monkeypatch):
    """状态文件被改过也不许越出对话自己的上传目录 —— 路径校验必须是唯一出口。

    `..\\evil.png` 在 URL 里是**一个路径段**（反斜杠不是 URL 分隔符，所以能走到
    处理函数），而它指向的是会话上传目录的**上一级**。把 `_original_path` 换成裸的
    `os.path.join` 后，这条用例就会把目录外的文件当图片发出去。
    """
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    _seed_image_message(client, monkeypatch, sid, conv_id)
    # 在「会话目录外面」放一张真图：能被读到就说明越界了
    (_upload_dir(sid, conv_id).parent / "evil.png").write_bytes(PNG)
    msgs = server.sessions[sid]["conversations"][conv_id]["messages"]
    msgs[0]["image"]["stored"] = "..\\evil.png"   # 引用校验会放行，只有路径校验能挡

    r = client.get(f"/api/conversations/{conv_id}/images/..%5Cevil.png?session_id={sid}")
    assert r.status_code == 404
    assert r.json()["error"] == "图片不存在"
    assert r.content != PNG


def test_original_path_refuses_traversal_on_any_platform():
    """`_original_path` 的穿越防护必须**与平台无关**（2026-11-30 最终审查 M1）。

    现有的穿越用例走的是 URL（`..%5Cevil.png`），要的是 Windows 上「反斜杠是路径分隔符」
    这个前提：在 POSIX 上 `os.path.basename('..\\evil.png')` 就是它自己，`_STORED_NAME`
    也不匹配，于是「删掉其中任意一道校验」都照样绿 —— CI 是 `ubuntu-latest`，那条用例
    在那儿会**静默失去区分力**。这里直接钉 `_original_path` 本身，两种分隔符写法都要求 None。
    """
    assert server._original_path("sid", "conv", "..\\evil.png") is None
    assert server._original_path("sid", "conv", "../evil.png") is None
    # 不含任何分隔符、但不像随机名的名字：只有 `_STORED_NAME` 那道校验能挡，
    # 这样「删掉白名单校验」在两个平台都会红（不是只靠 Windows 的路径语义）
    assert server._original_path("sid", "conv", "zzzzzzzz") is None
    path = server._original_path("sid", "conv", "deadbeef.png")
    assert path is not None and path.endswith("deadbeef.png"), "合法随机名仍要给出真路径"


def test_dirty_messages_yield_404_not_500(client, monkeypatch):
    """状态文件被改脏时也只能 404，不许 500 —— 本任务的威胁模型就是「状态可被篡改」。

    非 dict 的消息元素会让朴素的集合推导抛 AttributeError，`image.stored` 是列表这类
    不可哈希的值会让它抛 TypeError；两种都是 500。脏数据只该让「这个名字没被引用」，
    连带着正常的取图也必须照旧 200 —— 一条坏消息不能把整个取图端点弄挂。
    """
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    stored = _seed_image_message(client, monkeypatch, sid, conv_id)
    msgs = server.sessions[sid]["conversations"][conv_id]["messages"]
    msgs.append({"role": "user", "image": {"stored": ["x"]}})   # 不可哈希
    msgs.append("这不是一条消息")                                # 非 dict 元素

    bad = client.get(f"/api/conversations/{conv_id}/images/deadbeef.png?session_id={sid}")
    assert bad.status_code == 404
    assert bad.json()["error"] == "图片不存在"

    ok = client.get(f"/api/conversations/{conv_id}/images/{stored}?session_id={sid}")
    assert ok.status_code == 200
    assert ok.content == PNG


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
    {"stored": ["x"], "mime": "image/png"},
    "not-a-dict",
    ["x"],
])
def test_chat_drops_illegal_image_payloads(client, bad):
    """客户端能塞任何东西进 JSON：非法图片元信息一律丢弃，绝不落盘。

    参数里刻意都是**真值**（`["x"]` 而不是 `[]`）：空列表/空字典会被 `_answer_question`
    既有的 `if image:` 顺手挡掉，那样即使白名单整段删掉用例也照样绿，等于没测。
    """
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    r = client.post("/api/chat", json={
        "question": "ROE 是什么", "session_id": sid, "conv_id": conv_id, "image": bad})
    assert r.status_code == 200
    user = server.sessions[sid]["conversations"][conv_id]["messages"][0]
    assert "image" not in user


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


def test_recognize_vision_failure_does_not_echo_upstream_detail(client, monkeypatch, caplog):
    """读图失败的细节只进日志：用户文案固定，上游异常文本不许回显。

    502 以前把 `{e}` 拼进 JSON，上游的网关报错 / 内部地址会直接给到用户；
    同时 `logger.warning` 没带 `exc_info`，排查时只剩一行没有堆栈的字符串。
    """
    detail = "上游网关 500：secret-upstream-body"

    def boom(data, mime, hint=""):
        raise RuntimeError(detail)

    monkeypatch.setattr(server, "question_from_image", boom)
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    with caplog.at_level("WARNING", logger="ai_rag"):
        r = _recognize(client, sid, conv_id)

    assert r.status_code == 502
    assert r.json()["error"] == "读图失败，请重试或直接打字提问"
    assert detail not in r.text, "上游异常细节不许回显给用户"
    rec = next((x for x in caplog.records if "读图失败" in x.getMessage()), None)
    assert rec is not None, "读图失败必须留日志"
    assert rec.exc_info and isinstance(rec.exc_info[1], RuntimeError), \
        "日志必须带 exc_info，细节只进日志"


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


@pytest.mark.parametrize("which", ["recognize", "submit"])
def test_oversized_body_is_rejected_when_upload_size_is_unavailable(
        client, monkeypatch, which):
    """`_upload_size` 拿不到大小时（老 Starlette / 非 multipart 来源），
    读字节之后的第二道大小检查（`_image_upload_guard` 尾部）必须兜住。"""
    called = []
    monkeypatch.setattr(server, "question_from_image",
                        lambda *a, **k: called.append(1) or "x")
    monkeypatch.setattr(server, "IMAGE_MAX_BYTES", 10)
    monkeypatch.setattr(server, "_upload_size", lambda _f: None)  # 第一道门失效
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    big = b"\x89PNG" + b"0" * 100
    r = _recognize(client, sid, conv_id, data=big) if which == "recognize" \
        else _ask(client, sid, conv_id, data=big)
    assert r.status_code == 413
    assert r.json()["error"] == f"图片过大：上限 {server.IMAGE_MAX_MB} MB", \
        "必须命中 read() 之后的第二道检查"
    assert called == [], "超限拒绝必须早于模型调用"
    assert not _upload_dir(sid, conv_id).exists(), "超限拒绝必须早于落盘"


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
    second = client.post("/api/chat", json={"question": "什么是霍尔效应？",
                                            "session_id": sid, "conv_id": conv_id})
    assert second.status_code == 429, "识别耗掉的配额必须挡住打字提问（共用一把限流器）"
    retry_after = int(second.headers["Retry-After"])
    assert 1 <= retry_after <= 60, f"Retry-After 必须是窗口内剩余秒数：{retry_after}"


@pytest.mark.parametrize("which", ["recognize", "submit"])
def test_image_rate_limit_message_explains_the_two_quota_units(client, monkeypatch, which):
    """两个图片端点各扣 1 次配额：429 文案必须说清楚，不然「最多 20 次」会误导成 20 张图。"""
    monkeypatch.setattr(server, "_chat_limiter", SlidingWindowLimiter(1, 60))
    monkeypatch.setattr(server, "question_from_image", lambda *a, **k: "什么是霍尔效应？")
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    call = (lambda: _recognize(client, sid, conv_id)) if which == "recognize" \
        else (lambda: _ask(client, sid, conv_id))
    assert call().status_code == 200
    second = call()
    assert second.status_code == 429
    err = second.json()["error"]
    assert "请求过于频繁" in err
    assert "图片提问" in err and "各计 1 次" in err, f"文案要说明两次配额：{err}"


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
