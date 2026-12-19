# -*- coding: utf-8 -*-
"""前端源码静态守卫（P1-15）。

只做源码级断言，不引入 JS 测试依赖 —— 项目前端是零依赖原生 JS，pytest 之外
没有 JS 测试基建。开发期另用 node 真正执行过 renderSidebar（见提交说明）。

守的是这一类回归：**动态数据（对话名/文件名）绝不能拼进内联事件处理器**。
内联处理器是 HTML 属性，浏览器会当代码解析 —— 只要名字里带一个单引号，
就能闭合字符串执行任意 JS（改造前 index.html:260 的 confirmDelete('...','名称')）。
"""
import re
from pathlib import Path

INDEX = Path(__file__).resolve().parents[1] / "src" / "templates" / "index.html"


def _html():
    return INDEX.read_text(encoding="utf-8")


def _sidebar_source():
    html = _html()
    start = html.index("function renderSidebar")
    end = html.index("function renderChat")
    return html[start:end]


def _source_between(start_marker, end_marker):
    html = _html()
    start = html.index(start_marker)
    end = html.index(end_marker)
    assert start < end, f"{start_marker} 应在 {end_marker} 之前"
    return html[start:end]


def test_esc_escapes_single_quote():
    """esc() 之前漏了单引号；只要还有任何地方把 esc() 的结果放进单引号里就再次可注入。"""
    line = re.search(r"function esc\(s\).*", _html()).group(0)
    assert "&#39;" in line, f"esc() 必须转义单引号: {line}"


def test_no_template_interpolation_in_inline_handlers():
    """内联处理器里出现 ${...} 就是把动态数据当代码，必红。"""
    bad = re.findall(r'\son\w+\s*=\s*"[^"]*\$\{', _html())
    assert not bad, f"内联事件处理器里有模板插值：{bad[:3]}"


def test_no_escaped_dynamic_data_inside_inline_handlers():
    """esc() 只挡 HTML 元字符，挡不住 JS 字符串闭合，所以动态数据一律不许进内联处理器。"""
    bad = re.findall(r'\son\w+\s*=\s*"[^"]*esc\(', _html())
    assert not bad, f"内联事件处理器里拼了动态数据：{bad[:3]}"


def test_sidebar_uses_dataset_and_addEventListener():
    src = _sidebar_source()
    assert "dataset" in src, "对话项要用 dataset 传 id，而不是拼进 onclick"
    assert "addEventListener" in src, "事件要用 addEventListener 绑定"
    assert "onclick=" not in src, "renderSidebar 里不该再有内联 onclick"
    assert "textContent" in src, "对话名要用 textContent 写入，而不是拼 HTML"


def test_file_input_allows_multiple():
    tag = re.search(r'<input[^>]*id="fileInput"[^>]*>', _html()).group(0)
    assert "multiple" in tag, "file input 必须允许一次选多个文件"


def test_upload_sends_plural_files_field():
    """前端必须用复数 files 字段一次性提交，避免逐文件触发全量重建索引。"""
    html = _html()
    assert "form.append('files'" in html or 'form.append("files"' in html


def test_file_list_deletion_is_wired():
    """单文件删除要绑在 dataset 上并调用后端 DELETE，不能拼内联处理器。"""
    html = _html()
    assert "dataset.fileName" in html
    assert re.search(r"method:\s*'DELETE'", html), "缺少 DELETE 调用"
    assert "/files/" in html


# ── 2026-10-03 前端改版新增守卫 ──
# 约定不变：零依赖、动态数据不进内联处理器（上面三条通用 regex 已覆盖全文件，
# 这里只补新功能的「接线是否真的接上了」）。


def test_theme_follows_system_and_remembers_manual_choice():
    html = _html()
    assert "prefers-color-scheme" in html, "首次访问要跟随系统"
    assert "ragflow_theme" in html, "手动切换过就要记住，下次不再跟系统"
    assert "data-theme" in html, "主题要落在 html[data-theme] 上供 CSS 覆盖"
    assert 'id="themeBtn"' in html, "要有手动切换入口"


def test_responsive_drawer_has_breakpoint_and_backdrop():
    html = _html()
    assert "820px" in html, "移动端断点"
    assert 'id="sidebarBackdrop"' in html, "抽屉打开时要有遮罩可点关闭"
    assert "translateX" in html, "移动端侧边栏用位移收起，不是压宽度"


def test_stop_generation_uses_abort_controller():
    html = _html()
    assert "AbortController" in html
    assert ".abort()" in html
    assert "signal" in html, "fetch 要带 signal，否则中断不了"


def test_regenerate_and_edit_send_truncate_to():
    """前端必须把 truncate_to 发给服务端，否则服务端只会追加，历史重复。"""
    html = _html()
    assert "truncate_to" in html
    assert "regenerateMsg" in html
    assert "startEditMsg" in html


def test_edit_resend_carries_the_original_image():
    """编辑重发要带回原图：`S.editImage` 这条回落被删掉时必须变红。

    编辑重发走的不是 `regenerateMsg`（它有 opts.image 可用），而是 `startEditMsg`
    记下标 → 裸调 `sendMsg()`，那时拿不到 opts.image，只能从 `S.editImage` 回落；
    而 `truncate_to` 已经把原来那条带图的消息截掉了。整段删掉**不会有任何运行期报错**，
    只会让缩略图静默消失 —— 上一轮这条逻辑只靠一次性 node 桩验过，桩删了便无从复核。
    """
    edit = _source_between("function startEditMsg", "function cancelEditMsg")
    assert "S.editImage" in edit, "startEditMsg 必须记下原消息的 image，否则编辑重发拿不到图"

    cancel = _source_between("function cancelEditMsg", "function copyText")
    assert "S.editImage" in cancel, "cancelEditMsg 必须清掉 S.editImage"
    assert cancel.index("S.editImage") < cancel.index("editIndex === null"), \
        "S.editImage 的清理要写在 editIndex 早退之前，否则残留值永远清不掉"

    send = _source_between("async function sendMsg(opts)", "function buildCoverageTag")
    assert "S.editImage" in send, "sendMsg 要从 S.editImage 回落（编辑重发没有 opts.image）"
    assert "carriedImage" in send, "回落值要存成一个变量，请求体与本地气泡共用"
    assert re.search(r"body\.image\s*=\s*carriedImage", send), \
        "请求体要用回落值，不能退回 o.image"
    assert re.search(r"localMsg\.image\s*=\s*carriedImage", send), \
        "本地气泡也要用回落值，否则刷新前缩略图就是空的"


def test_export_conversation_as_markdown():
    html = _html()
    assert "new Blob" in html
    assert "text/markdown" in html
    assert "download" in html


def test_conversation_search_and_shortcut():
    html = _html()
    assert 'id="convSearch"' in html
    assert "ctrlKey" in html or "metaKey" in html, "Ctrl/Cmd+K 聚焦搜索"


def test_markdown_renderer_supports_tables_lists_quotes():
    html = _html()
    assert "thead" in html, "表格要渲染成真表格"
    assert "<li>" in html, "列表要渲染成真列表"
    assert "blockquote" in html, "引用块要渲染"
    assert "inlineMd" in html, "行内规则要复用，别每处各写一套"


def test_message_actions_are_bound_with_listener():
    html = _html()
    assert "mact" in html, "消息级操作按钮"
    assert "copyText" in html
    assert "fmtTime" in html, "时间戳格式化"


def test_quick_prompts_offered_when_knowledge_base_is_ready():
    html = _html()
    assert "QUICK_PROMPTS" in html, "知识库就绪但没有消息时给几个示例问题"
    assert "renderEmptyChat" in html


def test_switching_conversation_clears_edit_state():
    """编辑态绑在「某个对话的第 N 条」上。

    换对话不清掉的话，下一次发送会把那个下标当成 truncate_to 用到新对话上，
    把新对话的历史截掉一部分。

    2026-11-30 补：`S.editImage` 与 `S.editIndex` 同源 —— 换对话的路径不止 `switchConv`，
    删掉当前对话后切走（`confirmDelete`）与上传后切到新对话（`uploadFiles`）也改
    `S.activeCid`。漏清就会把上一份对话的图元信息写进另一份对话的状态文件
    （取图按会话目录取只会 404，但缩略图是坏的、状态是脏的）。
    """
    html = _html()
    start = html.index("async function switchConv")
    end = html.index("function startEdit(")
    assert "cancelEditMsg" in html[start:end]

    deleting = _source_between("function confirmDelete", "async function handleFileSelect")
    assert "cancelEditMsg" in deleting, "删掉当前对话后切走，必须先清编辑态"
    uploading = _source_between("async function uploadFiles", "function showUploadProgress")
    assert "cancelEditMsg" in uploading, "上传后切到新对话，必须先清编辑态"


def test_file_input_accepts_pptx():
    """PPT 支持链上，前端 accept 是最容易漏的一环：漏了用户在选择器里根本选不到。"""
    tag = re.search(r'<input[^>]*id="fileInput"[^>]*>', _html()).group(0)
    assert ".pptx" in tag, "file input 要接受 .pptx"
    assert ".pptm" in tag, "file input 要接受 .pptm"


def test_upload_surfaces_stripped_chars_to_user():
    """后端把「剥离了几个脏字符」放在 stripped_chars 里，前端必须读它并提示用户，
    否则「解析残缺」只写在后端日志里，用户完全无从得知。"""
    html = _html()
    assert "stripped_chars" in html, "前端要读后端返回的 stripped_chars"
    assert "无法解析" in html, "要用人话告诉用户发生了什么"


def test_toasts_stack_so_two_messages_do_not_overlap():
    """上传成功与「字符无法解析」会同时弹出，必须有容器让它们纵向排开。"""
    html = _html()
    assert "toast-wrap" in html
    assert "flex-direction:column" in html.replace(" ", "")


# ── 「查看文件」列表的刷新守卫 ──
# 两个真实 bug：①上传解析期间点开「查看文件」，上传成功后列表停在旧内容（没有新
# 上传的文件）；②在 A 知识库点开「查看文件」，切到 B 知识库后列表仍显示 A 的文件。
# 共同根因：只有 toggleFileList 会 renderFileList，showChat（上传成功 / 切对话都会
# 走它）只更新角标和 fileBar，不管已经展开的列表。


def test_open_file_list_follows_active_conversation():
    """已展开的文件列表必须用当前对话的文件重绘，且只重绘「展开」状态的列表。"""
    src = _source_between("function showChat", "function renderSidebar")
    assert "$('fileList')" in src, "showChat 要检查文件列表当前是否展开"
    assert "hidden" in src, "只在列表展开时重绘，别把用户收起的列表又弹开"
    assert "renderFileList()" in src, "展开的列表要用当前对话的文件重绘"


def test_upload_success_and_conversation_switch_refresh_show_chat():
    """两条触发路径都必须经过 refreshView→showChat，才能让上面那条重绘生效。"""
    upload = _source_between("async function uploadFiles", "function renderFileList")
    assert "refreshView()" in upload, "上传成功要刷新视图"
    switch = _source_between("async function switchConv", "function startEdit(")
    assert "refreshView()" in switch, "切换对话要刷新视图"


# ── 文件预览（右侧抽屉）守卫 ──
# 预览读的是后端 files[].file_text（抽取正文，服务端不保存原件）。约定不变：
# 动态数据只走 textContent，绝不 innerHTML；预览本身只读，不能碰索引。


def test_file_list_rows_have_preview_button():
    src = _source_between("function renderFileList", "const PREVIEW_MAX_CHARS")
    assert "openFilePreview" in src, "文件行要绑定预览入口"
    assert "预览" in src, "要有可见的「预览」按钮"


def test_file_preview_drawer_markup_exists():
    html = _html()
    for marker in ('id="filePreview"', 'id="filePreviewBody"',
                   'id="filePreviewClose"', 'id="filePreviewMask"'):
        assert marker in html, f"缺少预览抽屉元素 {marker}"


def test_file_preview_fetches_text_and_writes_with_textContent():
    src = _source_between("const PREVIEW_MAX_CHARS", "function confirmDeleteFile")
    assert "/files/" in src, "预览要调用单文件接口"
    assert "file_text" in src, "要读取后端返回的正文"
    assert "textContent" in src, "正文必须用 textContent 写入"
    # 唯一的例外是 Markdown 渲染：它必须走 toMd（先转义 HTML 再拼结构）。
    leftover = re.sub(r"\.innerHTML\s*=\s*toMd\([^;]*\);", "", src)
    assert "innerHTML" not in leftover, "除 toMd 渲染外，预览正文不得走 innerHTML"
    assert "filePreviewBody" in src


def test_file_preview_truncates_huge_text_with_notice():
    src = _source_between("const PREVIEW_MAX_CHARS", "function confirmDeleteFile")
    assert "PREVIEW_MAX_CHARS" in src
    assert "1000000" in src, "阈值写死 100 万字符，便于核对"
    assert "仅显示" in src, "截断后要提示用户只看到一部分"


def test_escape_closes_file_preview():
    src = _source_between("function onGlobalKey", "function onDrop")
    assert "closeFilePreview" in src, "Esc 要能关掉预览抽屉"


# ── 原文件预览（本地 vendor 渲染库）守卫 ──
# 用户要求「原文件原预览」：原件要持久化，PDF/文本直接看原件，DOCX/XLSX 用本地
# 内置的渲染库（非 CDN），PPTX 只下载。动态数据仍然只走 textContent。

VENDOR_LIBS = ('/vendor/jszip.min.js', '/vendor/docx-preview.min.js', '/vendor/xlsx.core.min.js',
               '/vendor/aiden0z-pptx-renderer.browser.es.js')


def test_vendor_renderers_are_local_not_cdn():
    html = _html()
    for lib in VENDOR_LIBS:
        assert lib in html, f"缺少本地 vendor 库 {lib}"
    assert not re.search(r'<script[^>]+src="https?://', html), "不能再引入外网 CDN 依赖"


def test_preview_drawer_has_tabs_frame_and_doc_stage():
    html = _html()
    for marker in ('id="filePreviewTabs"', 'id="fpTabOriginal"', 'id="fpTabText"',
                   'id="filePreviewFrame"', 'id="filePreviewDoc"'):
        assert marker in html, f"缺少原件预览元素 {marker}"


def test_original_preview_maps_formats_to_renderers():
    src = _source_between("function previewKind", "function closeFilePreview")
    assert "renderAsync" in src, "DOCX 要交给 docx-preview 渲染"
    assert "XLSX.read" in src, "XLSX 要用 SheetJS 解析"
    assert "sheet_to_json" in src, "XLSX 取出行数据后自己建表"
    assert "sheet_to_html" not in src, "不能把库生成的 HTML 直接塞进 DOM"
    assert "下载原件" in src, "PPTX/渲染失败要有下载兜底"
    assert "filePreviewFrame" in src, "PDF 用 iframe 看原件"
    assert "原件未保存" in src, "升级前的旧文件要标注没有原件"


def test_markdown_original_preview_renders_with_toMd():
    """Markdown 原文件不能当纯文本塞进 <pre>。

    用户实测：.md 原文件里 `#`、`**加粗**`、`>` 引用全按字面显示。要用项目里已有的
    toMd 渲染（它先转义 HTML 再拼结构，所以正文里的标签不会被当代码执行）。
    """
    kind = _source_between("function previewKind", "function previewRawUrl")
    assert "'.md'" in kind and "return 'markdown'" in kind, ".md 要分派到 markdown 渲染"
    src = _source_between("function renderMarkdown", "function downloadOriginal")
    assert "toMd(" in src, "Markdown 原文件必须复用 toMd 这个安全渲染器"
    assert "enhanceCodeBlocks" in src, "代码块要有复制按钮"
    assert "fp-md" in src, "渲染结果要有独立样式容器"


def test_xlsx_preview_builds_table_with_textcontent_only():
    src = _source_between("function renderXlsx", "async function renderOriginal")
    assert "createElement" in src, "要自己建 table"
    assert "textContent" in src, "单元格文本必须用 textContent 写入"
    assert "innerHTML" not in src, "单元格是用户文件内容，绝不能当 HTML 解析"


def test_preview_open_reads_original_metadata():
    src = _source_between("async function openFilePreview", "function closeFilePreview")
    assert "has_original" in src, "抽屉要根据后端返回的 has_original 选视图"
    assert "previewKind" in src, "按扩展名分派渲染器"


def test_docx_render_keeps_style_container_before_options():
    """docx-preview 的签名是 (data, bodyContainer, styleContainer, options)。

    options 放第 3 个参数会被当成 styleContainer，真实浏览器里对普通对象调
    appendChild 直接抛「appendChild is not a function」——2026-10-04 无头 Chrome
    实测抓到过。第 3 个参数必须留成 null（库内部兜底为 bodyContainer）。
    """
    src = _source_between("async function renderOriginal", "async function renderPreview")
    assert "renderAsync(buf, box, null," in src, "styleContainer 要传 null 占位，options 才能落到第 4 个参数"


def test_pptx_preview_uses_vendored_renderer():
    """PPTX 没有能直接 <script> 的内联库：用 Apache-2.0 的 @aiden0z/pptx-renderer
    浏览器 ESM bundle，按需动态 import，不拖慢首屏。"""
    html = _html()
    assert "/vendor/aiden0z-pptx-renderer.browser.es.js" in html, "PPTX 渲染库要是本地 vendor"
    kind = _source_between("function previewKind", "function previewRawUrl")
    assert "'.pptx'" in kind and "return 'pptx'" in kind, ".pptx 要分派到 pptx 渲染器"
    src = _source_between("async function renderOriginal", "async function renderPreview")
    assert "PptxViewer" in src, "要用 PptxViewer 渲染"
    assert "loadPptxModule" in src, "要动态 import 本地 ESM bundle"
    assert "pdfjs: false" in src, "关掉内嵌 PDF 的可选外部依赖"
    assert "renderDownloadFallback('PPTX 渲染失败')" in src, "渲染失败要回退下载"


def test_pptx_viewer_is_destroyed_on_close_and_text_mode():
    """PptxViewer 持有 IntersectionObserver / echarts 实例，不 destroy 会泄漏。"""
    text_mode = _source_between("function renderExtractedText", "function downloadOriginal")
    assert "destroyPptxViewer" in text_mode, "切回抽取文本要释放渲染器"
    close = _source_between("function closeFilePreview", "function confirmDeleteFile")
    assert "destroyPptxViewer" in close, "关闭抽屉要释放渲染器"


# ── 回答里的来源（P3）──

def test_sources_event_is_handled_defensively():
    """要接住 sources 事件；形状不对就当没有来源 —— 宁可什么都不显示。"""
    html = _html()
    assert "d.type==='sources'" in html, "前端必须处理 sources 事件"
    assert "Array.isArray(d.sources)" in html, "形状不对时不能硬用"


def test_sources_row_is_built_with_textContent_only():
    """文件名是用户可控的动态数据：来源 chip 只能 createElement + textContent。"""
    src = _source_between("function buildSources", "function appendStreamMsg")
    assert "createElement" in src
    assert "textContent" in src, "来源要用 textContent 写入"
    assert "innerHTML" not in src, "来源块不得走 innerHTML"


def test_sources_ride_along_with_the_message_and_renderChat_draws_them():
    """来源要挂到消息对象上（刷新后仍能渲染），并由 renderChat 渲染出来。"""
    html = _html()
    assert "entry.sources = sources" in html, "来源要跟着消息走，否则刷新就没了"
    chat = _source_between("function renderChat", "const QUICK_PROMPTS")
    assert "buildSources" in chat, "renderChat 要渲染来源行"


# ── 拒答（2026-11-06：让生成自己拒答之后，前端要能把它标出来）──

def test_refused_event_is_handled_and_rides_along_with_the_message():
    """拒答只认服务端推的 refused 事件（以及落盘的 refused 字段），前端不猜文案。"""
    html = _html()
    assert "d.type==='refused'" in html, "前端必须处理 refused 事件"
    assert "let refused = false" in html
    assert "entry.refused = true" in html, "拒答要跟着消息走，否则刷新就丢了"


def test_refused_tag_is_built_with_textContent_only():
    src = _source_between("function buildRefusedTag", "function renderChat")
    assert "createElement" in src
    assert "textContent" in src, "拒答标记要用 textContent 写入"
    assert "innerHTML" not in src


def test_renderChat_draws_the_refused_tag():
    chat = _source_between("function renderChat", "const QUICK_PROMPTS")
    assert "m.refused" in chat, "刷新后 renderChat 要把拒答标记画出来"
    assert "buildRefusedTag" in chat


def test_refused_tag_reports_the_searched_file_count_only():
    """拒答只报「已检索 N 个文件」的计数，不列文件名 —— 文件名跟「答案出处」绑在一起会误导人。"""
    src = _source_between("function buildRefusedTag", "function renderChat")
    assert "searched" in src, "标签要接受查过的文件数"
    assert "已检索" in src
    assert "file_name" not in src, "标签里不许出现文件名"
    assert "textContent" in src and "innerHTML" not in src


def test_frontend_reads_the_searched_files_count_defensively():
    html = _html()
    assert "d.searched_files" in html, "要接住服务端推的计数"
    assert "typeof d.searched_files === 'number'" in html, "形状不对时不能硬用"
    assert "entry.searched_files = searchedFiles" in html, "计数要跟着消息走，刷新后还能显示"


def test_frontend_handles_the_coverage_event():
    """覆盖说明（2026-11-15）：只摘了目标文件的 N/M 段时要显示、要落盘、刷新后还要在。"""
    html = _html()
    assert "d.type==='coverage'" in html, "前端必须处理 coverage 事件"
    assert "entry.coverage = coverage" in html, "覆盖说明要跟着消息走，否则刷新就丢了"
    assert "m.coverage" in html, "刷新后 renderChat 要把它画出来"
    assert "本次只摘录了" in html


# ── 删文件的即时反馈（2026-11-26）──
# 真实反馈：「上传错文件想删，删除很慢也没自动刷新，要手动刷新」。根因之一在后端（会整份重建
# 索引，见 tests/test_delete_fast.py），另一半在前端：点确认后弹窗立刻关掉、什么都不显示，
# 而 refreshView 要等 DELETE 返回才跑 —— 慢的时候用户看到的就是「点了没反应」。

def test_confirm_dialog_waits_for_the_action_and_disables_buttons():
    """慢操作（清索引）期间弹窗不许立刻关：要 await onOk，按钮禁用并显示「处理中…」。"""
    src = _source_between("function confirmDialog", "function confirmDelete(")
    assert "await onOk()" in src, "必须等 onOk 结束再关弹窗（否则慢请求看起来像没反应）"
    assert "disabled = true" in src, "处理中要禁用按钮，避免重复点触发两次删除"
    assert "处理中" in src, "要让用户看见它真的在干活"


def test_file_delete_is_optimistic_and_rolls_back_on_failure():
    """确认后立刻把该行拿掉（乐观更新），失败再回滚 —— 不再让用户对着旧列表手动刷新。"""
    src = _source_between("function confirmDeleteFile", "function toggleFileList")
    assert "filter(f => f.file_name !== name)" in src, "要先本地移除该文件再等后端"
    assert "snapshot" in src and "c.files = snapshot.files" in src, "失败必须回滚界面"
    assert "正在从索引里移除" in src, "要给「正在清理」的提示，别让界面干等"


# ── 上传进度条（2026-11-26）──
# 上传要「解析 → 切片 → 逐批 embedding」，实测 250 块 13.6 s，而以前只有一个静态的
# 「仍在解析中…」。现在改成：带 upload_id 上传 + 轮询 /api/upload/progress + 真进度条。

def test_upload_sends_an_upload_id_and_polls_progress():
    src = _source_between("async function uploadFiles", "function showUploadProgress")
    # 断言**真的把它塞进 FormData**，不是「源码里出现过 upload_id」——注释里也出现过，
    # 第一版守卫就是这么被自己的注释骗过去的（变异 D 全绿才发现）
    assert "form.append('upload_id', uploadId)" in src, "上传请求要带 upload_id（后端靠它记进度）"
    assert "startUploadProgressPolling(uploadId)" in src, "要边上传边轮询进度"
    assert "stopPolling()" in src, "上传结束/失败都要停轮询（否则会一直打后端）"
    assert "⏳" not in src, "静态的「仍在解析中…」提示应当被真实进度取代"


def test_progress_card_has_a_real_bar_and_an_indeterminate_state():
    """有 total 用真实百分比；没有 total（还在切片）显示不确定态，绝不假装进度。"""
    src = _source_between("function showUploadProgress", "function startUploadProgressPolling")
    assert "up-fill" in src and "style.width" in src, "要有进度条填充"
    assert "indeterminate" in src, "不知道总量时用不确定态"
    assert "percent: 30 + 70 * (done / total)" in src, \
        "embedding 阶段占后 70%（它是真正耗时的大头）"


def test_progress_polling_survives_the_startup_404_race():
    """第一次轮询常比后端建进度条目更早（实测第一帧就是 404）—— 不许因此停掉轮询。

    反过来也不行：404 就 `return` 的话，前端永远只看到「准备中…」。所以循环只由调用方
    （上传结束/失败时 stopPolling）收起，错误分支安静跳过。
    """
    src = _source_between("function startUploadProgressPolling", "function renderFileList")
    assert "catch (e)" in src, "要捕获 404/网络错误，别让它冒成未处理异常"
    catch_block = src.split("catch (e)", 1)[1].split("await new Promise", 1)[0]
    assert "return;" not in catch_block, "错误分支不许 return（那会永久停在准备中）"
    assert "setTimeout(r, 400)" in src, "轮询间隔 400 ms（够细也不会打爆后端）"


# ── 截图提问入口（2026-11-30）──
# 图片是另一种「输入方式」，不是另一种上传：压缩在前端做（手机原图 4000×3000 会让读图的
# token 与首字延迟失控）；选图只打 /api/ask/image/recognize 读成问句，用户确认后才带着
# 编辑后的文字提交 /api/ask/image（图片只在提交时落盘）。

def _question_branch():
    """`question` 事件那一条分支的源码：从 `d.type==='question'` 到下一个 `} else if`。

    按**分支边界**截，不用非贪婪正则（那会在第一个可匹配处就收尾），
    否则「在分支尾部插 renderChat」这类回归会落在区间外，守卫照样绿。
    """
    src = _source_between("async function submitWithImage", "function dropPendingImage")
    start = src.index("d.type==='question'")
    end = src.index("} else if", start)
    return src[start:end]


def _submit_failure_branch():
    """`submitWithImage` 里 `!r.ok` 那条失败分支的源码（截到它的 `return;`）。

    必须按分支圈定：中断 / 网络异常分支也写 `S.pending[cid] = rec`、`inp.value = text`、
    `restored = true`，整段搜索会被它们假绿。
    """
    src = _source_between("async function submitWithImage", "function dropPendingImage")
    fail = src[src.index("if (!r.ok)"):]
    return fail[:fail.index("return;")]


def test_image_question_entry_exists():
    """🖼️ 与 📎 是两个意图：一个提问、一个入库，各占一个按钮位。"""
    html = _html()
    assert re.search(r'<button[^>]*id="imageBtn"', html), "缺少用图片提问的按钮"
    tag = re.search(r'<input[^>]*id="imageInput"[^>]*>', html).group(0)
    assert "image/png" in tag and "image/jpeg" in tag and "image/webp" in tag
    assert "multiple" not in tag, "一次只收一张图"


def test_image_is_compressed_before_upload():
    """手机原图 4000×3000 会把读图的 token 与延迟打爆：前端先缩到长边 1600。"""
    src = _source_between("const IMAGE_MAX_EDGE", "function recognizeImage")
    # 两套断言必须**同时**在：只看值，把常量挪出缩放计算照样绿（缩放已废）；
    # 只看形状，把 1600 改成 4000 / 0.85 改成 0.92 也照样绿（上一轮就是把这两行删了）
    assert "1600" in src, "长边上限必须是 1600"
    assert "0.85" in src, "JPEG 质量必须是 0.85"
    assert "IMAGE_MAX_EDGE / longEdge" in src, "长边上限必须真的参与缩放计算"
    assert "'image/jpeg', IMAGE_QUALITY" in src, "必须用 IMAGE_QUALITY 输出 JPEG"
    assert "canvas" in src and "toBlob" in src, "压缩要用 canvas.toBlob"


def test_compress_image_always_settles():
    """`compressImage` 的 Promise 必须**任何路径都 settle**。

    `img.onload` 不在任何 await 链上：里面抛异常（拿不到 2d 上下文、超大图 OOM）
    只会变成一条控制台报错，Promise 既不 resolve 也不 reject，调用方的 `await` 永远等下去。
    而调用方 recognizeImage 已经把 `S.reading` 提前置位 —— 永久 hang = 识别条永远转、
    ↑ 一直禁用、再选图也被挡，用户只能刷新页面，无从恢复。
    """
    src = _source_between("function compressImage", "function userBubbleNode")
    assert src.count("try {") >= 2, "onload 的 body 和 toBlob 回调都要包 try/catch"
    assert "catch (e) { reject(e); }" in src, "onload 里抛异常必须 reject"
    assert "reject(new Error('这张图片读不出来'))" in src, "解码失败也要 reject"


def test_paste_and_drop_split_images_from_files():
    """粘贴/拖拽要分流：图片走提问，其他文件仍走入库。"""
    # 两条路分别盯：只看「这一段里出现过 isImageFile」的话，单独把 onDrop 改回
    # 「什么都入库」守卫照样绿 —— onPaste 里还有一份（变异 F/G 就是这么绿掉的）
    drop = _source_between("function onDrop", "function onPaste")
    paste = _source_between("function onPaste", "function bindEvents")
    for name, src in (("onDrop", drop), ("onPaste", paste)):
        assert "isImageFile" in src, f"{name} 要先判是不是图片"
        assert "recognizeImage" in src, f"{name} 里图片应该走识别那条路"
        assert "uploadFiles" in src, f"{name} 里非图片文件仍走入库"
        # 混着一批图 + 文件时，非图片那几个不许被一张图挤掉（相对 base 的行为回归）
        assert "files.filter(f => f !== img)" in src, f"{name} 要把非图片文件挑出来入库"
        assert "uploadFiles(others)" in src, f"{name} 剩余文件必须交给 uploadFiles"


def test_image_question_shows_a_reading_state():
    """识别中要有可见的过渡态 —— 在待定条上，不在气泡里。

    这里只钉接线（识别开始就打 reading 标记并调 showReadingBar，HTML 有待定条文案/×）；
    真渲染行为（bar 不含 hidden、文案含「识别」、× 禁用、失败恢复旧待定条）由
    `tests/test_frontend_render.py` 的 RECOGNIZE_HARNESS 守卫。
    变异确认：删掉 `showReadingBar(cid, previewUrl)` 或 `S.reading = { cid, previewUrl }`，
    本用例必须变红。
    """
    html = _html()
    src = _source_between("async function recognizeImage", "function restorePendingAfterFailure")
    assert "S.reading = { cid, previewUrl }" in src, "识别期间必须打上 reading 标记"
    assert "showReadingBar(cid, previewUrl)" in src, "识别开始必须立刻展示识别条"
    assert 'id="imageBarText"' in html, "待定条文案要有可寻址的 id"
    assert 'id="discardImageBtn"' in html, "待定条要有 × 移除按钮"


def test_image_compression_window_is_not_reentrant():
    """压缩要 150 ms 起，这期间必须已经算「在识别」：否则用户再拖一张图会起第二条识别。

    拦截条件从 `S.isStreaming` 换成 `S.reading` —— 识别阶段不再占用 isStreaming
    （它现在只表示「有一条回答流在跑」）。
    """
    src = _source_between("async function recognizeImage", "function restorePendingAfterFailure")
    assert re.search(r"if\s*\(\s*S\.reading\s*\)", src), "识别中必须挡住第二次选图"


def test_image_question_keeps_the_captured_conversation_after_the_await():
    """await 回来后必须用**捕获的 cid** 写 pending，绝不再读一次 S.activeCid。

    读第二遍的后果：用户压缩那 150 ms 里切走了，图和识别文字就写进了新对话。
    """
    src = _source_between("async function recognizeImage", "function restorePendingAfterFailure")
    assert re.search(r"const cid = S\.activeCid", src), "必须在 await 之前捕获 cid"
    assert re.search(r"S\.pending\[cid\]", src), "结果必须写进捕获的那个对话"
    assert not re.search(r"S\.pending\[S\.activeCid\]", src), "不许用 S.activeCid 当下标"


def test_user_bubble_renders_the_attached_image():
    src = _source_between("function renderChat", "const QUICK_PROMPTS")
    assert "m.image" in src, "renderChat 要认 image 字段"
    assert "buildMessageImage" in src
    # 必须钉到**那条赋值**上：切片里 index.html 还有 a.textContent = 'AI'（AI 头像），
    # 只断言 "textContent" in src 的话，正文改成 innerHTML 也照样绿（约束 2 就此失守）。
    assert "txt.textContent = m.content" in src, "正文必须走 textContent，不许拼 HTML"


def test_image_url_is_built_from_the_session_and_stored_name():
    """取图 URL 只有一处出处：`imageUrl()`，两处消费者都从它拼。

    只钉某处的字符串的话，另一处可以退化成裸拼（实测就漏过 stored 转义）。
    """
    src = _source_between("function imageUrl", "function buildMessageImage")
    assert "/images/" in src, "缩略图要打取图端点"
    assert "encodeURIComponent(stored)" in src, "stored 必须转义后拼进 URL"
    assert "encodeURIComponent(convId)" in src, "conv_id 也要转义"
    assert "encodeURIComponent(S.sid)" in src, "session_id 必须转义后带上"
    assert "nosniff" not in src
    # 两处消费者都真的走这一份，否则有人能把重复的拼装再写回来
    assert "imageUrl(img.stored, convId)" in _source_between("function buildMessageImage", "function renderChat")
    assert "imageUrl(d.image.stored, cid)" in _question_branch()


def test_existing_messages_without_image_still_render():
    """老数据没有 image 字段、或 stored 是空串/非字符串：不许报错，也不许画出空 img。"""
    src = _source_between("function buildMessageImage", "function renderChat")
    assert "if (!img)" in src or "if (!img ||" in src
    # 真正挡住 {} / {stored:''} / {stored:123} 的是这一行：没有它就画出 <img src="">
    assert "if (!src) return null" in src, "src 为空时必须提前 return，不许画空 img"


def test_export_marks_the_original_image_without_embedding_base64():
    src = _source_between("function exportConv", "// ── 事件绑定")
    assert "原图" in src
    assert "base64" not in src, "导出不许内嵌 base64"


def test_submit_never_touches_the_input_before_the_user_acts():
    """识别完成**不许**自动提交：这是本次改造的全部理由。

    变异确认：把 `recognizeImage` 里任何一行 `submitWithImage()` / `sendMsg()` 加回去，
    本用例必须变红。
    """
    src = _source_between("async function recognizeImage", "function restorePendingAfterFailure")
    assert "submitWithImage()" not in src, "识别完成不许自动提交"
    assert "sendMsg()" not in src, "识别完成不许自动发文字提问"
    assert "/api/ask/image/recognize" in src, "识别只打识别端点"
    assert "/api/chat" not in src, "识别阶段不许打提问端点"


def test_submit_failure_keeps_the_pending_image():
    """提交失败必须把图和**用户改过的文字**还给用户；三处失败出口共用同一个恢复函数。

    变异确认：删掉 `restorePendingAfterFailure(cid, rec, text)` 调用、或删掉
    函数里的 `rec.text = text` / `if (!S.convs[cid])` 回收分支，对应守卫必须变红。
    """
    fail = _submit_failure_branch()
    assert "restorePendingAfterFailure(cid, rec, text)" in fail, "失败分支必须统一走恢复函数"
    helper = _source_between("function restorePendingAfterFailure", "async function submitWithImage")
    assert re.search(r"rec\.text\s*=\s*text", helper), "必须先把用户改过的文字写回 pending 记录"
    assert re.search(r"S\.pending\[cid\]\s*=\s*rec", helper), "恢复时要写回 pending"
    assert re.search(r"inp\.value\s*=\s*text", helper), "恢复时要回填输入框"
    assert "if (!S.convs[cid])" in helper, "对话已删时必须先判存在"
    assert "URL.revokeObjectURL(rec.objectUrl)" in helper, "对话已删时必须显式回收 blob"


def test_submit_transfers_object_url_ownership():
    """提交时 objectUrl 从 pending 交给那条消息：pending 记录删掉但**不许** revoke。

    提前 revoke 会让屏幕上那张缩略图立刻裂掉（服务端还没回话）。
    """
    src = _source_between("async function submitWithImage", "function dropPendingImage")
    assert re.search(r"delete S\.pending\[cid\]", src), "提交后 pending 记录要清掉"
    before_event = src.split("d.type==='question'")[0]
    assert "revokeObjectURL" not in before_event, "question 事件之前不许回收 blob"


def test_failed_submit_does_not_revoke_the_restored_blob():
    """失败/中断后把 pending 还回去时，**不许**再把它的 objectUrl 回收掉。

    这条守的是 `finally` 里的 `if (!committed && !restored)`：少了 `!restored`，
    待定条会显示一张裂图，用户再点 ↑ 也是裂的。静态守卫只钉接线，
    语义正确性靠下面步骤 5 的突变确认。
    """
    fail = _submit_failure_branch()
    assert re.search(r"restored\s*=\s*true", fail), \
        "!r.ok 失败分支恢复 pending 时必须打 restored 标记"
    src = _source_between("async function submitWithImage", "function dropPendingImage")
    assert re.search(r"if\s*\(!committed\s*&&\s*!restored\)", src), \
        "finally 里回收 blob 必须排除「已还给用户」的情况"


def test_question_event_swaps_the_thumbnail_to_the_stored_image_in_place():
    """`question` 事件带回 {stored, mime} 后必须**就地**换地址，不许调 renderChat。

    renderChat 会把正在流式输出的 AI 气泡一起清掉。
    """
    src = _source_between("async function submitWithImage", "function dropPendingImage")
    assert "userBubbleNode(cid," in src, "要按「对话 + 下标」定位那条气泡"
    assert "revokeObjectURL" in src, "换完地址要回收临时 blob"
    branch = _source_between("d.type==='question'", "d.type==='sources'")
    assert "renderChat()" not in branch, "流式期间不许调 renderChat"


def test_question_event_adopts_the_stored_image():
    """`question` 事件必须把 `{stored, mime}` 写进那条消息。

    留着 `{localUrl}` 的话「编辑重发一条图片提问」会过不了 `_image_payload` 白名单，图被静默丢掉。
    """
    src = _source_between("async function submitWithImage", "function dropPendingImage")
    assert re.search(r"localMsg\.image\s*=\s*\{\s*stored:", src), \
        "必须换成 {stored, mime} 形状"


def test_conversation_activation_hands_off_pending_in_every_entry():
    """切对话收口（最终审查 I2）：四个入口都走 activateConversation，交接两行在 helper 里。

    变异确认：删掉 helper 里任一行 `onLeaveConversation(S.activeCid)` /
    `onEnterConversation(id)`，或把 createNewConv / confirmDelete / uploadFiles /
    switchConv 改回直接写 `S.activeCid`，本用例必须变红。
    """
    helper = _source_between("function activateConversation", "function createNewConv")
    assert "onLeaveConversation(S.activeCid)" in helper, "离开旧对话的交接不能被删"
    assert "S.activeCid = id" in helper, "赋值必须收口在 helper 里"
    assert "onEnterConversation(id)" in helper, "进入新对话的交接不能被删"

    new_conv = _source_between("function createNewConv", "async function switchConv")
    assert "activateConversation(null)" in new_conv, "新建对话必须走统一入口"
    switch = _source_between("async function switchConv", "function startEdit")
    assert "activateConversation(id)" in switch, "切换对话必须走统一入口"
    delete = _source_between("function confirmDelete", "async function handleFileSelect")
    assert "activateConversation(" in delete, "删当前对话后进下一个必须走统一入口"
    assert "discardPending(id)" in delete, "删对话无论是否当前都要回收 pending blob"
    upload = _source_between("async function uploadFiles", "// ── 上传进度卡")
    assert "activateConversation(cid)" in upload, "上传切到新对话必须走统一入口"

    # 收口后 S.activeCid 只许 loadState（初始化）与 helper 写；其它地方一律不得直接赋值
    writes = re.findall(r"S\.activeCid\s*=(?!=)", _html())
    assert len(writes) == 2, \
        f"S.activeCid 只许 loadState 与 activateConversation 写，实际 {len(writes)} 处"


def test_image_input_and_discard_button_are_wired_in_bind_events():
    """bindEvents 里的两条核心接线（最终审查 I5）：删掉任一行本用例必须变红。"""
    src = _source_between("function bindEvents", "init();")
    assert "$('discardImageBtn').addEventListener('click', dropPendingImage)" in src, \
        "× 按钮必须绑到 dropPendingImage"
    assert "$('imageBtn').addEventListener('click', () => $('imageInput').click())" in src, \
        "🖼️ 按钮要触发选图"
    assert "$('imageInput').addEventListener('change'" in src, "选图变化要接监听"
    assert "recognizeImage(f)" in src, "选中的图必须交给 recognizeImage"


def test_quick_prompts_route_through_dispatch_send():
    """快捷提问也要走统一发送入口：有待定图时必须带图提交，不能绕过状态机发纯文字。"""
    src = _source_between("function renderEmptyChat", "function buildMsgActions")
    assert "dispatchSend({ text: q })" in src, "快捷提问必须走 dispatchSend"
    assert "sendMsg({ text: q })" not in src, "不许绕过 pending 状态机直接 sendMsg"


def test_send_entry_points_route_through_dispatch_send():
    """Enter 与 ↑ 都收口到 dispatchSend，且 handleKey 不再自己判 pending。"""
    keys = _source_between("function handleKey", "function sendOrStop")
    assert "dispatchSend()" in keys, "Enter 必须走统一发送入口"
    assert "pendingOf" not in keys, "pending 分流收口在 dispatchSend 里"
    send = _source_between("function sendOrStop", "// ── 图片提问")
    assert "dispatchSend()" in send, "↑ 必须走统一发送入口"


def test_reading_blocks_send_edit_and_regenerate_wiring():
    """识别飞行中：sendMsg / startEditMsg / regenerateMsg 入口都要有 S.reading 守卫。"""
    send = _source_between("async function sendMsg(opts)", "function buildCoverageTag")
    assert re.search(r"if\s*\(S\.reading\)", send), "sendMsg 入口要挡识别中发送"
    edit = _source_between("function startEditMsg", "function cancelEditMsg")
    assert re.search(r"if\s*\(S\.reading\)\s*return\s+toast\(", edit), \
        "startEditMsg 入口要挡识别中并 toast"
    regen = _source_between("function regenerateMsg", "function startEditMsg")
    assert re.search(r"if\s*\(S\.reading\)\s*return\s+toast\(", regen), \
        "regenerateMsg 入口要挡识别中并 toast"
