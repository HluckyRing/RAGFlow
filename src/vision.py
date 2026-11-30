# -*- coding: utf-8 -*-
"""把一张截图读成一条可用于检索的问句。

只做这一件事。图片不进知识库、不参与检索 —— 它只是「打字」之外的另一种输入法，
之后整条链路（拆问 / HyDE / 融合 / 范围过滤 / 拒答）与打字提问逐位相同。

**为什么必须关思考**（2026-11-30 实测）：`deepseek-flash` 是推理模型，不关思考时
`max_tokens` 会先被 `reasoning_content` 吃掉 —— 实测 `max_tokens=64` 时 `content`
是空串，64 个 token 全花在思考上。仓库里 `answerability.py` / `retrieval.py` /
`decompose.py` 早就是这个口径。

**为什么用 `NONE` 哨兵而不是空串**：读不到字必须能**明确**区分于「模型返回了个空」。
靠猜空串会把一堆退化情况混成一种，日志里查不出到底是哪种。
"""
import base64
import logging
import re

from src.config import (client, MODEL_NAME, IMAGE_VISION_MAX_TOKENS,
                        IMAGE_VISION_MODEL)

logger = logging.getLogger("ai_rag.vision")

# 图里读不到任何文字时，模型只输出这个词
NO_TEXT = "NONE"

_VISION_PROMPT = """这张图里有用户的提问。请把它整理成一句可以直接拿去检索知识库的提问。

规则：
- 图里是问题：原样保留实体、数字、公式符号、题号与选项要点，不要自己加解释、不要改数字。
- 图里不是问题（只是一段内容）：把它转成一个针对这段内容的具体提问。
- 只输出提问本身，不要加「问题是」「图片显示」这类前缀，不要用 markdown。
- 图里读不到任何文字：只输出 NONE。"""


def _has_readable_text(text):
    """去掉标点后还有没有实义字符（中文、字母、数字都算）。"""
    return any(ch.isalnum() for ch in text)


# 模型很少只吐一个裸 `NONE`：实测会写成 `NONE。` / `none.` / `**NONE。**` /
# `NONE（图中没有文字）`。只做整串全等比较，这些变体里的字母会让 `_has_readable_text`
# 判成「有实义字符」，于是「模型明确说图里没字」被当成一条垃圾检索问句传下去 ——
# 用户看到的是「知识库里没有能回答这个问题的内容」而不是「图片里没有文字」，还白跑一次检索。
# 所以先剥掉首尾装饰再比；哨兵是一个词，**紧跟其后的括号说明**是模型的补充解释，
# 但「以 NONE 打头的正常问句」不许被误杀，所以只认「NONE 结尾」与「NONE + 括号」两种形状。
_EDGE_DECORATION = "*` \n\t。．.！!，,；;：:?？、~～“”\"'（）()「」『』"
_SENTINEL_RE = re.compile(r"^%s\b(?:\s*[（(【\[].*)?$" % NO_TEXT, re.S)


def _looks_like_no_text(cleaned):
    """这段输出是不是在说「图里读不到字」。

    判据作用在**剥掉装饰之后**的文本上：否则 `NONE` 自己那几个字母就会把「没字」骗成「有字」。
    """
    probe = cleaned.strip(_EDGE_DECORATION).upper()
    if not probe or not _has_readable_text(probe):
        return True
    return bool(_SENTINEL_RE.match(probe))


def question_from_image(data, mime, hint=""):
    """一张图 → 一条检索问句。读不到字返回 None，调用失败直接抛异常。

    异常刻意不在这里吞掉：端点要据此回 502 并删掉已经落盘的图片，
    悄悄返回空串会把「读图失败」伪装成「图片里没有字」。
    """
    if client is None:
        raise RuntimeError("未配置 API_KEY：读图需要大模型")
    if not data:
        return None

    prompt = _VISION_PROMPT
    if hint and hint.strip():
        prompt += f"\n\n用户的补充说明（要一并体现进提问里）：{hint.strip()}"

    data_url = "data:%s;base64,%s" % (mime, base64.b64encode(data).decode("ascii"))
    response = client.chat.completions.create(
        model=IMAGE_VISION_MODEL or MODEL_NAME,
        messages=[{"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": data_url}},
        ]}],
        temperature=0,
        max_tokens=IMAGE_VISION_MAX_TOKENS,
        extra_body={"thinking": {"type": "disabled"}},
    )
    raw = (response.choices[0].message.content or "").strip()
    cleaned = raw.strip("*`").strip()
    if _looks_like_no_text(cleaned):
        logger.info("读图没读到可用文字（原始返回 %r）", raw[:60])
        return None
    return cleaned
