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


def question_from_image(data, mime, hint=""):
    """临时兼容：任务 1–2 期间旧 server.py 仍顶层 import 本符号；任务 3 删除。"""
    return understand_images([(data, mime)], hint)["question"]
