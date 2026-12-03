# -*- coding: utf-8 -*-
"""读图能力的纪律（2026-11-30）。

这个文件守四件事：
1. 图必须走 base64 data URL 进 `image_url`，不是文本、不是文件路径；
2. **必须关思考**——`deepseek-flash` 是推理模型，不关思考时小 `max_tokens`
   会被 `reasoning_content` 吃光、`content` 返回空串（2026-11-30 实测：
   max_tokens=64 时零字符输出）；
3. 读不到字必须返回 `None`，不许把 `NONE`、空串、一串标点当成问句传下去；
4. 异常一律上抛——由端点转成 502。读图失败绝不许悄悄退化成空问句。
"""
from types import SimpleNamespace

import pytest

import src.vision as vision


def _fake_client(monkeypatch, content="什么是霍尔效应？", boom=False):
    completions = SimpleNamespace(calls=[])

    def create(**kwargs):
        completions.calls.append(kwargs)
        if boom:
            raise RuntimeError("网关 500")
        return SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content=content))])

    completions.create = create
    monkeypatch.setattr(vision, "client", SimpleNamespace(
        chat=SimpleNamespace(completions=completions)))
    return completions


PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


def test_reads_a_question_out_of_the_image(monkeypatch):
    _fake_client(monkeypatch, "什么是霍尔效应？")
    assert vision.question_from_image(PNG, "image/png") == "什么是霍尔效应？"


def test_image_rides_as_a_base64_data_url(monkeypatch):
    completions = _fake_client(monkeypatch)
    vision.question_from_image(PNG, "image/png")
    content = completions.calls[0]["messages"][0]["content"]
    assert content[0]["type"] == "text"
    assert content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_thinking_is_disabled_and_the_budget_is_small(monkeypatch):
    completions = _fake_client(monkeypatch)
    vision.question_from_image(PNG, "image/png")
    call = completions.calls[0]
    assert call["extra_body"] == {"thinking": {"type": "disabled"}}
    assert call["max_tokens"] == vision.IMAGE_VISION_MAX_TOKENS
    assert call["temperature"] == 0


def test_none_sentinel_means_no_text(monkeypatch):
    _fake_client(monkeypatch, "NONE")
    assert vision.question_from_image(PNG, "image/png") is None


@pytest.mark.parametrize("raw", ["", "   ", "。、！", "*NONE*", "```",
                                 "NONE。", "none.", "**NONE。**", "NONE（图中没有文字）"])
def test_blank_or_punctuation_only_returns_none(monkeypatch, raw):
    _fake_client(monkeypatch, raw)
    assert vision.question_from_image(PNG, "image/png") is None


# ── 哨兵必须双向钉住（2026-11-30 最终审查 I2）──────────────────────────────
# 只守一个方向都会实测出错：
# - 漏判（该判哨兵却当问句）→ 用户看到「知识库里没有能回答这个问题的内容」这句
#   **错误归因**，还白跑一次检索；
# - 误判（该当问句却判哨兵）→ 一条真问题被**静默丢掉**，用户以为图里没字。
# 两个方向各有真实模型输出为证，所以六种形状逐一有用例。

@pytest.mark.parametrize("raw", [
    "NONE（图中没有文字）",     # 括号解释
    "NONE：图中没有文字",       # 全角冒号解释（旧实现判成问句）
    "NONE - 图中没有文字",      # 破折号解释（旧实现判成问句）
    "## NONE",                 # markdown 标题符（旧实现判成问句）
])
def test_sentinel_variants_all_mean_no_text(monkeypatch, raw):
    """`NONE` + 一句简短解释的各种写法都必须回 `None`。"""
    _fake_client(monkeypatch, raw)
    assert vision.question_from_image(PNG, "image/png") is None, \
        f"「{raw}」是模型在说图里没字，不许当成问句传下去"


@pytest.mark.parametrize("raw", [
    "NONE（2019）年的规定是什么？",     # 题干里带 NONE + 括号括起的年份
    "NONE(N)是什么意思？",              # NONE 只是被问到的那个词
])
def test_a_real_question_that_starts_with_none_is_kept(monkeypatch, raw):
    """以 `NONE` 打头的**真问句**必须原样返回（旧实现会把这两条静默丢掉）。"""
    _fake_client(monkeypatch, raw)
    assert vision.question_from_image(PNG, "image/png") == raw, \
        "这条是用户真提的问题，判成「图里没字」等于把它静默吞掉"


def test_the_hint_is_folded_into_the_prompt(monkeypatch):
    completions = _fake_client(monkeypatch)
    vision.question_from_image(PNG, "image/png", hint="这题选哪个")
    prompt = completions.calls[0]["messages"][0]["content"][0]["text"]
    assert "这题选哪个" in prompt


def test_empty_image_short_circuits_without_calling_the_model(monkeypatch):
    completions = _fake_client(monkeypatch)
    assert vision.question_from_image(b"", "image/png") is None
    assert completions.calls == []


def test_errors_propagate(monkeypatch):
    _fake_client(monkeypatch, boom=True)
    with pytest.raises(RuntimeError):
        vision.question_from_image(PNG, "image/png")


def test_missing_api_key_raises_a_readable_error(monkeypatch):
    monkeypatch.setattr(vision, "client", None)
    with pytest.raises(RuntimeError):
        vision.question_from_image(PNG, "image/png")
