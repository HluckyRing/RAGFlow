# -*- coding: utf-8 -*-
"""多模态图片提问接口（2026-12-23）。

图片只作题面与辅助信息，知识库是唯一答案依据；旧的两段式识别/确认接口已退役。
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
from src.prompts import REFUSAL_MARKER
from src.security import SlidingWindowLimiter

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
PNG2 = b"\x89PNG\r\n\x1a\n" + b"1" * 64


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
                        lambda q, c, h, images=None: iter(["霍尔效应", "是……"]))
    monkeypatch.setattr(server, "understand_images",
                        lambda images, user_text="": {
                            "question": "图中题目是什么？",
                            "search_query": "霍尔效应",
                        })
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


def _ask(client, sid, conv_id, images=None, text="", reuse_images=None,
         truncate_to=None, reuse_raw=None):
    data = {"session_id": sid, "conv_id": conv_id, "text": text}
    if reuse_raw is not None:
        data["reuse_images"] = reuse_raw
    elif reuse_images is not None:
        data["reuse_images"] = json.dumps(reuse_images)
    if truncate_to is not None:
        data["truncate_to"] = str(truncate_to)
    files = [("images", (name, io.BytesIO(data_bytes), mime))
             for data_bytes, name, mime in (images or [])]
    kwargs = {"data": data}
    if files:
        kwargs["files"] = files
    return client.post("/api/ask/image", **kwargs)


def _events(resp):
    return [json.loads(line[6:]) for line in resp.text.split("\n")
            if line.startswith("data: ")]


def _upload_dir(sid, conv_id):
    return Path(server._conv_upload_dir(sid, conv_id))


def _seed_ok_image(client, sid, conv_id, data=PNG, name="shot.png", mime="image/png",
                   text=""):
    r = _ask(client, sid, conv_id, images=[(data, name, mime)], text=text)
    assert r.status_code == 200, r.text
    msgs = server.sessions[sid]["conversations"][conv_id]["messages"]
    for m in reversed(msgs):
        if m.get("role") == "user" and m.get("images"):
            return m["images"][0]["stored"]
    raise AssertionError("没有找到刚落盘的图片消息")


def test_old_recognize_route_is_gone(client):
    r = client.post("/api/ask/image/recognize",
                    files={"image": ("a.png", io.BytesIO(PNG), "image/png")})
    assert r.status_code == 404


def test_image_only_success_persists_derived_question_and_images_event(client, monkeypatch):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    seen = {}

    def fake_stream(q, c, h, images=None):
        seen["q"] = q
        seen["images"] = images
        yield "答案"

    monkeypatch.setattr(server, "stream_answer", fake_stream)
    r = _ask(client, sid, conv_id, images=[(PNG, "shot.png", "image/png")])
    assert r.status_code == 200
    events = _events(r)
    types = [e["type"] for e in events]
    assert types[0] == "images", f"首事件必须是 images：{types}"
    image = events[0]["images"][0]
    assert set(image) == {"stored", "mime"}
    assert image["mime"] == "image/png" and image["stored"].endswith(".png")
    msgs = server.sessions[sid]["conversations"][conv_id]["messages"]
    assert msgs[0]["role"] == "user"
    assert msgs[0]["content"] == ""
    assert msgs[0]["images"] == events[0]["images"]
    assert msgs[0]["derived_question"] == "图中题目是什么？"
    assert "image" not in msgs[0], "新消息只写 images 数组，不再写旧 image 字段"
    assert seen["q"] == "图中题目是什么？"
    assert seen["images"] == [(PNG, "image/png")]
    assert "token" in types and types[-1] == "done"


def test_image_with_user_text_keeps_user_content_and_skips_derived_question(
        client, monkeypatch):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    vision = {}
    streamed = {}

    def fake_understand(images, user_text=""):
        vision["images"] = list(images)
        vision["text"] = user_text
        return {"question": "整理后的问题", "search_query": "霍尔效应 三点"}

    def fake_stream(q, c, h, images=None):
        streamed["q"] = q
        streamed["images"] = images
        yield "答案"

    monkeypatch.setattr(server, "understand_images", fake_understand)
    monkeypatch.setattr(server, "stream_answer", fake_stream)
    r = _ask(client, sid, conv_id, images=[(PNG, "shot.png", "image/png")],
             text="  用三点总结  ")
    assert r.status_code == 200
    msgs = server.sessions[sid]["conversations"][conv_id]["messages"]
    assert msgs[0]["content"] == "用三点总结"
    assert "derived_question" not in msgs[0]
    assert vision["text"] == "用三点总结"
    assert streamed["q"] == "用三点总结"
    assert streamed["images"] == [(PNG, "image/png")]


def test_multiple_images_forwarded_in_order_and_served(client, monkeypatch):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    seen = {}

    def fake_understand(images, user_text=""):
        seen["vision"] = [data for data, _ in images]
        return {"question": "比较两张图", "search_query": "对比"}

    def fake_stream(q, c, h, images=None):
        seen["answer"] = [data for data, _ in images]
        yield "答案"

    monkeypatch.setattr(server, "understand_images", fake_understand)
    monkeypatch.setattr(server, "stream_answer", fake_stream)
    r = _ask(client, sid, conv_id,
             images=[(PNG, "a.png", "image/png"), (PNG2, "b.jpg", "image/jpeg")],
             text="比较这两张图")
    assert r.status_code == 200
    assert seen["vision"] == [PNG, PNG2]
    assert seen["answer"] == [PNG, PNG2]
    msgs = server.sessions[sid]["conversations"][conv_id]["messages"]
    assert len(msgs[0]["images"]) == 2
    events = _events(r)
    assert len(events[0]["images"]) == 2
    for item in msgs[0]["images"]:
        got = client.get(f"/api/conversations/{conv_id}/images/{item['stored']}?session_id={sid}")
        assert got.status_code == 200 and got.content in (PNG, PNG2)


def test_no_kb_files_is_still_400_and_never_calls_vision(client, monkeypatch):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid, with_files=False)
    monkeypatch.setattr(server, "understand_images",
                        lambda *a, **k: pytest.fail("没有知识库文件不该调识图"))
    r = _ask(client, sid, conv_id, images=[(PNG, "shot.png", "image/png")])
    assert r.status_code == 400
    assert "请先上传文件" in r.json()["error"]
    assert not _upload_dir(sid, conv_id).exists() or not list(_upload_dir(sid, conv_id).iterdir())


def test_missing_images_is_400(client):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    r = _ask(client, sid, conv_id)
    assert r.status_code == 400
    assert r.json()["error"] == "没有收到图片"


def test_image_count_limit(client, monkeypatch):
    monkeypatch.setattr(server, "IMAGE_MAX_COUNT", 1)
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    r = _ask(client, sid, conv_id,
             images=[(PNG, "a.png", "image/png"), (PNG2, "b.png", "image/png")])
    assert r.status_code == 400
    assert "一次最多上传 1 张图片" in r.json()["error"]
    assert _ask(client, sid, conv_id, images=[(PNG, "a.png", "image/png")]).status_code == 200


@pytest.mark.parametrize("name,mime", [
    ("a.txt", "text/plain"),
    ("a.pdf", "application/pdf"),
    ("a.gif", "image/gif"),
    ("noext", "application/octet-stream"),
])
def test_rejects_bad_formats_without_calling_vision(client, monkeypatch, name, mime):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    monkeypatch.setattr(server, "understand_images",
                        lambda *a, **k: pytest.fail("格式不对不该调识图"))
    r = _ask(client, sid, conv_id, images=[(PNG, name, mime)])
    assert r.status_code == 400


def test_rejects_oversized_image_at_door_and_after_read(client, monkeypatch):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    big = b"\x89PNG" + b"0" * 100
    monkeypatch.setattr(server, "IMAGE_MAX_BYTES", 10)
    r = _ask(client, sid, conv_id, images=[(big, "big.png", "image/png")])
    assert r.status_code == 413
    monkeypatch.setattr(server, "_upload_size", lambda f: 1)
    r2 = _ask(client, sid, conv_id, images=[(big, "big.png", "image/png")])
    assert r2.status_code == 413
    assert not _upload_dir(sid, conv_id).exists() or not list(_upload_dir(sid, conv_id).iterdir())


def test_rejects_empty_image_bytes(client):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    r = _ask(client, sid, conv_id, images=[(b"", "empty.png", "image/png")])
    assert r.status_code == 400
    assert r.json()["error"] == "图片是空的"


def test_rate_limit_is_one_quota_per_request_and_shared_with_text_chat(client, monkeypatch):
    monkeypatch.setattr(server, "_chat_limiter", SlidingWindowLimiter(1, 60))
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    first = _ask(client, sid, conv_id, images=[(PNG, "shot.png", "image/png")])
    assert first.status_code == 200, "一次图片请求只应消耗 1 次配额"
    second = _ask(client, sid, conv_id, images=[(PNG, "shot.png", "image/png")])
    assert second.status_code == 429
    err = second.json()["error"]
    assert "请求过于频繁" in err
    assert "各计 1 次" not in err, "旧的两段式配额文案必须删掉"
    assert 1 <= int(second.headers["Retry-After"]) <= 60
    monkeypatch.setattr(server, "_chat_limiter", SlidingWindowLimiter(1, 60))
    assert client.post("/api/chat", json={"question": "霍尔效应是什么？",
                                          "session_id": sid, "conv_id": conv_id}).status_code == 200
    assert _ask(client, sid, conv_id, images=[(PNG, "shot.png", "image/png")]).status_code == 429


def test_ask_and_get_image_check_session_ownership(client):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    stored = _seed_ok_image(client, sid, conv_id)

    other = TestClient(server.app)
    other.get("/api/session")
    r = _ask(other, sid, conv_id, images=[(PNG, "shot.png", "image/png")])
    assert r.status_code == 403
    got = other.get(f"/api/conversations/{conv_id}/images/{stored}?session_id={sid}")
    assert got.status_code == 403
    assert len(list(_upload_dir(sid, conv_id).iterdir())) == 1


def test_vision_failure_without_text_is_502_and_cleans_new_images(client, monkeypatch):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    def boom(*a, **k):
        raise RuntimeError("识图网关 500")

    monkeypatch.setattr(server, "understand_images", boom)
    r = _ask(client, sid, conv_id, images=[(PNG, "shot.png", "image/png")])
    assert r.status_code == 502
    assert server.sessions[sid]["conversations"][conv_id]["messages"] == []
    assert not _upload_dir(sid, conv_id).exists() or not list(_upload_dir(sid, conv_id).iterdir())


def test_vision_failure_with_text_degrades_to_user_query(client, monkeypatch):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    queries = []

    def fake_retrieve(q, *a, **k):
        queries.append(q)
        return ("背景：霍尔效应是……", [{"text": "背景", "file_name": "a.txt"}])

    def boom(*a, **k):
        raise RuntimeError("识图网关 500")

    monkeypatch.setattr(server, "retrieve_and_build_context", fake_retrieve)
    monkeypatch.setattr(server, "understand_images", boom)
    r = _ask(client, sid, conv_id, images=[(PNG, "shot.png", "image/png")],
             text="霍尔效应是什么")
    assert r.status_code == 200
    assert queries == ["霍尔效应是什么"]
    events = _events(r)
    assert events[0]["type"] == "images"
    msgs = server.sessions[sid]["conversations"][conv_id]["messages"]
    assert msgs[0]["content"] == "霍尔效应是什么"
    assert msgs[0]["images"]


def test_retrieval_empty_400_deletes_new_images(client, monkeypatch):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    monkeypatch.setattr(server, "retrieve_and_build_context", lambda *a, **k: ("", []))
    r = _ask(client, sid, conv_id, images=[(PNG, "shot.png", "image/png")])
    assert r.status_code == 400
    assert r.json()["error"] == "未找到相关内容"
    assert server.sessions[sid]["conversations"][conv_id]["messages"] == []
    assert not _upload_dir(sid, conv_id).exists() or not list(_upload_dir(sid, conv_id).iterdir())


def test_reuse_images_validation_and_failed_truncated_request_keeps_history(
        client, monkeypatch):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    stored = _seed_ok_image(client, sid, conv_id)
    assert len(server.sessions[sid]["conversations"][conv_id]["messages"]) == 2

    monkeypatch.setattr(server, "retrieve_and_build_context", lambda *a, **k: ("", []))
    r = _ask(client, sid, conv_id,
             reuse_images=[{"stored": stored, "mime": "image/png"}],
             text="追问", truncate_to=0)
    assert r.status_code == 400
    assert len(server.sessions[sid]["conversations"][conv_id]["messages"]) == 2
    assert (_upload_dir(sid, conv_id) / stored).is_file()

    assert _ask(client, sid, conv_id, images=[(PNG, "a.png", "image/png")],
                reuse_raw="{bad").status_code == 400
    assert _ask(client, sid, conv_id,
                reuse_images=[{"stored": stored, "mime": "text/html"}],
                text="x").status_code == 400
    assert _ask(client, sid, conv_id,
                reuse_images=[{"stored": "deadbeef.png", "mime": "image/png"}],
                text="x").status_code == 400
    msgs = server.sessions[sid]["conversations"][conv_id]["messages"]
    msgs.append({"role": "user", "content": "x",
                 "images": [{"stored": "deadbeef.png", "mime": "image/png"}]})
    assert _ask(client, sid, conv_id,
                reuse_images=[{"stored": "deadbeef.png", "mime": "image/png"}],
                text="x").status_code == 400


def test_reuse_image_reads_go_through_run_in_threadpool(client, monkeypatch):
    """复用图的 isfile + open/read 必须经 run_in_threadpool，不能在事件循环上同步读盘。"""
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    stored = _seed_ok_image(client, sid, conv_id)

    calls = []
    real = server.run_in_threadpool

    async def spy(func, *args, **kwargs):
        calls.append(getattr(func, "__name__", repr(func)))
        return await real(func, *args, **kwargs)

    monkeypatch.setattr(server, "run_in_threadpool", spy)

    r = _ask(client, sid, conv_id,
             reuse_images=[{"stored": stored, "mime": "image/png"}], text="追问")
    assert r.status_code == 200, r.text
    assert "_load_reuse_items" in calls, "复用图读盘必须走 run_in_threadpool"

    # 盘上不存在：检查同样要在工作线程里做，并保留原有 400 文案
    calls.clear()
    conv = server.sessions[sid]["conversations"][conv_id]
    conv["messages"].append({"role": "user", "content": "x",
                             "images": [{"stored": "deadbeef.png", "mime": "image/png"}]})
    bad = _ask(client, sid, conv_id,
               reuse_images=[{"stored": "deadbeef.png", "mime": "image/png"}], text="x")
    assert bad.status_code == 400
    assert bad.json()["error"] == "图片不存在"
    assert "_load_reuse_items" in calls, "文件存在性检查也必须在线程池里做"


def test_truncate_reuse_keeps_reused_and_cleans_orphan_images(client):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    stored_a = _seed_ok_image(client, sid, conv_id, data=PNG, name="a.png")
    stored_b = _seed_ok_image(client, sid, conv_id, data=PNG2, name="b.png")
    assert len(server.sessions[sid]["conversations"][conv_id]["messages"]) == 4
    r = _ask(client, sid, conv_id,
             reuse_images=[{"stored": stored_a, "mime": "image/png"}],
             text="重问", truncate_to=0)
    assert r.status_code == 200
    msgs = server.sessions[sid]["conversations"][conv_id]["messages"]
    assert len(msgs) == 2
    assert msgs[0]["images"][0]["stored"] == stored_a
    d = _upload_dir(sid, conv_id)
    assert (d / stored_a).is_file(), "被复用的图不能删"
    assert not (d / stored_b).exists(), "被截断且不再引用的旧图必须清理"


def test_disconnect_499_deletes_new_image(client):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    owner = client.cookies.get(server.OWNER_COOKIE)
    assert owner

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
            request=request, images=[image], text="",
            session_id=sid, conv_id=conv_id, truncate_to="", reuse_images="")

    response = asyncio.run(_call())
    assert not hasattr(response, "body_iterator")
    assert response.status_code == 499
    assert server.sessions[sid]["conversations"][conv_id]["messages"] == []
    assert not _upload_dir(sid, conv_id).exists() or not list(_upload_dir(sid, conv_id).iterdir())


def test_answer_question_crash_deletes_new_images_and_reraises(client, monkeypatch):
    async def boom(*args, **kwargs):
        raise RuntimeError("检索炸了")

    monkeypatch.setattr(server, "_answer_question", boom)
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    with pytest.raises(RuntimeError, match="检索炸了"):
        _ask(client, sid, conv_id, images=[(PNG, "shot.png", "image/png")])
    assert server.sessions[sid]["conversations"][conv_id]["messages"] == []
    assert not _upload_dir(sid, conv_id).exists() or not list(_upload_dir(sid, conv_id).iterdir())


def test_refusal_events_omit_sources_and_keep_images_event(client, monkeypatch):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)

    def refuse(q, c, h, images=None):
        yield REFUSAL_MARKER
        yield "材料不足"

    monkeypatch.setattr(server, "stream_answer", refuse)
    r = _ask(client, sid, conv_id, images=[(PNG, "shot.png", "image/png")])
    assert r.status_code == 200
    events = _events(r)
    types = [e["type"] for e in events]
    assert types[0] == "images"
    assert "refused" in types
    assert "sources" not in types, "拒答绝不挂来源"
    refused = next(e for e in events if e["type"] == "refused")
    assert refused["searched_files"] == 1
    msgs = server.sessions[sid]["conversations"][conv_id]["messages"]
    assert msgs[0]["images"], "拒答时用户消息与图片照常落盘"
    assert msgs[1]["refused"] is True and "sources" not in msgs[1]


def test_legacy_image_message_is_served_and_reusable(client):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    stored = server._store_original(sid, conv_id, "q.png", PNG)
    conv = server.sessions[sid]["conversations"][conv_id]
    conv["messages"] = [{"role": "user", "content": "旧问题",
                         "image": {"stored": stored, "mime": "image/png"}}]
    got = client.get(f"/api/conversations/{conv_id}/images/{stored}?session_id={sid}")
    assert got.status_code == 200 and got.content == PNG

    r = _ask(client, sid, conv_id,
             reuse_images=[{"stored": stored, "mime": "image/png"}], text="追问")
    assert r.status_code == 200
    msgs = server.sessions[sid]["conversations"][conv_id]["messages"]
    assert msgs[-2]["images"] == [{"stored": stored, "mime": "image/png"}]


def test_get_image_rejects_unreferenced_and_dirty_messages(client):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    stored = _seed_ok_image(client, sid, conv_id)
    stray = _upload_dir(sid, conv_id) / "deadbeef.png"
    stray.write_bytes(PNG)
    msgs = server.sessions[sid]["conversations"][conv_id]["messages"]
    msgs.append({"role": "user", "image": {"stored": ["x"]}})
    msgs.append("这不是一条消息")

    bad = client.get(f"/api/conversations/{conv_id}/images/deadbeef.png?session_id={sid}")
    assert bad.status_code == 404 and bad.json()["error"] == "图片不存在"
    ok = client.get(f"/api/conversations/{conv_id}/images/{stored}?session_id={sid}")
    assert ok.status_code == 200 and ok.content == PNG
    conv = server.sessions[sid]["conversations"][conv_id]
    conv["messages"] = [{"role": "user", "content": "旧",
                         "image": {"stored": stored, "mime": "image/png"}}]
    assert client.get(f"/api/conversations/{conv_id}/images/{stored}?session_id={sid}").status_code == 200


def test_delete_conversation_deletes_images(client):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    _seed_ok_image(client, sid, conv_id)
    d = _upload_dir(sid, conv_id)
    assert d.exists() and list(d.iterdir())
    assert client.delete(f"/api/conversations/{conv_id}?session_id={sid}").status_code == 200
    assert not d.exists()


def test_original_path_refuses_traversal_on_any_platform():
    assert server._original_path("sid", "conv", "..\\evil.png") is None
    assert server._original_path("sid", "conv", "../evil.png") is None
    assert server._original_path("sid", "conv", "zzzzzzzz") is None
    path = server._original_path("sid", "conv", "deadbeef.png")
    assert path is not None and path.endswith("deadbeef.png")


def test_chat_ignores_image_field_and_never_emits_images_event(client):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    r = client.post("/api/chat", json={
        "question": "霍尔效应是什么？", "session_id": sid, "conv_id": conv_id,
        "image": {"stored": "deadbeef.png", "mime": "image/png"}})
    assert r.status_code == 200
    types = [e["type"] for e in _events(r)]
    assert "images" not in types
    user = server.sessions[sid]["conversations"][conv_id]["messages"][0]
    assert "images" not in user and "image" not in user


def test_invalid_truncate_returns_400_and_cleans_new_images(client):
    sid = client.get("/api/session").json()["session_id"]
    conv_id = _prepare(client, sid)
    r = _ask(client, sid, conv_id, images=[(PNG, "shot.png", "image/png")],
             truncate_to="abc")
    assert r.status_code == 400
    assert "truncate_to" in r.json()["error"]
    assert not _upload_dir(sid, conv_id).exists() or not list(_upload_dir(sid, conv_id).iterdir())
    r2 = _ask(client, sid, conv_id, images=[(PNG, "shot.png", "image/png")],
              truncate_to=99)
    assert r2.status_code == 400
    d = _upload_dir(sid, conv_id)
    assert not d.exists() or not list(d.iterdir())
