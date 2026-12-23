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
