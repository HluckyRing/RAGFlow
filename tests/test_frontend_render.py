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


# ── 图片气泡：取图 URL / blob 优先级 / 空载荷（2026-11-30 最终审查 I3）──
#
# 这一波之前，图片链路只有 `tests/test_frontend.py` 里的子串存在性断言（`assert "1600" in src`
# 那一类）。它们挡不住「把 convId 传成 S.activeCid」「少转义一个参数」「{localUrl} 优先级写反」
# 「{} 仍画出空 <img src="">」—— 而 I1 那个真 bug 正是第一种形状。
# 这里按同一个 harness 的真渲染路子，把 `buildMessageImage` 与 `imageUrl` 真跑一遍。

IMAGE_HARNESS = r"""
const results = {};
// 极简 DOM 替身：只实现这两个函数用到的东西。
// textContent 赋值会清空子节点 —— 真 DOM 就是这样，替身不模拟的话
// 「对着整条气泡写 textContent」这种 bug 会被替身悄悄吃掉。
function createElement(tag) {
    const el = {
        tag: tag,
        className: '',
        children: [],
        parentNode: null,
        _text: '',
        get textContent() { return this._text; },
        set textContent(value) { this._text = String(value); this.children.length = 0; },
        appendChild(child) { child.parentNode = this; this.children.push(child); return child; },
        remove() {
            const p = this.parentNode;
            if (!p) return;
            const i = p.children.indexOf(this);
            if (i >= 0) p.children.splice(i, 1);
            this.parentNode = null;
        },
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
const API = '';                     // index.html 里就是空串（同源）
const S = { sid: 'sid-3f/9' };      // session_id 也必须转义后才拼进 URL

__FUNCTIONS__

function shot(img, convId) {
    const a = buildMessageImage(img, convId);
    if (!a) return null;
    const im = a.children[0];
    return { href: a.href, target: a.target, rel: a.rel, className: a.className,
             childCount: a.children.length,
             src: im && im.src, alt: im && im.alt, loading: im && im.loading };
}
// 「是不是 null」当场折成布尔：直接把节点对象丢进 JSON.stringify 会因为 parentNode
// 反向引用报 circular，那会让整个 fixture 报 ERROR 而不是一条干净的 FAILED。
function isNull(img, convId) { return buildMessageImage(img, convId) === null; }
process.stdout.write(JSON.stringify({
    stored: shot({ stored: 'a b.png' }, 'c/1'),
    blob: shot({ localUrl: 'blob:x' }, 'c'),
    blobWins: shot({ stored: 'deadbeef.png', localUrl: 'blob:x' }, 'c'),
    emptyIsNull: isNull({}, 'c'),
    emptyStoredIsNull: isNull({ stored: '' }, 'c'),
    numericStoredIsNull: isNull({ stored: 123 }, 'c'),
    undefinedImageIsNull: isNull(undefined, 'c'),
}));
"""


@pytest.fixture(scope="module")
def rendered_image(tmp_path_factory):
    node = shutil.which("node")
    if node is None:
        pytest.skip("本机没有 node，跳过前端渲染测试（CI 的 ubuntu runner 自带 node）")
    source = INDEX.read_text(encoding="utf-8")
    functions = "\n\n".join([_extract_function(source, "imageUrl"),
                             _extract_function(source, "buildMessageImage")])
    script = tmp_path_factory.mktemp("render-img") / "harness.js"
    script.write_text(IMAGE_HARNESS.replace("__FUNCTIONS__", functions), encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


def test_message_image_links_to_the_escaped_image_endpoint(rendered_image):
    """href 要打取图端点，且 stored / conv_id / session_id 三段都必须转义。

    这三段全是用户可控或含特殊字符的数据：`a b.png` 不转义就是坏 URL，
    `c/1` 不转义会被当成两个路径段（取图直接 404），session_id 不转义则是越权面。
    """
    shot = rendered_image["stored"]
    assert shot is not None, "合法载荷必须渲染出 <a>"
    href = shot["href"]
    assert "/images/" in href, "缩略图要走取图端点"
    assert "a%20b.png" in href, "stored 必须 encodeURIComponent（空格 → %20）"
    assert "c%2F1" in href, "conv_id 必须 encodeURIComponent（斜杠 → %2F）"
    assert "session_id=" in href and "sid-3f%2F9" in href, "session_id 必须转义后带上"
    # 图本身与链接同一个地址，且只有一个子节点（不许套出两层 <img>）
    assert shot["src"] == href, "<img> 与 <a> 必须指向同一个地址"
    assert shot["childCount"] == 1
    assert shot["target"] == "_blank" and shot["rel"] == "noopener"
    assert shot["alt"] == "提问截图" and shot["loading"] == "lazy"


def test_message_image_prefers_the_local_blob_url(rendered_image):
    """刚选的那张图用本地 blob URL：既快又不该去打取图端点。

    优先级写反（先看 stored）的后果是：服务端还没回话时就去请求一个
    `stored` 还不存在的地址 —— 裂图，而且白打一个必 404 的请求。
    """
    shot = rendered_image["blob"]
    assert shot is not None
    assert shot["href"] == "blob:x" and shot["src"] == "blob:x", "有 localUrl 就该用它"
    assert "/images/" not in shot["href"], "本地图不该去打取图端点"
    # 两个字段同时存在时（服务端已经回话但我们还在等下一帧）也必须先认 blob：
    # 优先级写反就是拿一个刚被 revoke 的临时图去请求端点，或者反过来白打 404。
    mixed = rendered_image["blobWins"]
    assert mixed is not None and mixed["href"] == "blob:x", "localUrl 优先于 stored"
    assert "/images/" not in mixed["href"], "有本地图时不许打取图端点"


def test_message_image_returns_null_for_payloads_without_a_usable_source(rendered_image):
    """`{}` / `{stored:''}` / `{stored:123}` / `undefined` 一律返回 null。

    没有这一条，`renderChat` 会 append 一个 `<img src="">` —— 浏览器把它当成
    「当前页面地址」再请求一次，既浪费又会在老数据上画出一个坏图占位。
    """
    assert rendered_image["emptyIsNull"] is True
    assert rendered_image["emptyStoredIsNull"] is True, "stored 是空串等于没有地址"
    assert rendered_image["numericStoredIsNull"] is True, "stored 不是字符串不许拼进 URL"
    assert rendered_image["undefinedImageIsNull"] is True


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
const els = {
    sendBtn: { disabled: false, textContent: '↑', title: '发送',
               classList: makeClassList([]) },
    msgInput: { value: '' },
    imageBar: { classList: makeClassList(['hidden']) },
    imageBarThumb: { src: '' },
    imageBarText: { textContent: '' },
    discardImageBtn: { disabled: false },
};
function $(id) { return els[id]; }
function autoResize() {}

const sent = [];
function sendMsg() { sent.push('text'); }
function submitWithImage() { sent.push('image'); }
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

// 空闲 + 有字 + 有待提交图 → Enter 走带图那条（submitWithImage 已在任务 4 接上派发）。
// **必须重新播种 c1**：上面 discardPending('c1') 已经把它丢掉了，
// 不播种的话这一步测的是一个没有 pending 的对话。
S.reading = null;
S.pending.c1 = { blob: 'B', text: 'x', objectUrl: 'blob:again' };
updateSend();
results.idleEnabled = els.sendBtn.disabled === false;
sent.length = 0;
handleKey({ key: 'Enter', shiftKey: false, preventDefault() {} });
results.enterWithPending = sent.slice();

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
revoked.length = 0;
els.imageBar.classList.remove('hidden');
dropPendingImage();
results.dropRevoked = revoked.slice();
results.dropBox = els.msgInput.value;
results.dropGone = pendingOf('c1') === null;
results.dropHidden = els.imageBar.classList.contains('hidden');

// 没有待提交图时点 `×`：用户打的字一个字都不许动
els.msgInput.value = '随手打的字';
dropPendingImage();
results.dropWithoutPendingKeepsText = els.msgInput.value;

// 待定条本身的真实 DOM 行为（不 stub）：showPendingBar 要写缩略图 src 并移除 hidden，
// hidePendingBar / 无 pending 时 showPendingBar 要把 hidden 加回去。
S.pending.c1 = { blob: 'BAR', text: '带条', objectUrl: 'blob:bar' };
els.imageBar.classList.add('hidden');
els.imageBarThumb.src = '';
showPendingBar('c1');
results.barShown = !els.imageBar.classList.contains('hidden');
results.barThumbSrc = els.imageBarThumb.src;
results.barText = els.imageBarText.textContent;
results.barDiscardEnabled = els.discardImageBtn.disabled === false;
showPendingBar('nope');
results.barHiddenWhenNoPending = els.imageBar.classList.contains('hidden');
showPendingBar('c1');
hidePendingBar();
results.barHiddenAfterHide = els.imageBar.classList.contains('hidden');

// 识别条：可见、文案含「识别」、缩略图用本地预览、× 禁用；确认态恢复文案 / 缩略图 / 启用 ×
S.pending.c1 = { blob: 'BAR2', text: '识别条', objectUrl: 'blob:bar2' };
showReadingBar('c1', 'blob:preview');
results.readingBarVisible = !els.imageBar.classList.contains('hidden');
results.readingBarText = els.imageBarText.textContent;
results.readingBarThumb = els.imageBarThumb.src;
results.readingDiscardDisabled = els.discardImageBtn.disabled === true;
showPendingBar('c1');
results.confirmBarText = els.imageBarText.textContent;
results.confirmBarThumb = els.imageBarThumb.src;
results.confirmDiscardEnabled = els.discardImageBtn.disabled === false;

// 识别中 × 必须无效：不动 pending、不清输入框、不回收 blob、不收起识别条
S.reading = { cid: 'c1', previewUrl: 'blob:preview' };
els.msgInput.value = '识别中的字';
els.imageBar.classList.remove('hidden');
revoked.length = 0;
dropPendingImage();
results.dropDuringReadingKeptPending = pendingOf('c1') !== null;
results.dropDuringReadingKeptBox = els.msgInput.value;
results.dropDuringReadingRevoked = revoked.slice();
results.dropDuringReadingBarVisible = !els.imageBar.classList.contains('hidden');
S.reading = null;

// 别的对话在后台识别时，当前对话自己的 × 仍必须可用（只挡「当前对话正在识别」）
S.activeCid = 'c2';
S.pending.c2 = { blob: 'C2', text: 'c2 识别文字', objectUrl: 'blob:c2b' };
S.reading = { cid: 'c1', previewUrl: 'blob:preview' };
els.msgInput.value = 'c2 识别文字';
els.imageBar.classList.remove('hidden');
revoked.length = 0;
dropPendingImage();
results.dropOtherConvReadingRevoked = revoked.slice();
results.dropOtherConvReadingGone = pendingOf('c2') === null;
results.dropOtherConvReadingBox = els.msgInput.value;
results.dropOtherConvReadingBarHidden = els.imageBar.classList.contains('hidden');
S.reading = null;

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
        _extract_function(source, "showPendingBar"),
        _extract_function(source, "showReadingBar"),
        _extract_function(source, "hidePendingBar"),
        _extract_function(source, "dropPendingImage"),
        _extract_function(source, "dispatchSend"),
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


def test_enter_uses_the_pending_image_after_dispatch_is_wired(rendered_pending):
    """有待提交图时按 Enter 必须走带图提交那条，不再退化回纯文字发送。"""
    assert rendered_pending["idleEnabled"] is True
    assert rendered_pending["enterWithPending"] == ["image"]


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


def test_pending_bar_really_shows_the_thumbnail_and_toggles_hidden(rendered_pending):
    """`showPendingBar` / `hidePendingBar` 的真实 DOM 效果（以前两处 harness 都 stub 掉了）。

    变异确认：删掉 `im.src = rec.objectUrl` 或 `bar.classList.remove('hidden')` 中任一行，
    或删掉恢复文案 / 启用 ×，本用例必须变红。
    """
    assert rendered_pending["barShown"] is True, "有 pending 时必须移除 hidden"
    assert rendered_pending["barThumbSrc"] == "blob:bar", "缩略图必须指向待定 blob"
    assert rendered_pending["barText"] == "图片已识别，可修改文字后提交"
    assert rendered_pending["barDiscardEnabled"] is True, "确认态 × 必须可用"
    assert rendered_pending["barHiddenWhenNoPending"] is True, "没有 pending 时待定条必须收起"
    assert rendered_pending["barHiddenAfterHide"] is True, "hidePendingBar 必须加回 hidden"


def test_reading_bar_is_visible_with_preview_and_disabled_discard(rendered_pending):
    """识别中要**看得见**：待定条不含 hidden、文案含「识别」、缩略图是本地预览、× 不可用。

    变异确认：删掉 `showReadingBar` 里的 `bar.classList.remove('hidden')` /
    `im.src = previewUrl` / `discardImageBtn.disabled = true`，本用例必须变红。
    """
    assert rendered_pending["readingBarVisible"] is True, "识别条必须可见"
    assert "识别" in rendered_pending["readingBarText"], "识别中文案必须能看出在识别"
    assert rendered_pending["readingBarThumb"] == "blob:preview", "识别条用本地预览缩略图"
    assert rendered_pending["readingDiscardDisabled"] is True, "识别中 × 必须禁用"
    assert rendered_pending["confirmBarText"] == "图片已识别，可修改文字后提交"
    assert rendered_pending["confirmBarThumb"] == "blob:bar2", "确认态恢复待定 blob 缩略图"
    assert rendered_pending["confirmDiscardEnabled"] is True, "确认态必须启用 ×"


def test_discard_is_ignored_while_reading(rendered_pending):
    """识别中就算误触 × 也不许丢 pending / 清框 / 回收 blob；`dropPendingImage` 直接 return。"""
    assert rendered_pending["dropDuringReadingKeptPending"] is True
    assert rendered_pending["dropDuringReadingKeptBox"] == "识别中的字"
    assert rendered_pending["dropDuringReadingRevoked"] == []
    assert rendered_pending["dropDuringReadingBarVisible"] is True


def test_discard_still_works_in_another_conversation_while_background_is_reading(
        rendered_pending):
    """别的对话在后台识别时，当前对话自己的 × 仍要能丢弃 pending（只挡当前对话的识别）。"""
    assert rendered_pending["dropOtherConvReadingRevoked"] == ["blob:c2b"]
    assert rendered_pending["dropOtherConvReadingGone"] is True
    assert rendered_pending["dropOtherConvReadingBox"] == ""
    assert rendered_pending["dropOtherConvReadingBarHidden"] is True


def test_empty_input_keeps_send_disabled(rendered_pending):
    assert rendered_pending["emptyDisabled"] is True


def test_shift_enter_never_submits(rendered_pending):
    assert rendered_pending["shiftEnter"] == []


# 识别态 / 识别条 / 替换 / 失败恢复 / 切对话 / 已删对话（R1 + O1）。
# 全部抽真 recognizeImage + 真 showReadingBar / showPendingBar / 交接函数跑一遍：
# 「S.reading 置位时 bar 可见、文案含识别、× 禁用」以及「失败恢复旧待定条 / 预览必回收」
# 都是代码里有这行证明不了的。
RECOGNIZE_HARNESS = r"""
const results = {};
const revoked = [];
let urlSeq = 0;
const URL = {
    revokeObjectURL(u) { revoked.push(u); },
    createObjectURL() { return 'blob:new' + (++urlSeq); },
};
const API = '';
let nextFetch = null;
function fetch() { return nextFetch(); }
function makeClassList(initial) {
    const set = new Set(initial || []);
    return { add(c) { set.add(c); }, remove(c) { set.delete(c); },
             toggle(c, on) { if (on === undefined ? !set.has(c) : on) set.add(c); else set.delete(c); },
             contains(c) { return set.has(c); } };
}
let S, els;
function $(id) { return els[id]; }
function autoResize() {}
function isImageFile() { return true; }
let compressImpl = () => Promise.resolve('BLOB');
function compressImage(file) { return compressImpl(file); }
function toast(m, kind) { results.lastToast = m; }
function updateSend() {}
// node 的 FormData.append(name, value, filename) 要求 value 是 Blob（浏览器允许字符串）。
// 这里只验流程不验表单，直接换成空壳，否则 harness 会在 append 那行崩，红得莫名其妙。
class FormData { append() {} }

__FUNCTIONS__

function reset() {
    revoked.length = 0;
    urlSeq = 0;
    results.lastToast = null;
    S = {
        sid: 'sid1', activeCid: 'c1', reading: null, isStreaming: false,
        editIndex: 1, editImage: { stored: 'old.png', mime: 'image/png' },
        convs: {
            c1: { files: ['a.pdf'], messages: [] },
            c2: { files: ['b.pdf'], messages: [] },
        },
        pending: { c1: { blob: 'OLD', text: '旧问句', objectUrl: 'blob:old' } },
    };
    els = {
        msgInput: { value: '', focus() {}, setSelectionRange() {} },
        editBar: { classList: makeClassList([]) },
        imageBar: { classList: makeClassList(['hidden']) },
        imageBarThumb: { src: '' },
        imageBarText: { textContent: '' },
        discardImageBtn: { disabled: false },
    };
}
function snapBar() {
    return {
        visible: !els.imageBar.classList.contains('hidden'),
        text: els.imageBarText.textContent,
        thumb: els.imageBarThumb.src,
        discardDisabled: els.discardImageBtn.disabled === true,
    };
}

(async () => {
    // ① 确认态再选图 = 替换 + 历史编辑态静默退出
    reset();
    nextFetch = () => Promise.resolve({
        ok: true, json: () => Promise.resolve({ question: '新问句' }),
    });
    await recognizeImage('FILE');
    results.revokedOnReplace = revoked.slice();
    results.newObjectUrl = S.pending.c1.objectUrl;
    results.newText = S.pending.c1.text;
    results.boxText = els.msgInput.value;
    results.successBar = snapBar();
    results.readingCleared = S.reading === null;
    results.editIndexCleared = S.editIndex === null;
    results.editImageCleared = S.editImage === null;
    results.editBarHidden = els.editBar.classList.contains('hidden');

    // ② 识别飞行中（fetch 发起那一刻）：识别条必须已经可见、文案含识别、× 禁用、
    //    缩略图是本地预览；识别成功后切到确认态并回收预览。
    reset();
    let mid = null;
    nextFetch = () => {
        mid = { readingCid: S.reading ? S.reading.cid : null, bar: snapBar() };
        return Promise.resolve({ ok: true, json: () => Promise.resolve({ question: '识别出的问题' }) });
    };
    await recognizeImage('FILE');
    results.midReading = mid;
    results.afterSuccess = {
        bar: snapBar(), box: els.msgInput.value,
        pendingText: S.pending.c1 ? S.pending.c1.text : null,
        pendingUrl: S.pending.c1 ? S.pending.c1.objectUrl : null,
        revoked: revoked.slice(), reading: S.reading, toast: results.lastToast,
    };

    // ③ 识别失败（!r.ok）且原有 pending：恢复旧待定条，框内原文字不动，预览回收
    reset();
    els.msgInput.value = '用户正在打的字';
    nextFetch = () => Promise.resolve({
        ok: false, json: () => Promise.resolve({ error: '图片里没读到文字' }),
    });
    await recognizeImage('FILE');
    results.failedWithPending = {
        bar: snapBar(), box: els.msgInput.value,
        pendingText: S.pending.c1 ? S.pending.c1.text : null,
        revoked: revoked.slice(), reading: S.reading, toast: results.lastToast,
    };

    // ④ 识别失败且没有旧 pending：收起待定条，框内文字不动
    reset();
    delete S.pending.c1;
    els.msgInput.value = '原有文字';
    nextFetch = () => Promise.resolve({
        ok: false, json: () => Promise.resolve({ error: '识别失败' }),
    });
    await recognizeImage('FILE');
    results.failedWithoutPending = {
        bar: snapBar(), box: els.msgInput.value, pending: !!S.pending.c1,
        revoked: revoked.slice(), reading: S.reading,
    };

    // ⑤ 网络异常同样按失败走，且恢复旧待定条
    reset();
    els.msgInput.value = '保留我';
    nextFetch = () => Promise.reject(new Error('network down'));
    await recognizeImage('FILE');
    results.networkFailure = {
        bar: snapBar(), box: els.msgInput.value,
        pendingText: S.pending.c1 ? S.pending.c1.text : null,
        revoked: revoked.slice(), reading: S.reading, toast: results.lastToast,
    };

    // ⑥ 返回非法 question（空白串）：按识别失败，不写 undefined / 空串进 pending
    reset();
    delete S.pending.c1;
    els.msgInput.value = '保留我';
    nextFetch = () => Promise.resolve({
        ok: true, json: () => Promise.resolve({ question: '   ' }),
    });
    await recognizeImage('FILE');
    results.invalidQuestion = {
        bar: snapBar(), box: els.msgInput.value, pending: !!S.pending.c1,
        revoked: revoked.slice(), reading: S.reading,
    };

    // ⑦ 识别途中切走再切回（仍识别中）：切走收起识别条、切回恢复识别条；
    //    在别的对话里完成时只写 S.pending[cid]，不动当前对话输入框 / 待定条。
    reset();
    let release = null;
    nextFetch = () => new Promise(resolve => {
        release = () => resolve({ ok: true, json: () => Promise.resolve({ question: '切走后的问句' }) });
    });
    const pendingRun = recognizeImage('FILE');
    while (!release) await Promise.resolve();
    const midBeforeLeave = snapBar();
    els.msgInput.value = '识别中改过的字';
    onLeaveConversation('c1');
    const barAfterLeave = snapBar();
    S.activeCid = 'c2';
    els.msgInput.value = 'B 的草稿';
    onEnterConversation('c2');
    const boxAfterEnterC2 = els.msgInput.value;
    const barAfterEnterC2 = snapBar();
    // 切回 c1 但还在识别：恢复识别条（本地预览），不是旧待定条
    S.activeCid = 'c1';
    els.msgInput.value = '';
    onEnterConversation('c1');
    const barBackWhileReading = snapBar();
    // 再切去 c2，让识别在别处完成
    onLeaveConversation('c1');
    S.activeCid = 'c2';
    els.msgInput.value = 'B 的草稿';
    onEnterConversation('c2');
    release();
    await pendingRun;
    results.switchDuringReading = {
        midBeforeLeave: midBeforeLeave,
        barAfterLeave: barAfterLeave,
        boxAfterEnterC2: boxAfterEnterC2,
        barAfterEnterC2: barAfterEnterC2,
        barBackWhileReading: barBackWhileReading,
        finalBarOnC2: snapBar(),
        c2Box: els.msgInput.value,
        c2Pending: !!S.pending.c2,
        c1PendingText: S.pending.c1 ? S.pending.c1.text : null,
        reading: S.reading,
        revoked: revoked.slice(),
    };

    // 切回已完成的 c1：恢复待定条与框内文字
    S.activeCid = 'c1';
    onEnterConversation('c1');
    results.switchBackAfterDone = { bar: snapBar(), box: els.msgInput.value };

    // ⑧ 识别期间对话被删：成功回来后不重建 pending、不新建 objectUrl、预览已回收
    reset();
    delete S.pending.c1;
    let releaseDeleted = null;
    nextFetch = () => new Promise(resolve => {
        releaseDeleted = () => resolve({ ok: true, json: () => Promise.resolve({ question: '被删对话的问题' }) });
    });
    const deletedRun = recognizeImage('FILE');
    while (!releaseDeleted) await Promise.resolve();
    delete S.convs.c1;
    S.activeCid = 'c2';
    els.msgInput.value = 'C2 的草稿';
    releaseDeleted();
    await deletedRun;
    results.deletedDuringRecognition = {
        pending: !!S.pending.c1,
        urlSeq: urlSeq,
        revoked: revoked.slice(),
        reading: S.reading,
        c2Box: els.msgInput.value,
    };

    // ⑨ 压缩失败：识别预览同样必须回收、恢复旧待定条、输入框原文字不动
    reset();
    els.msgInput.value = '压缩前的字';
    compressImpl = () => Promise.reject(new Error('图片压缩失败'));
    await recognizeImage('FILE');
    compressImpl = () => Promise.resolve('BLOB');
    results.compressFailure = {
        bar: snapBar(), box: els.msgInput.value,
        pendingText: S.pending.c1 ? S.pending.c1.text : null,
        revoked: revoked.slice(), reading: S.reading, toast: results.lastToast,
    };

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
        _extract_function(source, "savePendingText"),
        _extract_function(source, "restorePendingText"),
        _extract_function(source, "showPendingBar"),
        _extract_function(source, "showReadingBar"),
        _extract_function(source, "hidePendingBar"),
        _extract_function(source, "onLeaveConversation"),
        _extract_function(source, "onEnterConversation"),
        _extract_function(source, "cancelEditMsg"),
        _extract_function(source, "recognizeImage"),
    ])
    script = tmp_path_factory.mktemp("render-recognize") / "harness.js"
    script.write_text(RECOGNIZE_HARNESS.replace("__FUNCTIONS__", functions), encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


def test_picking_another_image_replaces_the_pending_one(rendered_recognize):
    """确认态再选图 = 替换：旧 blob 与识别预览都回收、新记录覆盖同一对话、文字与待定条更新。"""
    assert rendered_recognize["revokedOnReplace"] == ["blob:new1", "blob:old"], \
        "识别预览与旧待定 blob 都要回收"
    assert rendered_recognize["newObjectUrl"] == "blob:new2"
    assert rendered_recognize["newText"] == "新问句"
    assert rendered_recognize["boxText"] == "新问句"
    assert rendered_recognize["successBar"]["visible"] is True
    assert rendered_recognize["successBar"]["text"] == "图片已识别，可修改文字后提交"
    assert rendered_recognize["successBar"]["thumb"] == "blob:new2"
    assert rendered_recognize["successBar"]["discardDisabled"] is False
    assert rendered_recognize["readingCleared"] is True, "识别结束必须清掉 reading 标记"


def test_picking_an_image_leaves_history_edit_mode(rendered_recognize):
    """编辑历史提问时选图：必须静默退出编辑态（editBar 收起、editIndex 清空）。

    相对 v1.3.0 的回归：旧 `askWithImage` 入口有 `cancelEditMsg(true)`，两段式拆开后
    漏在了 `recognizeImage` 外面。变异确认：删掉 `cancelEditMsg(true)`，本用例必须变红。
    """
    assert rendered_recognize["editIndexCleared"] is True, "编辑下标必须清掉"
    assert rendered_recognize["editImageCleared"] is True, "编辑态带的旧图不能留着"
    assert rendered_recognize["editBarHidden"] is True, "editBar 必须收起来，不许和待定条同显"


def test_recognize_shows_a_visible_reading_bar_while_waiting(rendered_recognize):
    """识别 1–3 秒期间必须看得见过渡态：待定条可见、文案含「识别」、× 不可用、本地预览。"""
    mid = rendered_recognize["midReading"]
    assert mid["readingCid"] == "c1", "识别期间必须打上 S.reading 标记"
    assert mid["bar"]["visible"] is True, "识别中待定条不许带 hidden"
    assert "识别" in mid["bar"]["text"], "识别中文案必须能看出正在识别"
    assert mid["bar"]["thumb"] == "blob:new1", "识别条缩略图要用本地预览"
    assert mid["bar"]["discardDisabled"] is True, "识别中 × 必须禁用"
    after = rendered_recognize["afterSuccess"]
    assert after["bar"]["visible"] is True
    assert after["bar"]["text"] == "图片已识别，可修改文字后提交"
    assert after["bar"]["thumb"] == "blob:new2"
    assert after["bar"]["discardDisabled"] is False
    assert after["box"] == "识别出的问题" and after["pendingText"] == "识别出的问题"
    assert after["revoked"] == ["blob:new1", "blob:old"], "成功时预览与旧待定 blob 都要回收"
    assert after["reading"] is None


def test_recognize_failure_restores_old_pending_bar_and_keeps_input(rendered_recognize):
    """识别失败：该对话原有 pending 就恢复旧待定条，输入框原文字不动，预览必回收。"""
    r = rendered_recognize["failedWithPending"]
    assert r["bar"]["visible"] is True, "有旧 pending 时失败后要恢复显示"
    assert r["bar"]["text"] == "图片已识别，可修改文字后提交"
    assert r["bar"]["thumb"] == "blob:old", "缩略图要恢复成旧待定的 objectUrl"
    assert r["bar"]["discardDisabled"] is False
    assert r["box"] == "用户正在打的字", "失败不许改输入框原文字"
    assert r["pendingText"] == "旧问句", "旧 pending 记录不许被破坏"
    assert r["revoked"] == ["blob:new1"], "识别预览必须回收"
    assert r["reading"] is None
    assert r["toast"] == "图片里没读到文字"


def test_recognize_failure_without_pending_hides_bar_and_keeps_input(rendered_recognize):
    """识别失败且没有旧 pending：收起待定条，框内文字不动，不泄漏预览。"""
    r = rendered_recognize["failedWithoutPending"]
    assert r["bar"]["visible"] is False
    assert r["box"] == "原有文字"
    assert r["pending"] is False
    assert r["revoked"] == ["blob:new1"]
    assert r["reading"] is None
    r2 = rendered_recognize["networkFailure"]
    assert r2["bar"]["visible"] is True and r2["bar"]["thumb"] == "blob:old"
    assert r2["box"] == "保留我"
    assert r2["pendingText"] == "旧问句"
    assert r2["revoked"] == ["blob:new1"]
    assert r2["reading"] is None and r2["toast"] == "network down"


def test_recognize_rejects_non_string_or_blank_question_as_failure(rendered_recognize):
    """O1：question 不是非空字符串时按识别失败走，绝不把 undefined / 空白写进 pending 或输入框。"""
    r = rendered_recognize["invalidQuestion"]
    assert r["pending"] is False, "非法 question 不许创建 pending"
    assert r["box"] == "保留我", "非法 question 不许覆盖输入框"
    assert r["bar"]["visible"] is False
    assert r["revoked"] == ["blob:new1"]
    assert r["reading"] is None


def test_recognize_handles_switching_conversations_while_reading(rendered_recognize):
    """识别中切走/切回：切走收条、切回恢复识别条；在别处完成只写原 cid 的 pending。"""
    r = rendered_recognize["switchDuringReading"]
    assert r["midBeforeLeave"]["visible"] is True
    assert r["barAfterLeave"]["visible"] is False, "切走要收起识别条"
    assert r["boxAfterEnterC2"] == "B 的草稿", "不覆盖新对话草稿"
    assert r["barAfterEnterC2"]["visible"] is False, "识别条不许跟到别的对话"
    assert r["barBackWhileReading"]["visible"] is True, "切回仍在识别的对话要恢复识别条"
    assert "识别" in r["barBackWhileReading"]["text"]
    assert r["barBackWhileReading"]["thumb"] == "blob:new1"
    assert r["finalBarOnC2"]["visible"] is False, "在别处完成不许弹原对话的待定条"
    assert r["c2Box"] == "B 的草稿", "不许覆盖当前对话输入框"
    assert r["c2Pending"] is False, "不许给当前对话凭空造 pending"
    assert r["c1PendingText"] == "切走后的问句", "结果要写进发起识别的那个对话"
    assert r["reading"] is None
    assert r["revoked"] == ["blob:new1", "blob:old"], "预览与旧待定 blob 都要回收"
    back = rendered_recognize["switchBackAfterDone"]
    assert back["bar"]["visible"] is True
    assert back["bar"]["thumb"] == "blob:new2"
    assert back["box"] == "切走后的问句"


def test_recognize_does_not_recreate_pending_for_a_deleted_conversation(rendered_recognize):
    """O1：识别期间对话被删 → 成功回来也不重建 pending、不建新 objectUrl、预览已回收。"""
    r = rendered_recognize["deletedDuringRecognition"]
    assert r["pending"] is False, "已删对话不许被重建 pending"
    assert r["urlSeq"] == 1, "只允许创建过识别预览那一个 objectUrl"
    assert r["revoked"] == ["blob:new1"], "预览必须回收且不泄漏"
    assert r["reading"] is None
    assert r["c2Box"] == "C2 的草稿"


def test_recognize_compress_failure_revokes_preview_and_restores_bar(rendered_recognize):
    """压缩失败同样要回收识别预览、恢复旧待定条，且输入框原文字不动。"""
    r = rendered_recognize["compressFailure"]
    assert r["bar"]["visible"] is True and r["bar"]["thumb"] == "blob:old"
    assert r["box"] == "压缩前的字"
    assert r["pendingText"] == "旧问句"
    assert r["revoked"] == ["blob:new1"], "压缩失败也必须回收识别预览"
    assert r["reading"] is None
    assert r["toast"] == "图片压缩失败"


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


# 有待提交图时，↑ 与 Enter 都必须走 submitWithImage ——「只有用户点了才提交」的另一半是
# 「点了要真的带图提交」。两个入口都钉，防只接了一个。
KEYS_HARNESS = r"""
const results = {};
const sent = [];
const S = { activeCid: 'c1', isStreaming: false, reading: null,
            pending: { c1: { blob: 'B', text: 'q', objectUrl: 'blob:1' } } };
const els = { msgInput: { value: '有字' } };
function $(id) { return els[id]; }
function autoResize() {}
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
        _extract_function(source, "dispatchSend"),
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


# ── 提交失败 / 中断的行为守卫（2026-12-18 审查修复）──
# 抽真 `submitWithImage` + 真 `pendingOf`，用假 fetch 分别模拟：
#   ① 请求没成立就网络异常（普通 Error）
#   ② 响应头回来前点 ■（AbortError）
#   ③ 已 committed（响应头之后）流中断（普通 Error）
#   ④ 提交途中切走对话后网络异常
# 断言的是真实后果：blob 没被 revoke、pending 与文字还回去、会话里不留重复气泡。

SUBMIT_HARNESS = r"""
const results = {};
const revoked = [];
const URL = {
    revokeObjectURL(u) { revoked.push(u); },
    createObjectURL() { return 'blob:new'; },
};
const API = '';
class FormData { append() {} }
let nextFetch = null;
function fetch() { return nextFetch(); }

let shown = [], toasts = [], renders = 0;
let removedNode = 0, removedAib = 0;
let S, els, rec, convRef, nodeEl, aib, aibRow, domRows = [];
let nodeLink, nodeImg, rendersAtHref;

function $(id) { return els[id]; }
function toast(m, kind) { toasts.push({ m: m, kind: kind }); }
function cancelEditMsg() {}
function setSending() {}
function updateSend() {}
function autoResize() {}
function hidePendingBar() {}
function showPendingBar(cid) { shown.push(cid); }
// 真实 `appendStreamMsg()` 返回的是 `.msg.assistant > .msg-body > .bub`（不是整行）。
// 这里建出「行 + 子节点」的极简 DOM：只摘 `.bub` 时行还在、没有 .bub，就会在
// `emptyAssistantRows` 里现形；`renderChat()` 才按消息把整片 DOM 重绘掉。
function appendStreamMsg() {
    aibRow = { className: 'msg assistant', children: [{ className: 'avt' }] };
    aib = {
        innerHTML: '',
        remove() {
            removedAib++;
            aibRow.children = aibRow.children.filter(c => c !== aib);
        },
        querySelector() { return null; },
        appendChild() {},
    };
    aibRow.children.push(aib);
    domRows.push(aibRow);
    return aib;
}
function renderChat() {
    renders++;
    const c = S.convs[S.activeCid];
    domRows = c ? (c.messages || []).map(() => ({
        className: 'msg', children: [{ className: 'bub' }],
    })) : [];
}
function emptyAssistantRows() {
    return domRows.filter(row => String(row.className).includes('assistant')
        && !row.children.some(ch => ch.className === 'bub')).length;
}
function userBubbleNode() { return nodeEl; }
function toMd(s) { return s; }
function enhanceCodeBlocks() {}
function showCoverageTag() {}
function showRefusedTag() {}
function scrollDown() {}
function esc(s) { return String(s); }
function imageUrl(stored, cid) { return '/api/conversations/' + cid + '/images/' + stored; }

__FUNCTIONS__

function reset() {
    revoked.length = 0;
    shown = []; toasts = []; renders = 0;
    removedNode = 0; removedAib = 0;
    aib = null; aibRow = null; domRows = [];
    rec = { blob: 'BLOB', text: '旧问句', objectUrl: 'blob:1' };
    S = { sid: 'sid1', activeCid: 'c1', isStreaming: false, reading: null,
          pending: { c1: rec }, convs: {
              c1: { files: ['a.pdf'], messages: [] },
              c2: { files: ['b.pdf'], messages: [] },
          } };
    convRef = S.convs.c1;
    els = { msgInput: { value: '改过的问句', style: {}, focus() {}, setSelectionRange() {} } };
    nodeLink = {
        _href: '',
        get href() { return this._href; },
        set href(v) { this._href = v; rendersAtHref = renders; },
        querySelector(sel) { return sel === 'img' ? nodeImg : null; },
    };
    nodeImg = { src: '' };
    rendersAtHref = -1;
    nodeEl = {
        remove() { removedNode++; },
        querySelector(sel) { return sel === '.msg-image' ? nodeLink : null; },
    };
}
function snap() {
    return {
        revoked: revoked.slice(),
        pendingRestored: S.pending.c1 === rec,
        pendingUrl: S.pending.c1 ? S.pending.c1.objectUrl : null,
        pendingText: S.pending.c1 ? S.pending.c1.text : null,
        c2PendingText: S.pending.c2 ? S.pending.c2.text : null,
        c2PendingUrl: S.pending.c2 ? S.pending.c2.objectUrl : null,
        messages: (S.convs.c1 || convRef).messages.length,
        boxText: els.msgInput.value,
        shown: shown.slice(),
        toasts: toasts.map(t => t.m),
        toastKinds: toasts.map(t => t.kind === true),
        isStreaming: S.isStreaming,
        removedNode: removedNode,
        removedAib: removedAib,
        aibHtml: aib ? aib.innerHTML : null,
        renders: renders,
        emptyAssistantRows: emptyAssistantRows(),
    };
}

(async () => {
    // ① 网络异常：请求根本没成立
    reset();
    nextFetch = () => Promise.reject(new Error('network down'));
    await submitWithImage();
    results.networkError = snap();

    // ② 响应头回来前点 ■：fetch 抛 AbortError
    reset();
    nextFetch = () => Promise.reject(Object.assign(new Error('aborted'), { name: 'AbortError' }));
    await submitWithImage();
    results.abortBeforeHeaders = snap();

    // ③ 已 committed（响应头之后）流中断：保留现有错误展示，不恢复 pending
    reset();
    nextFetch = () => Promise.resolve({
        ok: true,
        body: { getReader() { return { read() {
            return Promise.reject(new Error('stream broke'));
        } }; } },
    });
    await submitWithImage();
    results.streamErrorAfterCommit = snap();

    // ④ 提交途中切走对话后网络异常：只还 pending，不动新对话的输入框与待定条
    reset();
    S.pending.c2 = { blob: 'B2', text: 'C2 原问句', objectUrl: 'blob:c2' };
    nextFetch = () => {
        S.activeCid = 'c2';
        els.msgInput.value = '另一个对话的草稿';
        return Promise.reject(new Error('network down'));
    };
    await submitWithImage();
    results.networkErrorSwitchedAway = snap();

    // ⑤ 服务端返回 !r.ok（如检索无命中 400）：状态恢复完必须整片重绘，不许留空 AI 行
    reset();
    nextFetch = () => Promise.resolve({
        ok: false,
        json: () => Promise.resolve({ error: '未找到相关内容' }),
    });
    await submitWithImage();
    results.httpError = snap();

    // ⑥ `!r.ok` 且提交途中对话被删：不重建 pending、blob 显式回收、不碰新对话
    reset();
    nextFetch = () => {
        S.activeCid = 'c2';
        els.msgInput.value = 'C2 草稿';
        delete S.convs.c1;
        return Promise.resolve({
            ok: false, json: () => Promise.resolve({ error: '对话不存在' }),
        });
    };
    await submitWithImage();
    results.httpErrorDeletedConversation = snap();

    // ⑦ 网络异常且提交途中对话被删：同样不重建 pending、blob 显式回收一次
    reset();
    nextFetch = () => {
        S.activeCid = 'c2';
        els.msgInput.value = 'C2 草稿';
        delete S.convs.c1;
        return Promise.reject(new Error('network down'));
    };
    await submitWithImage();
    results.networkErrorDeletedConversation = snap();

    // ⑧ 成功流：question 事件就地换缩略图 —— 不提前 renderChat、临时 blob 只回收一次
    reset();
    const sse = [
        'data: ' + JSON.stringify({
            type: 'question', content: '改过的问句',
            image: { stored: 'shot.png', mime: 'image/png' },
        }) + '\n\n',
        'data: ' + JSON.stringify({ type: 'token', content: '答案' }) + '\n\n',
    ];
    nextFetch = () => Promise.resolve({
        ok: true,
        body: { getReader() {
            let i = 0;
            return { read() {
                if (i >= sse.length) return Promise.resolve({ done: true });
                return Promise.resolve({ done: false, value: new TextEncoder().encode(sse[i++]) });
            } };
        } },
    });
    await submitWithImage();
    results.successStream = Object.assign(snap(), {
        msgImage: S.convs.c1.messages[0] ? S.convs.c1.messages[0].image : null,
        linkHref: nodeLink.href,
        imgSrc: nodeImg.src,
        rendersAtHref: rendersAtHref,
    });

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
        _extract_function(source, "pendingOf"),
        _extract_function(source, "restorePendingAfterFailure"),
        _extract_function(source, "submitWithImage"),
    ])
    script = tmp_path_factory.mktemp("render-submit") / "harness.js"
    script.write_text(SUBMIT_HARNESS.replace("__FUNCTIONS__", functions), encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


def test_network_error_restores_pending_and_removes_the_optimistic_message(rendered_submit):
    """请求没成立就网络异常 = 提交失败：待定图和文字必须原样还回去，不许留一条裂图气泡。"""
    r = rendered_submit["networkError"]
    assert r["revoked"] == [], "待定 blob 还要继续显示，绝不能被回收"
    assert r["pendingRestored"] is True, "pending 必须恢复"
    assert r["pendingUrl"] == "blob:1"
    assert r["pendingText"] == "改过的问句", "必须把用户改过的文字写回 pending（不是旧 OCR 文本）"
    assert r["messages"] == 0, "刚 push 的 localMsg 必须 splice 掉，不能重试时重复提问"
    assert r["boxText"] == "改过的问句", "用户改过的文字要还回输入框"
    assert r["shown"] == ["c1"], "待定条要重新显示"
    assert r["toasts"] == ["network down"], "要用 toast 告诉用户失败原因"
    assert r["toastKinds"] == [True], "失败提示要是错误样式"
    assert r["removedNode"] == 1 and r["removedAib"] == 1, "气泡和 AI 占位都要从 DOM 摘掉"
    assert r["renders"] >= 1, "状态恢复完必须重绘（return 前不能跳过 renderChat）"
    assert r["emptyAssistantRows"] == 0, "不许留下只剩 AI 头像的空行"
    assert r["isStreaming"] is False, "流式状态必须复位"


def test_abort_before_headers_restores_pending_without_a_duplicate_bubble(rendered_submit):
    """响应头回来前点 ■：图与文字还给用户，刚 push 的那条用户消息不许留在会话里。"""
    r = rendered_submit["abortBeforeHeaders"]
    assert r["revoked"] == [], "中断也要保留 blob（否则待定条是裂图）"
    assert r["pendingRestored"] is True
    assert r["pendingUrl"] == "blob:1"
    assert r["pendingText"] == "改过的问句", "响应前中断也要保留用户改过的文字"
    assert r["messages"] == 0, "已发送样式的气泡不许和待定条同时出现"
    assert r["boxText"] == "改过的问句"
    assert r["shown"] == ["c1"]
    assert r["toasts"] == ["已停止生成"]
    assert r["removedNode"] == 1 and r["removedAib"] == 1
    assert r["renders"] >= 1 and r["emptyAssistantRows"] == 0
    assert r["isStreaming"] is False


def test_stream_error_after_commit_keeps_the_error_and_does_not_restore_pending(rendered_submit):
    """响应头之后流中断：请求已经成立，保持现有错误展示，不要把 pending 还回去。"""
    r = rendered_submit["streamErrorAfterCommit"]
    assert r["revoked"] == [], "已 committed 时不推进 finally 的回收分支"
    assert r["pendingRestored"] is False, "请求已成立，不能再造一条待定图"
    assert r["pendingUrl"] is None
    assert r["messages"] == 1, "已发出的用户消息留在会话里"
    assert r["boxText"] == "", "输入框保持已清空"
    assert "stream broke" in (r["aibHtml"] or ""), "保持现有错误展示"
    assert r["isStreaming"] is False


def test_network_error_after_switching_conversation_leaves_the_other_draft_alone(rendered_submit):
    """提交途中切走对话再失败：pending 还回原对话，绝不覆盖新对话的草稿或待定条。"""
    r = rendered_submit["networkErrorSwitchedAway"]
    assert r["revoked"] == []
    assert r["pendingRestored"] is True, "图要还给发起提交的那个对话"
    assert r["pendingText"] == "改过的问句", \
        "切走后失败也必须把编辑文字写回 pending（否则切回会用旧 OCR 文本覆盖输入框）"
    assert r["c2PendingText"] == "C2 原问句", "新对话自己的待定记录不许被改写"
    assert r["c2PendingUrl"] == "blob:c2"
    assert r["messages"] == 0
    assert r["boxText"] == "另一个对话的草稿", "新对话的输入框不许被覆盖"
    assert r["shown"] == [], "切走了就不许弹原对话的待定条"
    assert r["toasts"] == ["network down"]
    assert r["renders"] >= 1 and r["emptyAssistantRows"] == 0
    assert r["isStreaming"] is False


def test_http_error_restores_pending_and_leaves_no_empty_assistant_row(rendered_submit):
    """`!r.ok`（如检索无命中 400）也要把 pending / 文字还回去，并重绘掉 AI 占位行。"""
    r = rendered_submit["httpError"]
    assert r["revoked"] == [], "待定 blob 还要继续显示，绝不能被回收"
    assert r["pendingRestored"] is True
    assert r["pendingUrl"] == "blob:1"
    assert r["pendingText"] == "改过的问句", "!r.ok 失败也要保留用户改过的文字"
    assert r["messages"] == 0
    assert r["boxText"] == "改过的问句"
    assert r["shown"] == ["c1"]
    assert r["toasts"] == ["未找到相关内容"]
    assert r["removedNode"] == 1 and r["removedAib"] == 1
    assert r["renders"] >= 1, "!r.ok 分支 return 前必须调 renderChat()"
    assert r["emptyAssistantRows"] == 0, "只摘 .bub 会留下空的 AI 行"
    assert r["isStreaming"] is False


def test_http_error_after_deleting_conversation_revokes_blob_without_recreating_pending(
        rendered_submit):
    """O2：提交飞行中对话被删 → `!r.ok` 不重建 pending，blob 显式回收一次且不碰新对话。"""
    r = rendered_submit["httpErrorDeletedConversation"]
    assert r["revoked"] == ["blob:1"], "对话已删时 blob 必须被回收（且只回收一次）"
    assert r["pendingRestored"] is False, "已删对话不许被重建 pending"
    assert r["pendingUrl"] is None and r["pendingText"] is None
    assert r["messages"] == 0
    assert r["boxText"] == "C2 草稿", "新对话的草稿不许被覆盖"
    assert r["shown"] == [], "切走了就不许弹待定条"
    assert r["toasts"] == ["对话不存在"]
    assert r["isStreaming"] is False


def test_network_error_after_deleting_conversation_revokes_blob_without_recreating_pending(
        rendered_submit):
    """O2：网络异常路径同样不重建已删对话的 pending，并显式回收 blob。"""
    r = rendered_submit["networkErrorDeletedConversation"]
    assert r["revoked"] == ["blob:1"], "对话已删时 blob 必须被回收（且只回收一次）"
    assert r["pendingRestored"] is False
    assert r["pendingUrl"] is None and r["pendingText"] is None
    assert r["messages"] == 0
    assert r["boxText"] == "C2 草稿"
    assert r["shown"] == []
    assert r["toasts"] == ["network down"]
    assert r["isStreaming"] is False


def test_question_event_swaps_the_thumbnail_in_place_without_rerendering(rendered_submit):
    """成功流的 question 事件：缩略图就地换成落盘地址，不重绘、临时 blob 回收一次。"""
    r = rendered_submit["successStream"]
    assert r["revoked"] == ["blob:1"], "question 事件到达后只回收一次临时 blob"
    assert r["msgImage"] == {"stored": "shot.png", "mime": "image/png"}, \
        "消息里的 image 必须换成 {stored, mime}，否则编辑重发会被白名单丢掉"
    assert r["linkHref"] == "/api/conversations/c1/images/shot.png", "气泡链接要就地换地址"
    assert r["imgSrc"] == "/api/conversations/c1/images/shot.png", "缩略图 img 要就地换地址"
    assert r["rendersAtHref"] == 1, \
        "换地址时 renderChat 只许有提交开头那次乐观渲染（1 次）；流式期间再重绘会清掉正在输出的回答"
    assert r["pendingRestored"] is False, "提交成功不恢复 pending"
    assert r["messages"] == 2, "user + assistant 两条消息"
    assert r["aibHtml"] == "答案", "回答正文必须留在流式气泡里"
    assert r["isStreaming"] is False
    assert r["emptyAssistantRows"] == 0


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
function showReadingBar(cid, url) { calls.push('reading:' + cid + ':' + url); }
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

// 识别中切走（该对话没有 pending）：也要收起识别条；切回仍在识别则恢复识别条
S.pending = {};
S.reading = { cid: 'c3', previewUrl: 'blob:preview' };
S.activeCid = 'c3';
els.msgInput.value = '识别中草稿';
calls.length = 0;
onLeaveConversation('c3');
results.readingLeaveHideCalled = calls.indexOf('hide') >= 0;
els.msgInput.value = '切到别的对话';
onEnterConversation('c3');
results.readingEnterShown = calls.indexOf('reading:c3:blob:preview') >= 0;
results.readingEnterKeptBox = els.msgInput.value;
S.reading = null;

// 旧 pending + 识别中切走再切回：onEnter 的 reading 分支必须先恢复旧 pending 的文字，
// 不能残留别的对话草稿（否则失败后再切走会把草稿写回 pending[cid].text，覆盖改过的问句）
S.pending = { c1: { blob: 'B', text: '旧问句（改过）', objectUrl: 'blob:old' } };
S.activeCid = 'c1';
els.msgInput.value = '旧问句（改过）';
onLeaveConversation('c1');
results.oldPendingLeaveSaved = S.pending.c1.text;
results.oldPendingLeaveBox = els.msgInput.value;
S.activeCid = 'c2';
els.msgInput.value = 'C2 的草稿';
S.reading = { cid: 'c1', previewUrl: 'blob:preview2' };
calls.length = 0;
onEnterConversation('c1');
results.readingWithPendingBox = els.msgInput.value;
results.readingWithPendingShown = calls.indexOf('reading:c1:blob:preview2') >= 0;
results.readingWithPendingText = S.pending.c1.text;
S.reading = null;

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
    assert rendered_switch["boxAfterEnter"] == "框里的字"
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


def test_switching_conversations_while_reading_hides_and_restores_the_reading_bar(
        rendered_switch):
    """识别中切走要收起识别条（即使没有 pending）；切回仍在识别则恢复识别条。"""
    assert rendered_switch["readingLeaveHideCalled"] is True
    assert rendered_switch["readingEnterShown"] is True
    assert rendered_switch["readingEnterKeptBox"] == "切到别的对话", \
        "识别中没有 pending 时切回不许动框内文字"


def test_returning_while_reading_restores_the_old_pending_text(rendered_switch):
    """旧 pending + 识别中切回：必须先恢复被 onLeave 存回 pending 的文字，不残留别的对话草稿。"""
    assert rendered_switch["oldPendingLeaveSaved"] == "旧问句（改过）"
    assert rendered_switch["oldPendingLeaveBox"] == ""
    assert rendered_switch["readingWithPendingBox"] == "旧问句（改过）", \
        "切回仍在识别的对话必须恢复旧 pending 的文字（不能留 C2 草稿）"
    assert rendered_switch["readingWithPendingShown"] is True
    assert rendered_switch["readingWithPendingText"] == "旧问句（改过）"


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
function makeClassList(initial) {
    const set = new Set(initial || []);
    return { add(c) { set.add(c); }, remove(c) { set.delete(c); },
             contains(c) { return set.has(c); } };
}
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
function updateSend() { calls.push('updateSend'); }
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
    lastDialog = null;
    apiImpl = () => Promise.resolve({ messages: [], files: [] });
    S = {
        sid: 'sid1', activeCid: 'c1', isStreaming: false, reading: null,
        editIndex: null, editImage: null, pending: {},
        convs: {
            c1: { id: 'c1', name: 'A', files: ['a.pdf'], messages: [] },
            c2: { id: 'c2', name: 'B', files: ['b.pdf'], messages: [] },
        },
    };
    els = {
        msgInput: { value: '', style: {}, focus() {} },
        imageBar: { classList: makeClassList(['hidden']) },
        imageBarThumb: { src: '' },
        imageBarText: { textContent: '' },
        discardImageBtn: { disabled: false },
        editBar: { classList: makeClassList([]) },
    };
}

(async () => {
    // ① A 有 pending（框里是改过的文字）→ 新建对话 → 欢迎页上传文件 → 切回 A
    resetState();
    S.pending.c1 = { blob: 'B1', text: '识别问句', objectUrl: 'blob:1' };
    els.msgInput.value = '改过的问句';
    showPendingBar('c1');
    results.barBeforeNew = !els.imageBar.classList.contains('hidden');
    createNewConv();
    results.afterNewActive = S.activeCid;
    results.afterNewSavedText = S.pending.c1.text;
    results.afterNewBox = els.msgInput.value;
    results.afterNewBarHidden = els.imageBar.classList.contains('hidden');
    results.afterNewUpdateSend = calls.filter(c => c === 'updateSend').length;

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

    apiImpl = () => Promise.resolve({ messages: [], files: ['a.pdf'] });
    await switchConv('c1');
    results.backActive = S.activeCid;
    results.backBox = els.msgInput.value;
    results.backBarHidden = els.imageBar.classList.contains('hidden');
    results.backThumb = els.imageBarThumb.src;
    results.backPendingKept = pendingOf('c1') !== null;

    // ② 删掉有 pending 的当前对话：pending 与 blob 必须一起清掉，待定条不带进下一个对话
    resetState();
    S.pending.c1 = { blob: 'B1', text: '识别问句', objectUrl: 'blob:del' };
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

    // ③ 删掉不是当前对话、但有 pending 的对话：blob 一样要回收，当前对话不受影响
    resetState();
    S.pending.c2 = { blob: 'B2', text: '另一个问句', objectUrl: 'blob:c2' };
    els.msgInput.value = '当前草稿';
    confirmDelete('c2', 'B');
    await lastDialog.onOk();
    results.delOtherActiveCid = S.activeCid;
    results.delOtherPendingGone = pendingOf('c2') === null;
    results.delOtherRevoked = revoked.slice();
    results.delOtherBox = els.msgInput.value;

    // ④ 上传把视图切到另一个对话（后端返回新 cid）：旧对话的 pending 交接不能跳过
    resetState();
    S.pending.c1 = { blob: 'B1', text: '识别问句', objectUrl: 'blob:up' };
    els.msgInput.value = '改过的问句';
    showPendingBar('c1');
    apiImpl = () => Promise.resolve({
        conv_id: 'c3', conv_name: 'C', messages: [],
        files: [{ file_name: 'x.pdf' }], file_names: ['x.pdf'],
    });
    await uploadFiles([{ name: 'x.pdf' }]);
    results.upSwitchActive = S.activeCid;
    results.upSwitchSavedText = S.pending.c1 ? S.pending.c1.text : null;
    results.upSwitchBox = els.msgInput.value;
    results.upSwitchBarHidden = els.imageBar.classList.contains('hidden');

    // ⑤ switchConv 无 pending：草稿一个字都不许动（保既有语义，不制造回归）
    resetState();
    els.msgInput.value = 'B 对话的草稿';
    await switchConv('c2');
    results.switchNoPendingActive = S.activeCid;
    results.switchNoPendingBox = els.msgInput.value;
    results.switchNoPendingBarHidden = els.imageBar.classList.contains('hidden');

    // ⑥ switchConv 有 pending：切走存改过的文字并清框，切回来恢复文字与待定条
    resetState();
    S.pending.c1 = { blob: 'B1', text: '识别问句', objectUrl: 'blob:sw' };
    els.msgInput.value = '改过的问句';
    showPendingBar('c1');
    await switchConv('c2');
    results.switchPendingSaved = S.pending.c1 ? S.pending.c1.text : null;
    results.switchPendingBox = els.msgInput.value;
    results.switchPendingBarHidden = els.imageBar.classList.contains('hidden');
    await switchConv('c1');
    results.switchBackBox = els.msgInput.value;
    results.switchBackBarHidden = els.imageBar.classList.contains('hidden');
    results.switchBackThumb = els.imageBarThumb.src;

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
        _extract_function(source, "pendingOf"),
        _extract_function(source, "discardPending"),
        _extract_function(source, "savePendingText"),
        _extract_function(source, "restorePendingText"),
        _extract_function(source, "showPendingBar"),
        _extract_function(source, "showReadingBar"),
        _extract_function(source, "hidePendingBar"),
        _extract_function(source, "onLeaveConversation"),
        _extract_function(source, "onEnterConversation"),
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
    assert r["afterNewSavedText"] == "改过的问句", "离开 A 时要把框里改过的文字存回 pending"
    assert r["afterNewBox"] == "", "A 的识别文字不许留在新建对话的输入框里"
    assert r["afterNewBarHidden"] is True, "待定条不许跟进新对话"
    assert r["afterNewUpdateSend"] >= 1, "清框后必须 updateSend（M4）"
    assert r["afterUploadActive"] == "c3"
    assert r["afterUploadPendingC3"] is True, "新对话没有 pending，不许凭空造一条"
    assert r["afterUploadBox"] == ""
    assert r["afterUploadBarHidden"] is True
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
    assert r["delBox"] == "", "被删对话的识别文字不许留在输入框"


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
    assert r["upSwitchSavedText"] == "改过的问句", "旧对话改过的文字要存回 pending"
    assert r["upSwitchBox"] == ""
    assert r["upSwitchBarHidden"] is True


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
    assert r["switchBackBox"] == "改过的问句"
    assert r["switchBackBarHidden"] is False
    assert r["switchBackThumb"] == "blob:sw"


# ── R3：识别飞行中必须挡住 sendMsg / startEditMsg / regenerateMsg ──
# 抽真三个入口跑一遍：识别中调它们必须不改 isStreaming / editIndex / messages / pending，
# 且要 toast（handleKey 仍有自己的 reading 早退，Enter 保持静默）。

READING_GUARD_HARNESS = r"""
const results = {};
const revoked = [];
const URL = { revokeObjectURL(u) { revoked.push(u); } };
const toasts = [];
function toast(m, kind) { toasts.push(m); }
const els = { msgInput: { value: '有字', focus() {} } };
function $(id) { return els[id]; }
function autoResize() {}
function updateSend() {}
function hidePendingBar() {}
function cancelEditMsg() {}
const S = {
    activeCid: 'c1', isStreaming: false, reading: { cid: 'c1', previewUrl: 'blob:p' },
    editIndex: null, editImage: null,
    convs: { c1: { files: ['a.pdf'], messages: [
        { role: 'user', content: '旧提问', image: null },
        { role: 'assistant', content: '旧回答' },
    ] } },
    pending: { c1: { blob: 'B', text: '待定问句', objectUrl: 'blob:pending' } },
};

__FUNCTIONS__

function snap() {
    return {
        isStreaming: S.isStreaming,
        editIndex: S.editIndex,
        editImage: S.editImage ? S.editImage.stored : null,
        messages: S.convs.c1.messages.length,
        pendingText: S.pending.c1 ? S.pending.c1.text : null,
        pendingUrl: S.pending.c1 ? S.pending.c1.objectUrl : null,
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
def rendered_reading_guards(tmp_path_factory):
    node = shutil.which("node")
    if node is None:
        pytest.skip("本机没有 node，跳过前端渲染测试（CI 的 ubuntu runner 自带 node）")
    source = INDEX.read_text(encoding="utf-8")
    functions = "\n\n".join([
        _extract_function(source, "sendMsg"),
        _extract_function(source, "startEditMsg"),
        _extract_function(source, "regenerateMsg"),
    ])
    script = tmp_path_factory.mktemp("render-reading-guards") / "harness.js"
    script.write_text(READING_GUARD_HARNESS.replace("__FUNCTIONS__", functions), encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


EXPECTED_READING_STATE = {
    "isStreaming": False,
    "editIndex": None,
    "editImage": None,
    "messages": 2,
    "pendingText": "待定问句",
    "pendingUrl": "blob:pending",
    "box": "有字",
    "revoked": [],
}


def test_reading_blocks_send_edit_and_regenerate_without_touching_state(
        rendered_reading_guards):
    """S.reading 为真时三个入口都必须早退：不改状态、不丢 pending、不回收 blob，且 toast 可见。"""
    for key in ("afterSend", "afterEdit", "afterRegen"):
        r = rendered_reading_guards[key]
        assert r["state"] == EXPECTED_READING_STATE, f"{key}: 识别中状态不许被改动"
        assert any("正在识别图片" in t for t in r["toasts"]), f"{key}: 要 toast 提醒识别中"


# ── R4：发送意图统一入口 vs 快捷提问 / 重新生成绕过 pending 状态机 ──

DISPATCH_HARNESS = r"""
const results = {};
const calls = [];
let resized = 0;
let S;
const els = { msgInput: { value: '原草稿' } };
function $(id) { return els[id]; }
function autoResize() { resized++; }
function sendMsg(opts) { calls.push(['send', opts ? opts.text : null]); }
function submitWithImage() { calls.push(['submit']); }

__FUNCTIONS__

function reset() {
    calls.length = 0;
    resized = 0;
    els.msgInput.value = '原草稿';
    S = {
        activeCid: 'c1', isStreaming: false, reading: null,
        pending: { c1: { blob: 'B', text: '待定', objectUrl: 'blob:p' } },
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
S.reading = { cid: 'c1', previewUrl: 'blob:p' };
dispatchSend({ text: '快捷问题' });
results.whileReading = { calls: calls.slice(), box: els.msgInput.value, resized: resized };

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
        _extract_function(source, "dispatchSend"),
    ])
    script = tmp_path_factory.mktemp("render-dispatch") / "harness.js"
    script.write_text(DISPATCH_HARNESS.replace("__FUNCTIONS__", functions), encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


def test_dispatch_send_routes_quick_prompt_to_pending_image_submit(rendered_dispatch):
    """有待定图时快捷提问必须带图提交，并把快捷问题填进输入框（不能绕过 pending 发纯文字）。"""
    r = rendered_dispatch["withPending"]
    assert r["calls"] == [["submit"]], "有待定图必须走 submitWithImage"
    assert r["box"] == "快捷问题", "输入框要先设为快捷问题（submitWithImage 读它）"
    assert r["resized"] == 1, "改输入框后要 autoResize"
    r2 = rendered_dispatch["withPendingNoText"]
    assert r2["calls"] == [["submit"]]
    assert r2["box"] == "原草稿", "不传 text 时不许动输入框"


def test_dispatch_send_without_pending_keeps_plain_send_behavior(rendered_dispatch):
    """无 pending 时行为与原先 `sendMsg({text:q})` 一致。"""
    r = rendered_dispatch["withoutPending"]
    assert r["calls"] == [["send", "快捷问题"]]
    assert r["box"] == "原草稿"
    assert r["resized"] == 0
    assert rendered_dispatch["whileReading"]["calls"] == [], "识别中快捷提问必须被挡住"
    assert rendered_dispatch["whileStreaming"]["calls"] == [], "流式中快捷提问必须被挡住"


REGENERATE_HARNESS = r"""
const results = {};
const revoked = [];
const URL = { revokeObjectURL(u) { revoked.push(u); } };
const calls = [];
const els = { msgInput: { value: '旧识别文字' } };
function $(id) { return els[id]; }
function autoResize() { calls.push('autoResize'); }
function updateSend() { calls.push('updateSend'); }
function hidePendingBar() { calls.push('hide'); }
function toast(m) { calls.push('toast:' + m); }
let sendOpts = null;
function sendMsg(opts) { calls.push('send'); sendOpts = opts; }
const S = {
    activeCid: 'c1', isStreaming: false, reading: null,
    pending: { c1: { blob: 'PENDING_BLOB', text: '待定问句', objectUrl: 'blob:pending' } },
    convs: { c1: { files: ['a.pdf'], messages: [
        { role: 'user', content: '原提问', image: null },
        { role: 'assistant', content: '原回答' },
    ] } },
};

__FUNCTIONS__

regenerateMsg(0);
results.withPending = {
    pendingGone: pendingOf('c1') === null,
    revoked: revoked.slice(),
    box: els.msgInput.value,
    calls: calls.slice(),
    sendOpts: sendOpts,
};

// 无 pending：不得无端丢东西 / 不出「放弃」toast，照常重新生成
delete S.pending.c1;
revoked.length = 0;
calls.length = 0;
sendOpts = null;
els.msgInput.value = '原草稿';
regenerateMsg(0);
results.withoutPending = {
    revoked: revoked.slice(),
    box: els.msgInput.value,
    calls: calls.slice(),
    sendOpts: sendOpts,
};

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
        _extract_function(source, "regenerateMsg"),
    ])
    script = tmp_path_factory.mktemp("render-regenerate") / "harness.js"
    script.write_text(REGENERATE_HARNESS.replace("__FUNCTIONS__", functions), encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


def test_regenerate_discards_pending_and_does_not_carry_it_into_the_request(rendered_regenerate):
    """有 pending 时「重新生成」必须丢弃待定图（回收 blob + 清框 + toast），不把 pending 带进请求。"""
    r = rendered_regenerate["withPending"]
    assert r["pendingGone"] is True, "pending 必须被丢弃"
    assert r["revoked"] == ["blob:pending"], "丢弃时必须回收 objectUrl"
    assert r["box"] == "", "框内旧识别文字必须清空"
    assert "hide" in r["calls"], "待定条要收起"
    assert "updateSend" in r["calls"]
    assert any(c == "toast:已放弃待提交的图片" for c in r["calls"]), "要与 startEditMsg 同口径出声"
    assert "send" in r["calls"]
    assert r["sendOpts"] == {"text": "原提问", "truncateTo": 0, "image": None}, \
        "截断重发只带原消息自己的 image，待定图绝不能被带进请求"
    assert "PENDING_BLOB" not in json.dumps(r["sendOpts"])
    assert "blob:pending" not in json.dumps(r["sendOpts"])


def test_regenerate_without_pending_keeps_original_behavior(rendered_regenerate):
    """无 pending 时不许无端清框 / 回收 / 出放弃 toast。"""
    r = rendered_regenerate["withoutPending"]
    assert r["revoked"] == []
    assert r["box"] == "原草稿"
    assert not any(c.startswith("toast:已放弃") for c in r["calls"])
    assert r["sendOpts"] == {"text": "原提问", "truncateTo": 0, "image": None}
