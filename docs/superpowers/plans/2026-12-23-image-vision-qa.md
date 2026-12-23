# 截图识图问答改造 实现计划

> **面向 AI 代理的工作者：** 必需子技能：使用 superpowers:subagent-driven-development（推荐）或 superpowers:executing-plans 逐任务实现此计划。步骤使用复选框（`- [ ]`）语法来跟踪进度。

**目标：** 把截图提问从「OCR 读成问句填进输入框」改成「图片作题面/辅助材料的多模态提问」：选图只挂缩略图、可直接发图或附图提问、纯图表能被理解、编辑重发/重新生成可复用原图；最终回答严格以知识库为唯一依据，并为多图做好数据结构准备（本轮界面仍限 1 张）。

**架构：** 前端本地压缩后把图片作为附件数组挂在对话上；`POST /api/ask/image` 校验并落盘图片 → `vision.understand_images` 生成默认问题与知识库检索词 → 复用现有检索链路 → `llm.stream_answer` 把本轮全部图片 + 知识库材料一起交给模型流式回答。消息状态、取图、导出、前端 pending 全部按 `images[]` 建模并兼容旧 `image` 单字段。

**技术栈：** Python 3.11 / FastAPI / OpenAI 兼容客户端 / ChromaDB / 原生 HTML+CSS+JS（零依赖）/ pytest / Node `vm` 真渲染测试。

---

**规格：** `docs/superpowers/specs/2026-12-23-image-vision-qa-design.md`（已提交 `b8f4e8a`）

**工作分支：** `feat/image-vision-qa`（所有任务都在这条分支上；commit 前按仓库约定确认提交信息，不推送）

**常用命令（Windows + 项目 venv，Git Bash 下把反斜杠换成正斜杠即可）：**

```bash
# 聚焦测试（迭代用）
.venv/Scripts/python.exe scripts/verify.py --tests tests/test_vision.py --no-readme-check

# 全量验证（收尾用，退出码 0 才算完）
.venv/Scripts/python.exe scripts/verify.py
```

**仓库纪律提醒（来自 AGENTS.md）：**
- 不要用 PowerShell 5.1 无编码参数读写文本文件；一律用 `edit` / `apply_patch` / `write` 工具。
- 只按路径 `git add <files>`，禁止 `git add -A`。
- 会产出 DOM 的前端行为必须写进 `tests/test_frontend_render.py` 的真渲染用例；`tests/test_frontend.py` 只钉接线。
- 每条新守卫都要做突变确认：改坏实现后守卫必须变红。
- 改完测试条数后运行 `python scripts/sync_readme.py --write`，否则 CI `--check` 会红。

---

## 文件结构

| 文件 | 动作 | 职责 |
| --- | --- | --- |
| `src/config.py` | 修改 | 新增 `IMAGE_MAX_COUNT`（默认 4）；`IMAGE_VISION_MAX_TOKENS` 默认 200 → 400 |
| `src/vision.py` | 重写 | `understand_images(images, user_text="")`：多图 → `{question, search_query}`；删除 `question_from_image` / `NONE` 哨兵 |
| `src/prompts.py` | 修改 | 新增 `IMAGE_QA_SYSTEM_PROMPT_TEMPLATE`；纯文字 `QA_SYSTEM_PROMPT_TEMPLATE` 不改 |
| `src/llm.py` | 修改 | `stream_answer(..., images=None)` 发送图片 content blocks；历史只保留 `role/content`；`resolve_query` 支持 `derived_question` 兜底 |
| `src/server.py` | 修改 | 新 `_image_upload_guard` / `_parse_reuse_images` / `_message_image_refs` / `_with_images_event`；重写 `/api/ask/image`；扩展 `_answer_question` 与 `_chat_stream`；删除 `/api/ask/image/recognize`；`/api/chat` 不再透传 `image`；取图端点兼容 `images[]` |
| `src/templates/index.html` | 修改 | 附件条 DOM/样式；`S.pending` 改 `{images, draft}`、新增 `S.compressing` / `S.editImages`；删 `S.reading`；删 `recognizeImage` / 确认条；新增 `messageImages` / `buildMessageImages` / `attachImage` / `submitPendingImages` / `submitReuseImages`；改 `renderChat` / `exportConv` / `sendMsg` / `regenerateMsg` / `startEditMsg` / `cancelEditMsg` |
| `tests/test_config.py` | 修改 | 图片配置默认值与 env 覆盖 |
| `tests/test_vision.py` | 重写 | 多图识图、关思考、JSON 解析/回退、纯图表、异常 |
| `tests/test_llm.py` | 修改 | 图片 content blocks、图片版提示词、历史清洗、`derived_question` 指代消解 |
| `tests/test_image_question.py` | 重写 | `/api/ask/image` 新契约、多图、reuse/truncate、清理、限流、归属、兼容 |
| `tests/test_frontend.py` | 修改 | 重写图片相关静态接线守卫 |
| `tests/test_frontend_render.py` | 修改 | 重写/新增图片附件、`images` 事件、编辑复用、导出渲染真渲染守卫 |
| `.env.example` | 修改 | `IMAGE_MAX_COUNT`、`IMAGE_VISION_MAX_TOKENS=400`、图片提问说明 |
| `scripts/sync_readme.py` | 修改 | 更新 `src/vision.py` 的 README 结构树说明 |
| `README.md` | 修改 | 更新截图提问功能描述；运行 `sync_readme --write` 同步机械块 |
| `AGENTS.md` | 修改 | 路由数 18 → 17（保持 ≤ 8,000 字符） |
| `docs/verification-map.md` | 修改 | 第 3 行截图提问功能地图更新为多模态链路 |

---

## 任务 0（前置门，不提交）：真实模型能力探测

**文件：**
- 临时脚本写到 `%TEMP%/image-vision-probe/probe.py`（**不入库**，不写进工作区）

**目的：** 验证当前 `deepseek-flash` 真支持「流式回答带图 / 多图 / 关思考 JSON 识图 / 纯图表读数」；任一关键项失败就停下来更新规格，不进入后续任务。

- [ ] **步骤 1：写探测脚本**

```python
# %TEMP%/image-vision-probe/probe.py
import base64, json, sys, time
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(r"D:\Python\ai_rag_project")
sys.path.insert(0, str(ROOT))
from src.config import client, MODEL_NAME

OUT = Path(__file__).resolve().parent

def make_chart(path):
    img = Image.new("RGB", (640, 400), "white")
    d = ImageDraw.Draw(img)
    d.line([(80, 330), (600, 330)], fill="black", width=2)
    d.line([(80, 40), (80, 330)], fill="black", width=2)
    for label, x, h in [("Q1", 120, 60), ("Q2", 220, 110), ("Q3", 320, 240), ("Q4", 420, 150)]:
        d.rectangle([x, 330 - h, x + 70, 330], fill=(70, 130, 200))
        d.text((x + 22, 340), label, fill="black")
        d.text((x + 22, 320 - h), str(h), fill="black")
    d.text((20, 12), "Quarterly Sales (units)", fill="black")
    img.save(path)

def make_question(path):
    img = Image.new("RGB", (640, 220), "white")
    d = ImageDraw.Draw(img)
    d.text((20, 30), "Question: Which quarter had the highest sales?", fill="black")
    d.text((20, 70), "A) Q1   B) Q2   C) Q3   D) Q4", fill="black")
    d.text((20, 120), "Use the attached chart to answer.", fill="black")
    img.save(path)

def data_url(path, mime="image/png"):
    return "data:%s;base64,%s" % (mime, base64.b64encode(path.read_bytes()).decode("ascii"))

chart = OUT / "chart.png"
question = OUT / "question.png"
make_chart(chart)
make_question(question)

assert client is not None, "未配置 API_KEY"
results = {}

# ① 流式回答带一张图（模拟系统提示词要求严格基于参考背景）
t = time.time()
resp = client.chat.completions.create(
    model=MODEL_NAME,
    messages=[
        {"role": "system",
         "content": "你是一个严谨的知识库助手，严格基于【参考背景】回答。\n【参考背景】：Q3 的销量最高，为 240 units。"},
        {"role": "user", "content": [
            {"type": "text", "text": "根据图片和参考背景回答：哪个季度销量最高？"},
            {"type": "image_url", "image_url": {"url": data_url(chart)}}]}],
    temperature=0.2, stream=True)
text = "".join(ch.choices[0].delta.content or "" for ch in resp if ch.choices)
results["stream_one_image"] = {"seconds": round(time.time() - t, 2), "text": text[:200]}
assert "Q3" in text or "第三" in text, results["stream_one_image"]

# ② 一条 user 消息带两张图（题目图 + 图表图）
t = time.time()
resp = client.chat.completions.create(
    model=MODEL_NAME,
    messages=[{"role": "user", "content": [
        {"type": "text", "text": "这两张图里，题目问哪个季度销量最高？只回答选项字母。"},
        {"type": "image_url", "image_url": {"url": data_url(question)}},
        {"type": "image_url", "image_url": {"url": data_url(chart)}}]}],
    temperature=0, stream=True)
text2 = "".join(ch.choices[0].delta.content or "" for ch in resp if ch.choices)
results["stream_two_images"] = {"seconds": round(time.time() - t, 2), "text": text2[:200]}
assert "C" in text2 or "Q3" in text2, results["stream_two_images"]

# ③ 关思考 + max_tokens=400 的 JSON 识图
t = time.time()
resp = client.chat.completions.create(
    model=MODEL_NAME,
    messages=[{"role": "user", "content": [
        {"type": "text", "text": '用户上传了 1 张图片。只输出 JSON：{"question":"...","search_query":"..."}。'
                                 '图片只作题面/辅助信息，不要回答；纯图表也要写出图表主题与关键指标。'},
        {"type": "image_url", "image_url": {"url": data_url(chart)}}]}],
    temperature=0, max_tokens=400,
    extra_body={"thinking": {"type": "disabled"}})
raw = resp.choices[0].message.content or ""
obj = json.loads(raw.strip().removeprefix("```json").removesuffix("```").strip())
results["json_understanding"] = {"seconds": round(time.time() - t, 2), "value": obj}
assert obj.get("question") and obj.get("search_query"), obj

print(json.dumps(results, ensure_ascii=False, indent=2))
```

- [ ] **步骤 2：运行探测**

```bash
.venv/Scripts/python.exe "$TEMP/image-vision-probe/probe.py"
```

预期：三条断言全过；记录延迟与输出。若任一关键项失败（例如多图被拒、流式带图报错、JSON 无法解析），停止执行本计划，先更新 `docs/superpowers/specs/2026-12-23-image-vision-qa-design.md` 的降级方案并重新确认。

---

## 任务 1：配置与多图识图模块（`src/config.py` / `src/vision.py`）

**文件：**
- 修改：`src/config.py:249-258`
- 重写：`src/vision.py`
- 重写：`tests/test_vision.py`
- 修改：`tests/test_config.py`（文件末尾追加）

- [ ] **步骤 1：编写失败的测试**

把 `tests/test_vision.py` **整文件替换**为：

```python
# -*- coding: utf-8 -*-
"""多图识图模块（2026-12-23）。

钉住：
1. 每张图都作为 base64 image_url 按顺序发送；
2. 必须关思考、temperature=0、输出预算来自 config；
3. 模型输出 JSON 可解析；非法 JSON 降级到原始文本；空/全缺字段抛 ValueError；
4. 纯图表没有可读文字也是正常输入，不再有 NONE 哨兵；
5. 异常上抛、缺 API_KEY 给中文错误。
"""
import base64
from types import SimpleNamespace

import pytest

import src.vision as vision

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
JPG = b"\xff\xd8\xff\xe0" + b"1" * 32


def _fake_client(monkeypatch, content='{"question": "q", "search_query": "s"}', boom=False):
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        if boom:
            raise RuntimeError("网关 500")
        return SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content=content))])

    completions = SimpleNamespace(calls=calls, create=create)
    monkeypatch.setattr(vision, "client", SimpleNamespace(
        chat=SimpleNamespace(completions=completions)))
    return completions


def test_reads_question_and_search_query(monkeypatch):
    _fake_client(monkeypatch, '{"question": "图中题目是什么？", "search_query": "霍尔效应"}')
    assert vision.understand_images([(PNG, "image/png")]) == {
        "question": "图中题目是什么？", "search_query": "霍尔效应"}


def test_every_image_is_sent_as_base64_data_url_in_order(monkeypatch):
    comp = _fake_client(monkeypatch)
    vision.understand_images([(PNG, "image/png"), (JPG, "image/jpeg")], "用三点总结")
    content = comp.calls[0]["messages"][0]["content"]
    assert content[0]["type"] == "text"
    assert "用三点总结" in content[0]["text"]
    assert [c["type"] for c in content[1:]] == ["image_url", "image_url"]
    assert content[1]["image_url"]["url"] == (
        "data:image/png;base64," + base64.b64encode(PNG).decode("ascii"))
    assert content[2]["image_url"]["url"] == (
        "data:image/jpeg;base64," + base64.b64encode(JPG).decode("ascii"))


def test_thinking_is_disabled_and_the_budget_comes_from_config(monkeypatch):
    comp = _fake_client(monkeypatch)
    vision.understand_images([(PNG, "image/png")])
    call = comp.calls[0]
    assert call["extra_body"] == {"thinking": {"type": "disabled"}}
    assert call["temperature"] == 0
    assert call["max_tokens"] == vision.IMAGE_VISION_MAX_TOKENS


def test_code_fence_json_is_parsed(monkeypatch):
    _fake_client(monkeypatch, '```json\n{"question": "q", "search_query": "s"}\n```')
    assert vision.understand_images([(PNG, "image/png")]) == {
        "question": "q", "search_query": "s"}


def test_non_json_output_falls_back_to_raw_text(monkeypatch):
    _fake_client(monkeypatch, "请解读这张图表的主要信息")
    assert vision.understand_images([(PNG, "image/png")]) == {
        "question": "请解读这张图表的主要信息",
        "search_query": "请解读这张图表的主要信息",
    }


def test_missing_field_is_filled_from_user_text(monkeypatch):
    _fake_client(monkeypatch, '{"question": "", "search_query": "霍尔效应"}')
    got = vision.understand_images([(PNG, "image/png")], "用三点总结")
    assert got == {"question": "用三点总结", "search_query": "霍尔效应"}


def test_missing_both_fields_raises_value_error(monkeypatch):
    _fake_client(monkeypatch, "{}")
    with pytest.raises(ValueError):
        vision.understand_images([(PNG, "image/png")])


def test_empty_model_output_raises_value_error(monkeypatch):
    _fake_client(monkeypatch, "   ")
    with pytest.raises(ValueError):
        vision.understand_images([(PNG, "image/png")])


def test_empty_images_short_circuits_without_calling_model(monkeypatch):
    comp = _fake_client(monkeypatch)
    with pytest.raises(ValueError):
        vision.understand_images([])
    assert comp.calls == []


def test_pure_chart_is_a_valid_input_without_ocr_text(monkeypatch):
    _fake_client(monkeypatch, '{"question": "请解读这张图表的主要信息", '
                              '"search_query": "季度销量 柱状图 Q3 240"}')
    got = vision.understand_images([(PNG, "image/png")])
    assert "图表" in got["question"]
    assert "柱状图" in got["search_query"]


def test_errors_propagate(monkeypatch):
    _fake_client(monkeypatch, boom=True)
    with pytest.raises(RuntimeError):
        vision.understand_images([(PNG, "image/png")])


def test_missing_api_key_raises_a_readable_error(monkeypatch):
    monkeypatch.setattr(vision, "client", None)
    with pytest.raises(RuntimeError, match="API_KEY"):
        vision.understand_images([(PNG, "image/png")])
```

在 `tests/test_config.py` 末尾追加：

```python
# ── 截认识图配置（2026-12-23）──

def test_image_config_defaults():
    assert config.IMAGE_MAX_COUNT == 4
    assert config.IMAGE_VISION_MAX_TOKENS == 400


def test_image_config_can_be_overridden_by_env(monkeypatch):
    import importlib
    monkeypatch.setenv("IMAGE_MAX_COUNT", "2")
    monkeypatch.setenv("IMAGE_VISION_MAX_TOKENS", "333")
    try:
        reloaded = importlib.reload(config)
        assert reloaded.IMAGE_MAX_COUNT == 2
        assert reloaded.IMAGE_VISION_MAX_TOKENS == 333
    finally:
        monkeypatch.delenv("IMAGE_MAX_COUNT", raising=False)
        monkeypatch.delenv("IMAGE_VISION_MAX_TOKENS", raising=False)
        importlib.reload(config)
```

- [ ] **步骤 2：运行测试确认失败**

```bash
.venv/Scripts/python.exe scripts/verify.py --tests tests/test_vision.py --no-readme-check
.venv/Scripts/python.exe scripts/verify.py --tests tests/test_config.py --no-readme-check
```

预期：`test_vision.py` 失败（`AttributeError: module 'src.vision' has no attribute 'understand_images'` 或导入报错）；`test_config.py` 两条新用例失败（`IMAGE_MAX_COUNT` 不存在、`IMAGE_VISION_MAX_TOKENS == 200`）。

- [ ] **步骤 3：实现配置与识图模块**

在 `src/config.py` 的截图提问配置区（原 `IMAGE_MAX_MB` / `IMAGE_VISION_MAX_TOKENS` 附近）改为：

```python
# 截认识图（2026-12-23）：图片只作题面/辅助信息，知识库是唯一答案依据。
# 单张大小上限不变；一次请求最多几张（新上传 + 复用）。本轮前端只允许附 1 张，
# 后端与测试按数组支持多图。
IMAGE_MAX_MB = int(os.getenv("IMAGE_MAX_MB", "10"))
IMAGE_MAX_BYTES = IMAGE_MAX_MB * 1024 * 1024
IMAGE_MAX_COUNT = int(os.getenv("IMAGE_MAX_COUNT", "4"))
# 识图输出 JSON（question + search_query），关思考后 400 足够；原 200 只够写一条短问句。
IMAGE_VISION_MAX_TOKENS = int(os.getenv("IMAGE_VISION_MAX_TOKENS", "400"))
# 留一个换模型的口子，空 = 沿用 MODEL_NAME（问答与识图用同一个模型）
IMAGE_VISION_MODEL = os.getenv("IMAGE_VISION_MODEL", "").strip()
```

把 `src/vision.py` **整文件替换**为：

```python
# -*- coding: utf-8 -*-
"""把一张或多张截图读成「默认问题 + 知识库检索词」。

图片只作为题面与辅助信息（题目、图表、表格、示意图、已知条件），不负责回答、不引用知识库。
纯图表没有可读文字也是正常输入，不再使用 NONE 哨兵。

调用纪律：
- 必须关思考（`deepseek-flash` 是推理模型，`extra_body={"thinking": {"type": "disabled"}}`）；
- `temperature=0`、`max_tokens=IMAGE_VISION_MAX_TOKENS`；
- 模型返回空内容或解析后字段仍为空 → 抛 `ValueError`；API/网络异常原样上抛，不返回 None。
"""
import base64
import json
import logging

from src.config import (client, MODEL_NAME, IMAGE_VISION_MAX_TOKENS,
                        IMAGE_VISION_MODEL)

logger = logging.getLogger("ai_rag.vision")

_MAX_QUESTION = 300
_MAX_SEARCH_QUERY = 120

_VISION_PROMPT = """用户上传了 {count} 张图片，可能还有一句文字要求。
这些图片只作为题面与辅助信息（题目、图表、表格、示意图、已知条件），不要替用户作答，也不要引用知识库。

请只输出一个 JSON 对象，字段如下：
{{"question": "...", "search_query": "..."}}

规则：
- 必须读完所有图片后再整理；多张图可能是「题目 + 图表/表格/补充条件」，要把关键条件合在一起理解。
- question：用户想通过图片问什么。若用户给了文字要求，以用户要求为准并结合图片补全；若没有文字：图里是题目/问题就整理成可直接作答的问句；图里是图表/内容就生成一个针对该图的默认提问（例如「请解读这张图表的主要信息」）。
- search_query：给知识库检索用的简短查询（不超过 {max_query} 字），保留实体、数字、公式符号、题号、选项要点和范围词（如「第2章」）；纯图表也要写出图表主题、坐标轴/图例/关键指标等可用于检索的词。
- 只输出 JSON，不要 markdown，不要解释。"""


def _strip_code_fence(raw):
    s = (raw or "").strip()
    if s.startswith("```"):
        s = s[3:]
        if s.lower().startswith("json"):
            s = s[4:]
        if s.rstrip().endswith("```"):
            s = s.rstrip()[:-3]
        s = s.strip()
    return s


def _parse_vision_payload(raw, user_text):
    text = _strip_code_fence(raw)
    if not text:
        raise ValueError("识图结果为空")
    question = ""
    search_query = ""
    try:
        obj = json.loads(text)
    except Exception:
        logger.warning("识图返回不是合法 JSON，按原始文本降级: %r", text[:80])
        question = text
    else:
        if isinstance(obj, dict):
            if isinstance(obj.get("question"), str):
                question = obj["question"].strip()
            if isinstance(obj.get("search_query"), str):
                search_query = obj["search_query"].strip()
    hint = (user_text or "").strip()
    if not question:
        question = hint or search_query
    if not search_query:
        search_query = hint or question
    question = question.strip()[:_MAX_QUESTION]
    search_query = search_query.strip()[:_MAX_SEARCH_QUERY]
    if not question or not search_query:
        raise ValueError("识图结果缺少 question/search_query")
    return {"question": question, "search_query": search_query}


def understand_images(images, user_text=""):
    """一组图片 + 可选用户文字 → {"question": str, "search_query": str}。"""
    if client is None:
        raise RuntimeError("未配置 API_KEY：读图需要大模型")
    pairs = []
    for item in images or []:
        if not isinstance(item, (tuple, list)) or len(item) != 2:
            raise ValueError("images 必须是 [(bytes, mime), ...]")
        data, mime = item
        if not data:
            raise ValueError("图片是空的")
        pairs.append((data, mime))
    if not pairs:
        raise ValueError("没有收到图片")

    hint = (user_text or "").strip()
    prompt = _VISION_PROMPT.format(count=len(pairs), max_query=_MAX_SEARCH_QUERY)
    if hint:
        prompt += f"\n\n用户的文字要求（优先满足）：{hint}"
    content = [{"type": "text", "text": prompt}]
    for data, mime in pairs:
        encoded = base64.b64encode(data).decode("ascii")
        content.append({"type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{encoded}"}})

    response = client.chat.completions.create(
        model=IMAGE_VISION_MODEL or MODEL_NAME,
        messages=[{"role": "user", "content": content}],
        temperature=0,
        max_tokens=IMAGE_VISION_MAX_TOKENS,
        extra_body={"thinking": {"type": "disabled"}},
    )
    raw = response.choices[0].message.content or ""
    return _parse_vision_payload(raw, hint)
```

- [ ] **步骤 4：运行测试确认通过**

```bash
.venv/Scripts/python.exe scripts/verify.py --tests tests/test_vision.py --no-readme-check
.venv/Scripts/python.exe scripts/verify.py --tests tests/test_config.py --no-readme-check
```

预期：两个文件全部 PASS。

- [ ] **步骤 5：突变确认（至少两项）**

1. 把 `src/vision.py` 的 `extra_body={"thinking": ...}` 删掉 → `test_thinking_is_disabled_and_the_budget_comes_from_config` 必须变红，确认后恢复。
2. 把 `content.append(...)` 的循环改成只发送第一张图 → `test_every_image_is_sent_as_base64_data_url_in_order` 必须变红，确认后恢复。

- [ ] **步骤 6：Commit**

```bash
git add src/config.py src/vision.py tests/test_vision.py tests/test_config.py
git commit -m "feat(识图): 多图识图理解模块与图片配置"
```

---

## 任务 2：图片版提示词与流式图片回答（`src/prompts.py` / `src/llm.py`）

**文件：**
- 修改：`src/prompts.py`（文件末尾追加 `IMAGE_QA_SYSTEM_PROMPT_TEMPLATE`）
- 修改：`src/llm.py:1-25`（imports）、`resolve_query`、`stream_answer`
- 修改：`tests/test_llm.py`（文件末尾追加新用例）

- [ ] **步骤 1：编写失败的测试**

在 `tests/test_llm.py` 末尾追加（`_Chunk` / `_Choice` 已在本文件定义）：

```python
# ── 图片版生成（2026-12-23）──

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 16
JPG = b"\xff\xd8\xff\xe0" + b"1" * 16


def _capture_stream(monkeypatch, tokens=("答案",)):
    captured = {}

    def create(**kwargs):
        captured.update(kwargs)
        return iter([_Chunk([_Choice(t)]) for t in tokens])

    monkeypatch.setattr(llm.client.chat.completions, "create", create)
    return captured


def test_stream_answer_without_images_keeps_string_content_and_text_prompt(monkeypatch):
    captured = _capture_stream(monkeypatch)
    assert list(llm.stream_answer("问题", "背景", [])) == ["答案"]
    msgs = captured["messages"]
    assert "必须严格基于【参考背景】" in msgs[0]["content"]
    assert msgs[-1] == {"role": "user", "content": "问题"}


def test_image_prompt_forbids_parametric_knowledge_and_keeps_kb_authority():
    prompt = llm.IMAGE_QA_SYSTEM_PROMPT_TEMPLATE
    assert "图片只作为题面与辅助信息" in prompt
    assert "必须严格基于【参考背景】回答" in prompt
    assert "绝不能用模型自身知识补答" in prompt
    assert "【无答案】" in prompt


def test_stream_answer_sends_every_image_as_data_url_blocks(monkeypatch):
    captured = _capture_stream(monkeypatch)
    list(llm.stream_answer("看图", "背景", [],
                           images=[(PNG, "image/png"), (JPG, "image/jpeg")]))
    msgs = captured["messages"]
    assert "图片只作为题面与辅助信息" in msgs[0]["content"]
    blocks = msgs[-1]["content"]
    assert blocks[0] == {"type": "text", "text": "看图"}
    assert blocks[1] == {"type": "image_url", "image_url": {
        "url": "data:image/png;base64," + __import__("base64").b64encode(PNG).decode("ascii")}}
    assert blocks[2]["type"] == "image_url"
    assert blocks[2]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_history_is_sanitized_to_role_and_content_only(monkeypatch):
    captured = _capture_stream(monkeypatch)
    history = [
        {"role": "user", "content": "",
         "images": [{"stored": "a.png", "mime": "image/png"}],
         "derived_question": "图中问什么？", "time": 1},
        {"role": "assistant", "content": "答案",
         "sources": [{"file_name": "a.txt"}], "time": 2},
    ]
    list(llm.stream_answer("追问", "背景", history))
    msgs = captured["messages"][1:-1]
    assert msgs == [
        {"role": "user", "content": "图中问什么？"},
        {"role": "assistant", "content": "答案"},
    ]


def test_resolve_query_reads_derived_question_of_image_only_turn():
    history = [{"role": "user", "content": "", "derived_question": "什么是市盈率"}]
    out = llm.resolve_query("它的公式是什么", history)
    assert "市盈率" in out
```

- [ ] **步骤 2：运行测试确认失败**

```bash
.venv/Scripts/python.exe scripts/verify.py --tests tests/test_llm.py --no-readme-check
```

预期：新用例失败（`IMAGE_QA_SYSTEM_PROMPT_TEMPLATE` 不存在、`stream_answer` 不接受 `images` 关键字、历史消息仍带原字段）。

- [ ] **步骤 3：实现提示词与 LLM 改造**

在 `src/prompts.py` 末尾追加：

```python
# 图片版 QA 提示词（2026-12-23）：图片只做题面与辅助信息，知识库是唯一答案依据。
# 纯文字继续使用 QA_SYSTEM_PROMPT_TEMPLATE（一字不改）。
IMAGE_QA_SYSTEM_PROMPT_TEMPLATE = (
    "你是一个严谨的知识库助手。用户本轮上传了图片，图片只作为题面与辅助信息"
    "（题干、图表、表格、示意图、已知条件），你必须结合图片理解用户问的是什么。\n"
    "要求：\n"
    "1. **必须严格基于【参考背景】回答**。图片里的条件、数据、图表信息可以用于理解问题和推理，"
    "但回答所需的知识必须来自【参考背景】，**绝不能用模型自身知识补答**。\n"
    "2. 先判断【参考背景】能回答到什么程度：\n"
    f"   - 参考背景完全没有涉及这个问题（即使你凭常识或图片本身能得出答案）→ 必须以「{REFUSAL_MARKER}」"
    "开头作答，再简述材料里有什么、缺少什么，不要编造。\n"
    "   - 只回答得了一部分 → 先正常回答能回答的部分并注明来源，再说明哪一部分材料里没有；"
    f"这种情况**不要**写「{REFUSAL_MARKER}」。\n"
    "   - 能完整回答 → 正常回答。\n"
    "3. 回答时尽量引用原文的具体表述，并注明来源：直接用参考背景里【来源：…】给出的文件名"
    "（有页码/工作表名一并写上），例如\"根据《01-财务指标.md》\"。不要自己数\"第X段\"，"
    "也不要编造来源；来源写\"未标注\"时就别写来源。\n"
    "4. 多轮对话结合历史理解指代。\n"
    "\n【参考背景】：\n{context}\n"
)
```

修改 `src/llm.py`：

1. imports 顶部加 `import base64`，并把 prompts 导入改成：

```python
from src.prompts import (QA_SYSTEM_PROMPT_TEMPLATE, IMAGE_QA_SYSTEM_PROMPT_TEMPLATE,
                         REFUSAL_MARKER)
```

2. `resolve_query` 里取上一轮用户消息改为：

```python
    user_msgs = []
    for msg in history or []:
        if not isinstance(msg, dict) or msg.get("role") != "user":
            continue
        content = msg.get("content")
        if not isinstance(content, str) or not content.strip():
            content = msg.get("derived_question")
        if isinstance(content, str) and content.strip():
            user_msgs.append(content)
    if not user_msgs:
        return question
```

3. 在 `stream_answer` 前新增清洗函数，并把 `stream_answer` 改为：

```python
def _history_for_llm(history):
    """只把 role/content 发给模型：绝不把 images/sources/derived_question 等 state 字段带出去。"""
    out = []
    for msg in (history or [])[-5:]:
        if not isinstance(msg, dict) or msg.get("role") not in ("user", "assistant"):
            continue
        role = msg["role"]
        content = msg.get("content")
        if not isinstance(content, str) or not content.strip():
            content = msg.get("derived_question") if role == "user" else ""
        if not isinstance(content, str) or not content.strip():
            if role == "user":
                content = "（图片提问）"
            else:
                continue
        out.append({"role": role, "content": content})
    return out


def _image_data_url(data, mime):
    return "data:%s;base64,%s" % (mime, base64.b64encode(data).decode("ascii"))


def stream_answer(question, context, history, images=None):
    # client 为 None 表示没配 API_KEY（见 config.build_client）。
    if client is None:
        raise LLMStreamError("未配置 API_KEY：请在项目根目录的 .env 中填入 API_KEY 后重启服务")
    has_images = bool(images)
    template = IMAGE_QA_SYSTEM_PROMPT_TEMPLATE if has_images else QA_SYSTEM_PROMPT_TEMPLATE
    system_prompt = template.format(context=context)
    history_messages = _history_for_llm(history)
    if has_images:
        blocks = [{"type": "text", "text": question}]
        for data, mime in images:
            blocks.append({"type": "image_url",
                           "image_url": {"url": _image_data_url(data, mime)}})
        user_message = {"role": "user", "content": blocks}
    else:
        user_message = {"role": "user", "content": question}
    llm_messages = [
        {"role": "system", "content": system_prompt},
        *history_messages,
        user_message,
    ]
    try:
        response = client.chat.completions.create(
            model=MODEL_NAME,
            messages=llm_messages,
            temperature=0.2,
            stream=True
        )
        for chunk in response:
            if not chunk.choices:
                continue
            delta = getattr(chunk.choices[0], "delta", None)
            content = getattr(delta, "content", None)
            if content:
                yield content
    except Exception as e:
        logger.error("LLM 流式调用失败: %s", e)
        raise LLMStreamError(f"调用大模型失败：{e}") from e
```

- [ ] **步骤 4：运行测试确认通过并回归纯文字**

```bash
.venv/Scripts/python.exe scripts/verify.py --tests tests/test_llm.py --no-readme-check
.venv/Scripts/python.exe scripts/verify.py --tests tests/test_chat_flow.py --no-readme-check
```

预期：`test_llm.py` 全 PASS；`test_chat_flow.py` 仍全 PASS（纯文字行为逐位不变）。

- [ ] **步骤 5：突变确认**

把 `IMAGE_QA_SYSTEM_PROMPT_TEMPLATE` 中「绝不能用模型自身知识补答」删掉 → `test_image_prompt_forbids_parametric_knowledge_and_keeps_kb_authority` 必须变红；恢复。再把 `_history_for_llm` 改回 `history[-5:]` 原始 dict → `test_history_is_sanitized_to_role_and_content_only` 必须变红；恢复。

- [ ] **步骤 6：Commit**

```bash
git add src/prompts.py src/llm.py tests/test_llm.py
git commit -m "feat(问答): 图片版生成提示词与流式图片输入"
```

---

## 任务 3：后端多模态图片提问接口（`src/server.py` / `tests/test_image_question.py`）

**文件：**
- 修改：`src/server.py`（imports、`_sanitize_messages`、`get_conv_image`、图片 helper/guard、`ask_image`、`_with_images_event`、`_answer_question`、`_chat_stream`、`chat`）
- 重写：`tests/test_image_question.py`

**核心约束（必须全部满足）：**
- 删除 `POST /api/ask/image/recognize` 与 `_with_question_event`；
- `POST /api/ask/image` 收 `images[]` + 可选 `text`（+ `truncate_to` / `reuse_images`），不再收 `question`；
- 没有知识库文件仍 400「请先上传文件」；
- 识图失败且无用户文字 → 502；有用户文字 → 用文字检索并仍带图回答；
- 检索为空 → 400「未找到相关内容」，不生成回答、不落消息、删除本次新落盘图；
- 图片只作题面/辅助信息，最终回答仍走知识库唯一依据的 `stream_answer`（图片经 `image_blocks` 传入）；
- `images` 事件在流最前面；`sources` / `refused` 语义不变；`/api/chat` 不再读取 `image`；
- 旧 `image` 字段只读兼容（取图、复用、清理）。

- [ ] **步骤 1：重写 `tests/test_image_question.py`（先写失败测试）**

用下面的完整内容替换 `tests/test_image_question.py`：

```python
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
```

- [ ] **步骤 2：运行新测试确认失败**

```bash
.venv/Scripts/python.exe scripts/verify.py --tests tests/test_image_question.py --no-readme-check
```

预期：大量失败（旧端点仍在、旧契约还在、`understand_images` 未被 `server` 导入、没有 `images` 事件、没有 `_message_image_refs` 等）。

- [ ] **步骤 3：修改 `src/server.py`**

按下面顺序修改：

**1) imports（`src/server.py:14-27` 附近）：**

把
```python
from src.config import (logger, MAX_UPLOAD_BYTES, MAX_UPLOAD_MB, HOST, PORT,
                        UPLOAD_DIR, IMAGE_MAX_BYTES, IMAGE_MAX_MB)
```
改为
```python
from src.config import (logger, MAX_UPLOAD_BYTES, MAX_UPLOAD_MB, HOST, PORT,
                        UPLOAD_DIR, IMAGE_MAX_BYTES, IMAGE_MAX_MB, IMAGE_MAX_COUNT)
```
把
```python
from src.vision import question_from_image
```
改为
```python
from src.vision import understand_images
```

**2) `_sanitize_messages`（`src/server.py` 约 183 行）：**

```python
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
```

**3) 取图端点 `get_conv_image`（`src/server.py` 约 871 行）：**

把原来的 `used = {m["image"]...}` 那段替换为：

```python
    used = _message_image_refs(conv.get("messages") or [])
    if stored_name not in used:
        return JSONResponse({"error": "图片不存在"}, status_code=404)
```

**4) 图片 helper、guard、识图事件与 `ask_image`（替换 `src/server.py` 约 936-1120 行整段）：**

删除 `_image_upload_guard` 旧实现、`ask_image_recognize` 路由、`_with_question_event`、旧 `ask_image`，换成：

```python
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
    for ref in reuse_refs:
        path = _original_path(sid, conv_id, ref["stored"])
        if not path or not os.path.isfile(path):
            return JSONResponse({"error": "图片不存在"}, status_code=400)
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except OSError:
            return JSONResponse({"error": "图片不存在"}, status_code=400)
        reuse_items.append({"data": data, "stored": ref["stored"], "mime": ref["mime"]})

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
```

**5) `_answer_question`（替换原函数，约 `src/server.py:1358-1446`）：**

```python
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
```

**6) `_chat_stream`（改签名与调用 `stream_answer` 的地方）：**

把签名改为：

```python
def _chat_stream(sid, conv_id, question, context, history, sources=None,
                 searched_files=0, coverage=None, images=None):
```

把循环入口：

```python
            for token in stream_answer(question, context, history):
```

改为（保持纯文字 3 参数调用，兼容现有测试里的 `lambda q,c,h`）：

```python
            tokens = (stream_answer(question, context, history, images=images)
                      if images else stream_answer(question, context, history))
            for token in tokens:
```

**7) `chat()`（`src/server.py:1447` 附近）：**

删除：

```python
    # image 只在「编辑重发一条图片提问」时由前端带回来：纯透传落盘，这里绝不读图。
    image = _image_payload(data.get("image"))
```

并把返回改为：

```python
    return await _answer_question(sid, sess, conv_id, question,
                                  truncate_to=truncate_to, request=request)
```

- [ ] **步骤 4：运行聚焦测试并回归纯文字链路**

```bash
.venv/Scripts/python.exe scripts/verify.py --tests tests/test_image_question.py --no-readme-check
.venv/Scripts/python.exe scripts/verify.py --tests tests/test_chat_flow.py --no-readme-check
.venv/Scripts/python.exe scripts/verify.py --tests tests/test_refusal.py --no-readme-check
.venv/Scripts/python.exe scripts/verify.py --tests tests/test_answerability.py --no-readme-check
.venv/Scripts/python.exe scripts/verify.py --tests tests/test_async_blocking.py --no-readme-check
```

预期：全部 PASS。若失败，先修实现，不要改测试来迁就旧行为。

- [ ] **步骤 5：突变确认（至少四项）**

1. 删掉 `ask_image` 里 `if not isinstance(response, StreamingResponse):` 的删新图循环 → `test_retrieval_empty_400_deletes_new_images` 必须变红；恢复。
2. 把 `_answer_question` 里 `truncate_to is not None` 的孤儿清理删掉 → `test_truncate_reuse_keeps_reused_and_cleans_orphan_images` 必须变红；恢复。
3. 把 `_message_image_refs` 改成只读旧 `image` → `test_get_image_rejects_unreferenced_and_dirty_messages` 里新 `images[]` 取图用例必须变红；恢复。
4. 把 `chat()` 里的 `image` 透传加回来 → `test_chat_ignores_image_field_and_never_emits_images_event` 必须变红；恢复。

- [ ] **步骤 6：Commit**

```bash
git add src/server.py tests/test_image_question.py
git commit -m "feat(接口): 图片提问改为多图识图 + 知识库唯一依据"
```

---

## 任务 4：前端多模态附件、发送与编辑复用（`src/templates/index.html` + 前端测试）

**文件：**
- 修改：`src/templates/index.html`（CSS、`#imageBar` DOM、`S` 状态、图片相关函数、`renderChat`、`exportConv`、`sendMsg`、`regenerateMsg`、`startEditMsg`、`cancelEditMsg`、`onDrop`、`onPaste`、`bindEvents`）
- 修改：`tests/test_frontend.py`（替换图片静态守卫）
- 修改：`tests/test_frontend_render.py`（删除旧识别/待定条 harness，新增附件/多图提交/复用 harness）

**前端总原则：**
- 选图只做本地压缩 + 挂缩略图，**绝不写输入框**；
- 输入框完全归用户：`×` 移除图片不清空文字，切换对话只保存/恢复 pending 的 `draft`；
- 删除 `recognizeImage`、`showReadingBar`、`S.reading`、`imageBarText`、`S.editImage`、旧确认条全部文案；
- `images` 事件就地替换全部缩略图，流式期间不调 `renderChat()`；
- 待提交/渲染/导出/编辑/重新生成全按 `images` 数组（兼容旧 `m.image`）。

### 4.1 先清理旧测试与旧符号

- [ ] **步骤 1：清理 `tests/test_frontend.py`**

1. 删除整个函数 `test_edit_resend_carries_the_original_image`（旧 `S.editImage` 守卫）。
2. 删除 `test_switching_conversation_clears_edit_state` 注释里关于 `S.editImage` 的两句（断言不动）。
3. 从 `# ── 截图提问入口（2026-11-30）──` 到文件末尾**整段替换**为下面的新静态守卫（文件里这一块是最后一段，替换后 EOF）：

```python
# ── 截图识图提问入口（2026-12-23）──
# 图片是题面/辅助信息：选图只挂缩略图不写输入框；可只发图，也可附图提问；
# 最终回答仍以知识库为唯一依据。旧的两段式识别/确认已删除。

def test_image_question_entry_exists():
    html = _html()
    assert re.search(r'<button[^>]*id="imageBtn"', html), "缺少附图提问按钮"
    tag = re.search(r'<input[^>]*id="imageInput"[^>]*>', html).group(0)
    assert "image/png" in tag and "image/jpeg" in tag and "image/webp" in tag
    assert "multiple" not in tag, "本轮界面一次只收一张图"


def test_image_is_compressed_before_upload():
    src = _source_between("const IMAGE_MAX_EDGE", "function isImageFile")
    assert "1600" in src and "0.85" in src
    assert "IMAGE_MAX_EDGE / longEdge" in src
    assert "'image/jpeg', IMAGE_QUALITY" in src
    assert "canvas" in src and "toBlob" in src


def test_compress_image_always_settles():
    src = _source_between("function compressImage", "function userBubbleNode")
    assert src.count("try {") >= 2
    assert "catch (e) { reject(e); }" in src
    assert "reject(new Error('这张图片读不出来'))" in src


def test_paste_and_drop_split_images_from_files():
    drop = _source_between("function onDrop", "function onPaste")
    paste = _source_between("function onPaste", "function bindEvents")
    for name, src in (("onDrop", drop), ("onPaste", paste)):
        assert "isImageFile" in src, f"{name} 要先判是不是图片"
        assert "attachImage(" in src, f"{name} 里图片走 attachImage"
        assert "uploadFiles(others)" in src, f"{name} 里非图片文件仍走入库"
        assert "files.filter" in src


def test_attach_image_never_writes_the_input_and_captures_cid():
    src = _source_between("async function attachImage", "function restorePendingAfterFailure")
    assert "const cid = S.activeCid" in src
    assert re.search(r"S\.pending\[cid\]", src)
    assert not re.search(r"\binp\.value\s*=", src), "attachImage 绝不许改输入框"
    assert "MAX_PENDING_IMAGES" in src, "必须有前端待提交上限"
    assert "S.compressing" in src, "本地压缩期间必须打 compressing 标记"
    assert "cancelEditMsg(true)" in src, "选图要退出编辑历史态"


def test_image_bar_is_a_thumbnail_list_without_recognized_text():
    html = _html()
    assert 'id="imageBarThumbs"' in html, "附件条要能渲染多张缩略图"
    assert 'id="discardImageBtn"' in html
    assert 'id="imageBarText"' not in html, "旧的「图片已识别」文案必须删掉"
    assert 'id="imageBarThumb"' not in html, "旧单图 img 元素必须删掉"
    assert "图片已识别" not in html and "正在识别图片" not in html


def test_user_bubble_renders_images_array_and_legacy_image():
    src = _source_between("function imageUrl", "function renderChat")
    assert "function messageImages" in src
    assert "function buildMessageImages" in src
    assert "Array.isArray(m.images)" in src
    assert "m.image" in src, "旧单图字段必须读兼容"
    chat = _source_between("function renderChat", "const QUICK_PROMPTS")
    assert "buildMessageImages(m, S.activeCid)" in chat
    assert "if (m.content)" in chat, "空 content 不许画空文本块"
    assert "txt.textContent = m.content" in chat, "正文仍走 textContent"


def test_image_url_is_built_from_the_session_and_stored_name():
    src = _source_between("function imageUrl", "function messageImages")
    assert "/images/" in src
    assert "encodeURIComponent(stored)" in src
    assert "encodeURIComponent(convId)" in src
    assert "encodeURIComponent(S.sid)" in src
    build = _source_between("function buildMessageImages", "function renderChat")
    assert "imageUrl(img.stored, convId)" in build
    assert "img.localUrl" in build


def test_export_marks_every_image_without_embedding_base64():
    src = _source_between("function exportConv", "// ── 事件绑定")
    assert "messageImages(m)" in src, "导出必须遍历图片数组"
    assert "原图" in src
    assert "base64" not in src


def test_submit_uses_plural_images_and_optional_text():
    src = _source_between("async function submitPendingImages", "async function submitReuseImages")
    assert "form.append('images'" in src, "必须用复数 images 字段"
    assert "form.append('text'" in src
    assert "/api/ask/image" in src
    assert "/api/chat" not in src
    assert "/api/ask/image/recognize" not in src
    assert "if (!text) return" not in src, "纯图片（空文字）必须允许提交"


def test_images_event_swaps_all_thumbnails_in_place():
    src = _source_between("async function submitPendingImages", "async function submitReuseImages")
    branch = _source_between("d.type==='images'", "d.type==='sources'")
    assert "localMsg.images" in branch
    assert "querySelectorAll('.msg-image')" in branch
    assert "revokeObjectURL" in branch
    assert "renderChat()" not in branch, "流式期间换地址不许重绘"


def test_drop_pending_image_keeps_user_text():
    src = _source_between("function dropPendingImage", "function stopStream")
    assert "discardPending(cid)" in src
    assert "hidePendingBar()" in src
    assert not re.search(r"inp\.value\s*=", src), "× 不许清空用户输入框"
    assert "inp.value = ''" not in src


def test_edit_and_regenerate_reuse_stored_images():
    edit = _source_between("function startEditMsg", "function cancelEditMsg")
    assert "messageImages(m)" in edit and "S.editImages" in edit
    cancel = _source_between("function cancelEditMsg", "function copyText")
    assert "S.editImages = []" in cancel
    assert cancel.index("S.editImages = []") < cancel.index("editIndex === null")
    regen = _source_between("function regenerateMsg", "function startEditMsg")
    assert "messageImages(msgs[ui])" in regen
    assert "submitReuseImages" in regen
    reuse = _source_between("async function submitReuseImages", "function dropPendingImage")
    assert "form.append('reuse_images'" in reuse
    assert "form.append('truncate_to'" in reuse
    assert "/api/ask/image" in reuse
    send = _source_between("async function sendMsg(opts)", "function buildCoverageTag")
    assert "carriedImage" not in send and "body.image" not in send and "S.editImage" not in send


def test_bind_events_wires_attach_image_and_discard():
    src = _source_between("function bindEvents", "init();")
    assert "$('discardImageBtn').addEventListener('click', dropPendingImage)" in src
    assert "$('imageBtn').addEventListener('click', () => $('imageInput').click())" in src
    assert "$('imageInput').addEventListener('change'" in src
    assert "attachImage(f)" in src


def test_send_entry_points_route_through_dispatch_send():
    disp = _source_between("function dispatchSend", "function handleKey")
    assert "submitPendingImages()" in disp
    assert "submitReuseImages(" in disp
    assert "pendingImageCount(S.activeCid)" in disp
    keys = _source_between("function handleKey", "function sendOrStop")
    assert "dispatchSend()" in keys
    assert "S.compressing" in keys
    assert "S.reading" not in keys
    send = _source_between("function sendOrStop", "// ── 图片提问")
    assert "dispatchSend()" in send


def test_no_legacy_recognize_symbols_remain():
    html = _html()
    for dead in (r"/api/ask/image/recognize", r"recognizeImage", r"showReadingBar",
                 r"S\.reading", r"imageBarText"):
        assert not re.search(dead, html), f"旧符号必须删干净：{dead}"
    assert not re.search(r"S\.editImage\b", html), "旧的 S.editImage 必须删干净（不能误伤 S.editImages）"


def test_conversation_activation_hands_off_pending_in_every_entry():
    """切对话收口（既有守卫保留）：四个入口都走 activateConversation，S.activeCid 只许两处写。"""
    helper = _source_between("function activateConversation", "function createNewConv")
    assert "onLeaveConversation(S.activeCid)" in helper
    assert "S.activeCid = id" in helper
    assert "onEnterConversation(id)" in helper

    new_conv = _source_between("function createNewConv", "async function switchConv")
    assert "activateConversation(null)" in new_conv
    switch = _source_between("async function switchConv", "function startEdit")
    assert "activateConversation(id)" in switch
    delete = _source_between("function confirmDelete", "async function handleFileSelect")
    assert "activateConversation(" in delete
    assert "discardPending(id)" in delete
    upload = _source_between("async function uploadFiles", "// ── 上传进度卡")
    assert "activateConversation(cid)" in upload

    writes = re.findall(r"S\.activeCid\s*=(?!=)", _html())
    assert len(writes) == 2, f"S.activeCid 只许 loadState 与 activateConversation 写，实际 {len(writes)} 处"


def test_quick_prompts_route_through_dispatch_send():
    src = _source_between("function renderEmptyChat", "function buildMsgActions")
    assert "dispatchSend({ text: q })" in src
    assert "sendMsg({ text: q })" not in src
```

### 4.2 清理 `tests/test_frontend_render.py` 的旧图片块

- [ ] **步骤 2：删除以下旧块（整段删除，保留同文件其他非图片测试）**

删除这些 `HARNESS` 常量、fixture 与测试函数：

- `IMAGE_HARNESS` / `rendered_image` / `test_message_image_links_to_the_escaped_image_endpoint` / `test_message_image_prefers_the_local_blob_url` / `test_message_image_returns_null_for_payloads_without_a_usable_source`
- `PENDING_HARNESS` / `rendered_pending` / 它的 13 条测试（从 `test_pending_is_kept_per_conversation` 到 `test_shift_enter_never_submits`）
- `RECOGNIZE_HARNESS` / `rendered_recognize` / 它的 8 条测试（从 `test_picking_another_image_replaces_the_pending_one` 到 `test_recognize_compress_failure_revokes_preview_and_restores_bar`）
- `READING_GUARD_HARNESS` / `rendered_reading_guards` / `test_reading_blocks_send_edit_and_regenerate_without_touching_state`
- **保留** `BUBBLE_HARNESS` 与它的 2 条 `userBubbleNode` 测试（函数未改）。

### 4.3 新增 / 更新真渲染 harness 与测试

按下面清单改造 `tests/test_frontend_render.py`。每个 harness 都沿用现有 `_extract_function` + Node `vm` 方式；**只抽取函数，不复制实现**。

- [ ] **步骤 3：替换 / 新增 harness 与用例**

| 新/改 harness | 抽取的真实函数 | 种子与桩（必须完全一致） | 测试名与断言 |
| --- | --- | --- | --- |
| `MESSAGE_IMAGES_HARNESS`（替换 `IMAGE_HARNESS`） | `imageUrl`、`messageImages`、`buildMessageImages` | DOM `createElement` 支持 `appendChild`、`className`、`href`、`src`、`alt`、`loading`、`children`、`querySelector`；`S.sid='sid1'` | `test_message_images_links_array_items_in_order`：`buildMessageImages({images:[{stored:'a b.png',mime:'image/png'},{stored:'c.png',mime:'image/png'}]}, 'c1')` 返回容器，`children.length==2`，href 依次含 `a%20b.png`/`c.png`、`?session_id=sid1`、`href` 不出现未转义空格；`test_message_images_supports_legacy_single_image`：`{image:{stored:'old.png'}}` → 1 个链接；`test_message_images_returns_null_for_empty_or_bad_sources`：`{}`、`{images:[]}`、`{images:[{stored:''}]}`、`{images:[null]}` 全部 `null`；`test_message_images_prefers_local_blob_url`：`{images:[{localUrl:'blob:1',stored:'a.png'}]}` href 为 `blob:1` 且不含 `/images/` |
| `ATTACH_HARNESS`（新增） | `pendingOf`、`pendingImageCount`、`discardPending`、`savePendingText`、`restorePendingText`、`showPendingBar`、`hidePendingBar`、`attachImage`、`restorePendingAfterFailure`、`dropPendingImage`、`onLeaveConversation`、`onEnterConversation`、`updateSend`、`dispatchSend`、`handleKey` | `const MAX_PENDING_IMAGES = 1;`；`URL` 记录 revoke/create；`document.createElement(tag)` 返回 `{tag,className:'',src:'',alt:'',children:[],appendChild(c){this.children.push(c)}}`（`showPendingBar` 渲染缩略图要用）；`els`：`msgInput{value,style,focus(){}}`、`sendBtn{disabled:false,textContent:'↑',classList}`、`imageBar{classList}`、`imageBarThumbs{children:[], set innerHTML(v){this.children=[]}, appendChild(c){this.children.push(c)}}`、`discardImageBtn{}`、`editBar{classList}`；`compressImage` 可配置 resolve/reject/deferred；桩：`toast`、`autoResize`、`cancelEditMsg`、`submitPendingImages`、`submitReuseImages`、`sendMsg`、`setSending`、`stopStream`；`S` 含 `activeCid:'c1', isStreaming:false, compressing:null, pending:{}, editIndex:null, editImages:[], convs:{c1:{files:['a.pdf'],messages:[]},c2:{files:['b.pdf'],messages:[]}}` | `test_attach_only_does_not_touch_input_and_enables_send`：`els.msgInput.value=''`，`await attachImage({type:'image/png'})` 后 `S.pending.c1.images.length==1`、`objectUrl=='blob:new'`、输入框仍 `''`、`sendBtn.disabled===false`、附件条移除 hidden、`imageBarThumbs.children[0].src=='blob:new'`；`test_attach_rejects_without_kb_files`：conv `files:[]` → toast 含「请先上传文件」、无 pending；`test_attach_rejects_over_cap`：先种 1 张 pending 再 attach → toast 含「当前一次只能附一张图片」、仍 1 张；`test_compressing_blocks_send_and_attach`：`S.compressing={cid:'c1'}` → `updateSend` 后 `sendBtn.disabled===true && textContent==='↑'`；`await attachImage(...)` toast 含「图片处理中」；`dispatchSend()`/`handleKey` 不触发任何提交；`test_compression_failure_keeps_state_and_toasts`：`compressImage` reject `new Error('压缩失败')` → toast「压缩失败」、无 pending；`test_attach_writes_to_captured_conversation_after_switch`：用 deferred 压缩，发起后把 `S.activeCid='c2'`，resolve → `S.pending.c1.images.length==1`、`S.pending.c2===undefined`、`imageBar` 仍 hidden（因为当前在 c2）；`test_discard_image_keeps_user_text`：种 pending（`objectUrl:'blob:1'`）+ `els.msgInput.value='用户问题'`，`dropPendingImage()` → 输入框仍 `'用户问题'`、pending 无、`revoked==['blob:1']`、bar hidden、`sendBtn.disabled===false`（仍有文字）；`test_leave_and_enter_saves_draft_and_restores_attachments`：种 `S.pending.c1={images:[{blob:'B',objectUrl:'blob:1'}],draft:'改过的要求'}`，`els.msgInput.value='改过的要求'`；`onLeaveConversation('c1')` → `draft=='改过的要求'`、输入框 `''`、bar hidden；`els.msgInput.value='C2 草稿'`；`onEnterConversation('c1')` → 输入框 `'改过的要求'`、bar 可见、thumb src `'blob:1'`；`test_no_pending_leave_enter_keeps_draft`：无 pending 时输入框不被碰；`test_enter_with_empty_text_submits_pending_image`：pending 1 张 + 输入框空，`updateSend` 后按钮可用，`handleKey(Enter)` → `submitPendingImages` 被调 1 次；`test_empty_input_without_image_keeps_send_disabled`：无文字无图片 `updateSend` 后 `sendBtn.disabled===true`；`test_shift_enter_never_submits`：Shift+Enter 不调 `submitPendingImages` 也不调 `sendMsg`；`test_edit_image_only_message_enables_send_with_empty_text`：`S.editIndex=0, S.editImages=[{stored:'a.png',mime:'image/png'}], els.msgInput.value=''` 时 `updateSend()` 后 `sendBtn.disabled===false` |
| `KEYS_HARNESS`（更新） | `pendingOf`、`pendingImageCount`、`dispatchSend`、`updateSend`、`handleKey`、`sendOrStop` | `S.pending.c1={images:[{blob:'B',objectUrl:'blob:1'}],draft:''}`；桩 `submitPendingImages(){sent.push('image')}`、`sendMsg(){sent.push('text')}`、`stopStream(){sent.push('stop')}`；`els.sendBtn` 带 `classList.toggle/add/remove` | `test_enter_submits_image_with_pending_even_without_text`：空输入 + pending，Enter → `['image']`；无 pending → `['text']`；`test_send_button_submits_image_with_pending`：点击同口径；`test_compressing_blocks_enter_and_button`：`S.compressing={cid:'c1'}` → 两者都不提交 |
| `SUBMIT_HARNESS`（更新，针对 `submitPendingImages`） | `pendingImageCount`、`pendingOf`、`restorePendingAfterFailure`、`submitPendingImages` | `rec={images:[{blob:'BLOB1',objectUrl:'blob:1'},{blob:'BLOB2',objectUrl:'blob:2'}],draft:''}`；`FormData` 实现 `append(k,v,name)` 记录到 `appends`；`fetch` 可配置；`node.querySelectorAll('.msg-image')` 返回 2 个 link 桩（`href` setter 记录 `rendersAtHref`，`querySelector('img')` 返回 img 桩）；SSE 成功样例含 `{"type":"images","images":[{"stored":"a.png","mime":"image/png"},{"stored":"b.jpg","mime":"image/jpeg"}]}` 与 `{"type":"token","content":"答案"}` | `test_submit_posts_plural_images_and_optional_empty_text`：`els.msgInput.value=''`，发起后 `appends` 里两条 `['images', blob, 'shot.jpg']`、`['text','']`、`['session_id','sid1']`、`['conv_id','c1']`，无 `question` 字段，URL 是 `/api/ask/image`；`test_images_event_swaps_all_thumbnails_without_rerender`：成功后 `messages[0].images==[{stored:'a.png',mime:'image/png'},{stored:'b.jpg',mime:'image/jpeg'}]`、两个 link.href 依次为 `/api/conversations/c1/images/a.png` / `b.jpg`、两个 img.src 同步、`revoked==['blob:1','blob:2']`、`rendersAtHref===1`、最终 messages 长度 2、assistant content `'答案'`、`isStreaming===false`、pending 未恢复；`test_http_400_restores_images_and_text_without_empty_assistant_row`：`!r.ok` + `{error:'未找到相关内容'}` → `revoked==[]`、`S.pending.c1===rec`、输入框恢复用户文字（用 `'用户要求'` 种子）、messages 0、toasts `['未找到相关内容']`、无空 AI 行、`isStreaming===false`；`test_network_error_and_abort_before_headers_restore_pending`：两种异常都恢复 pending、移除乐观消息、不 revoke、正确 toast（网络错误用异常消息，AbortError 用「已停止生成」）；`test_stream_error_after_commit_does_not_restore_pending`：messages 长度 1、aib 含错误、pending 不恢复、`isStreaming===false`；`test_failure_after_conversation_deleted_revokes_all_blobs_and_does_not_recreate_pending`：fetch 期间 `delete S.convs.c1`，失败后 `revoked==['blob:1','blob:2']`、无 pending、新对话草稿不动 |
| `SWITCH_HARNESS`（更新） | `pendingOf`、`discardPending`、`savePendingText`、`restorePendingText`、`showPendingBar`、`hidePendingBar`、`onLeaveConversation`、`onEnterConversation`、`messageImages`、`startEditMsg` | `S.pending.c1={images:[{blob:'B',objectUrl:'blob:1'}],draft:''}`；`document.createElement` 与 `els.imageBarThumbs` 按 `ATTACH_HARNESS`；`S.editImages=[]`；**移除** `S.reading` / `showReadingBar` 所有分支与断言 | `test_leaving_a_conversation_with_pending_saves_the_draft`：`savedText=='框里的文字'`、输入框 `''`、hide 被调；`test_returning_restores_the_draft_and_thumbnails`：输入框恢复、bar 可见、thumb src `'blob:1'`；`test_a_conversation_without_pending_keeps_its_draft`；`test_editing_history_discards_the_pending_image`：`startEditMsg(0)` 后 pending 无、`revoked==['blob:2']`、toast 含「放弃」、`S.editIndex===0`、`S.editImages` 为消息图片数组（旧 `image:null` 时为 `[]`） |
| `CONVERSATION_HARNESS`（更新） | 同原列表，但**删去** `showReadingBar`，`pending` 与 `els` 按 `ATTACH_HARNESS` 新形状 | 种子 `S.pending.c1={images:[{blob:'B1',objectUrl:'blob:1'}],draft:''}` 等；`document.createElement` 与 `els.imageBarThumbs` 按 `ATTACH_HARNESS`；`backThumb` 改读 `els.imageBarThumbs.children[0].src` | 原 6 条测试语义保留：`afterNewSavedText` 改断言 `S.pending.c1.draft`；`delRevoked` 期望 `['blob:del']`；`delOtherRevoked==['blob:c2']`；`switchBackThumb=='blob:sw'`；没有 pending 时草稿不动；删除当前对话后输入框清空（走 onLeave 保存草稿后清框） |
| `COMPRESSING_GUARD_HARNESS`（替换 `READING_GUARD_HARNESS`） | `sendMsg`、`startEditMsg`、`regenerateMsg` | `S={activeCid:'c1',isStreaming:false,compressing:{cid:'c1'},editIndex:null,editImages:[],pending:{c1:{images:[{blob:'B',objectUrl:'blob:pending'}],draft:''}},convs:{c1:{files:['a.pdf'],messages:[{role:'user',content:'旧提问',images:[]},{role:'assistant',content:'旧回答'}]}}}`；桩 `toast` 收集消息、`$`、`autoResize`、`updateSend`、`hidePendingBar`、`cancelEditMsg`、`pendingOf`（需提取） | `test_compressing_blocks_send_edit_and_regenerate`：三个入口都早退、状态与 pending 不变、各 toast 含「图片处理中」 |
| `DISPATCH_HARNESS`（更新） | `pendingOf`、`pendingImageCount`、`dispatchSend` | `S` 含 `pending:{c1:{images:[{blob:'B',objectUrl:'blob:p'}],draft:''}}, editIndex:null, editImages:[], isStreaming:false, compressing:null`；桩 `submitPendingImages` 记 `'submit'`、`submitReuseImages(ui,text,imgs)` 记 `'reuse'`、`sendMsg(opts)` 记 `'send'` | `test_dispatch_send_routes_pending_image`：带快捷文字时先填框再 `submitPendingImages`；不带文字不动框；`test_dispatch_send_without_pending_keeps_text_behavior`；`test_dispatch_send_routes_edit_mode_images_to_reuse`：`editIndex=0, editImages=[{stored:'a.png',mime:'image/png'}]` → 调 `submitReuseImages(0,'原草稿',editImages)`；`test_dispatch_send_blocked_while_compressing`：`S.compressing={cid:'c1'}` 无调用 |
| `REGENERATE_HARNESS`（更新） | `pendingOf`、`discardPending`、`messageImages`、`regenerateMsg` | 消息含一条带 `images:[{stored:'a.png',mime:'image/png'}]` 的 user 消息和一条带旧 `image` 的 user 消息；桩 `submitReuseImages(ui,text,imgs)` 记调用、`sendMsg(opts)` 记调用、`hidePendingBar`、`updateSend`、`toast`；`S.pending.c1={images:[{blob:'B',objectUrl:'blob:pending'}],draft:''}` | `test_regenerate_discards_pending_without_clearing_user_draft`：pending 丢弃、revoke、toast、输入框草稿保留；`test_regenerate_routes_image_message_to_reuse`：`submitReuseImages` 收到 `(ui, content, images)`；`test_regenerate_routes_text_message_to_send_without_image`：`sendMsg` 的 opts 只有 `{text, truncateTo}`；无 pending 时无 revoke/toast |
| `REUSE_SUBMIT_HARNESS`（新增） | `pendingOf`、`discardPending`、`hidePendingBar`、`messageImages`、`startEditMsg`、`cancelEditMsg`、`submitReuseImages` | `S` 含 `activeCid:'c1', isStreaming:false, compressing:null, editIndex:null, editImages:[], pending:{}, convs:{c1:{files:['a.pdf'], messages:[{role:'user',content:'原提问',images:[{stored:'a.png',mime:'image/png'}]},{role:'assistant',content:'原回答'}]}}`；`FormData` 记录 append；`fetch` 可控；DOM 桩同 `SUBMIT_HARNESS`；桩 `renderChat`、`appendStreamMsg`、`toast`、`setSending`、`sendMsg`、`updateSend`、`autoResize`、`showCoverageTag`、`showRefusedTag`、`toMd`、`enhanceCodeBlocks`、`scrollDown`、`$`、`esc` | `test_start_edit_sets_edit_images_for_new_and_legacy_messages`：新 `images` 与旧 `image` 都能让 `S.editImages` 有值，`cancelEditMsg(false)` 即使在 `editIndex===null` 时也把 `S.editImages` 清空；`test_submit_reuse_posts_reuse_images_and_truncate_to_without_files`：`submitReuseImages(0,'改过的要求',imgs)` 的 FormData 有 `reuse_images`（JSON 含 `a.png`）、`truncate_to='0'`、`text='改过的要求'`、`session_id`、`conv_id`，无任何 `images` 文件字段，URL `/api/ask/image`；`test_submit_reuse_http_error_restores_message_snapshot`：返回 400 → 消息恢复成原 2 条、AI 气泡移除、toast 错误；`test_submit_reuse_success_persists_assistant_and_user_images`：SSE token → 最终 2 条消息，user images 为 stored 形态、assistant content 正确 |

> `SUBMIT_HARNESS` / `REUSE_SUBMIT_HARNESS` 的 stubs 必须覆盖被抽取函数的所有自由变量：`URL`、`FormData`、`fetch`、`toast`、`setSending`、`updateSend`、`autoResize`、`hidePendingBar`、`showPendingBar`、`restorePendingAfterFailure`/`showCoverageTag`/`showRefusedTag`、`userBubbleNode`、`appendStreamMsg`、`renderChat`、`toMd`、`enhanceCodeBlocks`、`scrollDown`、`esc`、`imageUrl`、`cancelEditMsg`。缺哪个 node 会直接 ReferenceError，不要用 try/catch 吞掉。

- [ ] **步骤 4：运行前端测试确认失败**

```bash
.venv/Scripts/python.exe scripts/verify.py --tests tests/test_frontend.py --no-readme-check
.venv/Scripts/python.exe scripts/verify.py --tests tests/test_frontend_render.py --no-readme-check
```

预期：静态守卫与真渲染用例大量失败（旧函数仍在、新 DOM/字段不存在）。

### 4.4 实现 `src/templates/index.html`

- [ ] **步骤 5：CSS 与附件条 HTML 改造**

把 CSS 中：
```css
.bub .msg-image{display:block;margin-bottom:6px}
.bub .msg-image img{max-width:240px;max-height:180px;border-radius:8px;border:1px solid var(--border);display:block}
```
替换为：
```css
.bub .msg-images{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:6px}
.bub .msg-image{display:block;margin:0}
.bub .msg-image img{max-width:240px;max-height:180px;border-radius:8px;border:1px solid var(--border);display:block}
```
把：
```css
.ib-thumb { height: 28px; width: auto; border-radius: 4px; vertical-align: middle; margin-right: 8px; }
```
替换为：
```css
.ib-thumbs{flex:1;display:flex;flex-wrap:wrap;gap:6px;align-items:center;min-width:0}
.ib-thumbs .ib-thumb{height:36px;width:auto;border-radius:4px;border:1px solid var(--border);display:block}
```
把 `#imageBar` 整块替换为：
```html
        <div class="edit-bar hidden" id="imageBar">
            <div class="ib-thumbs" id="imageBarThumbs"></div>
            <button id="discardImageBtn" type="button" title="移除图片">×</button>
        </div>
```
并把 `imageInput` 上方注释改为「本轮界面一次只收一张；底层数据结构与后端已按多图准备」。

- [ ] **步骤 6：改 `S` 状态**

把：
```js
    editIndex: null,
    editImage: null,        // 正在编辑的那条提问的原图（编辑重发时要带回请求体）
    pending: {},             // { [cid]: { blob, text, objectUrl } } 待提交图片，按对话存
    reading: null,           // null | { cid, previewUrl } 识别中标记（挡住 ↑ / Enter / 再选图）
```
替换为：
```js
    editIndex: null,
    editImages: [],          // 正在编辑的那条提问的原图数组
    pending: {},             // { [cid]: { images: [{ blob, objectUrl }], draft: '' } }
    compressing: null,       // null | { cid } 本地压缩中（挡重复选图与发送）
```

- [ ] **步骤 7：改 `updateSend` / `dispatchSend` / `handleKey` / `sendOrStop`**

整段替换为：

```js
function updateSend() {
    const b = $('sendBtn');
    if (S.isStreaming) { b.classList.add('ok'); b.disabled = false; return; }
    if (S.compressing) { b.classList.remove('ok'); b.disabled = true; return; }
    const hasText = !!$('msgInput').value.trim();
    const hasImage = pendingImageCount(S.activeCid) > 0;
    const hasEditImages = S.editIndex !== null
        && Array.isArray(S.editImages) && S.editImages.length > 0;
    b.classList.toggle('ok', hasText || hasImage || hasEditImages);
    b.disabled = !(hasText || hasImage || hasEditImages);
}
function autoResize(el) { el.style.height = 'auto'; el.style.height = Math.min(el.scrollHeight, 180) + 'px'; }
function dispatchSend(opts) {
    if (S.isStreaming || S.compressing) return;
    if (pendingImageCount(S.activeCid) > 0) {
        if (opts && typeof opts.text === 'string') {
            const inp = $('msgInput');
            inp.value = opts.text;
            autoResize(inp);
        }
        return submitPendingImages();
    }
    if (S.editIndex !== null && Array.isArray(S.editImages) && S.editImages.length) {
        if (opts && typeof opts.text === 'string') {
            const inp = $('msgInput');
            inp.value = opts.text;
            autoResize(inp);
        }
        return submitReuseImages(S.editIndex, $('msgInput').value.trim(), S.editImages);
    }
    return sendMsg(opts);
}
function handleKey(e) {
    if (e.key !== 'Enter' || e.shiftKey) return;
    e.preventDefault();
    if (S.isStreaming || S.compressing) return;
    dispatchSend();
}
function sendOrStop() {
    if (S.isStreaming) return stopStream();
    dispatchSend();
}
```

- [ ] **步骤 8：替换图片提问 JS 整段**

从 `// ── 图片提问（2026-11-30）──` 开始，到 `function dropPendingImage() { ... }` 结束（`function stopStream()` 之前），整段替换为：

```js
// ── 图片提问（2026-12-23）──
// 图片是题面与辅助信息：选图只挂缩略图、不往输入框写字；可只发图，也可附图提问。
// 最终回答仍以知识库为唯一依据（后端识图 → 检索 → 带图回答）。
const IMAGE_MAX_EDGE = 1600;
const IMAGE_QUALITY = 0.85;
const MAX_PENDING_IMAGES = 1;      // 本轮界面上限；后端与数据结构已按多图准备

function pendingOf(cid) { return (S.pending && S.pending[cid]) || null; }

function pendingImageCount(cid) {
    const rec = pendingOf(cid);
    return rec && Array.isArray(rec.images) ? rec.images.length : 0;
}

function discardPending(cid) {
    const rec = pendingOf(cid);
    if (!rec) return false;
    for (const im of (rec.images || [])) {
        if (im && im.objectUrl) URL.revokeObjectURL(im.objectUrl);
    }
    delete S.pending[cid];
    return true;
}

function savePendingText(cid, text) {
    const rec = pendingOf(cid);
    if (!rec) return false;
    rec.draft = text;
    return true;
}

function restorePendingText(cid) {
    const rec = pendingOf(cid);
    return rec ? (typeof rec.draft === 'string' ? rec.draft : '') : null;
}

function showPendingBar(cid) {
    const rec = pendingOf(cid);
    const bar = $('imageBar');
    if (!rec || !(rec.images || []).length) { bar.classList.add('hidden'); return; }
    const box = $('imageBarThumbs');
    box.innerHTML = '';
    rec.images.forEach(im => {
        const el = document.createElement('img');
        el.className = 'ib-thumb';
        el.alt = '待提交的图片';
        el.src = im.objectUrl;
        box.appendChild(el);
    });
    $('discardImageBtn').disabled = false;
    bar.classList.remove('hidden');
}

function hidePendingBar() { $('imageBar').classList.add('hidden'); }

function onLeaveConversation(cid) {
    if (!pendingOf(cid)) return;
    savePendingText(cid, $('msgInput').value);
    const inp = $('msgInput');
    inp.value = '';
    autoResize(inp);
    hidePendingBar();
    updateSend();
}

function onEnterConversation(cid) {
    const text = restorePendingText(cid);
    if (text === null) return;
    const inp = $('msgInput');
    inp.value = text;
    autoResize(inp);
    showPendingBar(cid);
    updateSend();
}

function isImageFile(file) {
    return !!file && typeof file.type === 'string' && file.type.startsWith('image/');
}

function compressImage(file) {
    return new Promise((resolve, reject) => {
        const url = URL.createObjectURL(file);
        const img = new Image();
        img.onload = () => {
            URL.revokeObjectURL(url);
            try {
                const longEdge = Math.max(img.naturalWidth, img.naturalHeight);
                const scale = longEdge > IMAGE_MAX_EDGE ? IMAGE_MAX_EDGE / longEdge : 1;
                const w = Math.max(1, Math.round(img.naturalWidth * scale));
                const h = Math.max(1, Math.round(img.naturalHeight * scale));
                const cv = document.createElement('canvas');
                cv.width = w;
                cv.height = h;
                const ctx = cv.getContext('2d');
                if (!ctx) throw new Error('图片压缩失败');
                ctx.drawImage(img, 0, 0, w, h);
                cv.toBlob(b => {
                    try { b ? resolve(b) : reject(new Error('图片压缩失败')); }
                    catch (e) { reject(e); }
                }, 'image/jpeg', IMAGE_QUALITY);
            } catch (e) { reject(e); }
        };
        img.onerror = () => { URL.revokeObjectURL(url); reject(new Error('这张图片读不出来')); };
        img.src = url;
    });
}

function userBubbleNode(cid, index) {
    if (S.activeCid !== cid) return null;
    return document.querySelector('#chatInner .msg.user[data-idx="' + index + '"]');
}

async function attachImage(file) {
    if (S.isStreaming) return;
    if (S.compressing) return toast('图片处理中，请稍候');
    if (!isImageFile(file)) return;
    const cid = S.activeCid;
    const c = S.convs[cid];
    if (!c || !(c.files||[]).length) return toast('请先上传文件', true);
    if (pendingImageCount(cid) >= MAX_PENDING_IMAGES) {
        return toast('当前一次只能附一张图片');
    }
    cancelEditMsg(true);
    S.compressing = { cid };
    updateSend();
    let blob;
    try { blob = await compressImage(file); }
    catch(e) {
        if (S.compressing && S.compressing.cid === cid) S.compressing = null;
        updateSend();
        return toast(e.message || '图片处理失败', true);
    }
    if (S.compressing && S.compressing.cid === cid) S.compressing = null;
    if (!S.convs[cid]) { updateSend(); return; }
    const rec = pendingOf(cid) || { images: [], draft: '' };
    rec.images.push({ blob, objectUrl: URL.createObjectURL(blob) });
    S.pending[cid] = rec;
    if (S.activeCid === cid) {
        showPendingBar(cid);
        const inp = $('msgInput');
        inp.focus();
    }
    updateSend();
}

function restorePendingAfterFailure(cid, rec, text) {
    if (typeof text === 'string') rec.draft = text;
    if (!S.convs[cid]) {
        for (const im of (rec.images || [])) {
            if (im && im.objectUrl) URL.revokeObjectURL(im.objectUrl);
        }
        return;
    }
    S.pending[cid] = rec;
    if (S.activeCid === cid) {
        const inp = $('msgInput');
        inp.value = text;
        showPendingBar(cid);
        autoResize(inp);
    }
    updateSend();
}

async function submitPendingImages() {
    const cid = S.activeCid;
    const rec = pendingOf(cid);
    const c = S.convs[cid];
    if (!rec || !(rec.images || []).length || S.isStreaming || S.compressing) return;
    if (!c || !(c.files||[]).length) return toast('请先上传文件', true);
    const inp = $('msgInput');
    const text = inp.value.trim();
    cancelEditMsg(true);

    S.isStreaming = true;
    const ac = new AbortController();
    S.activeStream = ac;
    setSending(true);

    const localImages = rec.images.map(im => ({ localUrl: im.objectUrl }));
    delete S.pending[cid];
    const localMsg = { role:'user', content:text, time: Date.now()/1000,
                       images: localImages };
    c.messages.push(localMsg);
    inp.value = ''; hidePendingBar(); updateSend(); autoResize(inp); renderChat();
    const idx = c.messages.length - 1;
    const node = userBubbleNode(cid, idx);

    const form = new FormData();
    rec.images.forEach(im => form.append('images', im.blob, 'shot.jpg'));
    form.append('text', text);
    form.append('session_id', S.sid);
    form.append('conv_id', cid);

    const aib = appendStreamMsg();
    let full = '', aborted = false, refused = false, searchedFiles = 0;
    let sources = [], coverage = null, committed = false, restored = false;
    try {
        const r = await fetch(API+'/api/ask/image', { method:'POST', body:form, signal: ac.signal });
        if (!r.ok) {
            const e = await r.json().catch(()=>({}));
            const msg = e.error || '请求失败';
            const at = c.messages.indexOf(localMsg);
            if (at >= 0) c.messages.splice(at, 1);
            if (node) node.remove();
            aib.remove();
            restorePendingAfterFailure(cid, rec, text);
            restored = true;
            toast(msg, true);
            renderChat();
            return;
        }
        committed = true;
        const reader = r.body.getReader(); const dec = new TextDecoder(); let buf = '';
        while (true) {
            const {done, value} = await reader.read(); if (done) break;
            buf += dec.decode(value, {stream:true});
            const lines = buf.split('\n'); buf = lines.pop();
            for (const line of lines) {
                if (!line.startsWith('data: ')) continue;
                try { const d = JSON.parse(line.slice(6));
                    if (d.type==='images') {
                        const got = Array.isArray(d.images) ? d.images : [];
                        const valid = got.length === localImages.length && got.every(it =>
                            it && typeof it.stored === 'string'
                            && typeof it.mime === 'string');
                        if (valid) {
                            for (let i = 0; i < got.length; i++) {
                                localMsg.images[i] = { stored: got[i].stored, mime: got[i].mime };
                            }
                            const links = node ? node.querySelectorAll('.msg-image') : [];
                            for (let i = 0; i < localMsg.images.length; i++) {
                                const it = localMsg.images[i];
                                const imgUrl = imageUrl(it.stored, cid);
                                const link = links && links[i];
                                if (link) {
                                    link.href = imgUrl;
                                    const im = link.querySelector && link.querySelector('img');
                                    if (im) im.src = imgUrl;
                                }
                            }
                            rec.images.forEach(im => URL.revokeObjectURL(im.objectUrl));
                        }
                    } else if (d.type==='sources') {
                        sources = Array.isArray(d.sources) ? d.sources : [];
                    } else if (d.type==='coverage') {
                        if (typeof d.covered === 'number' && typeof d.total === 'number') {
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
            restored = true;
            if (full) { aib.innerHTML = toMd(full); enhanceCodeBlocks(aib); }
        } else if (!committed) {
            const msg = (e && e.message) || '请求失败';
            const at = c.messages.indexOf(localMsg);
            if (at >= 0) c.messages.splice(at, 1);
            if (node) node.remove();
            aib.remove();
            restorePendingAfterFailure(cid, rec, text);
            restored = true;
            toast(msg, true);
            renderChat();
            return;
        } else {
            aib.innerHTML = '❌ ' + esc(e.message || '请求失败');
        }
    } finally {
        S.isStreaming = false;
        S.activeStream = null;
        setSending(false);
        if (!committed && !restored) {
            rec.images.forEach(im => URL.revokeObjectURL(im.objectUrl));
        }
    }

    if (aborted && !committed) {
        const at = c.messages.indexOf(localMsg);
        if (at >= 0) c.messages.splice(at, 1);
        if (node) node.remove();
        aib.remove();
        restorePendingAfterFailure(cid, rec, text);
        restored = true;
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

async function submitReuseImages(ui, text, images) {
    const cid = S.activeCid;
    const c = S.convs[cid];
    if (!c || S.isStreaming || S.compressing) return;
    if (!Array.isArray(images) || !images.length) {
        return sendMsg({ text: text, truncateTo: ui });
    }
    if (!(c.files||[]).length) return toast('请先上传文件', true);
    const wasEditing = S.editIndex !== null && S.editIndex === ui;
    const snapshot = (c.messages || []).slice();

    S.isStreaming = true;
    const ac = new AbortController();
    S.activeStream = ac;
    setSending(true);

    c.messages = snapshot.slice(0, ui);
    const localMsg = { role:'user', content:text, time: Date.now()/1000,
                       images: images.map(im => ({ stored: im.stored, mime: im.mime })) };
    c.messages.push(localMsg);
    cancelEditMsg(true);
    if (wasEditing) {
        const inp = $('msgInput');
        inp.value = '';
        autoResize(inp);
    }
    updateSend(); renderChat();

    const aib = appendStreamMsg();
    const form = new FormData();
    form.append('reuse_images', JSON.stringify(images));
    form.append('text', text || '');
    form.append('truncate_to', String(ui));
    form.append('session_id', S.sid);
    form.append('conv_id', cid);

    let full = '', aborted = false, refused = false, searchedFiles = 0;
    let sources = [], coverage = null, committed = false;
    try {
        const r = await fetch(API+'/api/ask/image', { method:'POST', body:form, signal: ac.signal });
        if (!r.ok) {
            const e = await r.json().catch(()=>({}));
            c.messages = snapshot;
            aib.remove();
            toast(e.error || '请求失败', true);
            renderChat();
            return;
        }
        committed = true;
        const reader = r.body.getReader(); const dec = new TextDecoder(); let buf = '';
        while (true) {
            const {done, value} = await reader.read(); if (done) break;
            buf += dec.decode(value, {stream:true});
            const lines = buf.split('\n'); buf = lines.pop();
            for (const line of lines) {
                if (!line.startsWith('data: ')) continue;
                try { const d = JSON.parse(line.slice(6));
                    if (d.type==='sources') {
                        sources = Array.isArray(d.sources) ? d.sources : [];
                    } else if (d.type==='coverage') {
                        if (typeof d.covered === 'number' && typeof d.total === 'number') {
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
        } else if (!committed) {
            c.messages = snapshot;
            aib.remove();
            toast(e.message || '请求失败', true);
            renderChat();
            return;
        } else {
            aib.innerHTML = '❌ ' + esc(e.message || '请求失败');
        }
    } finally {
        S.isStreaming = false;
        S.activeStream = null;
        setSending(false);
    }

    if (aborted && !committed) {
        c.messages = snapshot;
        aib.remove();
        renderChat();
        toast('已停止生成');
        return;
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

function dropPendingImage() {
    if (S.compressing && S.compressing.cid === S.activeCid) return;
    const cid = S.activeCid;
    const had = discardPending(cid);
    hidePendingBar();
    if (!had) return;
    updateSend();
}
```

- [ ] **步骤 9：改 `renderChat`、`buildMessageImages`、`exportConv`**

把旧的 `function buildMessageImage(img, convId) { ... }` 替换为：

```js
function messageImages(m) {
    if (!m || typeof m !== 'object') return [];
    const fromArr = Array.isArray(m.images)
        ? m.images.filter(x => x && typeof x === 'object') : [];
    if (fromArr.length) return fromArr;
    if (m.image && typeof m.image === 'object') return [m.image];
    return [];
}

function buildMessageImages(m, convId) {
    const imgs = messageImages(m);
    if (!imgs.length) return null;
    const box = document.createElement('div');
    box.className = 'msg-images';
    let count = 0;
    imgs.forEach(img => {
        if (!img || typeof img !== 'object') return;
        let src = '';
        if (typeof img.localUrl === 'string' && img.localUrl) src = img.localUrl;
        else if (typeof img.stored === 'string' && img.stored) src = imageUrl(img.stored, convId);
        if (!src) return;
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
        box.appendChild(a);
        count++;
    });
    return count ? box : null;
}
```

`renderChat()` 里用户消息分支改为：

```js
        if (m.role === 'user') {
            const shots = buildMessageImages(m, S.activeCid);
            if (shots) b.appendChild(shots);
            if (m.content) {
                const txt = document.createElement('div');
                txt.className = 'msg-text';
                txt.textContent = m.content;
                b.appendChild(txt);
            }
        } else {
            b.innerHTML = toMd(m.content || '');
            enhanceCodeBlocks(b);
        }
```

`exportConv()` 的消息循环改为：

```js
    (c.messages || []).forEach(m => {
        out += '## ' + (m.role === 'user' ? '我' : 'RAGFlow') + '\n\n';
        if (m.content) out += m.content + '\n\n';
        if (m.role === 'user') {
            messageImages(m).forEach(img => {
                if (img && typeof img.stored === 'string' && img.stored) {
                    out += '（原图：' + img.stored + '）\n\n';
                }
            });
        }
        if (m.time) out += '> ' + fmtTime(m.time) + '\n\n';
    });
```

- [ ] **步骤 10：改 `sendMsg`、`regenerateMsg`、`startEditMsg`、`cancelEditMsg`**

`sendMsg` 头部把 `if (S.reading) ...` 改为 `if (S.compressing) return toast('图片处理中，请稍候');`；删除 `carriedImage` 相关行、`localMsg.image`、`body.image`，其余不动：

```js
async function sendMsg(opts) {
    if (S.isStreaming) return;
    if (S.compressing) return toast('图片处理中，请稍候');
    const o = opts || {};
    const inp = $('msgInput');
    const text = (o.text !== undefined ? String(o.text) : inp.value).trim();
    if (!text) return;
    const c = S.convs[S.activeCid];
    if (!c || !(c.files||[]).length) return toast('请先上传文件', true);

    const target = (o.truncateTo !== undefined) ? o.truncateTo : S.editIndex;
    if (typeof target === 'number') c.messages = (c.messages||[]).slice(0, target);
    cancelEditMsg(true);

    S.isStreaming = true;
    const ac = new AbortController();
    S.activeStream = ac;

    const localMsg = { role:'user', content:text, time: Date.now()/1000 };
    c.messages.push(localMsg);
    if (o.text === undefined) inp.value = '';
    updateSend(); autoResize(inp); renderChat();
    setSending(true);

    const aib = appendStreamMsg();
    let full = '';
    let aborted = false;
    let sources = [];
    let refused = false;
    let searchedFiles = 0;
    let coverage = null;
    try {
        const body = { question:text, session_id:S.sid, conv_id:S.activeCid };
        if (typeof target === 'number') body.truncate_to = target;
        const r = await fetch(API+'/api/chat', {
            method:'POST', headers:{'Content-Type':'application/json'},
            body:JSON.stringify(body), signal: ac.signal
        });
        if (!r.ok) {
            const e = await r.json().catch(()=>({}));
            aib.innerHTML = '❌ ' + esc(e.error || '请求失败');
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
                    if (d.type==='sources') {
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
    }

    if (full.trim()) {
        const entry = { role:'assistant', content:full, time: Date.now()/1000 };
        if (aborted) entry.stopped = true;
        if (refused) {
            entry.refused = true;
            if (searchedFiles > 0) entry.searched_files = searchedFiles;
        }
        if (sources.length) entry.sources = sources;
        if (coverage) entry.coverage = coverage;
        c.messages.push(entry);
    }
    if (aborted) toast('已停止生成');
    renderChat();
}
```

`regenerateMsg` / `startEditMsg` / `cancelEditMsg` 整段替换为：

```js
function regenerateMsg(index) {
    const c = S.convs[S.activeCid];
    if (!c || S.isStreaming) return;
    if (S.compressing) return toast('图片处理中，请稍候');
    const msgs = c.messages || [];
    let ui = index;
    while (ui >= 0 && msgs[ui].role !== 'user') ui--;
    if (ui < 0) return toast('找不到对应的提问', true);
    const pendCid = S.activeCid;
    if (pendingOf(pendCid)) {
        discardPending(pendCid);
        hidePendingBar();
        updateSend();
        toast('已放弃待提交的图片');
    }
    const imgs = messageImages(msgs[ui]);
    if (imgs.length) {
        return submitReuseImages(ui, msgs[ui].content || '', imgs);
    }
    sendMsg({ text: msgs[ui].content, truncateTo: ui });
}

function startEditMsg(index) {
    const c = S.convs[S.activeCid];
    if (!c || S.isStreaming) return;
    if (S.compressing) return toast('图片处理中，请稍候');
    const m = (c.messages||[])[index];
    if (!m || m.role !== 'user') return;
    const pendCid = S.activeCid;
    if (pendingOf(pendCid)) {
        discardPending(pendCid);
        hidePendingBar();
        toast('已放弃待提交的图片');
    }
    S.editIndex = index;
    S.editImages = messageImages(m);
    const inp = $('msgInput');
    inp.value = m.content || '';
    $('editBar').classList.remove('hidden');
    updateSend(); autoResize(inp); inp.focus();
}

function cancelEditMsg(silent) {
    S.editImages = [];
    if (S.editIndex === null) return;
    S.editIndex = null;
    $('editBar').classList.add('hidden');
    if (!silent) { const inp = $('msgInput'); inp.value = ''; updateSend(); autoResize(inp); }
}
```

- [ ] **步骤 11：改 `onDrop` / `onPaste` / `bindEvents`**

`onDrop` 与 `onPaste` 的图片分流改为（两处一致，保留 `uploadFiles` 先入库的顺序）：

```js
async function onDrop(e) {
    e.preventDefault();
    const files = Array.from(e.dataTransfer?.files || []);
    if (!files.length) return;
    const imgs = files.filter(isImageFile);
    const others = files.filter(f => !isImageFile(f));
    if (!imgs.length) return uploadFiles(files);
    if (others.length) {
        toast('这一批拆成两件事：图片去提问，其余文件先入库', 'warn');
        await uploadFiles(others);
    }
    if (imgs.length > 1) toast('当前一次只能附一张图片，多余的已忽略', 'warn');
    attachImage(imgs[0]);
}

async function onPaste(e) {
    const files = [];
    for (const item of e.clipboardData?.items || []) {
        if (item.kind === 'file') { const f = item.getAsFile(); if (f) files.push(f); }
    }
    if (!files.length) return;
    e.preventDefault();
    const imgs = files.filter(isImageFile);
    const others = files.filter(f => !isImageFile(f));
    if (!imgs.length) return uploadFiles(files);
    if (others.length) {
        toast('这一批拆成两件事：图片去提问，其余文件先入库', 'warn');
        await uploadFiles(others);
    }
    if (imgs.length > 1) toast('当前一次只能附一张图片，多余的已忽略', 'warn');
    attachImage(imgs[0]);
}
```

`bindEvents()` 里的 `imageInput` 监听改为：

```js
    $('imageInput').addEventListener('change', (e) => {
        const f = e.target.files && e.target.files[0];
        e.target.value = '';
        if (f) attachImage(f);
    });
```

同时把其它位置残留的 `editImage` 注释改为 `editImages`（`confirmDelete` / `uploadFiles` 两处注释），并确认全文不再出现 `S.reading` / `recognizeImage` / `/api/ask/image/recognize` / `imageBarText` / `S.editImage`。

- [ ] **步骤 12：运行前端测试并迭代**

```bash
node --version
.venv/Scripts/python.exe scripts/verify.py --tests tests/test_frontend.py --no-readme-check
.venv/Scripts/python.exe scripts/verify.py --tests tests/test_frontend_render.py --no-readme-check
```

预期：全部 PASS（本机无 node 时 `test_frontend_render.py` 会 skip，先装/确认 node 再判定完成）。

- [ ] **步骤 13：突变确认（至少五项）**

1. 在 `attachImage` 里加回 `inp.value = '识别文字'` → `test_attach_image_never_writes_the_input_and_captures_cid` 与 `test_attach_only_does_not_touch_input_and_enables_send` 变红；恢复。
2. 在 `dropPendingImage` 里加回 `inp.value = ''` → `test_drop_pending_image_keeps_user_text` 与 `test_discard_image_keeps_user_text` 变红；恢复。
3. 在 `submitPendingImages` 里把 `images` 字段改回 `image`，或恢复 `if (!text) return` → 对应静态/真渲染测试变红；恢复。
4. 在 `images` 事件分支里插一句 `renderChat()` → `test_images_event_swaps_all_thumbnails_without_rerender` 变红；恢复。
5. 把 `regenerateMsg` 改回 `sendMsg({text, truncateTo, image})` → `test_regenerate_routes_image_message_to_reuse` 与静态守卫变红；恢复。

- [ ] **步骤 14：Commit**

```bash
git add src/templates/index.html tests/test_frontend.py tests/test_frontend_render.py
git commit -m "feat(前端): 图片附件化、多图渲染与编辑复用"
```

---

## 任务 5：配置样例、README、AGENTS 与验证地图同步（全量验证）

**文件：**
- 修改：`.env.example`
- 修改：`scripts/sync_readme.py`（`DESCRIPTIONS["src/vision.py"]`）
- 修改：`README.md`（功能说明 bullet；机械块由脚本重写）
- 修改：`AGENTS.md`（路由数 18 → 17）
- 修改：`docs/verification-map.md`（第 3 行截图提问功能地图）

- [ ] **步骤 1：更新 `.env.example` 的截图提问块**

把原 `# 截图提问：单张图片的大小上限...` 到 `# IMAGE_VISION_MODEL=""` 整段替换为：

```dotenv
# 截认识图（2026-12-23）：图片只作题面/辅助信息，知识库是唯一答案依据。
# 单张图片大小上限（MB，默认 10）。与 MAX_UPLOAD_MB（一次上传文档的整批上限）语义不同。
# IMAGE_MAX_MB=10
# 一次图片提问最多几张（新上传 + 复用，默认 4）。本轮前端界面只允许附 1 张，
# 后端/状态/渲染/导出已按数组支持多图。
# IMAGE_MAX_COUNT=4
# 识图调用的输出预算（默认 400）。识图输出 JSON（默认问题 + 检索词），关思考口径。
# IMAGE_VISION_MAX_TOKENS=400
# 识图用的模型（默认空 = 沿用 MODEL_NAME）。
# IMAGE_VISION_MODEL=""
```

- [ ] **步骤 2：更新 `scripts/sync_readme.py` 的模块说明**

把：
```python
    "src/vision.py": "截图提问：一张图读成一条检索问句（关思考 + NONE 哨兵）",
```
改为：
```python
    "src/vision.py": "截图识图：多图 → 默认问题 + 知识库检索词（关思考 + JSON）",
```

- [ ] **步骤 3：更新 `README.md` 功能介绍**

把原来那条 `- 🖼️ **截图提问**：...`（含「纯图表截图读不出来是已知边界」与 2026-11-30 旧规格链接）整条替换为：

```markdown
- 🖼️ **截图识图提问**：点 `🖼️` 或把截图粘/拖进输入框只挂缩略图，**不往输入框写识别文字**；可直接发图，也可附图提问或提要求。模型会先识图理解题目与图表（纯图表也能读），再严格依据知识库材料回答并标来源；知识库未命中仍拒答，不用模型自身知识补答。图片存进会话，刷新后仍可看原图；底层已按多图数组建模（前端本轮暂限 1 张，见 [`docs/superpowers/specs/2026-12-23-image-vision-qa-design.md`](docs/superpowers/specs/2026-12-23-image-vision-qa-design.md)）。
```

改完用 grep 复核 `README.md` 里不再有「读成一条检索问句」「纯图表截图读不出来」「NONE 哨兵」「2026-11-30-image-question-design」等旧描述（历史文档链接除外）。

- [ ] **步骤 4：更新 `AGENTS.md` 路由数**

把表格行：
```markdown
| `server.py` | FastAPI 应用：18 个路由 |
```
改为：
```markdown
| `server.py` | FastAPI 应用：17 个路由 |
```

然后检查字符上限（AGENTS 文首钉死 8,000 字符）：

```bash
.venv/Scripts/python.exe -c "p=open('AGENTS.md',encoding='utf-8').read(); print(len(p)); assert len(p)<=8000"
```

预期：打印一个 ≤ 8000 的数字，断言通过。

- [ ] **步骤 5：更新 `docs/verification-map.md` 第 3 行**

把原来的「截图提问（v1.4.0：识别 → 可编辑确认 → 点 ↑ / Enter 提交）」那一行替换为：

```markdown
| 3 | 截图识图提问（2026-12-23：图片作题面/辅助材料，知识库唯一依据；多图底层就绪、前端暂限 1 张） | 选图/粘贴/拖入 → 只挂缩略图 → `POST /api/ask/image`（`images[]` + 可选 `text`；`reuse_images` + `truncate_to` 编辑重发/重生成）→ `understand_images` → 检索 → 带图 + 知识库材料流式回答；取图 `GET /api/conversations/{cid}/images/{stored_name}` | `tests/test_vision.py`、`test_image_question.py`、`test_llm.py`、`test_frontend.py` / `test_frontend_render.py` 图片组；**手动**：题干截图（命中/未命中）、纯图表截图、图片+文字要求、无文件拦截、刷新/删对话/旧图兼容 |
```

- [ ] **步骤 6：同步 README 机械块并做全量验证**

```bash
.venv/Scripts/python.exe scripts/sync_readme.py --write
.venv/Scripts/python.exe scripts/sync_readme.py --check
.venv/Scripts/python.exe scripts/verify.py
```

预期：
- `sync_readme --write` 重写 README 的 `AUTO:structure` 与测试条数；
- `sync_readme --check` 退出码 0；
- `verify.py` 退出码 0，三行 PASS（环境自检 / README 同步 / pytest 全绿）。

- [ ] **步骤 7：检查工作区与提交内容**

```bash
git status --short
git diff --stat
```

确认只包含本任务的 5 个文档/配置/脚本文件 + 前面任务文件；没有临时文件、没有 `uploads/`、`state/`、`chroma_db/` 改动。

- [ ] **步骤 8：Commit**

```bash
git add .env.example scripts/sync_readme.py README.md AGENTS.md docs/verification-map.md
git commit -m "docs: 同步截图识图改造的配置、README 与验证说明"
```

---

## 任务 6（最终验收，不产生代码提交）：真实模型 + 隔离 uvicorn 人工验收

**目的：** 自动化测试证明契约与接线；这一轮必须证明真实 `deepseek-flash` 下的端到端体验符合规格。**没有做完这几步不许宣布完成。**

- [ ] **步骤 1：准备隔离环境与真模型**

用独立临时目录起一个本地服务（不要复用真实 `state/`/`uploads/`/`chroma_db/`），回环地址不设 AUTH_TOKEN；`.env` 里已有真实 API 配置：

```bat
:: 在项目根目录用 cmd 执行（目录放 %TEMP%，跑完可整体删掉）
set AUTH_TOKEN=
set STATE_DIR=%TEMP%\ragflow-img-state
set UPLOAD_DIR=%TEMP%\ragflow-img-uploads
set VECTOR_DB_PATH=%TEMP%\ragflow-img-chroma
set PORT=8099
.venv\Scripts\python.exe server.py
```

浏览器打开 `http://127.0.0.1:8099`，Ctrl+F5 确认加载到新前端（有 `imageBarThumbs`、没有「图片已识别」文案）。

- [ ] **步骤 2：准备测试知识库与图片**

在 UI 上传一份小文本文件（内容包含已知事实，例如「霍尔效应：当电流垂直于外磁场通过导体时，在垂直于电流和磁场的方向上产生电势差。」）。用任意绘图工具准备两张截图：
- 一张**题干截图**（问「霍尔效应是什么？」）；
- 一张**纯图表截图**（如柱状图，坐标轴/图例/数值清晰）；
- 再准备一张**知识库没有相关内容的题目截图**（如「法国首都是哪里？」）。

- [ ] **步骤 3：逐项验收并记录结果**

1. **题干截图、不打字直接发**：选图后输入框必须保持空、只出现缩略图；点 ↑ 后正常流式回答、带知识库来源，回答是知识库内容而不是 OCR 复述；刷新页面缩略图仍能加载。
2. **题干截图、知识库未命中**：问「法国首都是哪里？」；预期返回「未找到相关内容」或拒答，**不得**凭模型知识回答「巴黎」；失败后待提交图片与文字应恢复；如果点 ×，输入框文字不许被清掉。
3. **纯图表截图**：选图后不再出现「图片里没读到文字」；知识库若有对应材料，回答能结合图内数据/趋势并带来源；知识库没有对应材料时按未命中/拒答处理。
4. **图片 + 文字要求**：附上图并打「用三点总结」→ 回答按三点组织且仍以知识库为依据。
5. **无知识库文件**：新建空对话，点 🖼️ 或粘贴图片必须被拦截并提示「请先上传文件」。
6. **编辑重发 / 重新生成带图消息**：对一条图片提问点「编辑重发」或对回答点「重新生成」→ 请求命中 `/api/ask/image` 且带 `reuse_images` 与 `truncate_to`，不重复上传文件；原图仍在气泡里。
7. **删除对话**：删除有图片的对话后，对应上传目录被清空。
8. **旧数据兼容**（如手头有旧版 state 文件）：旧 `image` 单字段消息能显示缩略图、取图 200；前端不报错。
9. **多图后端**（自动化已覆盖；如需手测）：用 `curl` 或 httpx 向 `/api/ask/image` 一次传两个 `images` 文件（题目图 + 图表图），确认两张都进识图与回答、`images` 事件返回 2 条、都能取回；前端 UI 本轮仍只允许选 1 张。

- [ ] **步骤 4：不通过时的处理**

任何一项不通过：先按 `superpowers:systematic-debugging` 查根因，修复后重跑对应聚焦测试 + 全量 `verify.py` + 本任务验收；不要用「模型偶尔这样」解释过去。验收结果写进本轮会话归档（按仓库约定 `docs/session-log/`）后再收尾。
