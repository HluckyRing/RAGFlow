# -*- coding: utf-8 -*-
"""前端拒答标签的**渲染**测试（不只是「代码里有这段字符串」）。

背景（2026-11-08 待办③）：`tests/test_frontend.py` 那些静态守卫只能证明「index.html 里有这行」，
证明不了「渲染出来是什么样」。这个文件补上真渲染：

- 从 `src/templates/index.html` 里**抽出真实的函数源码**（`buildRefusedTag` / `showRefusedTag`），
- 用 Node 内置 `vm` 跑一遍，配一个极小的 DOM 替身（`document.createElement` + 节点树），
- 断言它建出来的节点的 class / 文本、以及「拒绝使用 innerHTML」。

不引 npm 依赖、不装 headless 浏览器：前端本来就是零依赖原生 JS，测试也不该给它加工具链。
本机没有 `node` 时整组用例 skip（CI 的 ubuntu runner 自带 node，会真跑）。
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "src" / "templates" / "index.html"


def _extract_function(source, name):
    """从 HTML 里的 JS 源码切出 `function name(...) { ... }` 整段（含嵌套花括号）。

    只做花括号配对 —— 这两个函数里唯一的 `{` `}` 来自模板字符串 `${searched}`，是配平的。
    切不出来就直接报错，绝不静默返回半截（半截会让断言变成假的通过）。
    `async function name(...)` 声明要连 `async ` 一起切出来，否则函数体内的 `await`
    在 node 里直接是 SyntaxError（2026-12-09 截图提问的 recognizeImage 是第一例 async 函数）。
    """
    marker = f"function {name}("
    start = source.index(marker)
    if source[max(0, start - 6):start] == "async ":
        start -= 6
    depth = 0
    for index in range(start, len(source)):
        char = source[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[start:index + 1]
    raise AssertionError(f"没能从 index.html 里切出完整函数 {name}")


def _extract_const(source, name):
    """从 HTML 的 JS 源码里取出 `const NAME = ...;` 声明，让渲染 harness 用真实常量。"""
    match = re.search(rf"^const {name} = [^;]+;", source, re.M)
    if not match:
        raise AssertionError(f"没能从 index.html 里找到常量 {name}")
    return match.group(0)


HARNESS = r"""
const results = {};
// 极简 DOM 替身：只实现这两个函数用到的东西。
function createElement(tag) {
    const el = {
        tag: tag,
        className: '',
        children: [],
        _text: '',
        get textContent() { return this._text; },
        set textContent(value) { this._text = String(value); },
        get innerHTML() { return ''; },
        set innerHTML(_value) { throw new Error('拒答标签不许用 innerHTML'); },
        appendChild(child) { this.children.push(child); return child; },
        querySelector(selector) {
            const want = selector.replace(/^\./, '');
            for (const child of this.children) {
                if (String(child.className || '').split(/\s+/).includes(want)) return child;
            }
            return null;
        },
    };
    return el;
}
const document = { createElement };

__FUNCTIONS__

results.noCount = buildRefusedTag(0);
results.count2 = buildRefusedTag(2);
results.stringCount = buildRefusedTag('2');
results.undefinedCount = buildRefusedTag();
const host = createElement('div');
showRefusedTag(host, 3);
results.hostChildren = host.children.length;
results.hostTag = host.children[0];
showRefusedTag(host, 3);
results.hostChildrenAfterSecondCall = host.children.length;
process.stdout.write(JSON.stringify({
    noCount: { className: results.noCount.className, text: results.noCount.textContent },
    count2: { className: results.count2.className, text: results.count2.textContent },
    stringCount: results.stringCount.textContent,
    undefinedCount: results.undefinedCount.textContent,
    hostChildren: results.hostChildren,
    hostChildrenAfterSecondCall: results.hostChildrenAfterSecondCall,
    hostTagClassName: results.hostTag.className,
    hostTagText: results.hostTag.textContent,
}));
"""


@pytest.fixture(scope="module")
def rendered(tmp_path_factory):
    node = shutil.which("node")
    if node is None:
        pytest.skip("本机没有 node，跳过前端渲染测试（CI 的 ubuntu runner 自带 node）")
    source = INDEX.read_text(encoding="utf-8")
    functions = "\n\n".join([_extract_function(source, "buildRefusedTag"),
                             _extract_function(source, "showRefusedTag")])
    script = tmp_path_factory.mktemp("render") / "harness.js"
    script.write_text(HARNESS.replace("__FUNCTIONS__", functions), encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


BASE_TEXT = "⚠️ 知识库里没有能回答这个问题的内容"


def test_refused_tag_without_a_count(rendered):
    assert rendered["noCount"]["className"] == "refused-tag"
    assert rendered["noCount"]["text"] == BASE_TEXT, "没给计数时不要出现空括号"


def test_refused_tag_shows_the_file_count(rendered):
    assert rendered["count2"]["text"] == BASE_TEXT + "（已检索 2 个文件）"


def test_refused_tag_ignores_a_non_numeric_count(rendered):
    """形状不对就当没有（服务端契约变了自己也不该把脏数据渲染出来）。"""
    assert rendered["stringCount"] == BASE_TEXT
    assert rendered["undefinedCount"] == BASE_TEXT


def test_show_refused_tag_appends_once(rendered):
    assert rendered["hostChildren"] == 1
    assert rendered["hostChildrenAfterSecondCall"] == 1, "重复调用不许叠出第二个标签"
    assert rendered["hostTagClassName"] == "refused-tag"
    assert rendered["hostTagText"] == BASE_TEXT + "（已检索 3 个文件）"


# ── 覆盖说明标签（2026-11-15）──
#
# 文件内跨节取样只摘了目标文件的 N/M 段（8000 字上下文装不下 100 页课件），
# 服务端通过 SSE 的 coverage 事件把账推过来，前端渲染成一个小标签。
# 这里钉住：部分覆盖要说「只摘录了 N/M 段」、全覆盖要说「已覆盖全部」、
# 形状不对不许渲染脏数据、以及一律不许用 innerHTML。

COVERAGE_HARNESS = r"""
const results = {};
function createElement(tag) {
    const el = {
        tag: tag,
        className: '',
        children: [],
        _text: '',
        get textContent() { return this._text; },
        set textContent(value) { this._text = String(value); },
        get innerHTML() { return ''; },
        set innerHTML(_value) { throw new Error('覆盖说明不许用 innerHTML'); },
        appendChild(child) { this.children.push(child); return child; },
        querySelector(selector) {
            const want = selector.replace(/^\./, '');
            for (const child of this.children) {
                if (String(child.className || '').split(/\s+/).includes(want)) return child;
            }
            return null;
        },
    };
    return el;
}
const document = { createElement };

__FUNCTIONS__

const partial = buildCoverageTag({ file_name: '第2章 - 回归分析.pdf', covered: 43, total: 110 });
const full = buildCoverageTag({ file_name: '第3章 - k近邻算法.pdf', covered: 51, total: 51 });
const missing = buildCoverageTag({});
const stringy = buildCoverageTag({ file_name: 'x.pdf', covered: '43', total: '110' });
const gaps = buildCoverageTag({ file_name: '第2章 - 回归分析.pdf', covered: 43, total: 110,
                                missing_titles: ['岭回归', 'Lasso 回归'], missing_count: 7 });
const host = createElement('div');
showCoverageTag(host, { file_name: 'a.pdf', covered: 1, total: 2 });
showCoverageTag(host, { file_name: 'a.pdf', covered: 1, total: 2 });
process.stdout.write(JSON.stringify({
    partial: { className: partial.className, text: partial.textContent },
    full: full.textContent,
    missing: missing.textContent,
    stringy: stringy.textContent,
    hostChildren: host.children.length,
    hostTagText: host.children[0].textContent,
    gaps: gaps.textContent,
}));
"""


@pytest.fixture(scope="module")
def rendered_coverage(tmp_path_factory):
    node = shutil.which("node")
    if node is None:
        pytest.skip("本机没有 node，跳过前端渲染测试（CI 的 ubuntu runner 自带 node）")
    source = INDEX.read_text(encoding="utf-8")
    functions = "\n\n".join([_extract_function(source, "buildCoverageTag"),
                             _extract_function(source, "showCoverageTag")])
    script = tmp_path_factory.mktemp("render-cov") / "harness.js"
    script.write_text(COVERAGE_HARNESS.replace("__FUNCTIONS__", functions), encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


def test_coverage_tag_says_how_much_was_read(rendered_coverage):
    assert rendered_coverage["partial"]["className"] == "coverage-tag"
    text = rendered_coverage["partial"]["text"]
    assert "43/110" in text and "第2章 - 回归分析.pdf" in text
    assert "只摘录" in text


def test_coverage_tag_says_full_coverage(rendered_coverage):
    assert "51/51" not in rendered_coverage["full"], "全覆盖不该说「只摘录了」"
    assert "全部" in rendered_coverage["full"]


def test_coverage_tag_ignores_malformed_payload(rendered_coverage):
    """形状不对（缺字段 / 数字是字符串）不许渲染出脏数据。"""
    assert "只摘录" not in rendered_coverage["missing"]
    assert "只摘录" not in rendered_coverage["stringy"]


def test_coverage_tag_names_the_missing_titles(rendered_coverage):
    """缺口清单（2026-11-20）：光说「只摘了 43/110 段」不够，要说「没读到哪几页」。"""
    text = rendered_coverage["gaps"]
    assert "43/110" in text
    assert "岭回归" in text and "Lasso 回归" in text
    assert "等 7 处" in text, "被截断时要说总数，别让用户以为只缺两条"


def test_show_coverage_tag_appends_once(rendered_coverage):
    assert rendered_coverage["hostChildren"] == 1, "重复调用不许叠出第二个标签"
    assert "1/2" in rendered_coverage["hostTagText"]


# ── 用户气泡多图渲染：数组 / 旧单图 / 本地 blob 优先 / 空载荷（2026-12-23）──
#
# 图片从单个 `image` 字段改成 `images` 数组；旧消息里的 `image` 单字段必须继续能读。
# 一律 createElement + 属性赋值：stored / convId / sid 三段都要 encodeURIComponent。

MESSAGE_IMAGES_HARNESS = r"""
const results = {};
function createElement(tag) {
    const el = {
        tag: tag,
        className: '',
        href: '',
        src: '',
        alt: '',
        loading: '',
        children: [],
        appendChild(child) { this.children.push(child); return child; },
        querySelector(selector) {
            const want = selector.replace(/^\./, '');
            for (const child of this.children) {
                if (String(child.className || '').split(/\s+/).includes(want)) return child;
            }
            return null;
        },
    };
    return el;
}
const document = { createElement };
const API = '';
const S = { sid: 'sid1' };

__FUNCTIONS__

function shot(m, convId) {
    const box = buildMessageImages(m, convId);
    if (!box) return null;
    return {
        className: box.className,
        children: box.children.map(a => ({
            href: a.href,
            className: a.className,
            target: a.target,
            rel: a.rel,
            count: a.children.length,
            src: a.children[0] ? a.children[0].src : null,
            alt: a.children[0] ? a.children[0].alt : null,
            loading: a.children[0] ? a.children[0].loading : null,
        })),
    };
}
process.stdout.write(JSON.stringify({
    two: shot({ images: [{ stored: 'a b.png', mime: 'image/png' },
                         { stored: 'c.png', mime: 'image/png' }] }, 'c1'),
    legacy: shot({ image: { stored: 'old.png' } }, 'c1'),
    none: buildMessageImages({}, 'c1') === null,
    emptyArr: buildMessageImages({ images: [] }, 'c1') === null,
    emptyStored: buildMessageImages({ images: [{ stored: '' }] }, 'c1') === null,
    nullItem: buildMessageImages({ images: [null] }, 'c1') === null,
    local: shot({ images: [{ localUrl: 'blob:1', stored: 'a.png' }] }, 'c1'),
}));
"""


@pytest.fixture(scope="module")
def rendered_message_images(tmp_path_factory):
    node = shutil.which("node")
    if node is None:
        pytest.skip("本机没有 node，跳过前端渲染测试（CI 的 ubuntu runner 自带 node）")
    source = INDEX.read_text(encoding="utf-8")
    functions = "\n\n".join([
        _extract_function(source, "imageUrl"),
        _extract_function(source, "messageImages"),
        _extract_function(source, "buildMessageImages"),
    ])
    script = tmp_path_factory.mktemp("render-message-images") / "harness.js"
    script.write_text(MESSAGE_IMAGES_HARNESS.replace("__FUNCTIONS__", functions),
                      encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


def test_message_images_links_array_items_in_order(rendered_message_images):
    two = rendered_message_images["two"]
    assert two is not None, "合法载荷必须渲染出容器"
    assert two["className"] == "msg-images"
    kids = two["children"]
    assert len(kids) == 2, "两张图必须按顺序各渲染一个链接"
    assert "a%20b.png" in kids[0]["href"], "stored 必须 encodeURIComponent（空格 → %20）"
    assert "c.png" in kids[1]["href"]
    for kid in kids:
        assert "?session_id=sid1" in kid["href"], "session_id 必须转义后带上"
        assert " " not in kid["href"], "href 不许出现未转义空格"
        assert kid["src"] == kid["href"], "<img> 与 <a> 必须指向同一个地址"
        assert kid["className"] == "msg-image"
        assert kid["target"] == "_blank" and kid["rel"] == "noopener"
        assert kid["count"] == 1, "每个链接只套一层 <img>"
        assert kid["alt"] == "提问截图" and kid["loading"] == "lazy"


def test_message_images_supports_legacy_single_image(rendered_message_images):
    legacy = rendered_message_images["legacy"]
    assert legacy is not None, "旧 image 单字段必须继续可读"
    assert len(legacy["children"]) == 1
    assert "old.png" in legacy["children"][0]["href"]


def test_message_images_returns_null_for_empty_or_bad_sources(rendered_message_images):
    assert rendered_message_images["none"] is True
    assert rendered_message_images["emptyArr"] is True
    assert rendered_message_images["emptyStored"] is True, "stored 是空串等于没有地址"
    assert rendered_message_images["nullItem"] is True, "数组里的 null 不许画出空 img"


def test_message_images_prefers_local_blob_url(rendered_message_images):
    local = rendered_message_images["local"]
    assert local is not None
    href = local["children"][0]["href"]
    assert href == "blob:1", "有 localUrl 就该用它"
    assert "/images/" not in href, "本地图不该去打取图端点"


# ── 附件条 / 选图即挂缩略图（2026-12-23）──
#
# 选图只做本地压缩 + 挂缩略图，绝不写输入框；「×」移除图片不清文字；
# 压缩中挡住重复选图与发送；await 期间切走对话要写进捕获的 cid。

ATTACH_HARNESS = r"""
const results = {};
const revoked = [];
const created = [];
const URL = {
    revokeObjectURL(u) { revoked.push(u); },
    createObjectURL() { const u = 'blob:' + (created.length + 1); created.push(u); return u; },
};
const toasts = [];
const sent = [];
const calls = [];
const uploaded = [];
let compressCalls = 0;
let S, els;
let compressMode = 'resolve';
let compressBlob = 'BLOB';
let compressErr = null;
let deferredResolve = null;

function makeClassList(initial) {
    const set = new Set(initial || []);
    return {
        add(c) { set.add(c); },
        remove(c) { set.delete(c); },
        toggle(c, force) {
            if (force === undefined ? !set.has(c) : force) set.add(c); else set.delete(c);
        },
        contains(c) { return set.has(c); },
    };
}
function createElement(tag) {
    return {
        tag: tag, className: '', src: '', alt: '', title: '', textContent: '', children: [],
        attrs: {}, handlers: {},
        appendChild(c) { this.children.push(c); },
        setAttribute(k, v) { this.attrs[k] = v; },
        addEventListener(type, fn) { this.handlers[type] = fn; },
        click() { if (this.handlers.click) this.handlers.click(); },
    };
}
const document = { createElement };
function $(id) { return els[id]; }
function toast(m, kind) { toasts.push(m); }
function autoResize() {}
function cancelEditMsg(silent) { calls.push('cancelEdit:' + (silent ? 'silent' : 'loud')); }
function submitPendingImages() { sent.push('submitPendingImages'); }
function submitReuseImages() { sent.push('submitReuseImages'); }
function sendMsg() { sent.push('sendMsg'); }
function setSending() {}
function stopStream() { sent.push('stopStream'); }
function isImageFile(file) {
    return !!file && typeof file.type === 'string' && file.type.startsWith('image/');
}
function uploadFiles(files) { uploaded.push(...files); }
function compressImage(file) {
    compressCalls += 1;
    if (compressMode === 'reject') return Promise.reject(compressErr || new Error('图片处理失败'));
    if (compressMode === 'rejectBad' && file && file.name === 'bad') {
        return Promise.reject(new Error('坏图'));
    }
    if (compressMode === 'deferred') return new Promise(resolve => {
        deferredResolve = v => { deferredResolve = null; resolve(v); };
    });
    return Promise.resolve(compressBlob === 'AUTO' ? 'BLOB-' + ((file && file.name) || '') : compressBlob);
}

__FUNCTIONS__

function thumbSrcs() {
    return els.imageBarThumbs.children.map(item => item.tag === 'img'
        ? item.src : (item.children[0] ? item.children[0].src : ''));
}
function removeBtn(i) { return els.imageBarThumbs.children[i].children[1]; }

function reset() {
    revoked.length = 0; created.length = 0; toasts.length = 0; sent.length = 0; calls.length = 0;
    uploaded.length = 0; compressCalls = 0;
    compressMode = 'resolve'; compressBlob = 'BLOB'; compressErr = null; deferredResolve = null;
    S = {
        sid: 'sid1', activeCid: 'c1', isStreaming: false, compressing: null,
        pending: {}, editIndex: null, editImages: [],
        convs: {
            c1: { files: ['a.pdf'], messages: [] },
            c2: { files: ['b.pdf'], messages: [] },
        },
    };
    els = {
        msgInput: { value: '', style: {}, focus() { calls.push('focus'); } },
        sendBtn: { disabled: false, textContent: '↑', classList: makeClassList([]) },
        imageBar: { classList: makeClassList(['hidden']) },
        imageBarThumbs: {
            children: [],
            set innerHTML(v) { this.children = []; },
            get innerHTML() { return ''; },
            appendChild(c) { this.children.push(c); },
        },
        imageBarCount: { textContent: '' },
        editBar: { classList: makeClassList(['hidden']) },
    };
}

(async () => {
    // ① 只附图不写输入框 + 按钮变可用 + 缩略图渲染
    reset();
    await attachImage({ type: 'image/png' });
    results.attachOnly = {
        pendingCount: S.pending.c1 && S.pending.c1.images ? S.pending.c1.images.length : 0,
        objectUrl: S.pending.c1 ? S.pending.c1.images[0].objectUrl : null,
        box: els.msgInput.value,
        sendDisabled: els.sendBtn.disabled,
        barHidden: els.imageBar.classList.contains('hidden'),
        thumbSrc: thumbSrcs()[0] || null,
        compressing: S.compressing,
    };

    // ② 对话还没上传文件：拒绝并提示
    reset();
    S.convs.c1.files = [];
    await attachImage({ type: 'image/png' });
    results.noFiles = {
        toasts: toasts.slice(),
        pendingGone: S.pending.c1 === undefined,
        box: els.msgInput.value,
    };

    // ③ 已达上限（4 张）：再选被拒绝，且不触发压缩
    reset();
    S.pending.c1 = { images: [1, 2, 3, 4].map(n => ({ blob: 'X' + n, objectUrl: 'blob:x' + n })), draft: '' };
    await attachImage({ type: 'image/png' });
    results.overCap = {
        toasts: toasts.slice(),
        count: S.pending.c1.images.length,
        objectUrl: S.pending.c1.images[0].objectUrl,
        compressCalls: compressCalls,
    };

    // ④ 压缩中：按钮禁用、attach/发送全部挡住
    reset();
    S.compressing = { cid: 'c1' };
    S.pending.c1 = { images: [{ blob: 'X', objectUrl: 'blob:x' }], draft: '' };
    els.msgInput.value = '有字';
    updateSend();
    const disabled = els.sendBtn.disabled;
    const arrow = els.sendBtn.textContent === '↑';
    await attachImage({ type: 'image/png' });
    const attachToast = toasts.slice();
    dispatchSend();
    handleKey({ key: 'Enter', shiftKey: false, preventDefault() {} });
    results.compressing = {
        disabled: disabled, arrow: arrow, attachToast: attachToast,
        sent: sent.slice(), box: els.msgInput.value,
        pendingCount: S.pending.c1 ? S.pending.c1.images.length : 0,
    };

    // ⑤ 本地压缩失败：提示 + 不留 pending + 清掉 compressing
    reset();
    compressMode = 'reject';
    compressErr = new Error('压缩失败');
    await attachImage({ type: 'image/png' });
    results.compressFail = {
        toasts: toasts.slice(),
        pendingGone: S.pending.c1 === undefined,
        compressing: S.compressing,
        sendDisabled: els.sendBtn.disabled,
    };

    // ⑥ await 期间切走对话：结果写进捕获的 c1，不动 c2 与当前待定条
    reset();
    compressMode = 'deferred';
    const run = attachImage({ type: 'image/png' });
    while (!deferredResolve) await Promise.resolve();
    S.activeCid = 'c2';
    deferredResolve('BLOB-X');
    await run;
    results.switched = {
        c1Count: S.pending.c1 && S.pending.c1.images ? S.pending.c1.images.length : 0,
        c2Pending: S.pending.c2 === undefined,
        barHidden: els.imageBar.classList.contains('hidden'),
        c2Box: els.msgInput.value,
    };

    // ⑦ 逐张移除：只删目标 + 只回收它的 objectUrl + 不动输入框
    reset();
    S.pending.c1 = {
        images: [
            { blob: 'A', objectUrl: 'blob:1' },
            { blob: 'B', objectUrl: 'blob:2' },
            { blob: 'C', objectUrl: 'blob:3' },
        ],
        draft: '',
    };
    els.msgInput.value = '用户问题';
    showPendingBar('c1');
    removeBtn(1).click();
    results.removeOne = {
        box: els.msgInput.value,
        urls: S.pending.c1 ? S.pending.c1.images.map(im => im.objectUrl) : [],
        revoked: revoked.slice(),
        itemCount: els.imageBarThumbs.children.length,
        countText: els.imageBarCount.textContent,
        sendDisabled: els.sendBtn.disabled,
    };
    els.msgInput.value = '';
    removeBtn(1).click();
    removeBtn(0).click();
    results.removeAll = {
        pendingGone: S.pending.c1 === undefined,
        revoked: revoked.slice(),
        barHidden: els.imageBar.classList.contains('hidden'),
        sendDisabled: els.sendBtn.disabled,
    };

    reset();
    S.pending.c1 = { images: [{ blob: 'A', objectUrl: 'blob:1' }], draft: '' };
    showPendingBar('c1');
    S.compressing = { cid: 'c1' };
    removeBtn(0).click();
    results.removeCompressing = {
        urls: S.pending.c1 ? S.pending.c1.images.map(im => im.objectUrl) : [],
        revoked: revoked.slice(),
        toasts: toasts.slice(),
    };

    // ⑧ 切走保存草稿 + 清框 + 收条；切回恢复草稿 + 缩略图
    reset();
    S.pending.c1 = { images: [{ blob: 'B', objectUrl: 'blob:1' }], draft: '改过的要求' };
    els.msgInput.value = '改过的要求';
    onLeaveConversation('c1');
    const leave = {
        draft: S.pending.c1.draft,
        box: els.msgInput.value,
        barHidden: els.imageBar.classList.contains('hidden'),
    };
    els.msgInput.value = 'C2 草稿';
    onEnterConversation('c1');
    results.leaveEnter = {
        leave: leave,
        boxAfterEnter: els.msgInput.value,
        barHiddenAfterEnter: els.imageBar.classList.contains('hidden'),
        thumb: thumbSrcs()[0] || null,
    };

    // ⑨ 没有 pending 的对话：切走/切回都不碰草稿
    reset();
    els.msgInput.value = '随手打的草稿';
    onLeaveConversation('c1');
    const keptLeave = els.msgInput.value;
    onEnterConversation('c1');
    results.noPendingDraft = { leave: keptLeave, enter: els.msgInput.value };

    // ⑩ 空文字 + 有待提交图：按钮可用、Enter 带图提交
    reset();
    S.pending.c1 = { images: [{ blob: 'B', objectUrl: 'blob:1' }], draft: '' };
    els.msgInput.value = '';
    updateSend();
    const emptyWithImgDisabled = els.sendBtn.disabled;
    sent.length = 0;
    handleKey({ key: 'Enter', shiftKey: false, preventDefault() {} });
    results.emptyEnter = { disabled: emptyWithImgDisabled, sent: sent.slice() };

    // ⑪ 空文字无图：按钮禁用
    reset();
    els.msgInput.value = '';
    updateSend();
    results.emptyDisabled = els.sendBtn.disabled;

    // ⑫ Shift+Enter 永不提交
    reset();
    S.pending.c1 = { images: [{ blob: 'B', objectUrl: 'blob:1' }], draft: '' };
    els.msgInput.value = '有字';
    sent.length = 0;
    handleKey({ key: 'Enter', shiftKey: true, preventDefault() {} });
    results.shiftEnter = sent.slice();

    // ⑬ 编辑重发时只有原图、没有文字：按钮也要可用
    reset();
    S.editIndex = 0;
    S.editImages = [{ stored: 'a.png', mime: 'image/png' }];
    els.msgInput.value = '';
    updateSend();
    results.editImagesEnabled = els.sendBtn.disabled === false;

    // ⑭ 一次多张：顺序保留、计数与缩略图
    reset();
    compressBlob = 'AUTO';
    await attachImages([{ type: 'image/png', name: 'a' }, { type: 'image/jpeg', name: 'b' }]);
    results.multi = {
        count: S.pending.c1.images.length,
        blobs: S.pending.c1.images.map(im => im.blob),
        urls: S.pending.c1.images.map(im => im.objectUrl),
        box: els.msgInput.value,
        countText: els.imageBarCount.textContent,
        itemCount: els.imageBarThumbs.children.length,
        sendDisabled: els.sendBtn.disabled,
        compressing: S.compressing,
        compressCalls: compressCalls,
    };

    // ⑮ 一次附 5 张：只收 4 张并提示忽略 1 张
    reset();
    await attachImages(Array.from({ length: 5 }, (_, i) => ({ type: 'image/png', name: 'n' + i })));
    results.fiveAtOnce = {
        count: S.pending.c1.images.length,
        countText: els.imageBarCount.textContent,
        toasts: toasts.slice(),
        compressCalls: compressCalls,
    };

    // ⑯ 已有 3 张再附 2 张：只收 1 张
    reset();
    compressBlob = 'AUTO';
    S.pending.c1 = { images: [1, 2, 3].map(n => ({ blob: 'X' + n, objectUrl: 'blob:x' + n })), draft: '' };
    await attachImages([{ type: 'image/png', name: 'n1' }, { type: 'image/png', name: 'n2' }]);
    results.partial = {
        count: S.pending.c1.images.length,
        urls: S.pending.c1.images.map(im => im.objectUrl),
        blobs: S.pending.c1.images.map(im => im.blob),
        toasts: toasts.slice(),
        compressCalls: compressCalls,
    };

    // ⑰ 粘贴 2 张图：全部进入 pending，不触发入库
    reset();
    compressBlob = 'AUTO';
    await onPaste({
        clipboardData: { items: [
            { kind: 'file', getAsFile: () => ({ type: 'image/png', name: 'p1' }) },
            { kind: 'file', getAsFile: () => ({ type: 'image/png', name: 'p2' }) },
        ] },
        preventDefault() {},
    });
    results.pasteTwo = {
        count: S.pending.c1.images.length,
        blobs: S.pending.c1.images.map(im => im.blob),
        uploaded: uploaded.slice(),
    };

    // ⑱ 拖入 2 张图：全部进入 pending，不触发入库
    reset();
    compressBlob = 'AUTO';
    await onDrop({
        preventDefault() {},
        dataTransfer: { files: [
            { type: 'image/png', name: 'd1' },
            { type: 'image/jpeg', name: 'd2' },
        ] },
    });
    results.dropTwo = {
        count: S.pending.c1.images.length,
        blobs: S.pending.c1.images.map(im => im.blob),
        uploaded: uploaded.slice(),
    };

    // ⑲ 批处理中：发送禁用；全部压完才恢复
    reset();
    compressMode = 'deferred';
    const batchRun = attachImages([{ type: 'image/png' }, { type: 'image/png' }]);
    while (!deferredResolve) await Promise.resolve();
    els.msgInput.value = '文字';
    updateSend();
    results.batchMid = {
        compressingCid: S.compressing && S.compressing.cid,
        sendDisabled: els.sendBtn.disabled,
        count: pendingImageCount('c1'),
        barHidden: els.imageBar.classList.contains('hidden'),
    };
    deferredResolve('B1');
    while (!deferredResolve) await Promise.resolve();
    updateSend();
    results.batchAfterFirst = {
        count: pendingImageCount('c1'),
        sendDisabled: els.sendBtn.disabled,
    };
    deferredResolve('B2');
    await batchRun;
    results.batchEnd = {
        count: pendingImageCount('c1'),
        compressing: S.compressing,
        sendDisabled: els.sendBtn.disabled,
    };

    // ⑳ 批处理途中对话被删：中止剩余、回收已落盘 URL、不重建 pending
    reset();
    compressMode = 'deferred';
    const delRun = attachImages([{ type: 'image/png' }, { type: 'image/png' }]);
    while (!deferredResolve) await Promise.resolve();
    deferredResolve('B1');
    while (!deferredResolve) await Promise.resolve();
    discardPending('c1');
    delete S.convs.c1;
    deferredResolve('B2');
    await delRun;
    results.deletedMid = {
        pendingGone: S.pending.c1 === undefined,
        created: created.slice(),
        revoked: revoked.slice(),
        compressing: S.compressing,
    };

    // ㉑ 批处理中单张失败：提示错误、继续后面的、已成功的保留
    reset();
    compressBlob = 'AUTO';
    compressMode = 'rejectBad';
    await attachImages([
        { type: 'image/png', name: 'ok1' },
        { type: 'image/png', name: 'bad' },
        { type: 'image/png', name: 'ok2' },
    ]);
    results.partialFailure = {
        blobs: S.pending.c1.images.map(im => im.blob),
        toasts: toasts.slice(),
        compressing: S.compressing,
        compressCalls: compressCalls,
    };

    process.stdout.write(JSON.stringify(results));
})();
"""


@pytest.fixture(scope="module")
def rendered_attach(tmp_path_factory):
    node = shutil.which("node")
    if node is None:
        pytest.skip("本机没有 node，跳过前端渲染测试（CI 的 ubuntu runner 自带 node）")
    source = INDEX.read_text(encoding="utf-8")
    functions = "\n\n".join([
        _extract_const(source, "MAX_PENDING_IMAGES"),
        _extract_function(source, "pendingOf"),
        _extract_function(source, "pendingImageCount"),
        _extract_function(source, "discardPending"),
        _extract_function(source, "savePendingText"),
        _extract_function(source, "restorePendingText"),
        _extract_function(source, "showPendingBar"),
        _extract_function(source, "hidePendingBar"),
        _extract_function(source, "attachImages"),
        _extract_function(source, "attachImage"),
        _extract_function(source, "removePendingImage"),
        _extract_function(source, "restorePendingAfterFailure"),
        _extract_function(source, "onLeaveConversation"),
        _extract_function(source, "onEnterConversation"),
        _extract_function(source, "updateSend"),
        _extract_function(source, "dispatchSend"),
        _extract_function(source, "handleKey"),
        _extract_function(source, "onDrop"),
        _extract_function(source, "onPaste"),
    ])
    script = tmp_path_factory.mktemp("render-attach") / "harness.js"
    script.write_text(ATTACH_HARNESS.replace("__FUNCTIONS__", functions), encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


def test_attach_only_does_not_touch_input_and_enables_send(rendered_attach):
    r = rendered_attach["attachOnly"]
    assert r["pendingCount"] == 1
    assert r["objectUrl"] == "blob:1"
    assert r["box"] == "", "选图绝不许往输入框写字"
    assert r["sendDisabled"] is False, "有图无字也必须能发"
    assert r["barHidden"] is False, "附件条必须用缩略图显示出来"
    assert r["thumbSrc"] == "blob:1"
    assert r["compressing"] is None, "压缩结束必须清掉 compressing 标记"


def test_attach_rejects_without_kb_files(rendered_attach):
    r = rendered_attach["noFiles"]
    assert any("请先上传文件" in t for t in r["toasts"])
    assert r["pendingGone"] is True
    assert r["box"] == ""


def test_attach_rejects_over_cap(rendered_attach):
    r = rendered_attach["overCap"]
    assert any("一次最多附 4 张图片" in t for t in r["toasts"])
    assert r["count"] == 4, "满 4 张后再附必须被拒绝"
    assert r["objectUrl"] == "blob:x1", "原有图片不许被覆盖"
    assert r["compressCalls"] == 0, "满额后不许再压缩"


def test_compressing_blocks_send_and_attach(rendered_attach):
    r = rendered_attach["compressing"]
    assert r["disabled"] is True, "压缩中 ↑ 必须禁用"
    assert r["arrow"] is True, "压缩中不许把按钮改成停止态"
    assert any("图片处理中" in t for t in r["attachToast"]), "压缩中再选图要提示"
    assert r["sent"] == [], "压缩中 dispatchSend / Enter 都不许提交"
    assert r["pendingCount"] == 1, "pending 状态不许被压缩中的误触改坏"


def test_compression_failure_keeps_state_and_toasts(rendered_attach):
    r = rendered_attach["compressFail"]
    assert r["toasts"] == ["压缩失败"]
    assert r["pendingGone"] is True, "压缩失败不许留下半截 pending"
    assert r["compressing"] is None, "失败后必须能重新选图"
    assert r["sendDisabled"] is True, "空框无图仍然禁用"


def test_attach_writes_to_captured_conversation_after_switch(rendered_attach):
    r = rendered_attach["switched"]
    assert r["c1Count"] == 1, "await 回来后必须写进发起选图时捕获的对话"
    assert r["c2Pending"] is True, "不许写进当前（切过去）的对话"
    assert r["barHidden"] is True, "别的对话的待定条不许在当前对话弹出"
    assert r["c2Box"] == "", "不许覆盖当前对话输入框"


def test_attach_multiple_images_keeps_order_and_count(rendered_attach):
    r = rendered_attach["multi"]
    assert r["count"] == 2 and r["itemCount"] == 2
    assert r["blobs"] == ["BLOB-a", "BLOB-b"], "必须按传入顺序逐张压缩入列"
    assert r["urls"] == ["blob:1", "blob:2"]
    assert r["countText"] == "2/4"
    assert r["box"] == ""
    assert r["sendDisabled"] is False
    assert r["compressing"] is None
    assert r["compressCalls"] == 2


def test_attach_batch_over_cap_takes_only_remaining(rendered_attach):
    five = rendered_attach["fiveAtOnce"]
    assert five["count"] == 4 and five["countText"] == "4/4"
    assert five["compressCalls"] == 4, "超过名额的图不许再压缩"
    assert any("已忽略多余的 1 张" in t for t in five["toasts"])
    part = rendered_attach["partial"]
    assert part["count"] == 4
    assert part["blobs"] == ["X1", "X2", "X3", "BLOB-n1"]
    assert part["urls"] == ["blob:x1", "blob:x2", "blob:x3", "blob:1"]
    assert part["compressCalls"] == 1
    assert any("已忽略多余的 1 张" in t for t in part["toasts"])


def test_paste_and_drop_take_all_images(rendered_attach):
    p = rendered_attach["pasteTwo"]
    assert p["count"] == 2 and p["blobs"] == ["BLOB-p1", "BLOB-p2"]
    assert p["uploaded"] == []
    d = rendered_attach["dropTwo"]
    assert d["count"] == 2 and d["blobs"] == ["BLOB-d1", "BLOB-d2"]
    assert d["uploaded"] == []


def test_remove_one_image_keeps_the_others_and_user_text(rendered_attach):
    r = rendered_attach["removeOne"]
    assert r["box"] == "用户问题", "逐张移除绝不许清空输入框"
    assert r["urls"] == ["blob:1", "blob:3"]
    assert r["revoked"] == ["blob:2"], "只回收被移除那张的 objectUrl"
    assert r["itemCount"] == 2 and r["countText"] == "2/4"
    assert r["sendDisabled"] is False


def test_remove_last_image_hides_bar_and_disables_empty_send(rendered_attach):
    r = rendered_attach["removeAll"]
    assert r["pendingGone"] is True
    assert r["revoked"] == ["blob:2", "blob:3", "blob:1"]
    assert r["barHidden"] is True
    assert r["sendDisabled"] is True


def test_remove_is_blocked_while_compressing(rendered_attach):
    r = rendered_attach["removeCompressing"]
    assert r["urls"] == ["blob:1"]
    assert r["revoked"] == []
    assert any("图片处理中" in t for t in r["toasts"])


def test_batch_shows_send_disabled_until_all_images_ready(rendered_attach):
    assert rendered_attach["batchMid"] == {
        "compressingCid": "c1", "sendDisabled": True, "count": 0, "barHidden": True,
    }
    first = rendered_attach["batchAfterFirst"]
    assert first["count"] == 1 and first["sendDisabled"] is True, "整批没压完前不许发送"
    end = rendered_attach["batchEnd"]
    assert end["count"] == 2 and end["compressing"] is None and end["sendDisabled"] is False


def test_deleting_conversation_mid_batch_stops_and_revokes(rendered_attach):
    r = rendered_attach["deletedMid"]
    assert r["pendingGone"] is True
    assert r["created"] == ["blob:1"], "删除后不许再为剩余图片创建 objectUrl"
    assert r["revoked"] == ["blob:1"], "已落盘的 objectUrl 必须回收"
    assert r["compressing"] is None


def test_one_bad_image_does_not_drop_the_rest_of_the_batch(rendered_attach):
    r = rendered_attach["partialFailure"]
    assert r["blobs"] == ["BLOB-ok1", "BLOB-ok2"], "失败那张跳过，前后成功的都要保留"
    assert r["toasts"] == ["坏图"], "只提示失败那张的错误"
    assert r["compressing"] is None
    assert r["compressCalls"] == 3, "失败后面那张仍要继续压缩"


def test_leave_and_enter_saves_draft_and_restores_attachments(rendered_attach):
    r = rendered_attach["leaveEnter"]
    assert r["leave"]["draft"] == "改过的要求"
    assert r["leave"]["box"] == "", "离开有 pending 的对话要先把框清掉"
    assert r["leave"]["barHidden"] is True, "离开要收起附件条"
    assert r["boxAfterEnter"] == "改过的要求", "切回要恢复用户改过的草稿"
    assert r["barHiddenAfterEnter"] is False
    assert r["thumb"] == "blob:1", "切回要恢复缩略图"


def test_no_pending_leave_enter_keeps_draft(rendered_attach):
    r = rendered_attach["noPendingDraft"]
    assert r["leave"] == "随手打的草稿"
    assert r["enter"] == "随手打的草稿"


def test_enter_with_empty_text_submits_pending_image(rendered_attach):
    r = rendered_attach["emptyEnter"]
    assert r["disabled"] is False, "只有图片也必须让发送按钮可用"
    assert r["sent"] == ["submitPendingImages"], "空文字 + 有图，Enter 必须走带图提交"


def test_empty_input_without_image_keeps_send_disabled(rendered_attach):
    assert rendered_attach["emptyDisabled"] is True


def test_shift_enter_never_submits(rendered_attach):
    assert rendered_attach["shiftEnter"] == []


def test_edit_image_only_message_enables_send_with_empty_text(rendered_attach):
    assert rendered_attach["editImagesEnabled"] is True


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


# ── 发送入口（Enter / ↑）统一收口到 dispatchSend ──
# 有待提交图时，两个入口都必须走 submitPendingImages（不是纯文字那条）；
# 压缩中两个入口都不许提交。

KEYS_HARNESS = r"""
const results = {};
const sent = [];
function makeClassList() {
    return { add() {}, remove() {}, toggle() {}, contains() { return false; } };
}
const els = {
    msgInput: { value: '', style: {} },
    sendBtn: { disabled: false, textContent: '↑', classList: makeClassList() },
};
function $(id) { return els[id]; }
function autoResize() {}
function submitPendingImages() { sent.push('image'); }
function sendMsg() { sent.push('text'); }
function stopStream() { sent.push('stop'); }
const S = {
    activeCid: 'c1', isStreaming: false, compressing: null,
    editIndex: null, editImages: [],
    pending: { c1: { images: [{ blob: 'B', objectUrl: 'blob:1' }], draft: '' } },
};

__FUNCTIONS__

els.msgInput.value = '';
handleKey({ key: 'Enter', shiftKey: false, preventDefault() {} });
results.enterWithPending = sent.slice();

sent.length = 0;
delete S.pending.c1;
handleKey({ key: 'Enter', shiftKey: false, preventDefault() {} });
results.enterWithoutPending = sent.slice();

sent.length = 0;
S.pending.c1 = { images: [{ blob: 'B', objectUrl: 'blob:1' }], draft: '' };
els.msgInput.value = '有字';
sendOrStop();
results.buttonWithPending = sent.slice();

sent.length = 0;
delete S.pending.c1;
sendOrStop();
results.buttonWithoutPending = sent.slice();

// 压缩中：按钮禁用，Enter 与 ↑ 都不提交
S.compressing = { cid: 'c1' };
S.pending.c1 = { images: [{ blob: 'B', objectUrl: 'blob:1' }], draft: '' };
els.msgInput.value = '有字';
updateSend();
results.compressingDisabled = els.sendBtn.disabled === true;
results.compressingArrow = els.sendBtn.textContent === '↑';
sent.length = 0;
handleKey({ key: 'Enter', shiftKey: false, preventDefault() {} });
results.enterWhileCompressing = sent.slice();
sendOrStop();
results.buttonWhileCompressing = sent.slice();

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
        _extract_function(source, "pendingImageCount"),
        _extract_function(source, "dispatchSend"),
        _extract_function(source, "updateSend"),
        _extract_function(source, "handleKey"),
        _extract_function(source, "sendOrStop"),
    ])
    script = tmp_path_factory.mktemp("render-keys") / "harness.js"
    script.write_text(KEYS_HARNESS.replace("__FUNCTIONS__", functions), encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


def test_enter_submits_image_with_pending_even_without_text(rendered_keys):
    assert rendered_keys["enterWithPending"] == ["image"], \
        "有待提交图片时 Enter 必须走带图那条，不是纯文字那条"
    assert rendered_keys["enterWithoutPending"] == ["text"], "没有待提交图时 Enter 照常发文字"


def test_send_button_submits_image_with_pending(rendered_keys):
    assert rendered_keys["buttonWithPending"] == ["image"], \
        "有待提交图片时点 ↑ 必须带图提交"
    assert rendered_keys["buttonWithoutPending"] == ["text"]


def test_compressing_blocks_enter_and_button(rendered_keys):
    assert rendered_keys["compressingDisabled"] is True
    assert rendered_keys["compressingArrow"] is True
    assert rendered_keys["enterWhileCompressing"] == [], "压缩中 Enter 不许提交"
    assert rendered_keys["buttonWhileCompressing"] == [], "压缩中 ↑ 不许提交"


# ── 提交多图提问：multipart images[] / 就地换缩略图 / 失败恢复 ──
# 抽真 `submitPendingImages` + 真 `pendingOf` / `pendingImageCount` /
# `restorePendingAfterFailure`。断言真实后果：表单字段、就地换地址不重绘、
# 失败时 blob 不回收且 pending/文字还回去、已 committed 后不恢复。

SUBMIT_HARNESS = r"""
const results = {};
const revoked = [];
const URL = {
    revokeObjectURL(u) { revoked.push(u); },
    createObjectURL() { return 'blob:new'; },
};
const API = '';
const appends = [];
class FormData {
    append(k, v, name) {
        if (name === undefined) appends.push([k, v]);
        else appends.push([k, v, name]);
    }
}
let nextFetch = null;
let fetchUrl = '';
function fetch(url, opts) { fetchUrl = url; return nextFetch(url, opts); }

let shown = [], toasts = [], renders = 0;
let removedNode = 0, removedAib = 0;
let S, els, rec, convRef, chatInner, aib, aibRow;
let queriedSelectors = [], hrefWrites = [], srcWrites = [], rendersAtHref = -1;

const document = {
    querySelector(sel) {
        queriedSelectors.push(sel);
        const m = /^#chatInner \.msg\.user\[data-idx="(\d+)"\]$/.exec(sel);
        if (!m) return null;
        const idx = Number(m[1]);
        return chatInner.children.find(row =>
            String(row.className).includes('user') && row._idx === idx) || null;
    },
};
function $(id) { return els[id]; }
function toast(m, kind) { toasts.push({ m: m, kind: kind }); }
function cancelEditMsg() {}
function setSending() {}
function updateSend() {}
function autoResize() {}
function hidePendingBar() {}
function showPendingBar(cid) { shown.push(cid); }
function appendStreamMsg() {
    aibRow = { className: 'msg assistant', children: [{ className: 'avt' }] };
    aib = {
        className: 'bub',
        innerHTML: '',
        remove() {
            removedAib++;
            aibRow.children = aibRow.children.filter(c => c !== aib);
        },
        querySelector() { return null; },
        appendChild() {},
    };
    aibRow.children.push(aib);
    chatInner.children.push(aibRow);
    return aib;
}
function renderChat() {
    renders++;
    // 真 DOM 的 renderChat 第一行就是 el.innerHTML = ''：重绘会清空所有流式节点。
    chatInner.children = [];
    const c = S.convs[S.activeCid];
    const msgs = c ? (c.messages || []) : [];
    msgs.forEach((m, i) => {
        const row = {
            className: 'msg ' + (m.role === 'user' ? 'user' : 'assistant'),
            _idx: i,
            children: [{ className: 'bub', innerHTML: String(m.content || '') }],
        };
        if (m.role === 'user') {
            const imgList = Array.isArray(m.images) ? m.images : [];
            const links = imgList.map(img => {
                let initialHref = '';
                if (img && typeof img.localUrl === 'string' && img.localUrl) initialHref = img.localUrl;
                else if (img && typeof img.stored === 'string' && img.stored) {
                    initialHref = imageUrl(img.stored, S.activeCid);
                }
                const imgEl = {
                    _src: '',
                    get src() { return this._src; },
                    set src(v) { this._src = v; srcWrites.push(v); },
                    alt: '提问截图',
                    loading: 'lazy',
                };
                return {
                    _href: initialHref,
                    get href() { return this._href; },
                    set href(v) {
                        this._href = v;
                        rendersAtHref = renders;
                        hrefWrites.push({ href: v, renders: renders });
                    },
                    querySelector(sel) { return sel === 'img' ? imgEl : null; },
                    _img: imgEl,
                };
            });
            row._links = links;
            row.querySelectorAll = (sel) => sel === '.msg-image' ? links : [];
            row.querySelector = (sel) => sel === '.msg-image' ? (links[0] || null) : null;
            row.remove = () => {
                removedNode++;
                chatInner.children = chatInner.children.filter(r => r !== row);
            };
        }
        chatInner.children.push(row);
    });
}
function emptyAssistantRows() {
    return chatInner.children.filter(row => String(row.className).includes('assistant')
        && !row.children.some(ch => ch.className === 'bub')).length;
}
function userRowCount() {
    return chatInner.children.filter(row => String(row.className).includes('user')).length;
}
function visibleHtml() {
    return chatInner.children
        .map(row => row.children.map(ch => ch.innerHTML || '').join(' '))
        .join(' | ');
}
function linkSnapshots() {
    const row = chatInner.children.find(r => String(r.className).includes('user'));
    if (!row || !row._links) return [];
    return row._links.map(l => ({ href: l.href, src: l._img.src }));
}
function toMd(s) { return s; }
function enhanceCodeBlocks() {}
function showCoverageTag() {}
function showRefusedTag() {}
function scrollDown() {}
function esc(s) { return String(s); }
function imageUrl(stored, cid) { return '/api/conversations/' + cid + '/images/' + stored; }

__FUNCTIONS__

function reset() {
    revoked.length = 0; appends.length = 0;
    shown = []; toasts = []; renders = 0;
    removedNode = 0; removedAib = 0;
    aib = null; aibRow = null;
    chatInner = { children: [] };
    queriedSelectors = []; hrefWrites = []; srcWrites = [];
    rendersAtHref = -1;
    fetchUrl = '';
    rec = { images: [
        { blob: 'BLOB1', objectUrl: 'blob:1' },
        { blob: 'BLOB2', objectUrl: 'blob:2' },
    ], draft: '' };
    S = { sid: 'sid1', activeCid: 'c1', isStreaming: false, compressing: null,
          editIndex: null, editImages: [],
          pending: { c1: rec }, convs: {
              c1: { files: ['a.pdf'], messages: [] },
              c2: { files: ['b.pdf'], messages: [] },
          } };
    convRef = S.convs.c1;
    els = { msgInput: { value: '', style: {}, focus() {} } };
}
function snap() {
    const conv = S.convs.c1 || convRef;
    return {
        revoked: revoked.slice(),
        pendingRestored: S.pending.c1 === rec,
        pendingDraft: S.pending.c1 ? S.pending.c1.draft : null,
        c2Pending: !!S.pending.c2,
        c2Draft: S.pending.c2 ? S.pending.c2.draft : null,
        messages: conv ? conv.messages.length : 0,
        boxText: els.msgInput.value,
        shown: shown.slice(),
        toasts: toasts.map(t => t.m),
        toastKinds: toasts.map(t => t.kind === true),
        isStreaming: S.isStreaming,
        removedNode: removedNode,
        removedAib: removedAib,
        aibHtml: aib ? aib.innerHTML : null,
        visibleHtml: visibleHtml(),
        renders: renders,
        emptyAssistantRows: emptyAssistantRows(),
        userRows: userRowCount(),
    };
}
function stream(lines) {
    let i = 0;
    return { ok: true, body: { getReader() { return { read() {
        if (i >= lines.length) return Promise.resolve({ done: true });
        return Promise.resolve({ done: false, value: new TextEncoder().encode(lines[i++]) });
    } }; } } };
}
function streamThenBreak(lines, msg) {
    let i = 0;
    return { ok: true, body: { getReader() { return { read() {
        if (i < lines.length) {
            return Promise.resolve({ done: false, value: new TextEncoder().encode(lines[i++]) });
        }
        return Promise.reject(new Error(msg));
    } }; } } };
}

(async () => {
    // ① 成功流：multipart images[] + 空文字允许提交 + images 事件就地换地址
    reset();
    els.msgInput.value = '';
    let captured = null;
    nextFetch = () => {
        captured = {
            appends: appends.map(a => a.slice()),
            url: fetchUrl,
            messagesLen: S.convs.c1.messages.length,
            pendingGone: S.pending.c1 === undefined,
            isStreaming: S.isStreaming,
        };
        return Promise.resolve(stream([
            'data: ' + JSON.stringify({ type: 'images', images: [
                { stored: 'a.png', mime: 'image/png' },
                { stored: 'b.jpg', mime: 'image/jpeg' },
            ] }) + '\n',
            'data: ' + JSON.stringify({ type: 'token', content: '答案' }) + '\n',
        ]));
    };
    await submitPendingImages();
    results.submit = Object.assign(snap(), {
        atFetch: captured,
        msgImages: S.convs.c1.messages[0] ? S.convs.c1.messages[0].images : null,
        linkHrefs: hrefWrites.map(w => w.href),
        imgSrcs: srcWrites.slice(),
        finalLinks: linkSnapshots(),
        rendersAtHref: rendersAtHref,
        bubbleSelectors: queriedSelectors.slice(),
        assistant: S.convs.c1.messages[1] ? S.convs.c1.messages[1].content : null,
        messageCount: S.convs.c1.messages.length,
    });

    // ② HTTP 400：恢复图片与用户文字，不留下空 AI 行
    reset();
    els.msgInput.value = '用户要求';
    nextFetch = () => Promise.resolve({
        ok: false,
        json: () => Promise.resolve({ error: '未找到相关内容' }),
    });
    await submitPendingImages();
    results.httpError = snap();

    // ③ 网络异常 / 响应头前中断：都恢复 pending，不回收 blob，toast 正确
    reset();
    els.msgInput.value = '用户要求';
    nextFetch = () => Promise.reject(new Error('network down'));
    await submitPendingImages();
    results.networkError = snap();

    reset();
    els.msgInput.value = '用户要求';
    nextFetch = () => Promise.reject(Object.assign(new Error('aborted'), { name: 'AbortError' }));
    await submitPendingImages();
    results.abortBeforeHeaders = snap();

    // ④ 已 committed 后流中断：保持错误展示，不恢复 pending
    reset();
    els.msgInput.value = '用户要求';
    nextFetch = () => Promise.resolve({
        ok: true,
        body: { getReader() { return { read() {
            return Promise.reject(new Error('stream broke'));
        } }; } },
    });
    await submitPendingImages();
    results.streamError = snap();

    // ④-b 已 committed 后先收到一个 token 再断流：半截回答绝不进 c.messages；
    //      当前 DOM 保持错误气泡，主动重绘后也不许突然冒出半截回答。
    reset();
    els.msgInput.value = '用户要求';
    nextFetch = () => Promise.resolve(streamThenBreak(
        ['data: ' + JSON.stringify({ type: 'token', content: '半截回答' }) + '\n'],
        'stream broke mid-way'));
    await submitPendingImages();
    const partialBefore = snap();
    const partialStateBefore = S.convs.c1.messages.map(m => ({ role: m.role, content: m.content }));
    renderChat();
    results.partialStreamError = Object.assign({}, partialBefore, {
        stateBefore: partialStateBefore,
        afterRerender: {
            messages: S.convs.c1.messages.map(m => ({ role: m.role, content: m.content })),
            visibleHtml: visibleHtml(),
            renders: renders,
        },
    });

    // ⑤ 提交途中对话被删：不重建 pending，两个 blob 显式回收，新对话草稿不动
    reset();
    els.msgInput.value = '用户要求';
    S.pending.c2 = { images: [{ blob: 'B2', objectUrl: 'blob:c2' }], draft: 'C2 原草稿' };
    nextFetch = () => {
        S.activeCid = 'c2';
        els.msgInput.value = 'C2 草稿';
        delete S.convs.c1;
        return Promise.resolve({
            ok: false,
            json: () => Promise.resolve({ error: '对话不存在' }),
        });
    };
    await submitPendingImages();
    results.deleted = snap();

    // ⑥ 提交途中切走对话（原对话还在）：失败后 pending 只还给原对话，绝不碰新对话输入框/待定条
    reset();
    els.msgInput.value = '用户要求';
    S.pending.c2 = { images: [{ blob: 'B2', objectUrl: 'blob:c2' }], draft: 'C2 原问句' };
    nextFetch = () => {
        S.activeCid = 'c2';
        els.msgInput.value = '另一个对话的草稿';
        return Promise.reject(new Error('network down'));
    };
    await submitPendingImages();
    results.switchedAwayFailure = snap();

    // ⑦ 提交途中切走对话且流成功：images 事件只更新提交时捕获的 c1 气泡，绝不碰 c2 当前气泡
    reset();
    els.msgInput.value = '用户要求';
    let c2Touched = false;
    let c2Href = '';
    nextFetch = () => {
        S.activeCid = 'c2';
        const c2Links = [0, 1].map(() => {
            const c2Img = {
                _src: '',
                get src() { return this._src; },
                set src(v) { this._src = v; c2Touched = true; },
            };
            return {
                _href: '',
                get href() { return this._href; },
                set href(v) { this._href = v; c2Href = v; c2Touched = true; },
                querySelector(sel) { return sel === 'img' ? c2Img : null; },
            };
        });
        chatInner.children = [{
            className: 'msg user', _idx: 0,
            children: [{ className: 'bub', innerHTML: 'c2 当前气泡' }],
            querySelectorAll(sel) { return sel === '.msg-image' ? c2Links : []; },
            querySelector() { return null; },
            remove() { c2Touched = true; },
        }];
        return Promise.resolve(stream([
            'data: ' + JSON.stringify({ type: 'images', images: [
                { stored: 'a.png', mime: 'image/png' },
                { stored: 'b.jpg', mime: 'image/jpeg' },
            ] }) + '\n',
            'data: ' + JSON.stringify({ type: 'token', content: '答案' }) + '\n',
        ]));
    };
    await submitPendingImages();
    results.switchedMidStream = {
        c2Touched: c2Touched,
        c2Href: c2Href,
        c1HrefWrites: hrefWrites.map(w => w.href),
        msgImages: S.convs.c1.messages[0] ? S.convs.c1.messages[0].images : null,
        revoked: revoked.slice(),
        isStreaming: S.isStreaming,
    };

    process.stdout.write(JSON.stringify(results));
})();
"""


@pytest.fixture(scope="module")
def rendered_submit(tmp_path_factory):
    node = shutil.which("node")
    if node is None:
        pytest.skip("本机没有 node，跳过前端渲染测试（CI 的 ubuntu runner 自带 node）")
    source = INDEX.read_text(encoding="utf-8")
    functions = "\n\n".join([
        _extract_function(source, "pendingImageCount"),
        _extract_function(source, "pendingOf"),
        _extract_function(source, "restorePendingAfterFailure"),
        _extract_function(source, "userBubbleNode"),
        _extract_function(source, "submitPendingImages"),
    ])
    script = tmp_path_factory.mktemp("render-submit") / "harness.js"
    script.write_text(SUBMIT_HARNESS.replace("__FUNCTIONS__", functions), encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


def test_submit_posts_plural_images_and_optional_empty_text(rendered_submit):
    r = rendered_submit["submit"]
    appends = r["atFetch"]["appends"]
    assert ["images", "BLOB1", "shot.jpg"] in appends, "必须用复数 images 字段逐张附上"
    assert ["images", "BLOB2", "shot.jpg"] in appends
    order = [i for i, a in enumerate(appends) if a and a[0] == "images"]
    assert order[0] < order[1], "images 字段必须按本地顺序提交"
    assert ["text", ""] in appends, "纯图片（空文字）必须允许提交"
    assert ["session_id", "sid1"] in appends
    assert ["conv_id", "c1"] in appends
    assert all(a[0] != "question" for a in appends), "旧 question 字段必须删干净"
    assert r["atFetch"]["url"] == "/api/ask/image", "必须打新的多图提问端点"
    assert r["atFetch"]["messagesLen"] == 1, "提交时要先乐观插入用户消息"
    assert r["atFetch"]["pendingGone"] is True
    assert r["atFetch"]["isStreaming"] is True


def test_images_event_swaps_all_thumbnails_without_rerender(rendered_submit):
    r = rendered_submit["submit"]
    expected = [
        "/api/conversations/c1/images/a.png",
        "/api/conversations/c1/images/b.jpg",
    ]
    assert r["msgImages"] == [
        {"stored": "a.png", "mime": "image/png"},
        {"stored": "b.jpg", "mime": "image/jpeg"},
    ], "images 事件必须把 {stored,mime} 写进消息（否则编辑重发会被白名单丢掉）"
    assert r["linkHrefs"] == expected, "两个气泡链接都要就地换地址"
    assert r["imgSrcs"] == expected, "缩略图 img 必须同步换地址"
    assert [l["href"] for l in r["finalLinks"]] == expected, \
        "最终重绘出的气泡也要指向落盘后的取图地址"
    assert r["bubbleSelectors"] == ['#chatInner .msg.user[data-idx="0"]'], \
        "换缩略图必须按「对话 + 消息下标」精确定位那条用户气泡"
    assert r["revoked"] == ["blob:1", "blob:2"], "换完地址每张临时 blob 都要回收一次"
    assert r["rendersAtHref"] == 1, \
        "换地址时 renderChat 只许有提交开头那次乐观渲染（1 次）；流式期间再重绘会清掉正在输出的回答"
    assert r["messageCount"] == 2, "user + assistant 两条消息"
    assert r["assistant"] == "答案"
    assert r["aibHtml"] == "答案", "回答正文必须留在流式气泡里"
    assert "答案" in r["visibleHtml"], "最终可见气泡必须显示回答"
    assert r["isStreaming"] is False
    assert r["pendingDraft"] is None, "提交成功不恢复 pending"
    assert r["emptyAssistantRows"] == 0


def test_http_400_restores_images_and_text_without_empty_assistant_row(rendered_submit):
    r = rendered_submit["httpError"]
    assert r["revoked"] == [], "待定 blob 还要继续显示，绝不能被回收"
    assert r["pendingRestored"] is True, "pending 必须恢复"
    assert r["pendingDraft"] == "用户要求", "必须保留用户改过的文字"
    assert r["boxText"] == "用户要求", "用户改过的文字要还回输入框"
    assert r["messages"] == 0, "刚 push 的 localMsg 必须 splice 掉"
    assert r["shown"] == ["c1"], "待定条要重新显示"
    assert r["toasts"] == ["未找到相关内容"]
    assert r["toastKinds"] == [True], "失败提示要是错误样式"
    assert r["removedNode"] == 1, "乐观用户气泡要摘掉"
    assert r["removedAib"] == 1, "AI 占位要摘掉"
    assert r["renders"] >= 1, "状态恢复完必须重绘"
    assert r["emptyAssistantRows"] == 0, "不许留下只剩 AI 头像的空行"
    assert r["userRows"] == 0, "乐观用户行必须从最终 DOM 消失"
    assert r["visibleHtml"] == ""
    assert r["isStreaming"] is False


def test_network_error_and_abort_before_headers_restore_pending(rendered_submit):
    net = rendered_submit["networkError"]
    assert net["revoked"] == [], "待定 blob 还要继续显示，绝不能被回收"
    assert net["pendingRestored"] is True
    assert net["boxText"] == "用户要求"
    assert net["messages"] == 0
    assert net["toasts"] == ["network down"], "要用 toast 告诉用户失败原因"
    assert net["removedNode"] == 1, "乐观用户气泡要摘掉"
    assert net["removedAib"] == 1, "AI 占位要摘掉"
    assert net["renders"] >= 1, "状态恢复完必须重绘"
    assert net["emptyAssistantRows"] == 0, "不许留下只剩 AI 头像的空行"
    assert net["userRows"] == 0, "乐观用户行必须从最终 DOM 消失"
    assert net["isStreaming"] is False

    abort = rendered_submit["abortBeforeHeaders"]
    assert abort["revoked"] == [], "中断也要保留 blob（否则待定条是裂图）"
    assert abort["pendingRestored"] is True
    assert abort["boxText"] == "用户要求"
    assert abort["messages"] == 0, "已发送样式的气泡不许和待定条同时出现"
    assert abort["toasts"] == ["已停止生成"]
    assert abort["removedNode"] == 1, "乐观用户气泡要摘掉"
    assert abort["removedAib"] == 1, "AI 占位要摘掉"
    assert abort["renders"] >= 1, "状态恢复完必须重绘"
    assert abort["emptyAssistantRows"] == 0, "不许留下只剩 AI 头像的空行"
    assert abort["userRows"] == 0, "乐观用户行必须从最终 DOM 消失"
    assert abort["isStreaming"] is False


def test_stream_error_after_commit_does_not_restore_pending(rendered_submit):
    r = rendered_submit["streamError"]
    assert r["revoked"] == [], "已 committed 时不推进 finally 的回收分支"
    assert r["pendingRestored"] is False, "请求已成立，不能再造一条待定图"
    assert r["pendingDraft"] is None
    assert r["messages"] == 1, "已发出的用户消息留在会话里"
    assert r["boxText"] == "", "输入框保持已清空"
    assert "stream broke" in r["visibleHtml"], \
        "错误必须留在最终可见 DOM 里（不许被末尾 renderChat 抹掉）"
    assert r["renders"] == 1, \
        "流异常后不许再无条件 renderChat（只应有提交开头那 1 次乐观渲染）"
    assert r["emptyAssistantRows"] == 0
    assert r["userRows"] == 1
    assert r["isStreaming"] is False


def test_stream_error_after_partial_token_never_persists_half_answer(rendered_submit):
    """先收到 token 再断流：半截回答绝不进 c.messages，主动重绘也不会突然冒出来。

    变异确认：把末尾 `if (full.trim() && !streamError)` 改回 `if (full.trim())`，
    半截 assistant 会被 push 进状态，本用例必须变红。
    """
    r = rendered_submit["partialStreamError"]
    assert r["stateBefore"] == [{"role": "user", "content": "用户要求"}], \
        "流异常时半截回答绝不能写进会话状态"
    assert r["messages"] == 1, "状态里只留已发出的用户消息"
    assert "stream broke mid-way" in r["visibleHtml"], "当前可见 DOM 仍要显示错误"
    assert "半截回答" not in r["visibleHtml"], "错误气泡必须替换掉流式中的半截回答"
    assert r["renders"] == 1, \
        "流异常后不重绘（只应有提交开头那 1 次乐观渲染）"
    after = r["afterRerender"]
    assert after["messages"] == [{"role": "user", "content": "用户要求"}]
    assert "半截回答" not in after["visibleHtml"], \
        "下一次重绘必须与状态一致：不许突然显示半截回答"
    assert "用户要求" in after["visibleHtml"]
    assert after["renders"] == 2, "主动重绘只多出这一次"


def test_failure_after_conversation_deleted_revokes_all_blobs_and_does_not_recreate_pending(
        rendered_submit):
    r = rendered_submit["deleted"]
    assert r["revoked"] == ["blob:1", "blob:2"], "对话已删时两张 blob 都要显式回收"
    assert r["pendingRestored"] is False, "已删对话不许被重建 pending"
    assert r["messages"] == 0
    assert r["c2Pending"] is True, "新对话自己的 pending 不许被清掉"
    assert r["c2Draft"] == "C2 原草稿"
    assert r["boxText"] == "C2 草稿", "新对话的草稿不许被覆盖"
    assert r["toasts"] == ["对话不存在"]
    assert r["removedNode"] == 1 and r["removedAib"] == 1
    assert r["renders"] >= 1 and r["emptyAssistantRows"] == 0
    assert r["userRows"] == 0
    assert r["isStreaming"] is False


def test_network_error_after_switching_conversation_leaves_the_other_draft_alone(
        rendered_submit):
    """提交途中切走对话再失败：pending 还回原对话，绝不碰新对话的输入框/待定条。

    变异确认：`restorePendingAfterFailure` 里删掉 `if (S.activeCid === cid)` 守卫，
    `boxText` 会被改回『用户要求』并弹出待定条，本用例必须变红。
    """
    r = rendered_submit["switchedAwayFailure"]
    assert r["revoked"] == []
    assert r["pendingRestored"] is True, "图要还给发起提交的那个对话"
    assert r["pendingDraft"] == "用户要求", \
        "切走后失败也必须把编辑文字写回原对话 pending"
    assert r["c2Pending"] is True, "新对话自己的待定记录不许被改写"
    assert r["c2Draft"] == "C2 原问句"
    assert r["boxText"] == "另一个对话的草稿", "新对话的输入框不许被覆盖"
    assert r["shown"] == [], "切走了就不许弹原对话的待定条"
    assert r["toasts"] == ["network down"]
    assert r["messages"] == 0
    assert r["removedNode"] == 1 and r["removedAib"] == 1
    assert r["renders"] >= 1 and r["emptyAssistantRows"] == 0
    assert r["userRows"] == 0
    assert r["isStreaming"] is False


def test_images_event_updates_the_captured_bubble_after_switching_conversations(
        rendered_submit):
    """提交途中切走对话且流成功：images 事件只更新提交时捕获的 c1 气泡，不碰 c2 当前气泡。"""
    r = rendered_submit["switchedMidStream"]
    assert r["c2Touched"] is False, "切走后绝不许触碰当前对话的气泡"
    assert r["c2Href"] == ""
    assert r["c1HrefWrites"] == [
        "/api/conversations/c1/images/a.png",
        "/api/conversations/c1/images/b.jpg",
    ], "缩略图地址必须更新在提交时捕获的 c1 气泡上"
    assert r["msgImages"] == [
        {"stored": "a.png", "mime": "image/png"},
        {"stored": "b.jpg", "mime": "image/jpeg"},
    ]
    assert r["revoked"] == ["blob:1", "blob:2"]
    assert r["isStreaming"] is False


# ── 切对话时的 pending 交接 / 编辑历史丢弃 pending ──

SWITCH_HARNESS = r"""
const results = {};
const revoked = [];
const URL = {
    revokeObjectURL(u) { revoked.push(u); },
    createObjectURL() { return 'blob:new'; },
};
const calls = [];
function makeClassList(initial) {
    const set = new Set(initial || []);
    return {
        add(c) { set.add(c); },
        remove(c) { set.delete(c); },
        toggle(c, force) { if (force === undefined ? !set.has(c) : force) set.add(c); else set.delete(c); },
        contains(c) { return set.has(c); },
    };
}
function createElement(tag) {
    return {
        tag: tag, className: '', src: '', alt: '', title: '', textContent: '', children: [],
        attrs: {}, handlers: {},
        appendChild(c) { this.children.push(c); },
        setAttribute(k, v) { this.attrs[k] = v; },
        addEventListener(type, fn) { this.handlers[type] = fn; },
    };
}
const document = { createElement };
let S, els;
function $(id) { return els[id]; }
function toast(m) { calls.push('toast:' + m); }
function autoResize() {}
function updateSend() {}

__FUNCTIONS__

function reset() {
    revoked.length = 0; calls.length = 0;
    S = {
        sid: 'sid1', activeCid: 'c1', isStreaming: false, compressing: null,
        editIndex: null, editImages: [], pending: {},
        convs: { c1: { files: ['a.pdf'], messages: [
            { role: 'user', content: '旧提问', images: [{ stored: 'a.png', mime: 'image/png' }] },
            { role: 'user', content: '老提问', image: null },
        ] } },
    };
    els = {
        msgInput: { value: '', style: {}, focus() {} },
        imageBar: { classList: makeClassList(['hidden']) },
        imageBarThumbs: {
            children: [],
            set innerHTML(v) { this.children = []; },
            get innerHTML() { return ''; },
            appendChild(c) { this.children.push(c); },
        },
        imageBarCount: { textContent: '' },
        editBar: { classList: makeClassList(['hidden']) },
    };
}

// ① 有 pending：切走存文字 + 清框 + 收条
reset();
S.pending.c1 = { images: [
    { blob: 'B', objectUrl: 'blob:1' },
    { blob: 'C', objectUrl: 'blob:2' },
], draft: '' };
els.msgInput.value = '框里的字';
els.imageBar.classList.remove('hidden');
onLeaveConversation('c1');
results.leave = {
    savedText: S.pending.c1.draft,
    box: els.msgInput.value,
    barHidden: els.imageBar.classList.contains('hidden'),
};

// ② 切回：恢复文字 + 待定条 + 缩略图
onEnterConversation('c1');
results.enter = {
    box: els.msgInput.value,
    barHidden: els.imageBar.classList.contains('hidden'),
    thumb: els.imageBarThumbs.children[0] ? els.imageBarThumbs.children[0].children[0].src : null,
    thumbs: els.imageBarThumbs.children.map(c => c.children[0].src),
    countText: els.imageBarCount.textContent,
};

// ③ 无 pending 的对话：切走/切回都不碰草稿
reset();
els.msgInput.value = 'B 对话的草稿';
onLeaveConversation('c2');
const leaveKept = els.msgInput.value;
onEnterConversation('c2');
results.noPending = { leave: leaveKept, enter: els.msgInput.value };

// ④ 编辑历史提问：丢弃 pending、回收 blob、toast、记下原图（新/旧字段都支持）
reset();
S.pending.c1 = { images: [{ blob: 'B', objectUrl: 'blob:2' }], draft: '待定草稿' };
revoked.length = 0;
calls.length = 0;
startEditMsg(0);
results.editNew = {
    pendingGone: pendingOf('c1') === null,
    revoked: revoked.slice(),
    toasts: calls.filter(c => c.indexOf('toast:') === 0),
    editIndex: S.editIndex,
    editImages: S.editImages,
    barHidden: els.imageBar.classList.contains('hidden'),
    box: els.msgInput.value,
};
startEditMsg(1);
results.editLegacy = {
    editIndex: S.editIndex,
    editImages: S.editImages,
    box: els.msgInput.value,
};

process.stdout.write(JSON.stringify(results));
"""


@pytest.fixture(scope="module")
def rendered_switch(tmp_path_factory):
    node = shutil.which("node")
    if node is None:
        pytest.skip("本机没有 node，跳过前端渲染测试（CI 的 ubuntu runner 自带 node）")
    source = INDEX.read_text(encoding="utf-8")
    functions = "\n\n".join([
        _extract_const(source, "MAX_PENDING_IMAGES"),
        _extract_function(source, "pendingOf"),
        _extract_function(source, "discardPending"),
        _extract_function(source, "savePendingText"),
        _extract_function(source, "restorePendingText"),
        _extract_function(source, "showPendingBar"),
        _extract_function(source, "hidePendingBar"),
        _extract_function(source, "onLeaveConversation"),
        _extract_function(source, "onEnterConversation"),
        _extract_function(source, "messageImages"),
        _extract_function(source, "startEditMsg"),
    ])
    script = tmp_path_factory.mktemp("render-switch") / "harness.js"
    script.write_text(SWITCH_HARNESS.replace("__FUNCTIONS__", functions), encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


def test_leaving_a_conversation_with_pending_saves_the_draft(rendered_switch):
    """切走时把框里（可能已被用户改过）的文字存回 pending 草稿，并清空框。"""
    r = rendered_switch["leave"]
    assert r["savedText"] == "框里的字"
    assert r["box"] == ""
    assert r["barHidden"] is True, "离开要收起附件条"


def test_returning_restores_the_draft_and_thumbnails(rendered_switch):
    r = rendered_switch["enter"]
    assert r["box"] == "框里的字"
    assert r["barHidden"] is False, "切回要恢复附件条"
    assert r["thumb"] == "blob:1", "缩略图必须指向待定的 blob"
    assert r["thumbs"] == ["blob:1", "blob:2"], "切回要恢复全部待定图"
    assert r["countText"] == "2/4", "切回要恢复计数"


def test_a_conversation_without_pending_keeps_its_draft(rendered_switch):
    """**不许制造回归**：今天草稿跨对话不丢，没有 pending 时一个字都不许动。"""
    r = rendered_switch["noPending"]
    assert r["leave"] == "B 对话的草稿"
    assert r["enter"] == "B 对话的草稿"


def test_editing_history_discards_the_pending_image(rendered_switch):
    """编辑历史提问与 pending 互斥：两者都要改写同一轮消息。"""
    r = rendered_switch["editNew"]
    assert r["pendingGone"] is True
    assert r["revoked"] == ["blob:2"], "丢弃时必须回收 objectUrl"
    assert any("放弃" in t for t in r["toasts"]), "要出声，不能静默丢"
    assert r["editIndex"] == 0, "编辑态本身必须照常建立"
    assert r["editImages"] == [{"stored": "a.png", "mime": "image/png"}], \
        "S.editImages 必须是这条消息的图片数组"
    assert r["barHidden"] is True
    legacy = rendered_switch["editLegacy"]
    assert legacy["editIndex"] == 1
    assert legacy["editImages"] == [], "旧 image:null 消息应得到空数组"


# ── 切对话入口收口（2026-12-18 最终审查 I2）──
# createNewConv / switchConv / confirmDelete / uploadFiles 全部走 `activateConversation`：
# 经过 helper 时 pending 的图与「用户改过的文字」会被保存/恢复/回收；绕过它直接写
# S.activeCid 就会「待定条还在屏幕上、pending 却属于另一个 cid」，删对话还会泄漏 blob。

CONVERSATION_HARNESS = r"""
const results = {};
const revoked = [];
const URL = {
    revokeObjectURL(u) { revoked.push(u); },
    createObjectURL() { return 'blob:new'; },
};
const calls = [];
let disabledWrites = 0;
function makeClassList(initial) {
    const set = new Set(initial || []);
    return { add(c) { set.add(c); }, remove(c) { set.delete(c); },
             toggle(c, force) {
                 if (force === undefined ? !set.has(c) : force) set.add(c); else set.delete(c);
             },
             contains(c) { return set.has(c); } };
}
function makeSendBtn() {
    return {
        _disabled: true,
        get disabled() { return this._disabled; },
        set disabled(v) { this._disabled = v; disabledWrites++; },
        textContent: '↑',
        title: '发送',
        classList: makeClassList([]),
    };
}
function createElement(tag) {
    return {
        tag: tag, className: '', src: '', alt: '', title: '', textContent: '', children: [],
        attrs: {}, handlers: {},
        appendChild(c) { this.children.push(c); },
        setAttribute(k, v) { this.attrs[k] = v; },
        addEventListener(type, fn) { this.handlers[type] = fn; },
    };
}
const document = { createElement };
let S, els, lastDialog = null;
let apiImpl = () => Promise.resolve({});
function $(id) { return els[id]; }
function toast(m) { calls.push('toast:' + m); }
function closeFilePreview() { calls.push('closeFilePreview'); }
function cancelEditMsg(silent) {
    S.editIndex = null;
    els.editBar.classList.add('hidden');
    calls.push('cancelEdit:' + (silent ? 'silent' : 'loud'));
}
function showWelcome(name) { calls.push('showWelcome:' + name); }
function renderSidebar() { calls.push('renderSidebar'); }
function refreshView() { calls.push('refreshView'); }
function setSidebar(open) { calls.push('setSidebar:' + open); }
function autoResize() {}
function confirmDialog(opts) { lastDialog = opts; }
function api(url, opts) { calls.push('api:' + url.split('?')[0]); return apiImpl(url, opts); }
function showUploadProgress() { calls.push('progress:show'); }
function startUploadProgressPolling() { return function () { calls.push('progress:stop'); }; }
function finishUploadProgress() { calls.push('progress:finish'); }
function hideUploadProgress() { calls.push('progress:hide'); }
class FormData { append() {} }
const mqMobile = { matches: false };
const window = { crypto: null };

__FUNCTIONS__

function resetState() {
    revoked.length = 0;
    calls.length = 0;
    disabledWrites = 0;
    lastDialog = null;
    apiImpl = () => Promise.resolve({ messages: [], files: [] });
    S = {
        sid: 'sid1', activeCid: 'c1', isStreaming: false, compressing: null,
        editIndex: null, editImages: [], pending: {},
        convs: {
            c1: { id: 'c1', name: 'A', files: ['a.pdf'], messages: [] },
            c2: { id: 'c2', name: 'B', files: ['b.pdf'], messages: [] },
        },
    };
    els = {
        msgInput: { value: '', style: {}, focus() {} },
        sendBtn: makeSendBtn(),
        imageBar: { classList: makeClassList(['hidden']) },
        imageBarThumbs: {
            children: [],
            set innerHTML(v) { this.children = []; },
            get innerHTML() { return ''; },
            appendChild(c) { this.children.push(c); },
        },
        imageBarCount: { textContent: '' },
        editBar: { classList: makeClassList(['hidden']) },
    };
}

(async () => {
    // ① A 有 pending（框里是改过的文字）→ 新建对话 → 欢迎页上传文件 → 切回 A
    resetState();
    S.pending.c1 = { images: [{ blob: 'B1', objectUrl: 'blob:1' }], draft: '' };
    els.msgInput.value = '改过的问句';
    showPendingBar('c1');
    results.barBeforeNew = !els.imageBar.classList.contains('hidden');
    createNewConv();
    results.afterNewActive = S.activeCid;
    results.afterNewSavedText = S.pending.c1 ? S.pending.c1.draft : null;
    results.afterNewBox = els.msgInput.value;
    results.afterNewBarHidden = els.imageBar.classList.contains('hidden');
    results.afterNewUpdateSend = disabledWrites;
    results.afterNewSendDisabled = els.sendBtn.disabled;
    results.afterNewSendOk = els.sendBtn.classList.contains('ok');

    apiImpl = (url) => {
        if (url.indexOf('/api/upload') >= 0) {
            return Promise.resolve({
                conv_id: 'c3', conv_name: '新对话', messages: [],
                files: [{ file_name: 'x.pdf' }], file_names: ['x.pdf'],
            });
        }
        return Promise.resolve({ messages: [], files: [] });
    };
    await uploadFiles([{ name: 'x.pdf' }]);
    results.afterUploadActive = S.activeCid;
    results.afterUploadPendingC3 = pendingOf('c3') === null;
    results.afterUploadBox = els.msgInput.value;
    results.afterUploadBarHidden = els.imageBar.classList.contains('hidden');
    results.afterUploadSendDisabled = els.sendBtn.disabled;
    results.afterUploadSendOk = els.sendBtn.classList.contains('ok');

    apiImpl = () => Promise.resolve({ messages: [], files: ['a.pdf'] });
    await switchConv('c1');
    results.backActive = S.activeCid;
    results.backBox = els.msgInput.value;
    results.backBarHidden = els.imageBar.classList.contains('hidden');
    results.backThumb = els.imageBarThumbs.children[0] ? els.imageBarThumbs.children[0].children[0].src : null;
    results.backPendingKept = pendingOf('c1') !== null;

    // ② 删掉有 pending 的当前对话：pending 与 blob 必须一起清掉，待定条不带进下一个对话
    resetState();
    S.pending.c1 = { images: [{ blob: 'B1', objectUrl: 'blob:del' }], draft: '' };
    els.msgInput.value = '识别问句';
    showPendingBar('c1');
    confirmDelete('c1', 'A');
    await lastDialog.onOk();
    results.delActiveCid = S.activeCid;
    results.delConvGone = S.convs.c1 === undefined;
    results.delPendingGone = pendingOf('c1') === null;
    results.delRevoked = revoked.slice();
    results.delBarHidden = els.imageBar.classList.contains('hidden');
    results.delBox = els.msgInput.value;
    results.delSendDisabled = els.sendBtn.disabled;

    // ③ 删掉不是当前对话、但有 pending 的对话：blob 一样要回收，当前对话不受影响
    resetState();
    S.pending.c2 = { images: [{ blob: 'B2', objectUrl: 'blob:c2' }], draft: '' };
    els.msgInput.value = '当前草稿';
    confirmDelete('c2', 'B');
    await lastDialog.onOk();
    results.delOtherActiveCid = S.activeCid;
    results.delOtherPendingGone = pendingOf('c2') === null;
    results.delOtherRevoked = revoked.slice();
    results.delOtherBox = els.msgInput.value;

    // ④ 上传把视图切到另一个对话（后端返回新 cid）：旧对话的 pending 交接不能跳过
    resetState();
    S.pending.c1 = { images: [{ blob: 'B1', objectUrl: 'blob:up' }], draft: '' };
    els.msgInput.value = '改过的问句';
    showPendingBar('c1');
    apiImpl = () => Promise.resolve({
        conv_id: 'c3', conv_name: 'C', messages: [],
        files: [{ file_name: 'x.pdf' }], file_names: ['x.pdf'],
    });
    await uploadFiles([{ name: 'x.pdf' }]);
    results.upSwitchActive = S.activeCid;
    results.upSwitchSavedText = S.pending.c1 ? S.pending.c1.draft : null;
    results.upSwitchBox = els.msgInput.value;
    results.upSwitchBarHidden = els.imageBar.classList.contains('hidden');
    results.upSwitchSendDisabled = els.sendBtn.disabled;

    // ⑤ switchConv 无 pending：草稿一个字都不许动（保既有语义，不制造回归）
    resetState();
    els.msgInput.value = 'B 对话的草稿';
    await switchConv('c2');
    results.switchNoPendingActive = S.activeCid;
    results.switchNoPendingBox = els.msgInput.value;
    results.switchNoPendingBarHidden = els.imageBar.classList.contains('hidden');

    // ⑥ switchConv 有 pending：切走存改过的文字并清框，切回来恢复文字与待定条
    resetState();
    S.pending.c1 = { images: [{ blob: 'B1', objectUrl: 'blob:sw' }], draft: '' };
    els.msgInput.value = '改过的问句';
    showPendingBar('c1');
    await switchConv('c2');
    results.switchPendingSaved = S.pending.c1 ? S.pending.c1.draft : null;
    results.switchPendingBox = els.msgInput.value;
    results.switchPendingBarHidden = els.imageBar.classList.contains('hidden');
    results.switchPendingSendDisabled = els.sendBtn.disabled;
    await switchConv('c1');
    results.switchBackBox = els.msgInput.value;
    results.switchBackBarHidden = els.imageBar.classList.contains('hidden');
    results.switchBackThumb = els.imageBarThumbs.children[0] ? els.imageBarThumbs.children[0].children[0].src : null;
    results.switchBackSendDisabled = els.sendBtn.disabled;

    process.stdout.write(JSON.stringify(results));
})();
"""


@pytest.fixture(scope="module")
def rendered_conversation(tmp_path_factory):
    node = shutil.which("node")
    if node is None:
        pytest.skip("本机没有 node，跳过前端渲染测试（CI 的 ubuntu runner 自带 node）")
    source = INDEX.read_text(encoding="utf-8")
    functions = "\n\n".join([
        _extract_const(source, "MAX_PENDING_IMAGES"),
        _extract_function(source, "pendingOf"),
        _extract_function(source, "pendingImageCount"),
        _extract_function(source, "discardPending"),
        _extract_function(source, "savePendingText"),
        _extract_function(source, "restorePendingText"),
        _extract_function(source, "showPendingBar"),
        _extract_function(source, "hidePendingBar"),
        _extract_function(source, "onLeaveConversation"),
        _extract_function(source, "onEnterConversation"),
        _extract_function(source, "updateSend"),
        _extract_function(source, "activateConversation"),
        _extract_function(source, "createNewConv"),
        _extract_function(source, "switchConv"),
        _extract_function(source, "confirmDelete"),
        _extract_function(source, "uploadFiles"),
    ])
    script = tmp_path_factory.mktemp("render-conv") / "harness.js"
    script.write_text(CONVERSATION_HARNESS.replace("__FUNCTIONS__", functions), encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


def test_new_conversation_hands_off_pending_and_keeps_it_out_of_the_next_one(
        rendered_conversation):
    """复现 ①：A 有 pending → ＋ 新建 → 上传文件 → 切回 A：改过的文字不丢、图不带错对话。"""
    r = rendered_conversation
    assert r["barBeforeNew"] is True
    assert r["afterNewActive"] is None
    assert r["afterNewSavedText"] == "改过的问句", "离开 A 时要把框里改过的文字存回 pending.draft"
    assert r["afterNewBox"] == "", "A 的草稿不许留在新建对话的输入框里"
    assert r["afterNewBarHidden"] is True, "待定条不许跟进新对话"
    assert r["afterNewUpdateSend"] >= 1, "清框后必须 updateSend（M4）"
    assert r["afterNewSendDisabled"] is True, "切到空的无 pending 对话后发送键必须禁用"
    assert r["afterNewSendOk"] is False, "空的无 pending 对话不许保持 ok 高亮"
    assert r["afterUploadActive"] == "c3"
    assert r["afterUploadPendingC3"] is True, "新对话没有 pending，不许凭空造一条"
    assert r["afterUploadBox"] == ""
    assert r["afterUploadBarHidden"] is True
    assert r["afterUploadSendDisabled"] is True, "切到新上传的对话后发送键必须重新禁用"
    assert r["afterUploadSendOk"] is False
    assert r["backActive"] == "c1"
    assert r["backBox"] == "改过的问句", "切回 A 必须恢复用户改过的文字"
    assert r["backBarHidden"] is False, "切回 A 待定条要重新显示"
    assert r["backThumb"] == "blob:1"
    assert r["backPendingKept"] is True


def test_deleting_the_active_conversation_discards_its_pending_and_blob(
        rendered_conversation):
    """复现 ②：删掉有 pending 的当前对话 → pending 删掉、blob 回收、待定条收进下一个对话。"""
    r = rendered_conversation
    assert r["delActiveCid"] == "c2"
    assert r["delConvGone"] is True
    assert r["delPendingGone"] is True, "被删对话的 pending 必须删掉"
    assert r["delRevoked"] == ["blob:del"], "objectUrl 必须回收"
    assert r["delBarHidden"] is True, "不许带着被删对话的缩略图进下一个对话"
    assert r["delBox"] == "", "被删对话的草稿不许留在输入框"
    assert r["delSendDisabled"] is True, "删掉带 pending 的当前对话后发送键必须禁用"


def test_deleting_another_conversation_still_discards_its_pending_and_blob(
        rendered_conversation):
    """删的不是当前对话也要回收它的 blob，当前对话的输入框不许被碰。"""
    r = rendered_conversation
    assert r["delOtherActiveCid"] == "c1"
    assert r["delOtherPendingGone"] is True
    assert r["delOtherRevoked"] == ["blob:c2"]
    assert r["delOtherBox"] == "当前草稿"


def test_upload_switching_conversations_runs_the_pending_handoff(rendered_conversation):
    """uploadFiles 把活跃对话切到新 cid 时也必须走交接，不能直接写 S.activeCid。"""
    r = rendered_conversation
    assert r["upSwitchActive"] == "c3"
    assert r["upSwitchSavedText"] == "改过的问句", "旧对话改过的文字要存回 pending.draft"
    assert r["upSwitchBox"] == ""
    assert r["upSwitchBarHidden"] is True
    assert r["upSwitchSendDisabled"] is True, "上传切到新对话后发送键必须禁用"


def test_switch_conversation_without_pending_keeps_the_draft(rendered_conversation):
    """既有行为不许回归：没有 pending 的对话切走/切回，草稿一个字都不动。"""
    r = rendered_conversation
    assert r["switchNoPendingActive"] == "c2"
    assert r["switchNoPendingBox"] == "B 对话的草稿"
    assert r["switchNoPendingBarHidden"] is True


def test_switch_conversation_with_pending_saves_and_restores(rendered_conversation):
    """switchConv 走统一交接：切走存文字清框收条，切回恢复文字与待定条。"""
    r = rendered_conversation
    assert r["switchPendingSaved"] == "改过的问句"
    assert r["switchPendingBox"] == ""
    assert r["switchPendingBarHidden"] is True
    assert r["switchPendingSendDisabled"] is True, \
        "从带 pending 的对话切到无 pending 对话后，发送键不许保持可点"
    assert r["switchBackBox"] == "改过的问句"
    assert r["switchBackBarHidden"] is False
    assert r["switchBackThumb"] == "blob:sw"
    assert r["switchBackSendDisabled"] is False, "切回带 pending 的对话后发送键必须恢复可用"


# ── R3：本地压缩中必须挡住 sendMsg / startEditMsg / regenerateMsg ──
# 抽真三个入口跑一遍：压缩中调它们必须不改 isStreaming / editIndex / messages / pending，
# 且要 toast（handleKey 仍有自己的 compressing 早退，Enter 保持静默）。

COMPRESSING_GUARD_HARNESS = r"""
const results = {};
const revoked = [];
const URL = { revokeObjectURL(u) { revoked.push(u); } };
const toasts = [];
function toast(m, kind) { toasts.push(m); }
const els = {
    msgInput: { value: '有字', style: {}, focus() {} },
    editBar: { classList: { add() {}, remove() {} } },
};
function $(id) { return els[id]; }
function autoResize() {}
function updateSend() {}
function hidePendingBar() {}
function cancelEditMsg() {}
function discardPending() {}
function messageImages() { return []; }
function submitReuseImages() {}
const S = {
    activeCid: 'c1', isStreaming: false, compressing: { cid: 'c1' },
    editIndex: null, editImages: [],
    convs: { c1: { files: ['a.pdf'], messages: [
        { role: 'user', content: '旧提问', images: [] },
        { role: 'assistant', content: '旧回答' },
    ] } },
    pending: { c1: { images: [{ blob: 'B', objectUrl: 'blob:pending' }], draft: '' } },
};

__FUNCTIONS__

function snap() {
    return {
        isStreaming: S.isStreaming,
        editIndex: S.editIndex,
        editImages: S.editImages.length,
        messages: S.convs.c1.messages.length,
        pendingCount: S.pending.c1 ? S.pending.c1.images.length : 0,
        pendingUrl: S.pending.c1 ? S.pending.c1.images[0].objectUrl : null,
        box: els.msgInput.value,
        revoked: revoked.slice(),
    };
}

(async () => {
    await sendMsg({ text: '快捷问题' });
    results.afterSend = { state: snap(), toasts: toasts.slice() };

    toasts.length = 0;
    startEditMsg(0);
    results.afterEdit = { state: snap(), toasts: toasts.slice() };

    toasts.length = 0;
    regenerateMsg(0);
    results.afterRegen = { state: snap(), toasts: toasts.slice() };

    process.stdout.write(JSON.stringify(results));
})();
"""


@pytest.fixture(scope="module")
def rendered_compressing_guards(tmp_path_factory):
    node = shutil.which("node")
    if node is None:
        pytest.skip("本机没有 node，跳过前端渲染测试（CI 的 ubuntu runner 自带 node）")
    source = INDEX.read_text(encoding="utf-8")
    functions = "\n\n".join([
        _extract_function(source, "pendingOf"),
        _extract_function(source, "sendMsg"),
        _extract_function(source, "startEditMsg"),
        _extract_function(source, "regenerateMsg"),
    ])
    script = tmp_path_factory.mktemp("render-compressing-guards") / "harness.js"
    script.write_text(COMPRESSING_GUARD_HARNESS.replace("__FUNCTIONS__", functions),
                      encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


EXPECTED_COMPRESSING_STATE = {
    "isStreaming": False,
    "editIndex": None,
    "editImages": 0,
    "messages": 2,
    "pendingCount": 1,
    "pendingUrl": "blob:pending",
    "box": "有字",
    "revoked": [],
}


def test_compressing_blocks_send_edit_and_regenerate(rendered_compressing_guards):
    """S.compressing 为真时三个入口都必须早退：不改状态、不丢 pending、不回收 blob，且 toast 可见。"""
    for key in ("afterSend", "afterEdit", "afterRegen"):
        r = rendered_compressing_guards[key]
        assert r["state"] == EXPECTED_COMPRESSING_STATE, f"{key}: 压缩中状态不许被改动"
        assert any("图片处理中" in t for t in r["toasts"]), f"{key}: 要 toast 提醒图片处理中"


# ── R4：发送意图统一入口 vs 快捷提问 / 编辑重发 / 重新生成 ──

DISPATCH_HARNESS = r"""
const results = {};
const calls = [];
let resized = 0;
let S;
const els = { msgInput: { value: '原草稿', style: {} } };
function $(id) { return els[id]; }
function autoResize() { resized++; }
function submitPendingImages() { calls.push(['submit']); }
function submitReuseImages(ui, text, imgs) { calls.push(['reuse', ui, text, imgs]); }
function sendMsg(opts) { calls.push(['send', opts ? opts.text : null]); }

__FUNCTIONS__

function reset() {
    calls.length = 0;
    resized = 0;
    els.msgInput.value = '原草稿';
    S = {
        activeCid: 'c1', isStreaming: false, compressing: null,
        pending: { c1: { images: [{ blob: 'B', objectUrl: 'blob:p' }], draft: '' } },
        editIndex: null, editImages: [],
    };
}

reset();
dispatchSend({ text: '快捷问题' });
results.withPending = { calls: calls.slice(), box: els.msgInput.value, resized: resized };

reset();
dispatchSend();
results.withPendingNoText = { calls: calls.slice(), box: els.msgInput.value, resized: resized };

reset();
delete S.pending.c1;
dispatchSend({ text: '快捷问题' });
results.withoutPending = { calls: calls.slice(), box: els.msgInput.value, resized: resized };

reset();
delete S.pending.c1;
S.editIndex = 0;
S.editImages = [{ stored: 'a.png', mime: 'image/png' }];
dispatchSend();
results.editReuse = { calls: calls.slice(), box: els.msgInput.value, resized: resized };

reset();
S.compressing = { cid: 'c1' };
dispatchSend({ text: '快捷问题' });
results.whileCompressing = { calls: calls.slice(), box: els.msgInput.value, resized: resized };

reset();
S.isStreaming = true;
dispatchSend({ text: '快捷问题' });
results.whileStreaming = { calls: calls.slice(), box: els.msgInput.value, resized: resized };

process.stdout.write(JSON.stringify(results));
"""


@pytest.fixture(scope="module")
def rendered_dispatch(tmp_path_factory):
    node = shutil.which("node")
    if node is None:
        pytest.skip("本机没有 node，跳过前端渲染测试（CI 的 ubuntu runner 自带 node）")
    source = INDEX.read_text(encoding="utf-8")
    functions = "\n\n".join([
        _extract_function(source, "pendingOf"),
        _extract_function(source, "pendingImageCount"),
        _extract_function(source, "dispatchSend"),
    ])
    script = tmp_path_factory.mktemp("render-dispatch") / "harness.js"
    script.write_text(DISPATCH_HARNESS.replace("__FUNCTIONS__", functions), encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


def test_dispatch_send_routes_pending_image(rendered_dispatch):
    """有待定图时快捷提问必须带图提交，并把快捷问题填进输入框（不能绕过 pending 发纯文字）。"""
    r = rendered_dispatch["withPending"]
    assert r["calls"] == [["submit"]], "有待定图必须走 submitPendingImages"
    assert r["box"] == "快捷问题", "输入框要先设为快捷问题（submitPendingImages 读它）"
    assert r["resized"] == 1, "改输入框后要 autoResize"
    r2 = rendered_dispatch["withPendingNoText"]
    assert r2["calls"] == [["submit"]]
    assert r2["box"] == "原草稿", "不传 text 时不许动输入框"


def test_dispatch_send_without_pending_keeps_text_behavior(rendered_dispatch):
    """无 pending 时行为与原先 `sendMsg({text:q})` 一致。"""
    r = rendered_dispatch["withoutPending"]
    assert r["calls"] == [["send", "快捷问题"]]
    assert r["box"] == "原草稿"
    assert r["resized"] == 0
    assert rendered_dispatch["whileCompressing"]["calls"] == [], "压缩中快捷提问必须被挡住"
    assert rendered_dispatch["whileStreaming"]["calls"] == [], "流式中快捷提问必须被挡住"


def test_dispatch_send_routes_edit_mode_images_to_reuse(rendered_dispatch):
    """编辑历史提问且带原图时，即使输入框文字为空也要走 submitReuseImages。"""
    r = rendered_dispatch["editReuse"]
    assert r["calls"] == [["reuse", 0, "原草稿", [{"stored": "a.png", "mime": "image/png"}]]]
    assert r["box"] == "原草稿"
    assert r["resized"] == 0


def test_dispatch_send_blocked_while_compressing(rendered_dispatch):
    r = rendered_dispatch["whileCompressing"]
    assert r["calls"] == [], "压缩中 dispatchSend 必须直接早退"
    assert r["box"] == "原草稿"
    assert r["resized"] == 0


REGENERATE_HARNESS = r"""
const results = {};
const revoked = [];
const URL = { revokeObjectURL(u) { revoked.push(u); } };
const calls = [];
const els = { msgInput: { value: '用户草稿' } };
function $(id) { return els[id]; }
function toast(m) { calls.push('toast:' + m); }
function hidePendingBar() { calls.push('hide'); }
function updateSend() { calls.push('updateSend'); }
let reuseArgs = null;
function submitReuseImages(ui, text, imgs) { calls.push('reuse'); reuseArgs = [ui, text, imgs]; }
let sendOpts = null;
function sendMsg(opts) { calls.push('send'); sendOpts = opts; }
const S = {
    activeCid: 'c1', isStreaming: false, compressing: null,
    pending: { c1: { images: [{ blob: 'B', objectUrl: 'blob:pending' }], draft: '' } },
    convs: { c1: { files: ['a.pdf'], messages: [
        { role: 'user', content: '原提问', images: [{ stored: 'a.png', mime: 'image/png' }] },
        { role: 'assistant', content: '原回答' },
        { role: 'user', content: '老提问', image: { stored: 'old.png', mime: 'image/png' } },
        { role: 'assistant', content: '老回答' },
        { role: 'user', content: '纯文字提问' },
        { role: 'assistant', content: '纯文字回答' },
    ] } },
};

__FUNCTIONS__

// ① 有 pending 时重新生成带图消息：丢 pending、回收 blob、toast、框内草稿不动、走 reuse
regenerateMsg(0);
results.withPending = {
    pendingGone: pendingOf('c1') === null,
    revoked: revoked.slice(),
    box: els.msgInput.value,
    calls: calls.slice(),
    reuseArgs: reuseArgs,
};

// ② 旧 image 单字段消息：同样走 reuse，且无 pending 时不回收也不出放弃 toast
delete S.pending.c1;
revoked.length = 0;
calls.length = 0;
reuseArgs = null;
regenerateMsg(2);
results.legacy = {
    revoked: revoked.slice(),
    calls: calls.slice(),
    reuseArgs: reuseArgs,
    box: els.msgInput.value,
};

// ③ 纯文字消息：走 sendMsg，只带 {text, truncateTo}
calls.length = 0;
sendOpts = null;
regenerateMsg(4);
results.textOnly = {
    revoked: revoked.slice(),
    calls: calls.slice(),
    sendOpts: sendOpts,
    box: els.msgInput.value,
};

// ④ 多图消息：重新生成把全部图片交给 reuse
delete S.pending.c1;
calls.length = 0; reuseArgs = null; revoked.length = 0;
S.convs.c1.messages.push({ role: 'user', content: '两图提问', images: [
    { stored: 'a.png', mime: 'image/png' }, { stored: 'b.jpg', mime: 'image/jpeg' } ] });
regenerateMsg(6);
results.multi = { reuseArgs: reuseArgs, calls: calls.slice() };

process.stdout.write(JSON.stringify(results));
"""


@pytest.fixture(scope="module")
def rendered_regenerate(tmp_path_factory):
    node = shutil.which("node")
    if node is None:
        pytest.skip("本机没有 node，跳过前端渲染测试（CI 的 ubuntu runner 自带 node）")
    source = INDEX.read_text(encoding="utf-8")
    functions = "\n\n".join([
        _extract_function(source, "pendingOf"),
        _extract_function(source, "discardPending"),
        _extract_function(source, "messageImages"),
        _extract_function(source, "regenerateMsg"),
    ])
    script = tmp_path_factory.mktemp("render-regenerate") / "harness.js"
    script.write_text(REGENERATE_HARNESS.replace("__FUNCTIONS__", functions), encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


def test_regenerate_discards_pending_without_clearing_user_draft(rendered_regenerate):
    """有 pending 时「重新生成」必须丢弃待定图（回收 blob + 收条 + toast），但不许清用户草稿。"""
    r = rendered_regenerate["withPending"]
    assert r["pendingGone"] is True, "pending 必须被丢弃"
    assert r["revoked"] == ["blob:pending"], "丢弃时必须回收 objectUrl"
    assert "hide" in r["calls"], "待定条要收起"
    assert "updateSend" in r["calls"]
    assert any(c == "toast:已放弃待提交的图片" for c in r["calls"]), "要与 startEditMsg 同口径出声"
    assert r["box"] == "用户草稿", "重新生成不许清空用户正在打的草稿"


def test_regenerate_routes_image_message_to_reuse(rendered_regenerate):
    """带图（新数组或旧单字段）的历史提问，重新生成必须走 submitReuseImages 带回原图。"""
    r = rendered_regenerate["withPending"]
    assert r["reuseArgs"] == [0, "原提问", [{"stored": "a.png", "mime": "image/png"}]]
    legacy = rendered_regenerate["legacy"]
    assert legacy["reuseArgs"] == [2, "老提问", [{"stored": "old.png", "mime": "image/png"}]]
    assert legacy["revoked"] == [], "无 pending 时不回收任何 blob"
    assert not any("放弃" in c for c in legacy["calls"]), "无 pending 时不该出放弃 toast"
    assert legacy["box"] == "用户草稿"


def test_regenerate_routes_multi_image_message_to_reuse(rendered_regenerate):
    r = rendered_regenerate["multi"]
    assert r["reuseArgs"] == [6, "两图提问", [
        {"stored": "a.png", "mime": "image/png"},
        {"stored": "b.jpg", "mime": "image/jpeg"},
    ]]
    assert "reuse" in r["calls"]


def test_regenerate_routes_text_message_to_send_without_image(rendered_regenerate):
    """纯文字消息仍走 sendMsg，opts 只有 {text, truncateTo}，绝不夹带待定图。"""
    r = rendered_regenerate["textOnly"]
    assert r["calls"] == ["send"]
    assert r["sendOpts"] == {"text": "纯文字提问", "truncateTo": 4}
    assert "image" not in r["sendOpts"]
    assert r["revoked"] == [], "无 pending 时无 revoke"
    assert not any("放弃" in c for c in r["calls"]), "无 pending 时不该出放弃 toast"


# ── 编辑重发复用已落盘图片：reuse_images + truncate_to ──
# 抽真 `startEditMsg` / `cancelEditMsg` / `submitReuseImages`：编辑历史图片提问时
# 不再带文件重传，而是把 {stored,mime} 通过 reuse_images 交给后端，并带 truncate_to。

REUSE_SUBMIT_HARNESS = r"""
const results = {};
const appends = [];
const API = '';
class FormData {
    append(k, v, name) {
        if (name === undefined) appends.push([k, v]);
        else appends.push([k, v, name]);
    }
}
let nextFetch = null;
let fetchUrl = '';
function fetch(url, opts) { fetchUrl = url; return nextFetch(url, opts); }

let toasts = [], renders = 0, removedAib = 0;
let S, els, aib, aibRow, chatInner;
let atFetch = null;

function makeClassList(initial) {
    const set = new Set(initial || []);
    return { add(c) { set.add(c); }, remove(c) { set.delete(c); },
             toggle(c, force) { if (force === undefined ? !set.has(c) : force) set.add(c); else set.delete(c); },
             contains(c) { return set.has(c); } };
}
function $(id) { return els[id]; }
function toast(m, kind) { toasts.push(m); }
function setSending() {}
function updateSend() {}
function autoResize() {}
function sendMsg(opts) { results.sendMsgCalled = opts; }
function showCoverageTag() {}
function showRefusedTag() {}
function scrollDown() {}
function toMd(s) { return s; }
function enhanceCodeBlocks() {}
function esc(s) { return String(s); }
function renderChat() {
    renders++;
    // 真 DOM 的 renderChat 第一行就是 el.innerHTML = ''：重绘会清空所有流式节点。
    chatInner.children = [];
    const c = S.convs[S.activeCid];
    const msgs = c ? (c.messages || []) : [];
    msgs.forEach(m => {
        chatInner.children.push({
            className: 'msg ' + (m.role === 'user' ? 'user' : 'assistant'),
            children: [{ className: 'bub', innerHTML: String(m.content || '') }],
        });
    });
}
function appendStreamMsg() {
    aibRow = { className: 'msg assistant', children: [{ className: 'avt' }] };
    aib = {
        className: 'bub',
        innerHTML: '',
        remove() {
            removedAib++;
            aibRow.children = aibRow.children.filter(c => c !== aib);
        },
        querySelector() { return null; },
        appendChild() {},
    };
    aibRow.children.push(aib);
    chatInner.children.push(aibRow);
    return aib;
}
function emptyAssistantRows() {
    return chatInner.children.filter(row => String(row.className).includes('assistant')
        && !row.children.some(ch => ch.className === 'bub')).length;
}
function userRowCount() {
    return chatInner.children.filter(row => String(row.className).includes('user')).length;
}
function visibleHtml() {
    return chatInner.children
        .map(row => row.children.map(ch => ch.innerHTML || '').join(' '))
        .join(' | ');
}

__FUNCTIONS__

function reset() {
    appends.length = 0;
    toasts = [];
    renders = 0;
    removedAib = 0;
    aib = null; aibRow = null;
    chatInner = { children: [] };
    fetchUrl = '';
    atFetch = null;
    results.sendMsgCalled = null;
    S = {
        sid: 'sid1', activeCid: 'c1', isStreaming: false, compressing: null,
        editIndex: null, editImages: [], pending: {},
        convs: { c1: { files: ['a.pdf'], messages: [
            { role: 'user', content: '原提问', images: [{ stored: 'a.png', mime: 'image/png' }] },
            { role: 'assistant', content: '原回答' },
        ] } },
    };
    els = {
        msgInput: { value: '', style: {}, focus() {} },
        editBar: { classList: makeClassList(['hidden']) },
        imageBar: { classList: makeClassList(['hidden']) },
    };
}
function stream(lines) {
    let i = 0;
    return { ok: true, body: { getReader() { return { read() {
        if (i >= lines.length) return Promise.resolve({ done: true });
        return Promise.resolve({ done: false, value: new TextEncoder().encode(lines[i++]) });
    } }; } } };
}
function streamThenBreak(lines, msg) {
    let i = 0;
    return { ok: true, body: { getReader() { return { read() {
        if (i < lines.length) {
            return Promise.resolve({ done: false, value: new TextEncoder().encode(lines[i++]) });
        }
        return Promise.reject(new Error(msg));
    } }; } } };
}

(async () => {
    // ① startEditMsg 记录新/旧图片；cancelEditMsg(false) 即使 editIndex===null 也清 editImages
    reset();
    S.convs.c1.messages.push({ role: 'user', content: '老提问',
                               image: { stored: 'old.png', mime: 'image/png' } });
    startEditMsg(0);
    results.editNew = {
        editIndex: S.editIndex,
        editImages: S.editImages,
        box: els.msgInput.value,
        editBarHidden: els.editBar.classList.contains('hidden'),
    };
    startEditMsg(2);
    results.editLegacy = {
        editIndex: S.editIndex,
        editImages: S.editImages,
        box: els.msgInput.value,
    };
    cancelEditMsg(false);
    results.cancel = {
        editIndex: S.editIndex,
        editImages: S.editImages,
        editBarHidden: els.editBar.classList.contains('hidden'),
        box: els.msgInput.value,
    };
    S.editImages = [{ stored: 'ghost.png', mime: 'image/png' }];
    S.editIndex = null;
    cancelEditMsg(false);
    results.cancelWhenIdle = { editImages: S.editImages };

    // ② submitReuseImages：reuse_images + truncate_to + 无文件字段
    reset();
    let captured = null;
    nextFetch = () => {
        captured = {
            appends: appends.map(a => a.slice()),
            url: fetchUrl,
            messages: S.convs.c1.messages.map(m => ({ content: m.content, images: m.images })),
            isStreaming: S.isStreaming,
        };
        return Promise.resolve(stream([
            'data: ' + JSON.stringify({ type: 'token', content: '答案' }) + '\n',
        ]));
    };
    await submitReuseImages(0, '改过的要求', [{ stored: 'a.png', mime: 'image/png' }]);
    results.reuseSubmit = {
        atFetch: captured,
        appends: appends.slice(),
        url: fetchUrl,
        messages: S.convs.c1.messages.map(m => ({ role: m.role, content: m.content,
                                                   images: m.images })),
        toasts: toasts.slice(),
        isStreaming: S.isStreaming,
        renders: renders,
        visibleHtml: visibleHtml(),
        emptyAssistantRows: emptyAssistantRows(),
    };

    // ③ 400 失败：消息恢复成原快照（2 条）、AI 气泡移除、toast 错误
    reset();
    nextFetch = () => Promise.resolve({
        ok: false,
        json: () => Promise.resolve({ error: '未找到相关内容' }),
    });
    await submitReuseImages(0, '改过的要求', [{ stored: 'a.png', mime: 'image/png' }]);
    results.httpError = {
        messages: S.convs.c1.messages.map(m => ({ role: m.role, content: m.content })),
        toasts: toasts.slice(),
        removedAib: removedAib,
        isStreaming: S.isStreaming,
        renders: renders,
        emptyAssistantRows: emptyAssistantRows(),
        userRows: userRowCount(),
        visibleHtml: visibleHtml(),
    };

    // ④ 成功流：最终 2 条消息，user images 为 stored 形态、assistant content 正确
    reset();
    nextFetch = () => Promise.resolve(stream([
        'data: ' + JSON.stringify({ type: 'token', content: '答案' }) + '\n',
    ]));
    await submitReuseImages(0, '改过的要求', [{ stored: 'a.png', mime: 'image/png' }]);
    results.success = {
        messages: S.convs.c1.messages.map(m => ({ role: m.role, content: m.content,
                                                   images: m.images })),
        toasts: toasts.slice(),
        isStreaming: S.isStreaming,
        renders: renders,
        emptyAssistantRows: emptyAssistantRows(),
        visibleHtml: visibleHtml(),
    };

    // ⑤ 已 committed 后流异常：错误必须留在最终可见 DOM，不许被末尾 renderChat 抹掉
    reset();
    nextFetch = () => Promise.resolve({
        ok: true,
        body: { getReader() { return { read() {
            return Promise.reject(new Error('stream broke'));
        } }; } },
    });
    await submitReuseImages(0, '改过的要求', [{ stored: 'a.png', mime: 'image/png' }]);
    results.streamError = {
        messages: S.convs.c1.messages.map(m => ({ role: m.role, content: m.content })),
        toasts: toasts.slice(),
        removedAib: removedAib,
        isStreaming: S.isStreaming,
        renders: renders,
        emptyAssistantRows: emptyAssistantRows(),
        userRows: userRowCount(),
        visibleHtml: visibleHtml(),
    };

    // ⑤-b 先收到一个 token 再断流：半截回答不进 c.messages，主动重绘后也不出现
    reset();
    nextFetch = () => Promise.resolve(streamThenBreak(
        ['data: ' + JSON.stringify({ type: 'token', content: '半截回答' }) + '\n'],
        'stream broke mid-way'));
    await submitReuseImages(0, '改过的要求', [{ stored: 'a.png', mime: 'image/png' }]);
    const partialBefore = {
        messages: S.convs.c1.messages.map(m => ({ role: m.role, content: m.content })),
        toasts: toasts.slice(),
        isStreaming: S.isStreaming,
        renders: renders,
        visibleHtml: visibleHtml(),
    };
    renderChat();
    results.partialStreamError = {
        before: partialBefore,
        afterRerender: {
            messages: S.convs.c1.messages.map(m => ({ role: m.role, content: m.content })),
            visibleHtml: visibleHtml(),
            renders: renders,
        },
    };

    // ⑥ 没有图片时回落 sendMsg
    reset();
    await submitReuseImages(0, '改过的要求', []);
    results.fallback = { sendMsgCalled: results.sendMsgCalled };

    // ⑦ 多图编辑复用：两张图都进 reuse_images，乐观消息也带两张
    reset();
    let multiCaptured = null;
    nextFetch = () => {
        multiCaptured = {
            reuse: JSON.parse((appends.find(a => a[0] === 'reuse_images') || [null, '[]'])[1]),
            userImages: (S.convs.c1.messages[S.convs.c1.messages.length - 1] || {}).images,
        };
        return Promise.resolve(stream([]));
    };
    const twoImgs = [{ stored: 'a.png', mime: 'image/png' }, { stored: 'b.jpg', mime: 'image/jpeg' }];
    S.convs.c1.messages[0].images = twoImgs;
    S.convs.c1.messages[0].content = '两图提问';
    startEditMsg(0);
    const editTwo = S.editImages.slice();
    await submitReuseImages(0, '两图提问', editTwo);
    results.multiReuse = { editImages: editTwo, capture: multiCaptured };

    process.stdout.write(JSON.stringify(results));
})();
"""


@pytest.fixture(scope="module")
def rendered_reuse_submit(tmp_path_factory):
    node = shutil.which("node")
    if node is None:
        pytest.skip("本机没有 node，跳过前端渲染测试（CI 的 ubuntu runner 自带 node）")
    source = INDEX.read_text(encoding="utf-8")
    functions = "\n\n".join([
        _extract_function(source, "pendingOf"),
        _extract_function(source, "discardPending"),
        _extract_function(source, "hidePendingBar"),
        _extract_function(source, "messageImages"),
        _extract_function(source, "startEditMsg"),
        _extract_function(source, "cancelEditMsg"),
        _extract_function(source, "submitReuseImages"),
    ])
    script = tmp_path_factory.mktemp("render-reuse-submit") / "harness.js"
    script.write_text(REUSE_SUBMIT_HARNESS.replace("__FUNCTIONS__", functions),
                      encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


def test_start_edit_sets_edit_images_for_new_and_legacy_messages(rendered_reuse_submit):
    """编辑历史图片提问：新 images 数组与旧 image 单字段都要记进 S.editImages。"""
    new = rendered_reuse_submit["editNew"]
    assert new["editIndex"] == 0
    assert new["editImages"] == [{"stored": "a.png", "mime": "image/png"}]
    assert new["box"] == "原提问"
    assert new["editBarHidden"] is False, "进入编辑态要显示编辑条"

    legacy = rendered_reuse_submit["editLegacy"]
    assert legacy["editIndex"] == 2
    assert legacy["editImages"] == [{"stored": "old.png", "mime": "image/png"}], \
        "旧 image 单字段消息也要能编辑重发原图"

    cancel = rendered_reuse_submit["cancel"]
    assert cancel["editIndex"] is None
    assert cancel["editImages"] == []
    assert cancel["editBarHidden"] is True
    assert cancel["box"] == ""

    assert rendered_reuse_submit["cancelWhenIdle"]["editImages"] == [], \
        "即使 editIndex===null，cancelEditMsg 也必须把 S.editImages 清空"


def test_submit_reuse_posts_reuse_images_and_truncate_to_without_files(rendered_reuse_submit):
    """编辑重发走 reuse_images + truncate_to，绝不重新上传文件。"""
    r = rendered_reuse_submit["reuseSubmit"]
    appends = r["appends"]
    reuse = [a for a in appends if a[0] == "reuse_images"]
    assert len(reuse) == 1, "必须带一份 reuse_images"
    payload = json.loads(reuse[0][1])
    assert payload == [{"stored": "a.png", "mime": "image/png"}], "reuse 里要含原图 stored 名"
    assert ["truncate_to", "0"] in appends, "必须把编辑下标作为 truncate_to 发给服务端"
    assert ["text", "改过的要求"] in appends
    assert ["session_id", "sid1"] in appends
    assert ["conv_id", "c1"] in appends
    assert not any(a[0] == "images" for a in appends), "编辑重发不许再传文件字段"
    assert r["url"] == "/api/ask/image", "编辑复用打多图提问端点"
    assert r["atFetch"]["messages"] == [
        {"content": "改过的要求", "images": [{"stored": "a.png", "mime": "image/png"}]}
    ], "乐观插入的用户消息要带 stored 形态图片"
    assert r["atFetch"]["isStreaming"] is True


def test_submit_reuse_http_error_restores_message_snapshot(rendered_reuse_submit):
    r = rendered_reuse_submit["httpError"]
    assert r["messages"] == [
        {"role": "user", "content": "原提问"},
        {"role": "assistant", "content": "原回答"},
    ], "400 后会话必须恢复成原快照 2 条"
    assert r["removedAib"] == 1, "AI 占位气泡要摘掉"
    assert r["renders"] >= 1, "状态恢复完必须重绘"
    assert r["emptyAssistantRows"] == 0, "不许留下只剩 AI 头像的空行"
    assert r["userRows"] == 1, "最终 DOM 只应有快照里那一条用户消息"
    assert "原提问" in r["visibleHtml"] and "原回答" in r["visibleHtml"], \
        "最终可见 DOM 必须是恢复后的快照"
    assert "改过的要求" not in r["visibleHtml"], "乐观插入的用户消息必须从最终 DOM 消失"
    assert r["toasts"] == ["未找到相关内容"]
    assert r["isStreaming"] is False


def test_submit_reuse_stream_error_keeps_the_error_visible(rendered_reuse_submit):
    """submitReuseImages 已 committed 后流异常：错误必须留在最终可见 DOM。"""
    r = rendered_reuse_submit["streamError"]
    assert r["messages"] == [{"role": "user", "content": "改过的要求"}], \
        "已发出的用户消息留在会话里，错误不写入 c.messages"
    assert "stream broke" in r["visibleHtml"], \
        "错误必须留在最终可见 DOM 里（不许被末尾 renderChat 抹掉）"
    assert r["renders"] == 1, \
        "流异常后不许再无条件 renderChat（只应有提交开头那 1 次乐观渲染）"
    assert r["emptyAssistantRows"] == 0
    assert r["userRows"] == 1
    assert r["toasts"] == []
    assert r["isStreaming"] is False


def test_submit_reuse_partial_stream_error_never_persists_half_answer(rendered_reuse_submit):
    """submitReuseImages 先收 token 再断流：半截回答不进 c.messages，重绘也不出现。

    变异确认：把末尾 `if (full.trim() && !streamError)` 改回 `if (full.trim())`，
    本用例必须变红。
    """
    r = rendered_reuse_submit["partialStreamError"]
    before = r["before"]
    assert before["messages"] == [{"role": "user", "content": "改过的要求"}], \
        "已发出的用户消息保留，半截 assistant 绝不落状态"
    assert "stream broke mid-way" in before["visibleHtml"], "当前可见 DOM 仍要显示错误"
    assert "半截回答" not in before["visibleHtml"], "错误气泡必须替换掉流式中的半截回答"
    assert before["renders"] == 1, \
        "流异常后不重绘（只应有提交开头那 1 次乐观渲染）"
    assert before["isStreaming"] is False
    after = r["afterRerender"]
    assert after["messages"] == [{"role": "user", "content": "改过的要求"}]
    assert "半截回答" not in after["visibleHtml"], \
        "下一次重绘必须与状态一致：不许突然显示半截回答"
    assert "改过的要求" in after["visibleHtml"]
    assert after["renders"] == 2, "主动重绘只多出这一次"


def test_submit_reuse_success_persists_assistant_and_user_images(rendered_reuse_submit):
    r = rendered_reuse_submit["success"]
    assert r["messages"] == [
        {"role": "user", "content": "改过的要求",
         "images": [{"stored": "a.png", "mime": "image/png"}]},
        {"role": "assistant", "content": "答案"},
    ]
    assert r["isStreaming"] is False
    assert r["emptyAssistantRows"] == 0
    assert "答案" in r["visibleHtml"]
    fallback = rendered_reuse_submit["fallback"]
    assert fallback["sendMsgCalled"] == {"text": "改过的要求", "truncateTo": 0}, \
        "没有图时 submitReuseImages 要回落 sendMsg"


def test_edit_two_image_message_reuses_both(rendered_reuse_submit):
    r = rendered_reuse_submit["multiReuse"]
    two = [{"stored": "a.png", "mime": "image/png"}, {"stored": "b.jpg", "mime": "image/jpeg"}]
    assert r["editImages"] == two
    assert r["capture"]["reuse"] == two, "reuse_images 必须带全部两张图"
    assert r["capture"]["userImages"] == two, "乐观消息也必须带全部两张图"
