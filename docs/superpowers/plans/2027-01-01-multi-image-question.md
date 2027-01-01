# 多图提问（前端放开多图）实现计划

> **面向 AI 代理的工作者：** 必需子技能：使用 superpowers:subagent-driven-development（推荐）或 superpowers:executing-plans 逐任务实现此计划。步骤使用复选框（`- [ ]`）语法来跟踪进度。

**目标：** 不改后端、接口与状态结构，把前端图片提问从「一次 1 张、整组清空」放开为「一次最多 4 张，可多选/粘贴/拖入，逐张移除并显示计数」。

**架构：** 只改 `src/templates/index.html`。新增批处理入口 `attachImages(files)`（`attachImage` 委托它），change / paste / drop 三个入口统一调用；附件条改为每项「缩略图 + 独立移除按钮」，移除只动 `S.pending[cid].images` 中被点的那一项。后端 `IMAGE_MAX_COUNT=4` 与 `images[]` 契约保持不变。

**技术栈：** 原生 HTML/CSS/JS（零依赖）；pytest + Node `vm` 真渲染 harness；`scripts/verify.py` 一键验证。

**规格：** `docs/superpowers/specs/2027-01-01-multi-image-question-design.md`（`56617ee`）。

---

## 文件结构

| 文件 | 改动 |
| --- | --- |
| `src/templates/index.html` | `MAX_PENDING_IMAGES=4`；`attachImages`；`multiple` + change/paste/drop 全收；`showPendingBar` 逐项渲染 + 计数；`removePendingImage`；删除 `dropPendingImage` 与 `discardImageBtn`；CSS |
| `tests/test_frontend.py` | 静态接线守卫改成多图口径（`multiple`、`attachImages(imgs)`、`imageBarCount`、无 `discardImageBtn`） |
| `tests/test_frontend_render.py` | `ATTACH_HARNESS` 扩多图/超限/粘贴拖入/逐张移除/压缩中；`SWITCH_HARNESS`、`CONVERSATION_HARNESS` 适配新附件条 DOM；`REGENERATE_HARNESS`、`REUSE_SUBMIT_HARNESS` 补多图复用 |
| `README.md` | 第 53 行功能说明改为多图上限 4、逐张移除；AUTO 块由 `sync_readme.py --write` 生成 |
| `docs/verification-map.md` | 第 3 行（截图识图提问）补多图 UI 与手动验证 |

**不改：** `src/server.py`、`src/config.py`、`src/vision.py`、`src/llm.py`、路由数、`S.pending` / 消息结构。`SUBMIT_HARNESS` 已覆盖「2 张 `images` 字段按序提交」与 `images` 事件，无需改动。

---

## 任务 1：前端多图录入与附件条逐张移除

**文件：**
- 修改：`src/templates/index.html`（CSS 172–173 行；附件条 319–322 行；`imageInput` 351 行；常量 1488–1490 行；`showPendingBar` 1521–1536 行；`attachImage` 1600–1631 行；`dropPendingImage` 1921–1931 行；`onDrop` / `onPaste` 2221–2252 行；`bindEvents` 2259–2265 行）
- 修改：`tests/test_frontend.py`（480–486、503–520、523–529、585–590、593–617 行）
- 修改：`tests/test_frontend_render.py`（`ATTACH_HARNESS` 371–607 行与 fixture 610–638 行、测试 641–732 行；`SWITCH_HARNESS` 1467–1576 行；`CONVERSATION_HARNESS` 1645–1846 行；`REGENERATE_HARNESS` 2179–2245 行；`REUSE_SUBMIT_HARNESS` 2302–2567 行）
- 修改：`README.md:53`、`docs/verification-map.md:35`

### 步骤 1：把静态守卫改成多图口径（先写、先红）

在 `tests/test_frontend.py` 做以下替换：

```python
# test_image_question_entry_exists 内，把 "multiple" not in tag 改为：
assert "multiple" in tag, "一次可选多张图片"

# test_paste_and_drop_split_images_from_files 内，把 attachImage 断言改为：
assert "attachImages(imgs)" in src, f"{name} 里全部图片走 attachImages"
assert "imgs[0]" not in src, f"{name} 不许只取第一张"

# 替换 test_attach_image_never_writes_the_input_and_captures_cid 整个函数：
def test_attach_images_batch_never_writes_input_and_captures_cid():
    src = _source_between("async function attachImages", "function attachImage(")
    assert "const cid = S.activeCid" in src
    assert re.search(r"S\.pending\[cid\]", src)
    assert not re.search(r"\binp\.value\s*=", src), "attachImages 绝不许改输入框"
    assert "MAX_PENDING_IMAGES" in src, "必须有前端待提交上限"
    assert "S.compressing" in src, "本地压缩期间必须打 compressing 标记"
    assert "cancelEditMsg(true)" in src, "选图要退出编辑历史态"
    assert "const take = list.slice(0, room)" in src, "超限只收剩余名额"
    assert "for (const file of take)" in src, "按顺序逐张压缩"
    assert "const MAX_PENDING_IMAGES = 4;" in _html(), "前端上限与后端默认 IMAGE_MAX_COUNT 一致"

# test_image_bar_is_a_thumbnail_list_without_recognized_text 内，替换 discardImageBtn 断言：
assert 'id="imageBarCount"' in html
assert 'id="discardImageBtn"' not in html, "整组清空按钮已由逐张移除取代"
bar = _source_between("function showPendingBar", "function removePendingImage")
assert "removePendingImage(cid, idx)" in bar
assert "setAttribute('aria-label'" in bar
assert bar.count("innerHTML") == 1, "只许清空容器，动态内容不许走 innerHTML"
assert "innerHTML +=" not in bar

# 替换 test_drop_pending_image_keeps_user_text 整个函数：
def test_remove_pending_image_keeps_user_text_and_other_images():
    src = _source_between("function removePendingImage", "function hidePendingBar")
    assert "rec.images.splice(idx, 1)" in src
    assert "URL.revokeObjectURL(gone.objectUrl)" in src
    assert "delete S.pending[cid]" in src
    assert not re.search(r"inp\.value\s*=", src), "逐张移除不许清空用户输入框"
    assert "dropPendingImage" not in _html(), "旧的整组清空函数必须删掉"

# test_submit_posts_plural_images_and_optional_empty_text 末尾加一条顺序断言：
assert appends.index(["images", "BLOB1", "shot.jpg"]) < \
    appends.index(["images", "BLOB2", "shot.jpg"]), "images 字段必须按本地顺序提交"

# test_edit_and_regenerate_reuse_stored_images 内：
reuse = _source_between("async function submitReuseImages", "function stopStream")

# 替换 test_bind_events_wires_attach_image_and_discard 整个函数：
def test_bind_events_wires_multi_image_input_and_per_image_remove():
    src = _source_between("function bindEvents", "init();")
    assert "$('imageBtn').addEventListener('click', () => $('imageInput').click())" in src
    assert "$('imageInput').addEventListener('change'" in src
    assert "Array.from(e.target.files || [])" in src
    assert "attachImages(files)" in src
    assert "attachImage(f)" not in src
    assert "discardImageBtn" not in src, "整组清空按钮与绑定必须删掉"
```

### 步骤 2：更新真渲染 harness 并新增多图断言

**(a) `ATTACH_HARNESS` 的桩与工具函数**

- `createObjectURL` 改为每次返回不同的 URL（原第 377 行）：
```js
    createObjectURL() { const u = 'blob:' + (created.length + 1); created.push(u); return u; },
```
- `const MAX_PENDING_IMAGES = 1;` → `const MAX_PENDING_IMAGES = 4;`
- 在 `const calls = [];` 后加：`const uploaded = []; let compressCalls = 0;`
- `createElement` 换成：
```js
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
```
- 在 `__FUNCTIONS__` 前加：`function uploadFiles(files) { uploaded.push(...files); }`
- `compressImage` 换成：
```js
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
```
- 在 `__FUNCTIONS__` 后加：
```js
function thumbSrcs() {
    return els.imageBarThumbs.children.map(item => item.tag === 'img'
        ? item.src : (item.children[0] ? item.children[0].src : ''));
}
function removeBtn(i) { return els.imageBarThumbs.children[i].children[1]; }
```
- `reset()` 内：`revoked.length = 0; created.length = 0;` 后加 `uploaded.length = 0; compressCalls = 0;`；`els` 里删除 `discardImageBtn`，加 `imageBarCount: { textContent: '' },`。

**(b) 既有场景的改动**

- ① `attachOnly`：`thumbSrc` 改取 `thumbSrcs()[0] || null`（对象 URL 断言改 `"blob:1"`）。
- ③ `overCap` 换成（4 张才满额）：
```js
    reset();
    S.pending.c1 = { images: [1, 2, 3, 4].map(n => ({ blob: 'X' + n, objectUrl: 'blob:x' + n })), draft: '' };
    await attachImage({ type: 'image/png' });
    results.overCap = {
        toasts: toasts.slice(),
        count: S.pending.c1.images.length,
        objectUrl: S.pending.c1.images[0].objectUrl,
        compressCalls: compressCalls,
    };
```
- ⑦ 删掉原 `dropPendingImage()` 场景，换成：
```js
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
        urls: S.pending.c1.images.map(im => im.objectUrl),
        revoked: revoked.slice(),
        itemCount: els.imageBarThumbs.children.length,
        countText: els.imageBarCount.textContent,
        sendDisabled: els.sendBtn.disabled,
    };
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
        urls: S.pending.c1.images.map(im => im.objectUrl),
        revoked: revoked.slice(),
        toasts: toasts.slice(),
    };
```
- ⑧ `leaveEnter`：`thumb` 改取 `thumbSrcs()[0] || null`。其余场景（④⑤⑥⑨–⑬）保持。

**(c) 在 `ATTACH_HARNESS` 的 `process.stdout.write(JSON.stringify(results));` 之前追加：**

```js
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
```

**(d) `rendered_attach` fixture 的函数列表**：`attachImage` 后加 `_extract_function(source, "attachImages")`、`_extract_function(source, "removePendingImage")`，删掉 `dropPendingImage`，并在 `handleKey` 后加 `_extract_function(source, "onDrop")`、`_extract_function(source, "onPaste")`。

**(e) Python 断言**（`test_attach_only...` 的 `objectUrl`/`thumbSrc` 改 `"blob:1"`；`test_attach_rejects_over_cap` 换成下面；`test_discard_image_keeps_user_text` 删除）：

```python
def test_attach_rejects_over_cap(rendered_attach):
    r = rendered_attach["overCap"]
    assert any("一次最多附 4 张图片" in t for t in r["toasts"])
    assert r["count"] == 4, "满 4 张后再附必须被拒绝"
    assert r["objectUrl"] == "blob:x1", "原有图片不许被覆盖"
    assert r["compressCalls"] == 0, "满额后不许再压缩"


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
```

**(f) 其它 harness 的适配**

- `SWITCH_HARNESS` 与 `CONVERSATION_HARNESS`：
  - 顶部（`__FUNCTIONS__` 前）加 `const MAX_PENDING_IMAGES = 4;`
  - `createElement` 换成与上面 ATTACH 相同的版本；
  - `els` 里把 `discardImageBtn: { disabled: false },` 换成 `imageBarCount: { textContent: '' },`；
  - 所有读缩略图的地方（`SWITCH_HARNESS` 第 1540 行，`CONVERSATION_HARNESS` 第 1773、1839 行）把 `els.imageBarThumbs.children[0] ? els.imageBarThumbs.children[0].src : null` 改成 `els.imageBarThumbs.children[0] ? els.imageBarThumbs.children[0].children[0].src : null`。
- `SWITCH_HARNESS` 场景 ① 改成两张待定图，并在 `enter` 里带上多图快照：
```js
S.pending.c1 = { images: [
    { blob: 'B', objectUrl: 'blob:1' },
    { blob: 'C', objectUrl: 'blob:2' },
], draft: '' };
```
```js
results.enter = {
    box: els.msgInput.value,
    barHidden: els.imageBar.classList.contains('hidden'),
    thumb: els.imageBarThumbs.children[0] ? els.imageBarThumbs.children[0].children[0].src : null,
    thumbs: els.imageBarThumbs.children.map(c => c.children[0].src),
    countText: els.imageBarCount.textContent,
};
```
  并在 `test_returning_restores_the_draft_and_thumbnails` 里加：
```python
assert r["thumbs"] == ["blob:1", "blob:2"], "切回要恢复全部待定图"
assert r["countText"] == "2/4", "切回要恢复计数"
```
- `REGENERATE_HARNESS` 在 `process.stdout.write(...)` 前追加：
```js
    // ④ 多图消息：重新生成把全部图片交给 reuse
    delete S.pending.c1;
    calls.length = 0; reuseArgs = null; revoked.length = 0;
    S.convs.c1.messages.push({ role: 'user', content: '两图提问', images: [
        { stored: 'a.png', mime: 'image/png' }, { stored: 'b.jpg', mime: 'image/jpeg' } ] });
    regenerateMsg(6);
    results.multi = { reuseArgs: reuseArgs, calls: calls.slice() };
```
  测试文件加：
```python
def test_regenerate_routes_multi_image_message_to_reuse(rendered_regenerate):
    r = rendered_regenerate["multi"]
    assert r["reuseArgs"] == [6, "两图提问", [
        {"stored": "a.png", "mime": "image/png"},
        {"stored": "b.jpg", "mime": "image/jpeg"},
    ]]
    assert "reuse" in r["calls"]
```
- `REUSE_SUBMIT_HARNESS` 在 `process.stdout.write(...)` 前追加：
```js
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
```
  测试文件加：
```python
def test_edit_two_image_message_reuses_both(rendered_reuse_submit):
    r = rendered_reuse_submit["multiReuse"]
    two = [{"stored": "a.png", "mime": "image/png"}, {"stored": "b.jpg", "mime": "image/jpeg"}]
    assert r["editImages"] == two
    assert r["capture"]["reuse"] == two, "reuse_images 必须带全部两张图"
    assert r["capture"]["userImages"] == two, "乐观消息也必须带全部两张图"
```

### 步骤 3：跑定向测试确认红灯

运行：

```bash
.venv/Scripts/python.exe -m pytest tests/test_frontend.py tests/test_frontend_render.py -q
```

预期：FAIL。应看到 `_extract_function` 找不到 `attachImages` / `removePendingImage`、静态断言 `multiple` / `imageBarCount` 失败、`dropPendingImage` 相关测试失败。若全绿说明测试没改到位，回到步骤 1、2 检查。

### 步骤 4：实现 `src/templates/index.html`

1) CSS（替换 172–173 行附近）：

```css
.ib-thumbs{flex:1;display:flex;flex-wrap:wrap;gap:8px;align-items:center;min-width:0}
.ib-item{position:relative;display:inline-flex;align-items:center}
.ib-thumbs .ib-thumb{height:36px;width:auto;border-radius:4px;border:1px solid var(--border);display:block}
.edit-bar .ib-remove{position:absolute;top:-6px;right:-6px;width:18px;height:18px;line-height:1;padding:0;border-radius:50%;border:1px solid var(--border);background:var(--input-bg);color:var(--text-secondary);font-size:12px;cursor:pointer}
.ib-count{flex-shrink:0;font-size:12px;color:var(--text-secondary);font-variant-numeric:tabular-nums}
```

2) 附件条 HTML（319–322 行附近）：

```html
<div class="edit-bar hidden" id="imageBar">
    <div class="ib-thumbs" id="imageBarThumbs"></div>
    <div class="ib-count" id="imageBarCount"></div>
</div>
```

3) `imageInput`（351 行）加 `multiple`：

```html
<input type="file" id="imageInput" accept="image/png,image/jpeg,image/webp" multiple hidden>
```

4) 常量（1488–1490 行）：

```js
const MAX_PENDING_IMAGES = 4;      // 与后端 IMAGE_MAX_COUNT 默认值一致；后端仍做最终校验
```

5) 用下面两段替换 `showPendingBar`（1521–1536 行）；顺序必须是 `showPendingBar` → `removePendingImage` → `hidePendingBar`（静态测试按这个边界切片）：

```js
function showPendingBar(cid) {
    const rec = pendingOf(cid);
    const bar = $('imageBar');
    if (!rec || !(rec.images || []).length) { bar.classList.add('hidden'); return; }
    const box = $('imageBarThumbs');
    box.innerHTML = '';
    rec.images.forEach((im, idx) => {
        const item = document.createElement('div');
        item.className = 'ib-item';
        const el = document.createElement('img');
        el.className = 'ib-thumb';
        el.alt = '待提交的图片';
        el.src = im.objectUrl;
        item.appendChild(el);
        const rm = document.createElement('button');
        rm.type = 'button';
        rm.className = 'ib-remove';
        rm.textContent = '×';
        const label = '移除第 ' + (idx + 1) + ' 张图片';
        rm.title = label;
        rm.setAttribute('aria-label', label);
        rm.addEventListener('click', () => removePendingImage(cid, idx));
        item.appendChild(rm);
        box.appendChild(item);
    });
    $('imageBarCount').textContent = rec.images.length + '/' + MAX_PENDING_IMAGES;
    bar.classList.remove('hidden');
}

function removePendingImage(cid, idx) {
    if (S.compressing) return toast('图片处理中，请稍候');
    const rec = pendingOf(cid);
    if (!rec || !Array.isArray(rec.images) || idx < 0 || idx >= rec.images.length) return;
    const gone = rec.images.splice(idx, 1)[0];
    if (gone && gone.objectUrl) URL.revokeObjectURL(gone.objectUrl);
    if (!rec.images.length) delete S.pending[cid];
    if (S.activeCid === cid) {
        showPendingBar(cid);
        updateSend();
    }
}
```

6) 用下面两段替换 `attachImage`（1600–1631 行）：

```js
async function attachImages(files) {
    if (S.isStreaming) return;
    if (S.compressing) return toast('图片处理中，请稍候');
    const list = Array.from(files || []).filter(isImageFile);
    if (!list.length) return;
    const cid = S.activeCid;
    const c = S.convs[cid];
    if (!c || !(c.files || []).length) return toast('请先上传文件', true);
    const rec = pendingOf(cid) || { images: [], draft: '' };
    const room = MAX_PENDING_IMAGES - (rec.images || []).length;
    if (room <= 0) return toast('一次最多附 ' + MAX_PENDING_IMAGES + ' 张图片');
    const take = list.slice(0, room);
    if (list.length > room) {
        toast('一次最多附 ' + MAX_PENDING_IMAGES + ' 张图片，已忽略多余的 ' + (list.length - room) + ' 张', 'warn');
    }
    cancelEditMsg(true);
    S.compressing = { cid };
    updateSend();
    try {
        for (const file of take) {
            let blob;
            try { blob = await compressImage(file); }
            catch (e) {
                toast((e && e.message) || '图片处理失败', true);
                continue;
            }
            if (!S.convs[cid]) break;
            const cur = pendingOf(cid) || { images: [], draft: '' };
            if ((cur.images || []).length >= MAX_PENDING_IMAGES) break;
            cur.images.push({ blob, objectUrl: URL.createObjectURL(blob) });
            S.pending[cid] = cur;
            if (S.activeCid === cid) {
                showPendingBar(cid);
                $('msgInput').focus();
            }
            updateSend();
        }
    } finally {
        if (S.compressing && S.compressing.cid === cid) S.compressing = null;
        updateSend();
    }
}

function attachImage(file) {
    return attachImages([file]);
}
```

7) 删除 `dropPendingImage` 整个函数（1921–1931 行，含上方注释）。

8) `onDrop` 与 `onPaste`（2221–2252 行）里，各把：

```js
    if (imgs.length > 1) toast('当前一次只能附一张图片，多余的已忽略', 'warn');
    attachImage(imgs[0]);
```

换成：

```js
    attachImages(imgs);
```

9) `bindEvents`（2259–2265 行）：

```js
    $('imageInput').addEventListener('change', (e) => {
        const files = Array.from(e.target.files || []);
        e.target.value = '';
        if (files.length) attachImages(files);
    });
    $('imageBtn').addEventListener('click', () => $('imageInput').click());
```

并删掉 `$('discardImageBtn').addEventListener('click', dropPendingImage);` 这一行。

### 步骤 5：跑定向测试确认绿灯

```bash
.venv/Scripts/python.exe -m pytest tests/test_frontend.py tests/test_frontend_render.py -q
```

预期：全部 PASS。失败就修到全绿；不许改弱断言（若测试本身写错，先核对本计划步骤 1、2 的意图再改）。

### 步骤 6：突变确认（逐条改坏 → 跑定向测试 → 确认变红 → 改回）

| # | 改坏哪一行 | 必须变红的测试 |
| --- | --- | --- |
| 1 | `MAX_PENDING_IMAGES = 4` → `1` | `test_attach_multiple_images_keeps_order_and_count`、`test_attach_batch_over_cap_takes_only_remaining`、多选静态测试 |
| 2 | `const take = list.slice(0, room)` → `const take = list` | `test_attach_batch_over_cap_takes_only_remaining`（count=5 / compressCalls=5） |
| 3 | 删掉「已忽略多余的」toast | `test_attach_batch_over_cap_takes_only_remaining` |
| 4 | `rec.images.splice(idx, 1)` → `rec.images = []` | `test_remove_one_image_keeps_the_others_and_user_text` |
| 5 | 删掉 `URL.revokeObjectURL(gone.objectUrl)` | 两条 `remove_*` 测试 |
| 6 | 删掉 `removePendingImage` 开头的 `S.compressing` 守卫 | `test_remove_is_blocked_while_compressing` |
| 7 | `if (!rec.images.length) delete S.pending[cid]` 删掉 | `test_remove_last_image_hides_bar_and_disables_empty_send`（pendingGone） |
| 8 | `onPaste` / `onDrop` 的 `attachImages(imgs)` 改回 `attachImages([imgs[0]])` | `test_paste_and_drop_take_all_images` |
| 9 | `attachImages` 的 `for (const file of take)` 改成倒序（`take.slice().reverse()`） | `test_attach_multiple_images_keeps_order_and_count`（blobs） |
| 10 | `if (!S.convs[cid]) break;` 删掉 | `test_deleting_conversation_mid_batch_stops_and_revokes` |

每条都确认测试真的变红后把实现改回；不需要提交突变。

### 步骤 7：文档与 README 自动块

- `README.md:53` 的功能说明改为：「…图片存进会话，刷新后仍可看原图；一次提问最多可附 4 张图（可多选/粘贴/拖入），附件条可逐张移除并显示计数（底层与多图契约见 `docs/superpowers/specs/2026-12-23-image-vision-qa-design.md`）。」原链接保留。
- `docs/verification-map.md:35`：功能名改为「截图识图提问（2026-12-23：图片作题面/辅助材料，知识库唯一依据；2027-01-01：前端一次最多 4 张、多选/粘贴/拖入、逐张移除与计数）」，手动验证列表补「一次选 4 张发送、逐张移除、超限提示」。
- 同步 README 自动块并自检：

```bash
.venv/Scripts/python.exe scripts/sync_readme.py --write
.venv/Scripts/python.exe scripts/sync_readme.py --check
```

预期：`--check` 退出码 0。

### 步骤 8：全量验证

```bash
.venv/Scripts/python.exe scripts/verify.py
```

预期：退出码 0，三行全 PASS（环境自检、README 同步、pytest 全量）。把日志路径与 pytest 条数记到任务报告里。

### 步骤 9：Commit

```bash
git add src/templates/index.html tests/test_frontend.py tests/test_frontend_render.py README.md docs/verification-map.md
git commit -m "feat(多图提问): 前端支持一次附 4 张图并逐张移除"
```

提交信息先按上面写；若用户另有要求以其为准。确认 `git status --short` 干净（只留本计划文件如未跟踪则一并说明）。

---

## 验收对照（规格 → 测试）

| 规格条目 | 覆盖测试 |
| --- | --- |
| 目标 1：一次 1..4 张，多选/粘贴/拖入 | `test_attach_multiple_images_keeps_order_and_count`、`test_paste_and_drop_take_all_images`、`test_image_question_entry_exists` |
| 目标 2：逐张缩略图 + 独立 × + `N/4` | `test_attach_multiple_images_keeps_order_and_count`、`test_remove_one_image_keeps_the_others_and_user_text` |
| 目标 3：超限只收剩余名额并提示 | `test_attach_rejects_over_cap`、`test_attach_batch_over_cap_takes_only_remaining` |
| 口径 3：顺序 | `test_attach_multiple_images_keeps_order_and_count`（blobs）、`test_edit_two_image_message_reuses_both` |
| 口径 4：单张失败继续 | 既有 `test_compression_failure_keeps_state_and_toasts`、`test_one_bad_image_does_not_drop_the_rest_of_the_batch` |
| 口径 5：压缩中发送禁用 / 移除与再次附图被拦 | 既有 `test_compressing_blocks_send_and_attach`、`test_batch_shows_send_disabled_until_all_images_ready`、`test_remove_is_blocked_while_compressing` |
| 口径 7：移除只 revoke 自己 / 删空隐藏 / 不动文字 | 三条 `remove_*` 测试 + 静态测试 |
| 口径 8：切对话归属 / 删对话中止回收 | 既有 `test_attach_writes_to_captured_conversation_after_switch`、`test_deleting_conversation_mid_batch_stops_and_revokes` |
| 口径 9：失败恢复整组多图 | 既有 `rendered_submit` 的 400 / 网络错误 / 中断恢复用例（`restorePendingAfterFailure` 未改，仍覆盖多图） |
| 编辑重发 / 重新生成多图 | `test_edit_two_image_message_reuses_both`、`test_regenerate_routes_multi_image_message_to_reuse` |
| 文档 | README 功能说明 + `sync_readme.py --check` + `docs/verification-map.md` |
