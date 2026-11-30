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
