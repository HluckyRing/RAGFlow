# -*- coding: utf-8 -*-
import json
import uuid
import os
import re
import time
import hashlib
import shutil
import threading
from fastapi import FastAPI, UploadFile, File, Form, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse, HTMLResponse, JSONResponse, FileResponse

import src.state as state
import src.answerability as answerability
import src.config as config
from src.config import (logger, MAX_UPLOAD_BYTES, MAX_UPLOAD_MB, HOST, PORT,
                        UPLOAD_DIR, IMAGE_MAX_BYTES, IMAGE_MAX_MB, IMAGE_MAX_COUNT)
from src.loaders import load_file
from src.pdf_ingestion import split_files
from src.text_utils import strip_surrogates, strip_surrogates_counted
from src.retrieval import (init_vector_store, sanitize_collection_name, drop_collection,
                           chroma_meta, yika_index_blocks, yika_retrieve,
                           yika_delete_collection)
from src.llm import (resolve_query, retrieve_and_build_context, stream_answer,
                     source_list, LLMStreamError, refusal_state, strip_refusal_marker)
from src.vision import understand_images
import hmac
import secrets

from fastapi import HTTPException

from src.security import SlidingWindowLimiter

# session_id -> 状态 dict。与 state 模块的缓存共用同一个对象，改动会被 _save_state 落盘。
sessions = {}

# /api/chat 限流：每问一次都要花钱调大模型。按**客户端 IP** 计数 —— session_id 是
# 客户端自己生成的，换一个就绕过了。0 表示关闭。
_chat_limiter = SlidingWindowLimiter(config.CHAT_RATE_LIMIT, config.CHAT_RATE_WINDOW)
_sessions_lock = threading.Lock()

_INDEX_PATH = os.path.join(os.path.dirname(__file__), "templates", "index.html")
_VENDOR_DIR = os.path.join(os.path.dirname(__file__), "templates", "vendor")
# 只放行这几个本地 vendor 库（原文件预览用）；用白名单而不是静态目录挂载，
# 目录里以后多放任何东西也不会被顺手暴露出去。
_VENDOR_ASSETS = {"jszip.min.js", "docx-preview.min.js", "xlsx.core.min.js",
                  "aiden0z-pptx-renderer.browser.es.js"}

app = FastAPI(title="RAGFlow")


@app.middleware("http")
async def _auth_and_csrf_guard(request: Request, call_next):
    """逐请求鉴权 + CSRF（2026-11-24 第二十二轮，待办 ⑦ 第一刀）。

    以前 `AUTH_TOKEN` **只在启动时**被检查（对外监听必须设），请求到达时一次都没校验过 ——
    设了 token 的对外部署实际上对任何人开放，还带着「我设过 token」的错觉。这里补上：

    - 设了 `AUTH_TOKEN` → 所有请求必须带正确的 **HTTP Basic** 凭证（用户名随便填，密码 = token）；
      401 带 `WWW-Authenticate`，浏览器会弹一次框，之后同源请求自动带凭证（前端零改动）；
    - **CSRF**：Basic 凭证是浏览器自动附带的，所以写操作带 `Origin` 且与 Host 不同源 → 403；
      不带 `Origin`（curl / 脚本）放行 —— 匿名请求已经被上一条挡住；
    - **没设 token（默认回环单机）→ 原样放行**，零摩擦，行为与改造前一致。
    """
    from src.security import basic_auth_ok, origin_allowed

    if not origin_allowed(request.headers.get("origin"), request.headers.get("host"),
                          request.method):
        logger.warning("拒绝跨站写请求：Origin=%s Host=%s",
                       request.headers.get("origin"), request.headers.get("host"))
        return JSONResponse({"error": "跨站请求被拒绝（Origin 与 Host 不一致）"}, status_code=403)
    if not basic_auth_ok(request.headers.get("authorization"), config.AUTH_TOKEN):
        return JSONResponse(
            {"error": "需要 AUTH_TOKEN 凭证：HTTP Basic，用户名随便填、密码填 AUTH_TOKEN"},
            status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="RAGFlow"'},
        )
    return await call_next(request)


def _conv_cname(conv_id):
    return sanitize_collection_name("conv_" + conv_id)


# ── 上传原件（原文件预览用）────────────────────────────────────────────
# 目录布局：UPLOAD_DIR/<sha1(session_id)>/<清洗后的 conv_id>/<随机名><扩展名>。
# 原始文件名只作展示与扩展名来源，绝不参与磁盘路径，避免路径穿越。
_SAFE_EXT = re.compile(r"^\.[a-z0-9]{1,16}$")
_STORED_NAME = re.compile(r"^[0-9a-f]{8,64}(\.[a-z0-9]{1,16})?$")

# 能在浏览器里安全内联的格式；其余一律 attachment，避免把上传内容当 HTML 执行。
_INLINE_MEDIA = {
    ".pdf": "application/pdf",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
}
_ATTACH_MEDIA = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".pptm": "application/vnd.ms-powerpoint.presentation.macroEnabled.12",
}


def _safe_ext(file_name):
    ext = os.path.splitext(file_name or "")[1].lower()
    return ext if _SAFE_EXT.match(ext) else ""


def _media_info(file_name):
    """返回 (media_type, 是否内联)。未知格式按二进制附件下发。"""
    ext = _safe_ext(file_name)
    if ext in _INLINE_MEDIA:
        return _INLINE_MEDIA[ext], True
    if ext in _ATTACH_MEDIA:
        return _ATTACH_MEDIA[ext], False
    return "application/octet-stream", False


def _conv_upload_dir(sid, conv_id):
    safe_sid = hashlib.sha1((sid or "").encode("utf-8")).hexdigest()[:32]
    safe_conv = re.sub(r"[^0-9A-Za-z_-]", "_", conv_id or "")[:64] or "conv"
    return os.path.join(UPLOAD_DIR, safe_sid, safe_conv)


def _store_original(sid, conv_id, file_name, data):
    """把上传原字节落盘，返回写入状态文件的 stored_name。"""
    stored_name = uuid.uuid4().hex + _safe_ext(file_name)
    directory = _conv_upload_dir(sid, conv_id)
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, stored_name), "wb") as fh:
        fh.write(data)
    return stored_name


def _original_path(sid, conv_id, stored_name):
    """stored_name → 磁盘路径。名字非法直接 None（状态文件被篡改也不越出 UPLOAD_DIR）。"""
    if not stored_name or os.path.basename(stored_name) != stored_name:
        return None
    if not _STORED_NAME.match(stored_name):
        return None
    return os.path.join(_conv_upload_dir(sid, conv_id), stored_name)


def _delete_original(sid, conv_id, stored_name):
    path = _original_path(sid, conv_id, stored_name)
    if path and os.path.isfile(path):
        try:
            os.remove(path)
        except OSError:
            logger.warning("删除原件失败: %s", path)


def _delete_conv_uploads(sid, conv_id):
    """删对话时整目录清掉原件。ignore_errors：目录可能本来就不存在。"""
    shutil.rmtree(_conv_upload_dir(sid, conv_id), ignore_errors=True)


def _serializable_file(f):
    out = {"file_name": f.get("file_name"),
           "file_text": strip_surrogates(f.get("file_text", ""))}
    # 旧数据没有 stored_name；保持原样不写 None，兼容既有状态文件形状。
    if f.get("stored_name"):
        out["stored_name"] = f["stored_name"]
    return out


def _file_summary(f):
    return {"file_name": f["file_name"], "has_original": bool(f.get("stored_name"))}


def _conv_full_text(conv):
    """对话全文 = 各文件文本拼接。这是派生值，不落盘（见 P1-9）。

    这里**不做空值兜底**：文件被删光时结果必须是空串，否则索引里会残留已删掉的
    正文。历史状态文件里「有 full_text 却没有 files」的兼容放在 _hydrate_collections。
    """
    return "\n\n".join(f.get("file_text", "") for f in (conv.get("files") or []))


def _sanitize_messages(messages):
    """落盘前洗一遍消息正文（客户端可以用 \\ud800 这类 JSON 转义直接塞进来）。"""
    out = []
    for m in messages:
        if isinstance(m, dict):
            updated = m
            if isinstance(m.get("content"), str):
                updated = {**updated, "content": strip_surrogates(m["content"])}
            if isinstance(m.get("derived_question"), str):
                updated = {**updated,
                           "derived_question": strip_surrogates(m["derived_question"])}
            m = updated
        out.append(m)
    return out


def _serializable(sess):
    """剥掉 collection / use_vector / _cname 这些不可序列化的运行时字段。

    顺带把正文洗干净：state 用 json.dump(ensure_ascii=False) 落盘，孤立代理字符会让
    整个保存抛 UnicodeEncodeError，而且该异常被 state 内部吞掉 —— 表现为「接口成功、
    状态没存」。这是落盘前的最后一道防线。
    """
    convs_out = {}
    for cid, c in sess.get("conversations", {}).items():
        convs_out[cid] = {
            "name": c.get("name", "对话"),
            "created_at": c.get("created_at", 0),
            "files": [_serializable_file(f) for f in c.get("files", [])],
            "messages": _sanitize_messages(c.get("messages", [])),
            # 不落盘 full_text：它是 files 里各 file_text 的拼接，加载时由
            # _hydrate_collections 重新派生（见 P1-9）。
            "collection_name": c.get("_cname") or c.get("collection_name") or _conv_cname(cid),
        }
    return {"active_conv": sess.get("active_conv"), "conversations": convs_out,
            # 会话归属令牌的哈希：只存哈希，明文只在 cookie 里（2026-11-24）
            "session_token_hash": sess.get("session_token_hash")}


# ── 会话归属（2026-11-24 第二十二轮，待办 ⑦ 第二刀）──
#
# 病根：`session_id` 是**客户端生成**的（`localStorage.ragflow_sid`），服务端对任何 sid 都
# 无条件加载状态 —— sid 一旦泄漏（它天天出现在 URL 里：`?session_id=...`、预览链接、历史记录），
# 别人就能读到整份会话、还能往里提问（花你的额度）。
#
# 做法：服务端**下发 HttpOnly cookie**（值 `sid.token`），状态里只存 `sha256(token)`；
# 之后所有接口都要求「cookie 的 sid 与 token 都对得上」。token 不落明文 —— 拿到状态文件也
# 伪造不出 cookie。

OWNER_COOKIE = "ragflow_owner"
OWNER_MAX_AGE = 365 * 24 * 3600          # 一年：本地工具，别让用户天天重新开会话


def _hash_owner(token):
    """令牌只存哈希（状态文件被拷走也不等于能冒充）。"""
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()


def _issue_owner(sid):
    """给会话发一个新令牌：哈希进状态，明文只出现在 Set-Cookie 里。"""
    token = secrets.token_urlsafe(32)
    with _sessions_lock:
        sess = sessions.setdefault(sid, {})
    sess["session_token_hash"] = _hash_owner(token)
    _save_state(sid)
    return token


def _owner_cookie(request):
    """从 cookie 里取 `(sid, token)`；没有或格式不对返回 `("", "")`。"""
    raw = request.cookies.get(OWNER_COOKIE) or ""
    sid, _, token = str(raw).partition(".")
    return (sid, token) if sid and token else ("", "")


def _owner_ok(request, sid, sess):
    """cookie 是否就是这个会话的钥匙。"""
    expected = (sess or {}).get("session_token_hash")
    cookie_sid, token = _owner_cookie(request)
    if not expected or not token or cookie_sid != sid:
        return False
    return hmac.compare_digest(_hash_owner(token), str(expected))


def _request_is_https(request):
    """这次请求是不是走的 HTTPS。

    反代（nginx / Caddy / Cloudflare）后面直连是 http，真实 scheme 只在 `X-Forwarded-Proto`
    里；只认第一个值（多级代理会追加），并且**不信任**它来决定安全边界 —— 这里只用来决定
    cookie 要不要带 `Secure`（判断反了最多是「cookie 没被标记」，不会放宽归属校验）。
    """
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    if proto:
        return proto == "https"
    return request.url.scheme == "https"


def _cookie_secure(request):
    """要不要给归属 cookie 加 `Secure`：`COOKIE_SECURE=auto|1|0`。

    为什么要这一层（2026-11-25 第二十四轮）：以前 cookie 硬编码不带 `Secure`，对外套 HTTPS
    后它就能被明文信道带出去；但直接无脑加 `Secure`，本机 http 调试时浏览器会**丢掉**这个
    cookie，表现成「刷新就掉会话」。`auto` 两头都照顾。
    """
    setting = str(getattr(config, "COOKIE_SECURE", "auto") or "auto").strip().lower()
    if setting in ("1", "true", "yes", "on"):
        return True
    if setting in ("0", "false", "no", "off"):
        return False
    return _request_is_https(request)


def _attach_owner(response, sid, token, secure=False):
    """把钥匙放进 HttpOnly cookie（JS 读不到，XSS 也偷不走）。

    `secure` 由调用方按请求算（`_cookie_secure`）：HTTPS 上才加 `Secure`，本机 http 不加。
    """
    response.set_cookie(OWNER_COOKIE, f"{sid}.{token}", max_age=OWNER_MAX_AGE,
                        httponly=True, samesite="lax", secure=bool(secure), path="/")
    return response


def _session_or_403(request, session_id):
    """取会话并校验归属；不是这个浏览器的会话就 403（在进任何业务逻辑之前）。"""
    sid, sess = _ensure_session(session_id)
    if not _owner_ok(request, sid, sess):
        logger.warning("会话归属校验失败：sid=%s（cookie 的 sid=%s）",
                       sid, _owner_cookie(request)[0] or "无")
        raise HTTPException(status_code=403,
                            detail="会话归属校验失败：这个 session_id 不属于当前浏览器")
    return sid, sess


def _save_state(session_id):
    """把内存里的会话状态落盘。真正的写盘在 state.save() 的会话锁内完成。"""
    with _sessions_lock:
        sess = sessions.get(session_id)
    if not sess:
        return
    state.save(session_id, _serializable(sess))


def _hydrate_collections(session_id, data):
    """首次加载后为每个对话恢复 Chroma 句柄和运行时字段（只做一次）。

    会触发 embedding 模型加载，属于阻塞操作，调用方必须放进线程池。
    """
    for cid, cd in data.get("conversations", {}).items():
        cname = cd.get("collection_name") or _conv_cname(cid)
        collection, use_vector = init_vector_store(cname)
        cd["collection"] = collection
        cd["use_vector"] = use_vector
        cd["_cname"] = cname
        # full_text 不落盘，每次加载都从 files 重新拼，顺带修正历史文件里可能过期的值；
        # 只有「有 full_text 却没有 files」的旧格式才保留原值，免得把正文弄丢
        cd["full_text"] = _conv_full_text(cd) if cd.get("files") else cd.get("full_text", "")


def _ensure_session(session_id, client_supplied=True):
    """取会话状态。

    只有首次访问才从磁盘加载并重建 collection，避免每个请求都全量重载。
    client_supplied=False 表示 sid 是服务端刚生成的，不参与旧状态认领。
    """
    if not session_id:
        session_id = uuid.uuid4().hex[:16]
        client_supplied = False
    with _sessions_lock:
        sess = sessions.get(session_id)
    if sess is not None:
        return session_id, sess

    data = state.load(session_id, allow_legacy=client_supplied)
    _hydrate_collections(session_id, data)
    with _sessions_lock:
        sess = sessions.setdefault(session_id, data)
    return session_id, sess


def _append_message(sid, conv_id, message, truncate_to=None):
    """追加一条消息并落盘。同步实现，调用方统一用线程池执行。

    truncate_to 不为 None 时先把 messages 截到该长度：截断与追加在同一把会话锁内
    完成，重新生成/编辑重发靠它覆盖旧轮次，而不是往历史里再叠一份。

    没带 time 的消息在这里补服务器时间戳 —— 时间戳只活在前端内存里的话，
    刷新一次就没了。
    """
    with state.lock_for(sid):
        # 按 id 重新取一次：期间对话可能已被删除
        target = sessions.get(sid, {}).get("conversations", {}).get(conv_id)
        if target is None:
            return False
        msgs = target.setdefault("messages", [])
        if truncate_to is not None:
            del msgs[truncate_to:]
        message.setdefault("time", time.time())
        msgs.append(message)
        _save_state(sid)
        return True


def _commit_upload(sid, conv_id, uploads, progress=None):
    """把一批上传内容并入会话、重建向量库并落盘。整块同步执行，交给线程池跑。

    uploads 是 [(file_name, file_text, original_bytes), ...]，original_bytes 为 None
    表示不落原件（兼容不需要原件的调用）。**一次批量只重建一次索引** ——
    _rebuild_collection 是「清空 + 全量重写」，逐文件提交会让 N 个文件退化成
    O(N²) 次重复嵌入。
    embedding 推理和写盘都是阻塞操作，放在事件循环上会卡住所有请求。

    `progress(done, total)` 可选：传下去当**嵌入进度**回调（前端上传进度条靠它）。
    返回 None 表示对话不存在。
    """
    sess = sessions.get(sid)
    if sess is None:
        return None
    with state.lock_for(sid):
        if not conv_id:
            conv_id = uuid.uuid4().hex[:12]
            cname = _conv_cname(conv_id)
            collection, use_vector = init_vector_store(cname)
            sess["conversations"][conv_id] = {
                "id": conv_id, "name": time.strftime("%m-%d %H:%M"), "created_at": time.time(),
                "files": [], "full_text": "",
                "collection": collection, "use_vector": use_vector,
                "messages": [], "_cname": cname,
            }
            sess["active_conv"] = conv_id

        conv = sess["conversations"].get(conv_id)
        if not conv:
            return None

        # 对话可能是通过 POST /api/conversations 建的（那时刻意没建库），
        # 所以这里要按需补建，不能只在「顺便新建对话」的分支里建。
        if conv.get("collection") is None:
            cname = conv.get("_cname") or _conv_cname(conv_id)
            conv["collection"], conv["use_vector"] = init_vector_store(cname)
            conv["_cname"] = cname

        names = []
        stripped_chars = []
        created = []
        replaced = []
        try:
            for file_name, file_text, original_bytes in uploads:
                names.append(file_name)
                # 上传文本进入会话数据的唯一入口，脏字符必须在这里就洗掉：
                # 只清洗 embedding 输入是不够的 —— state 用 json.dump(ensure_ascii=False)
                # 落盘，代理字符会让写盘那一步直接 UnicodeEncodeError（2026-10-03 的 500）。
                # 剥掉的数量要带回去给前端提示，否则「解析残缺」只躺在后端日志里，用户看不到。
                file_text, stripped = strip_surrogates_counted(file_text)
                if stripped:
                    stripped_chars.append({"file_name": file_name, "count": stripped})

                stored_name = None
                if original_bytes is not None:
                    stored_name = _store_original(sid, conv_id, file_name, original_bytes)
                    created.append(stored_name)

                existing = next((f for f in conv.get("files", []) if f["file_name"] == file_name), None)
                if existing:
                    old_stored = existing.get("stored_name")
                    existing["file_text"] = file_text
                    if stored_name:
                        existing["stored_name"] = stored_name
                        if old_stored and old_stored != stored_name:
                            replaced.append(old_stored)
                else:
                    entry = {"file_name": file_name, "file_text": file_text}
                    if stored_name:
                        entry["stored_name"] = stored_name
                    conv.setdefault("files", []).append(entry)

            conv["full_text"] = _conv_full_text(conv)
            _rebuild_collection(conv, progress=progress)
            _save_state(sid)
        except Exception:
            # 这批新落的原件要清掉，别让失败请求留下孤儿文件；旧原件等成功落盘后才删，
            # 避免「重建/写盘失败 + 旧原件已删」把一份可用原件弄丢。
            for stored_name in created:
                _delete_original(sid, conv_id, stored_name)
            raise
        for old_stored in replaced:
            _delete_original(sid, conv_id, old_stored)

        return {
            "conv_id": conv_id, "file_names": names, "file_count": len(conv["files"]),
            "conv_name": conv["name"],
            "files": [_file_summary(f) for f in conv["files"]],
            "messages": conv.get("messages", []),
            "stripped_chars": stripped_chars,
        }


def _expected_chunk_count(conv):
    """按当前 files 重新切片后**应该有**多少块（纯字符串操作，不花 embedding）。

    用来给定向删除做一致性校验：删完 chunk 数得和「剩下文件重新切片」的块数一致。
    """
    files = [(f.get("file_name", ""), strip_surrogates(f.get("file_text", "")))
             for f in (conv.get("files") or [])]
    return len(split_files(files))


def _delete_file_chunks(conv, file_name):
    """只删掉 `file_name` 的 chunk，返回是否成功（失败让调用方退回整份重建）。

    为什么不再整份重建（2026-11-26 实测）：删一个文件原来走 `_rebuild_collection`，会把
    **剩下所有文件**重新切片 + 重新 embedding。真实语料 811 块时删一个文件约 3 分钟，
    而定向删除是毫秒级 —— 删除根本不需要 embedding。

    为什么删完要验两件事（不能无脑 `delete(where=...)`）：P2 之前建的**老索引**里
    metadatas 没有 `file_name`，这种 where 过滤会**静默删 0 条**（不抛错），后果是检索还
    召回已删文件的内容 —— 比慢更糟。所以校验：
    ① 该文件名的 chunk 一条不剩；
    ② 索引总块数 == 「剩下文件重新切片」的块数（切片是纯字符串操作，不花 embedding）。
    任一不满足就退回整份重建（慢但正确）。
    """
    collection = conv.get("collection")
    if not collection:
        return True
    try:
        collection.delete(where={"file_name": file_name})
        leftover = collection.get(where={"file_name": file_name}) or {}
        if leftover.get("ids"):
            logger.warning("定向删除后该文件仍有 %d 条 chunk，退回整份重建",
                           len(leftover["ids"]))
            return False
        expected = _expected_chunk_count(conv)
        actual = int(collection.count())
        if actual != expected:
            logger.warning("定向删除后块数不符（索引 %d 条 / 应为 %d 条），退回整份重建",
                           actual, expected)
            return False
        return True
    except Exception as e:
        logger.warning("按文件定向删除索引失败（%s），退回整份重建", str(e)[:120])
        return False


def _remove_file(sid, conv_id, file_name):
    """从对话里移除一个文件、清掉它的索引并落盘。

    返回 None 表示对话不存在，False 表示该对话里没有这个文件。
    """
    sess = sessions.get(sid)
    if sess is None:
        return None
    with state.lock_for(sid):
        conv = sess.get("conversations", {}).get(conv_id)
        if not conv:
            return None
        before = conv.get("files", [])
        removed = [f for f in before if f.get("file_name") == file_name]
        after = [f for f in before if f.get("file_name") != file_name]
        if not removed:
            return False
        conv["files"] = after
        conv["full_text"] = _conv_full_text(conv)
        # 定向删除只要几毫秒；只有老索引/块数对不上时才退回整份重建（2026-11-26）
        if not _delete_file_chunks(conv, file_name):
            _rebuild_collection(conv)
        _save_state(sid)
        # 落盘成功后再删原件；失败前面就抛了，原件还在，不会「文件没了原件也没了」。
        for f in removed:
            if f.get("stored_name"):
                _delete_original(sid, conv_id, f["stored_name"])
        return {
            "file_count": len(after),
            "files": [_file_summary(f) for f in after],
            "messages": conv.get("messages", []),
        }


# 一次往 collection 里写多少块。全量重建时是「每批一次 embedding 调用」，不再逐块调用
# （2026-11-26：811 块的语料逐块写要分钟级，批量后几秒）。64 是 CPU 上延迟/内存的折中。
EMBED_BATCH = 64


# ── 上传进度（2026-11-26）──
#
# 为什么要它：上传一个文件要「解析 → 切片 → 逐批 embedding」，实测 26 万字/250 块要 13.6 s，
# 期间前端只有一个「仍在解析中…」的静态提示 —— 用户不知道是卡死了还是在干活。
# 这里用一个**按 upload_id 的内存进度表** + 前端轮询（HTTP 请求本身是同步的，不该为进度改成
# 后台任务队列；轮询够用且没有队列的失败/清理问题）。
_UPLOAD_PROGRESS = {}
_UPLOAD_PROGRESS_LOCK = threading.Lock()
UPLOAD_PROGRESS_TTL = 300.0        # 进度条目最多留 5 分钟（正常上传完就删）


def _progress_update(upload_id, **fields):
    """更新某个上传任务的进度（没有 `upload_id` 就什么都不做，兼容老客户端）。"""
    if not upload_id:
        return
    now = time.time()
    with _UPLOAD_PROGRESS_LOCK:
        entry = _UPLOAD_PROGRESS.setdefault(upload_id, {"started": now})
        entry.update(fields)
        entry["updated"] = now
        # 顺手清过期的，避免失败请求留下的条目不回收
        stale = [key for key, value in _UPLOAD_PROGRESS.items()
                 if now - float(value.get("updated", now)) > UPLOAD_PROGRESS_TTL]
        for key in stale:
            _UPLOAD_PROGRESS.pop(key, None)


def _progress_snapshot(upload_id):
    """取进度快照；没有（或已过期清理）返回 None。"""
    with _UPLOAD_PROGRESS_LOCK:
        entry = _UPLOAD_PROGRESS.get(str(upload_id or ""))
        if not entry:
            return None
        return {
            "stage": entry.get("stage") or "",
            "file_name": entry.get("file_name") or "",
            "done": int(entry.get("done") or 0),
            "total": int(entry.get("total") or 0),
            "elapsed": round(time.time() - float(entry.get("started") or time.time()), 1),
        }


def _progress_done(upload_id):
    """上传结束（成功或失败）后删掉条目：前端最后一帧拿到 done/error 就停轮询。"""
    if not upload_id:
        return
    with _UPLOAD_PROGRESS_LOCK:
        _UPLOAD_PROGRESS.pop(upload_id, None)


def _rebuild_collection(conv, progress=None):
    """Rebuild ChromaDB collection from all files in a conversation.

    顺序很讲究：**先把新 chunk 全部写成功，再删旧 id**。反过来的话，add 中途抛错
    （embedding 收到脏字符、模型挂了、磁盘满……）会把一份原本可用的索引清空 ——
    2026-10-03 那次 500 就真发生了：状态文件里正文还在，索引却空了。
    新 id 带一代随机前缀避免和旧 id 撞车；旧 id 留到新内容写成功之后才清理。
    """
    collection = conv.get("collection")
    if not collection:
        return
    try:
        old_ids = list(collection.get()["ids"])
    except Exception as e:
        logger.debug("读取 collection 现有 id 失败: %s", e)
        old_ids = []

    # 第二道防线：历史状态或别处来的文本也可能带脏字符，这里是进 embedding 的最后一关。
    # P2：按文件分别切片，并把来源（文件名 / 块序号 / 页码或工作表名）写进 metadatas ——
    # 引用要可核验，前提是每个块只有唯一来源；多文件拼接之后再切，这层对应关系就丢了。
    files = [(f.get("file_name", ""), strip_surrogates(f.get("file_text", "")))
             for f in (conv.get("files") or [])]
    pairs = split_files(files)
    new_ids = []
    total = len(pairs)
    if progress:
        progress(0, total)          # 切片完成：先告诉前端「一共要嵌入多少块」
    if pairs:
        generation = uuid.uuid4().hex[:8]
        # **批量** embedding（2026-11-26）：以前是每块一次 collection.add，811 块的语料要 811 次
        # embedding 调用（分钟级）；分批后同一份语料是几秒。批次别开太大：一次 64 块在 CPU 上
        # 内存和延迟都稳，也不会让单次失败重试的代价太夸张。
        for start in range(0, len(pairs), EMBED_BATCH):
            batch = pairs[start:start + EMBED_BATCH]
            batch_ids = [f"{generation}_c{start + offset}" for offset in range(len(batch))]
            collection.add(documents=[chunk for chunk, _meta in batch],
                           ids=batch_ids,
                           metadatas=[chroma_meta(meta) for _chunk, meta in batch])
            new_ids.extend(batch_ids)
            if progress:            # 每批报一次：这是上传里最耗时的一段，必须有进度
                progress(min(start + len(batch), total), total)

    # 全空时 stale 就是全部旧 id —— 也就是「删光文件必须把索引也清空」那条路径
    new_set = set(new_ids)
    stale = [i for i in old_ids if i not in new_set]
    if stale:
        try:
            collection.delete(ids=stale)
        except Exception as e:
            # 删不掉只是新旧 chunk 并存（检索可能召回两份），总比把索引弄丢好
            logger.warning("删除旧索引失败，新旧 chunk 会同时存在: %s", e)
    logger.info("索引已重建: 新增 %d 个 chunk，清理 %d 个旧 chunk", len(new_ids), len(stale))


# ── Routes ──
#
# 约定：所有可能阻塞的调用（文件解析、embedding 推理、LLM 网络请求、写盘）
# 一律通过 run_in_threadpool 执行，保证事件循环不被卡住。

@app.get("/", response_class=HTMLResponse)
async def index():
    def _read():
        with open(_INDEX_PATH, encoding="utf-8") as f:
            return f.read()

    return await run_in_threadpool(_read)


@app.get("/vendor/{name}")
async def vendor_asset(name: str):
    """本地 vendor 的前端渲染库；白名单之外一律 404。"""
    if name not in _VENDOR_ASSETS:
        return JSONResponse({"error": "资源不存在"}, status_code=404)
    return FileResponse(os.path.join(_VENDOR_DIR, name),
                        media_type="text/javascript; charset=utf-8")


@app.get("/api/session")
async def create_session(request: Request, session_id: str = ""):
    """创建会话，或**凭 cookie 恢复**已有会话（2026-11-24 会话归属）。

    三种情况：
    1. cookie 有效 → 恢复那个会话（刷新页面/重开浏览器都还在）；
    2. 传了 `session_id` 且这个会话**还没有令牌**（本刀之前建的旧会话）→ **首次绑定**：
       给它发一把钥匙，之后就必须带 cookie 了（一次性迁移，见归档里的风险说明）；
    3. 其余 → 建新会话并发钥匙。

    旧会话的首次绑定只可能在「已经拿到 sid」的客户端身上发生（前端从 localStorage 带上来），
    而且请求本身已经过了 AUTH_TOKEN 那一关 —— 风险与收益写在 `docs/session-log/` 里。
    **想彻底关掉这个窗口**：把老会话清干净后设 `SESSION_BIND_LEGACY=0`，旧 sid 会直接换新会话。
    """
    secure = _cookie_secure(request)
    cookie_sid, cookie_token = _owner_cookie(request)
    if cookie_sid and cookie_token:
        sid, sess = await run_in_threadpool(_ensure_session, cookie_sid)
        expected = (sess or {}).get("session_token_hash")
        if expected and hmac.compare_digest(_hash_owner(cookie_token), str(expected)):
            return _attach_owner(JSONResponse({"session_id": sid, "resumed": True}),
                                 sid, cookie_token, secure=secure)

    if session_id:
        sid, sess = await run_in_threadpool(_ensure_session, session_id)
        if not (sess or {}).get("session_token_hash"):
            if getattr(config, "SESSION_BIND_LEGACY", 1):
                token = await run_in_threadpool(_issue_owner, sid)
                logger.info("旧会话首次绑定归属令牌：sid=%s", sid)
                return _attach_owner(JSONResponse({"session_id": sid, "resumed": True}),
                                     sid, token, secure=secure)
            # SESSION_BIND_LEGACY=0：不再给旧会话发钥匙，直接落到下面建新会话。
            # 旧会话的数据不删（磁盘上还在），只是**拿不到钥匙就进不来**。
            logger.warning("拒绝为旧会话绑定归属令牌（SESSION_BIND_LEGACY=0）：sid=%s", sid)

    sid, _sess = await run_in_threadpool(_ensure_session, "")
    token = await run_in_threadpool(_issue_owner, sid)
    return _attach_owner(JSONResponse({"session_id": sid, "resumed": False}),
                         sid, token, secure=secure)


@app.get("/api/state")
async def get_state(request: Request, session_id: str):
    sid, sess = await run_in_threadpool(_session_or_403, request, session_id)
    convs = []
    for cid, c in sess.get("conversations", {}).items():
        convs.append({
            "id": cid, "name": c["name"],
            "created_at": c.get("created_at", 0),
            "file_count": len(c.get("files", [])),
            "message_count": len(c.get("messages", [])),
        })
    return {
        "conversations": sorted(convs, key=lambda x: x["created_at"], reverse=True),
        "active_conv": sess.get("active_conv"),
    }


# ── 忆卡 RAG sidecar（R1）─────────────────────────────────────────────
# 供忆卡 Java 后端调用：按导入任务写文档块索引 / 按知识库或导入任务检索片段。
# 走同一套 AUTH_TOKEN + Origin 校验；不读写会话状态，没有会话归属问题。

async def _sidecar_json_body(request: Request):
    """返回 (payload, error_response)；请求体必须是 JSON 对象，否则给 400。"""
    try:
        payload = await request.json()
    except Exception:                                  # noqa: BLE001
        return None, JSONResponse({"error": "请求体不是合法 JSON"}, status_code=400)
    if not isinstance(payload, dict):
        return None, JSONResponse({"error": "请求体必须是 JSON 对象"}, status_code=400)
    return payload, None


@app.post("/api/index")
async def yika_index(request: Request):
    payload, bad = await _sidecar_json_body(request)
    if bad is not None:
        return bad
    try:
        result = await run_in_threadpool(
            yika_index_blocks, payload.get("collection"),
            payload.get("import_job_id"), payload.get("blocks"))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    except Exception:                                  # noqa: BLE001
        logger.exception("忆卡索引写入失败")
        return JSONResponse({"error": "向量索引暂不可用，请稍后重试"}, status_code=503)
    return JSONResponse(result)


@app.post("/api/retrieve")
async def yika_retrieve_route(request: Request):
    payload, bad = await _sidecar_json_body(request)
    if bad is not None:
        return bad
    top_k = payload.get("top_k", 5)
    if top_k is None:
        top_k = 5
    try:
        hits = await run_in_threadpool(
            yika_retrieve, payload.get("collection"), payload.get("query"),
            top_k, payload.get("import_job_id"))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    except Exception:                                  # noqa: BLE001
        logger.exception("忆卡检索失败")
        return JSONResponse({"error": "检索服务暂不可用，请稍后重试"}, status_code=503)
    return JSONResponse({"collection": payload.get("collection"), "hits": hits,
                         "total": len(hits)})


@app.post("/api/delete")
async def yika_delete_route(request: Request):
    payload, bad = await _sidecar_json_body(request)
    if bad is not None:
        return bad
    try:
        deleted = await run_in_threadpool(
            yika_delete_collection, payload.get("collection"))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    except Exception:                                  # noqa: BLE001
        logger.exception("忆卡索引集合删除失败")
        return JSONResponse({"error": "向量索引暂不可用，请稍后重试"}, status_code=503)
    return JSONResponse({"collection": payload.get("collection"), "deleted": bool(deleted)})


@app.post("/api/conversations")
async def create_conversation(request: Request):
    data = await request.json()
    sid, sess = await run_in_threadpool(_session_or_403, request, data.get("session_id", ""))
    cid = uuid.uuid4().hex[:12]
    name = data.get("name") or time.strftime("%m-%d %H:%M")
    cname = _conv_cname(cid)
    # 这里刻意不建 Chroma collection：既避免一次可能几秒的模型加载阻塞请求，
    # 也不会因为「建了对话却没传文件」而留下空集合。真正的建库推迟到首次上传。
    conv = {
        "id": cid, "name": name, "created_at": time.time(),
        "files": [], "full_text": "",
        "collection": None, "use_vector": False,
        "messages": [], "_cname": cname,
    }
    with state.lock_for(sid):
        sess["conversations"][cid] = conv
        sess["active_conv"] = cid
        _save_state(sid)
    return {"id": cid, "name": name, "session_id": sid}


@app.post("/api/conversations/{conv_id}/switch")
async def switch_conversation(conv_id: str, request: Request):
    data = await request.json()
    sid, sess = await run_in_threadpool(_session_or_403, request, data.get("session_id", ""))
    with state.lock_for(sid):
        if conv_id not in sess.get("conversations", {}):
            return JSONResponse({"error": "对话不存在"}, status_code=404)
        sess["active_conv"] = conv_id
        _save_state(sid)
    return {"active_conv": conv_id}


@app.put("/api/conversations/{conv_id}")
async def rename_conversation(conv_id: str, request: Request):
    data = await request.json()
    sid, sess = await run_in_threadpool(_session_or_403, request, data.get("session_id", ""))
    with state.lock_for(sid):
        if conv_id not in sess.get("conversations", {}):
            return JSONResponse({"error": "对话不存在"}, status_code=404)
        sess["conversations"][conv_id]["name"] = data.get("name", "对话")
        _save_state(sid)
    return {"ok": True}


@app.delete("/api/conversations/{conv_id}")
async def delete_conversation(request: Request, conv_id: str, session_id: str):
    sid, sess = await run_in_threadpool(_session_or_403, request, session_id)
    with state.lock_for(sid):
        if conv_id not in sess.get("conversations", {}):
            return JSONResponse({"error": "对话不存在"}, status_code=404)
        conv = sess["conversations"].pop(conv_id)
        if sess.get("active_conv") == conv_id:
            remaining = list(sess["conversations"].keys())
            sess["active_conv"] = remaining[0] if remaining else None
        _save_state(sid)
    # 集合也要删掉，否则 chroma_db 只增不减
    await run_in_threadpool(drop_collection, conv.get("_cname") or conv.get("collection_name"))
    # 上传原件同样要清，否则 uploads/ 只增不减
    await run_in_threadpool(_delete_conv_uploads, sid, conv_id)
    return {"ok": True}


@app.get("/api/conversations/{conv_id}")
async def get_conversation(request: Request, conv_id: str, session_id: str):
    sid, sess = await run_in_threadpool(_session_or_403, request, session_id)
    conv = sess.get("conversations", {}).get(conv_id)
    if not conv:
        return JSONResponse({"error": "对话不存在"}, status_code=404)
    return {
        "id": conv_id, "name": conv["name"],
        "created_at": conv.get("created_at", 0),
        "files": [_file_summary(f) for f in conv.get("files", [])],
        "messages": conv.get("messages", []),
    }


@app.get("/api/conversations/{conv_id}/files/{file_name}")
async def get_file_content(request: Request, conv_id: str, file_name: str, session_id: str):
    """读取单个文件的抽取正文，供前端「查看文件」预览。

    返回的 file_text 是 loaders 抽取、且进过索引的纯文本；has_original 表示是否
    还存有上传原件（原文件预览用）。只读：不落盘、不重建索引，也不改动文件列表。
    """
    _sid, sess = await run_in_threadpool(_session_or_403, request, session_id)
    conv = sess.get("conversations", {}).get(conv_id)
    if not conv:
        return JSONResponse({"error": "对话不存在"}, status_code=404)
    for f in conv.get("files", []):
        if f.get("file_name") == file_name:
            text = f.get("file_text") or ""
            return {"file_name": file_name, "file_text": text, "char_count": len(text),
                    "has_original": bool(f.get("stored_name")),
                    "ext": _safe_ext(file_name)}
    return JSONResponse({"error": "文件不存在"}, status_code=404)


@app.get("/api/conversations/{conv_id}/files/{file_name}/raw")
async def get_file_raw(request: Request, conv_id: str, file_name: str, session_id: str):
    """按原字节返回上传原件，供「原文件预览」/下载。

    内联与否按扩展名白名单决定：只有 PDF 与纯文本类走 inline，Office 等一律
    attachment，并带 nosniff —— 不把用户可控内容当网页执行。
    """
    sid, sess = await run_in_threadpool(_session_or_403, request, session_id)
    conv = sess.get("conversations", {}).get(conv_id)
    if not conv:
        return JSONResponse({"error": "对话不存在"}, status_code=404)
    f = next((x for x in conv.get("files", []) if x.get("file_name") == file_name), None)
    if not f:
        return JSONResponse({"error": "文件不存在"}, status_code=404)
    stored_name = f.get("stored_name")
    if not stored_name:
        return JSONResponse({"error": "原件未保存（该文件是升级前上传的），请重新上传后再预览"},
                            status_code=404)
    path = _original_path(sid, conv_id, stored_name)
    if not path or not os.path.isfile(path):
        return JSONResponse({"error": "原件不存在，请重新上传"}, status_code=404)
    media_type, inline = _media_info(file_name)
    return FileResponse(
        path,
        media_type=media_type,
        filename=file_name,
        content_disposition_type="inline" if inline else "attachment",
        headers={"X-Content-Type-Options": "nosniff"},
    )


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
    # 状态文件是可被篡改的输入：消息元素可能不是 dict、`image.stored` 可能是列表
    # 这类不可哈希的值。脏数据一律当「没引用过」→ 404，不许变成 500。
    used = _message_image_refs(conv.get("messages") or [])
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


@app.delete("/api/conversations/{conv_id}/files/{file_name}")
async def delete_file(request: Request, conv_id: str, file_name: str, session_id: str):
    """删除对话里的单个文件，并重建该对话的索引。"""
    sid, _ = await run_in_threadpool(_session_or_403, request, session_id)
    result = await run_in_threadpool(_remove_file, sid, conv_id, file_name)
    if result is None:
        return JSONResponse({"error": "对话不存在"}, status_code=404)
    if result is False:
        return JSONResponse({"error": "文件不存在"}, status_code=404)
    return result


def _upload_size(file):
    """取上传文件的字节数。

    Starlette 会给 UploadFile 带 size；拿不到时（老版本 / 非 multipart 来源）
    退回 seek 量一次长度，保证上限判断不会因为缺字段而形同虚设。
    """
    size = getattr(file, "size", None)
    if size is not None:
        return size
    stream = getattr(file, "file", None)
    if stream is None or not hasattr(stream, "seek"):
        return None
    pos = stream.tell()
    stream.seek(0, os.SEEK_END)
    size = stream.tell()
    stream.seek(pos)
    return size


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

# 400 文案也从白名单派生（按白名单出现顺序去重，得到 png / jpeg / webp）：
# 白名单是**唯一出处**，以后加一种格式只改上面那张表，提示语自动跟着变，
# 不会漂成「代码收 webp，提示语里没写」这种两份真相。
_IMAGE_FORMAT_HINT = " / ".join(
    dict.fromkeys(mime.split("/", 1)[1] for mime in _IMAGE_MEDIA.values()))

# mime → 扩展名的兜底表：从 _IMAGE_MEDIA 反推，不另抄一份（`.jpg` 先出现者胜）。
# 兜底也必须吃同一张表 —— 否则往白名单里加一种格式后，客户端只给 content-type、
# 文件名没扩展名的同类图片仍然被 400，白名单就有两份真相了。
_MIME_TO_EXT = {}
for _ext, _mime in _IMAGE_MEDIA.items():
    _MIME_TO_EXT.setdefault(_mime, _ext)


def _image_ext(upload):
    """图片扩展名：优先信文件名，没有就按 content-type 猜。都不认识返回空串。"""
    ext = _safe_ext(upload.filename or "")
    if ext in _IMAGE_MEDIA:
        return ext
    return _MIME_TO_EXT.get((upload.content_type or "").lower(), "")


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


def _message_images(msg):
    """一条消息引用的图片元信息列表（兼容新 images[] 与旧 image 单字段；脏数据跳过）。"""
    if not isinstance(msg, dict):
        return []
    items = []
    raw = msg.get("images")
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and isinstance(item.get("stored"), str):
                items.append(item)
    legacy = msg.get("image")
    if isinstance(legacy, dict) and isinstance(legacy.get("stored"), str):
        items.append(legacy)
    out, seen = [], set()
    for item in items:
        stored = item["stored"]
        if stored in seen:
            continue
        seen.add(stored)
        out.append(item)
    return out


def _message_image_refs(messages):
    """消息列表里被引用过的全部图片 stored 名。"""
    refs = set()
    for msg in (messages or []):
        for item in _message_images(msg):
            refs.add(item["stored"])
    return refs


def _parse_reuse_images(raw):
    """解析 reuse_images 表单字段；非法返回 None，合法返回 [{stored,mime}]。"""
    if raw is None or not str(raw).strip():
        return []
    try:
        arr = json.loads(raw)
    except Exception:
        return None
    if not isinstance(arr, list):
        return None
    out = []
    for item in arr:
        payload = _image_payload(item)
        if not payload:
            return None
        out.append(payload)
    return out


def _parse_truncate_to(raw):
    """表单里的 truncate_to：空 → None；非整数 → 'invalid'。"""
    if raw is None or str(raw).strip() == "":
        return None
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return "invalid"


class _ReuseImageMissing(Exception):
    """复用图缺失或读不出来（统一映射成 400「图片不存在」）。"""


def _load_reuse_items(sid, conv_id, refs):
    """同步读取复用图字节。必须经 run_in_threadpool 调用（AGENTS 约束 20）。"""
    items = []
    for ref in refs:
        path = _original_path(sid, conv_id, ref["stored"])
        if not path or not os.path.isfile(path):
            raise _ReuseImageMissing()
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except OSError:
            raise _ReuseImageMissing()
        items.append({"data": data, "stored": ref["stored"], "mime": ref["mime"]})
    return items


async def _image_upload_guard(request, images, session_id, conv_id, reuse_raw=""):
    """图片入口校验：非空 → 限流 → 格式/大小 → 归属 → 对话 → 知识库 → reuse → 总数 → 读字节。"""
    uploads = list(images or [])
    if not uploads and not (reuse_raw or "").strip():
        return JSONResponse({"error": "没有收到图片"}, status_code=400)

    client_key = request.client.host if request.client else "unknown"
    if not _chat_limiter.allow(client_key):
        wait = max(1, int(_chat_limiter.retry_after(client_key)))
        return JSONResponse(
            {"error": f"请求过于频繁，请 {wait} 秒后再试"
                      f"（每 {int(config.CHAT_RATE_WINDOW)} 秒最多 {config.CHAT_RATE_LIMIT} 次请求）"},
            status_code=429, headers={"Retry-After": str(wait)})

    exts = []
    for upload in uploads:
        ext = _image_ext(upload)
        if not ext:
            return JSONResponse(
                {"error": f"不支持这种图片格式，只收 {_IMAGE_FORMAT_HINT}"}, status_code=400)
        size = _upload_size(upload)
        if size is not None and size > IMAGE_MAX_BYTES:
            return JSONResponse(
                {"error": f"图片过大：{size / 1024 / 1024:.1f} MB，上限 {IMAGE_MAX_MB} MB"},
                status_code=413)
        exts.append(ext)

    sid, sess = await run_in_threadpool(_session_or_403, request, session_id)
    conv = sess.get("conversations", {}).get(conv_id)
    if not conv:
        return JSONResponse({"error": "对话不存在"}, status_code=400)
    if not conv.get("files"):
        return JSONResponse({"error": "请先上传文件"}, status_code=400)

    reuse_refs = _parse_reuse_images(reuse_raw)
    if reuse_refs is None:
        return JSONResponse({"error": "reuse_images 不合法"}, status_code=400)
    existing = _message_image_refs(conv.get("messages") or [])
    for ref in reuse_refs:
        if ref["stored"] not in existing:
            return JSONResponse({"error": "图片不属于本对话"}, status_code=400)

    total = len(uploads) + len(reuse_refs)
    if total < 1:
        return JSONResponse({"error": "没有收到图片"}, status_code=400)
    if total > IMAGE_MAX_COUNT:
        return JSONResponse(
            {"error": f"一次最多上传 {IMAGE_MAX_COUNT} 张图片"}, status_code=400)

    new_items = []
    for upload, ext in zip(uploads, exts):
        data = await upload.read()
        if not data:
            return JSONResponse({"error": "图片是空的"}, status_code=400)
        if len(data) > IMAGE_MAX_BYTES:
            return JSONResponse(
                {"error": f"图片过大：上限 {IMAGE_MAX_MB} MB"}, status_code=413)
        new_items.append({"data": data, "ext": ext, "mime": _IMAGE_MEDIA[ext]})

    reuse_items = []
    if reuse_refs:
        try:
            reuse_items = await run_in_threadpool(
                _load_reuse_items, sid, conv_id, reuse_refs)
        except _ReuseImageMissing:
            return JSONResponse({"error": "图片不存在"}, status_code=400)

    return sid, sess, conv, new_items, reuse_items


def _with_images_event(images_meta, stream):
    """在流最前面插一条 images 事件（同步生成器，与 _chat_stream 同类型）。"""
    yield _sse_event({"type": "images", "images": list(images_meta)})
    yield from stream


@app.post("/api/ask/image")
async def ask_image(request: Request,
                    images: list[UploadFile] | None = File(None),
                    text: str = Form(""),
                    session_id: str = Form(""),
                    conv_id: str = Form(""),
                    truncate_to: str = Form(""),
                    reuse_images: str = Form("")):
    """多模态图片提问：图片只作题面/辅助信息，回答仍以知识库为唯一依据。"""
    guarded = await _image_upload_guard(request, images, session_id, conv_id, reuse_images)
    if isinstance(guarded, JSONResponse):
        return guarded
    sid, sess, conv, new_items, reuse_items = guarded

    trunc = _parse_truncate_to(truncate_to)
    if trunc == "invalid":
        return JSONResponse({"error": "truncate_to 必须是整数"}, status_code=400)

    user_text = (text or "").strip()
    image_blocks = ([(it["data"], it["mime"]) for it in new_items]
                    + [(r["data"], r["mime"]) for r in reuse_items])

    stored_new = []
    try:
        for it in new_items:
            stored = await run_in_threadpool(
                _store_original, sid, conv_id, "q" + it["ext"], it["data"])
            stored_new.append({"stored": stored, "mime": it["mime"]})
    except Exception:
        for item in stored_new:
            await run_in_threadpool(_delete_original, sid, conv_id, item["stored"])
        raise
    images_meta = (stored_new
                   + [{"stored": r["stored"], "mime": r["mime"]} for r in reuse_items])

    understood = None
    try:
        understood = await run_in_threadpool(understand_images, image_blocks, user_text)
    except Exception as e:                                    # noqa: BLE001
        logger.warning("识图失败: %s", e, exc_info=True)

    if understood is None and not user_text:
        for item in stored_new:
            await run_in_threadpool(_delete_original, sid, conv_id, item["stored"])
        return JSONResponse(
            {"error": "识图失败，请重试或输入问题"}, status_code=502)

    derived = (understood or {}).get("question") or ""
    search_query = (understood or {}).get("search_query") or ""
    if not search_query:
        search_query = user_text
    effective_question = user_text or derived
    if not search_query or not effective_question:
        for item in stored_new:
            await run_in_threadpool(_delete_original, sid, conv_id, item["stored"])
        return JSONResponse(
            {"error": "识图失败，请重试或输入问题"}, status_code=502)

    try:
        response = await _answer_question(
            sid, sess, conv_id, effective_question,
            retrieval_query=search_query,
            user_content=user_text,
            images=images_meta,
            image_blocks=image_blocks,
            derived_question=(derived if not user_text else None),
            truncate_to=trunc,
            request=request,
        )
    except Exception:
        for item in stored_new:
            await run_in_threadpool(_delete_original, sid, conv_id, item["stored"])
        raise
    if not isinstance(response, StreamingResponse):
        for item in stored_new:
            await run_in_threadpool(_delete_original, sid, conv_id, item["stored"])
    return response


@app.get("/api/upload/progress")
async def upload_progress(request: Request, session_id: str = "", upload_id: str = ""):
    """查某个上传任务的进度（前端在 POST /api/upload 期间轮询它）。

    返回 `{"stage", "file_name", "done", "total", "elapsed"}`：
    - `stage="parse"`：解析第 done/total 个文件（`done` 是**已完成**个数）
    - `stage="index"`：切片完成、开始 embedding，`done/total` 是**块数**
    - `stage="done"`：收尾（随后条目就被删掉）
    没有这个任务（已完成/过期/伪造）返回 404 —— 前端见到 404 就停轮询。
    """
    await run_in_threadpool(_session_or_403, request, session_id)
    snapshot = _progress_snapshot(upload_id)
    if snapshot is None:
        return JSONResponse({"error": "没有这个上传任务（可能已完成或已过期）"}, status_code=404)
    return snapshot


@app.post("/api/upload")
async def upload_file(request: Request,
                      files: list[UploadFile] | None = File(None),
                      file: UploadFile | None = File(None),
                      session_id: str = Form(""), conv_id: str = Form(""),
                      upload_id: str = Form("")):
    # files（复数，可一次多个）是首选；file（单数）保留兼容既有调用方
    uploads = ([file] if file is not None else []) + list(files or [])
    if not uploads:
        return JSONResponse({"error": "没有收到文件"}, status_code=400)

    # 上限按整批总字节数算，并挡在入口：解析大 PDF/DOCX 是全流程最贵的一步。
    # 只累计拿得到的大小 —— 不能因为某个文件量不出大小就整批放行。
    total = sum(s for s in (_upload_size(f) for f in uploads) if s is not None)
    if total > MAX_UPLOAD_BYTES:
        logger.warning("拒绝超限上传: %d 个文件共 %.1f MB (> %d MB)",
                       len(uploads), total / 1024 / 1024, MAX_UPLOAD_MB)
        return JSONResponse(
            {"error": f"本次上传过大：共 {total} 字节（{total / 1024 / 1024:.1f} MB），"
                      f"超过上限 {MAX_UPLOAD_MB} MB"},
            status_code=413,
        )

    sid, _ = await run_in_threadpool(_session_or_403, request, session_id)

    # 进度只在客户端愿意轮询时才有意义（upload_id 缺省 = 老客户端，行为不变）
    def report_parse(done, name):
        _progress_update(upload_id, stage="parse", done=done, total=len(uploads),
                         file_name=name)

    def report_index(done, total_chunks):
        _progress_update(upload_id, stage="index", done=done, total=total_chunks,
                         file_name="")

    parsed = []
    try:
        for index, uf in enumerate(uploads):
            name = uf.filename or "未命名文件"
            report_parse(index, name)      # 「正在解析第 index+1 个」
            try:
                # 原文件预览要留原件：先把原始字节读出来，再解析。
                # load_file 内部的 _unwrap 会 seek(0)，所以读完不影响后续解析。
                original_bytes = await uf.read()
                # 解析 PDF/DOCX/XLSX 是纯阻塞 I/O + CPU，必须移出事件循环
                text = await run_in_threadpool(load_file, uf)
            except Exception as e:
                return JSONResponse({"error": f"{name}: {e}"}, status_code=400)
            if not text.strip():
                return JSONResponse({"error": f"文件内容为空：{name}"}, status_code=400)
            parsed.append((name, text, original_bytes))
            report_parse(index + 1, name)

        result = await run_in_threadpool(_commit_upload, sid, conv_id, parsed,
                                        report_index)
    finally:
        # 无论成功失败，条目都删掉：前端最后一帧是 done/404，不再轮询
        _progress_done(upload_id)

    if result is None:
        return JSONResponse({"error": "对话不存在"}, status_code=404)
    return result


def _sse_event(payload):
    return f"data: {json.dumps(payload)}\n\n"


def _coverage_payload(coverage):
    """覆盖账的统一形状（SSE 事件与落盘共用一份），没有账时返回 None。

    总账（摘了 N/M 段）+ 缺口清单（`missing_titles` / `missing_count`，2026-11-20）：
    光说「摘了 48/86 段」用户不知道少了什么，缺口清单点名「哪些页标题一次都没读到」。
    解析不出页标题的语料上只有总账 —— 那一列**宁缺不编**。
    """
    if not coverage or not coverage.get("total"):
        return None
    payload = {"file_name": coverage.get("file_name") or "",
               "covered": int(coverage.get("covered") or 0),
               "total": int(coverage.get("total") or 0)}
    missing = list(coverage.get("topics_missing") or [])
    if missing:
        payload["missing_titles"] = missing
        payload["missing_count"] = int(coverage.get("missing_count") or len(missing))
    return payload


def _chat_stream(sid, conv_id, question, context, history, sources=None,
                 searched_files=0, coverage=None, images=None):
    """同步生成器：把 stream_answer 的 token 转成 SSE，并在结束时落盘。

    Starlette 会用 iterate_in_threadpool 迭代它，因此 stream_answer 里等 LLM
    出 token 的阻塞不会占住事件循环。（写成 async 生成器反而会走 AsyncIterable
    分支、在事件循环上迭代，把整个服务卡住 —— 这正是改造前的问题。）

    前端点「停止生成」时这个生成器会被 close()、抛 GeneratorExit：已经吐给前端
    的半截回答必须落盘（否则刷新后凭空消失），并打上 stopped 标记，免得下次加载
    把一段半截回答当成完整回答。错误文案仍然只推给前端、绝不进历史。

    sources（见 `llm.source_list`）：在**第一个 token 之前**推一条 sources 事件，
    并跟着 assistant 消息一起落盘 —— 刷新后靠 `message.sources` 重新渲染。一个 token
    都没出来（LLM 直接报错）时不推也不落，免得给一条错误消息挂上引用。

    拒答（2026-11-06）：模型答不出时按 `prompts.REFUSAL_MARKER` 开头输出。**开头要缓冲**
    到判得出来为止（标记可能被拆在两个 token 里），判成拒答就推一条 `refused` 事件、
    把标记从正文里去掉，落盘带 `refused: true` —— 前端据此单独渲染，而不是靠事后猜文案。

    **拒答不挂来源**（2026-11-07）：既然材料答不了这个问题，把「查过哪些文件」贴给用户只会
    让人以为这些文件就是答案出处。所以 sources 事件**推迟到判定之后**再推：正常回答照旧
    在第一个 token 之前到达（token 本来就被缓冲着），拒答则既不推也不落盘。代价是前端在
    判定完成前看不到来源行 —— 也就是头几十个 token 的延迟，用户无感。

    **但「查过什么」不能完全丢**（2026-11-08）：拒答事件里带 `searched_files`（查过几个不同的
    文件），前端渲染成「已检索 N 个文件，均未涉及该问题」—— 只给计数、不给文件名，既让用户知道
    「文件确实被看过了」，又不会把某个文件名跟「答案出处」绑定。计数跟着消息落盘，刷新后还在。
    """
    full_answer = ""
    stopped = False
    refused = False
    decided = False        # 开头到底是拒答还是正常回答，判出来没有
    pending = ""           # 判定期间攒着的 token（判定完一次性吐出）

    def _sources_event():
        """判成正常回答后才推来源；拒答一条都不推。"""
        if sources:
            return _sse_event({"type": "sources", "sources": sources})
        return None

    def _coverage_event():
        """覆盖说明（2026-11-15）：这条回答只摘了目标文件的 N/M 段，得让用户知道。

        与 sources 同一时机（判成正常回答之后）：它不是「答案出处」，而是「这份上下文有多全」。
        拒答时不推 —— 拒答那边已经用 `searched_files` 说过「查过几个文件」了。
        """
        payload = _coverage_payload(coverage)
        if payload:
            return _sse_event(dict(type="coverage", **payload))
        return None

    try:
        try:
            tokens = (stream_answer(question, context, history, images=images)
                      if images else stream_answer(question, context, history))
            for token in tokens:
                if decided:
                    full_answer += token
                    yield _sse_event({"type": "token", "content": token})
                    continue
                pending += token
                state = refusal_state(pending)
                if state is None:
                    continue                     # 还看不出来，继续攒
                decided = True
                refused = state
                if refused:
                    yield _sse_event({"type": "refused", "searched_files": searched_files})
                    pending = strip_refusal_marker(pending)
                else:
                    event = _coverage_event()
                    if event:
                        yield event
                    event = _sources_event()
                    if event:
                        yield event
                if pending:
                    full_answer += pending
                    yield _sse_event({"type": "token", "content": pending})
                pending = ""
            # 流结束还没判出来（回答就是标记本身、或比标记还短）→ 按判定结果补发
            if not decided and pending:
                if refusal_state(pending):
                    refused = True
                    yield _sse_event({"type": "refused", "searched_files": searched_files})
                    pending = strip_refusal_marker(pending)
                else:
                    event = _coverage_event()
                    if event:
                        yield event
                    event = _sources_event()
                    if event:
                        yield event
                if pending:
                    full_answer += pending
                    yield _sse_event({"type": "token", "content": pending})
                pending = ""
        except LLMStreamError as e:
            logger.warning("流式回答中断，错误文案不写入历史: %s", e)
            # 错误照样推给前端（前端不用改），但绝不写进 messages
            yield _sse_event({"type": "token", "content": "\n\n" + str(e)})
    except GeneratorExit:
        stopped = True
        raise
    finally:
        # 已生成的部分照常落盘，不丢用户已经看到的内容；空回答不落一条空的 assistant
        if full_answer.strip():
            entry = {"role": "assistant", "content": full_answer}
            if stopped:
                entry["stopped"] = True
            if refused:
                entry["refused"] = True
                if searched_files:
                    entry["searched_files"] = searched_files
            if sources and not refused:
                entry["sources"] = sources
            if coverage and not refused:
                entry["coverage"] = _coverage_payload(coverage)
            _append_message(sid, conv_id, entry)
    yield _sse_event({"type": "done"})


def _decomposer():
    """`DECOMPOSE_ENABLED=1` 时返回拆问函数，否则返回 None（连闸门都不跑、一次 API 不花）。

    抽成函数是为了能在测试里按开关覆盖它，而不用去改全局 config。
    """
    if not config.DECOMPOSE_ENABLED:
        return None
    import src.decompose as decompose_mod
    return decompose_mod.decompose_question


async def _answer_question(sid, sess, conv_id, question,
                          retrieval_query=None, user_content=None,
                          images=None, image_blocks=None, derived_question=None,
                          truncate_to=None, request=None):
    """问句 → 检索 → 拒答判定 → 落盘 → SSE 流。

    纯文字：`images=None`，`user_content=question`，`retrieval_query` 走 `resolve_query`。
    图片轮次：`images`/`image_blocks` 非空，`retrieval_query` 是识图产出的 `search_query`，
    `user_content` 是用户自己打的字（可为空）；`derived_question` 只在 content 为空时落盘。
    """
    conv = sess.get("conversations", {}).get(conv_id)
    if not conv:
        return JSONResponse({"error": "对话不存在"}, status_code=400)
    if not conv.get("files"):
        return JSONResponse({"error": "请先上传文件"}, status_code=400)

    original_messages = list(conv.get("messages", []))
    if truncate_to is not None:
        if (isinstance(truncate_to, bool) or not isinstance(truncate_to, int)
                or truncate_to < 0 or truncate_to > len(original_messages)):
            return JSONResponse(
                {"error": f"truncate_to 超出消息范围（0-{len(original_messages)}）"},
                status_code=400)
        stored = original_messages[:truncate_to]
    else:
        stored = original_messages

    history = list(stored)
    is_image_turn = bool(images)
    search_query = retrieval_query if is_image_turn else resolve_query(question, history)
    if not search_query:
        search_query = question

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
    sources = source_list(used)
    searched_files = len({item.get("file_name") for item in (used or [])
                          if isinstance(item, dict) and item.get("file_name")})
    if request is not None and await request.is_disconnected():
        return JSONResponse({"error": "客户端已断开"}, status_code=499)

    entry = {"role": "user",
             "content": user_content if user_content is not None else question}
    if images:
        entry["images"] = list(images)
    if derived_question and not entry["content"]:
        entry["derived_question"] = derived_question
    if not await run_in_threadpool(_append_message, sid, conv_id, entry, truncate_to):
        return JSONResponse({"error": "对话不存在"}, status_code=400)

    if truncate_to is not None:
        removed = _message_image_refs(original_messages[truncate_to:])
        kept = _message_image_refs(conv.get("messages") or [])
        for stored_name in sorted(removed - kept):
            await run_in_threadpool(_delete_original, sid, conv_id, stored_name)

    stream = _chat_stream(sid, conv_id, question, context, history, sources,
                          searched_files, coverage_report or None,
                          images=image_blocks)
    if images:
        stream = _with_images_event(images, stream)
    return StreamingResponse(stream, media_type="text/event-stream")


@app.post("/api/chat")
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
                                  truncate_to=truncate_to, request=request)


if __name__ == "__main__":
    import uvicorn

    from src.security import ensure_startup_safe

    ensure_startup_safe(HOST, config.AUTH_TOKEN)
    logger.info("RAGFlow 启动: http://%s:%d", HOST, PORT)
    uvicorn.run(app, host=HOST, port=PORT)
