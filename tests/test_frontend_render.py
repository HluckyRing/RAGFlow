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
    """
    marker = f"function {name}("
    start = source.index(marker)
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


# ── 待定气泡的定位（2026-11-30 最终审查 I1）──
#
# `setPendingImageText` / `removePendingImageBubble` 现在收**节点**，节点由
# `pendingImageNode(对话, 消息下标)` 定位。以前按「#chatInner 里最后一条用户气泡」找：
# 用户切走对话后那条已经属于新对话，问句就写进了别人的气泡。这里真跑一遍：
# 换文字不许吃掉缩略图、切走的对话必须拿不到节点、摘气泡要真的从父节点上消失。

CAPTION_HARNESS = r"""
const results = {};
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
const S = { activeCid: 'c1' };
const document = {
    createElement: createElement,
    querySelector: function (selector) {
        return selector.indexOf('data-idx="3"') >= 0 ? row : null;
    },
};

__FUNCTIONS__

// 屏幕上的一条待定气泡：缩略图 + 正文
const host = createElement('div');
const row = createElement('div');
row.className = 'msg user';
row.dataset = { idx: '3' };
host.appendChild(row);
const link = createElement('a');
link.className = 'msg-image';
row.appendChild(link);
const txt = createElement('div');
txt.className = 'msg-text';
txt.textContent = '正在读图';
row.appendChild(txt);

results.sameConv = (pendingImageNode('c1', 3) === row);
// 折成布尔再进 JSON：节点对象带 parentNode 反向引用，直接 stringify 会 circular，
// 那样变异时看到的是 fixture ERROR 而不是一条干净的 FAILED。
results.switchedConvIsNull = (pendingImageNode('c2', 3) === null);
setPendingImageText(pendingImageNode('c1', 3), '什么是霍尔效应？');
results.caption = txt.textContent;
results.childCount = row.children.length;
setPendingImageText(null, 'x');
removePendingImageBubble(null);
results.hostBefore = host.children.length;
removePendingImageBubble(row);
results.hostAfter = host.children.length;
process.stdout.write(JSON.stringify(results));
"""


@pytest.fixture(scope="module")
def rendered_caption(tmp_path_factory):
    node = shutil.which("node")
    if node is None:
        pytest.skip("本机没有 node，跳过前端渲染测试（CI 的 ubuntu runner 自带 node）")
    source = INDEX.read_text(encoding="utf-8")
    functions = "\n\n".join([_extract_function(source, "pendingImageNode"),
                            _extract_function(source, "setPendingImageText"),
                            _extract_function(source, "removePendingImageBubble")])
    script = tmp_path_factory.mktemp("render-cap") / "harness.js"
    script.write_text(CAPTION_HARNESS.replace("__FUNCTIONS__", functions), encoding="utf-8")
    proc = subprocess.run([node, str(script)], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, f"node 跑挂了：{proc.stderr[:800]}"
    return json.loads(proc.stdout)


def test_pending_caption_swap_keeps_the_thumbnail(rendered_caption):
    """换正文只许碰 `.msg-text` 那一个节点 —— 对着整条气泡写会把缩略图一起清掉。"""
    assert rendered_caption["caption"] == "什么是霍尔效应？"
    assert rendered_caption["childCount"] == 2, \
        "缩略图 + 正文两个子节点都要在；少一个就是把 textContent 写到整条气泡上了"


def test_pending_bubble_locator_refuses_a_switched_conversation(rendered_caption):
    """切走的对话不许拿到节点 —— I1 的「问句写进两份对话」就是从这一步开始的。"""
    assert rendered_caption["sameConv"] is True, "本对话 + 本下标必须能定位到"
    assert rendered_caption["switchedConvIsNull"] is True, "已经切走的对话必须拿不到节点"


def test_remove_pending_bubble_takes_only_that_row_off(rendered_caption):
    """摘气泡要真的从父节点上消失，且传 null 时不许抛。"""
    assert rendered_caption["hostBefore"] == 1
    assert rendered_caption["hostAfter"] == 0
