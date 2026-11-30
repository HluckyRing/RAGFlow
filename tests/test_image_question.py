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


def test_empty_retrieval_returns_400_and_deletes_the_stored_image(client, monkeypatch):
    """检索没命中时 `_answer_question` 返回 400（不是流），这次提问没入库 —— 图片必须删掉。

    这条是简报明确列出的删图分支之一，也是「缺陷存在时测试仍然通过」的高危点：
    把端点里 `if not isinstance(response, StreamingResponse)` 那段删掉，本用例必须变红。
    """
    monkeypatch.setattr(server, "question_from_image",
                        lambda data, mime, hint="": "什么是霍尔效应？")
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


def test_answer_question_crash_deletes_the_stored_image_and_reraises(client, monkeypatch):
    """检索/落盘阶段直接抛异常时也不许留孤儿文件，异常本身照旧往上抛（FastAPI 记 500）。

    与上一条同一个病根：只要「图片已经落盘」之后的任何一条出口漏了 `_delete_original`，
    线上就会攒孤儿文件，而 12 条用例照样全绿。
    """
    monkeypatch.setattr(server, "question_from_image",
                        lambda data, mime, hint="": "什么是霍尔效应？")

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
