"""تست‌های واحد برای کلاینت مدل زبانی و تحلیل‌گر تصویر LLM (بدون تماس شبکه)."""

import json
import os
import sys

import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import config
from app.assistant import ask_stylist, wardrobe_summary
from app.llm import LlmClient, LlmError, _extract_json
from app.vision import (
    HeuristicVisionAnalyzer,
    LlmVisionAnalyzer,
    VisionResult,
    build_vision_analyzer,
)


class _Item:
    def __init__(self, category, color, season="all", price=None, worn=0, archived=False):
        self.category = category
        self.dominant_color = color
        self.style = None
        self.season = season
        self.purchase_price = price
        self.times_worn = worn
        self.archived = archived


def _client(handler, **kwargs) -> LlmClient:
    return LlmClient(
        api_url="https://llm.example/v1",
        api_key="test-key",
        model="test-model",
        timeout=5,
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


def test_extract_json_handles_fenced_output():
    assert _extract_json('```json\n{"category": "shirt"}\n```') == {"category": "shirt"}
    assert _extract_json('text before {"a": 1} text after') == {"a": 1}


def test_extract_json_rejects_garbage():
    with pytest.raises(LlmError):
        _extract_json("no json here")
    with pytest.raises(LlmError):
        _extract_json("{broken")


def test_client_requires_configuration():
    client = LlmClient(api_url="", api_key="", model="")
    assert client.configured is False
    with pytest.raises(LlmError):
        client.chat("sys", "user")


def test_analyze_image_parses_model_json():
    def handler(request):
        assert request.headers["Authorization"] == "Bearer test-key"
        payload = json.loads(request.content)
        assert payload["model"] == "test-model"
        assert payload["messages"][1]["content"][1]["type"] == "image_url"
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "category": "jacket",
                                    "dominant_color": "Navy",
                                    "style": "Formal",
                                    "pattern": "Solid",
                                }
                            )
                        }
                    }
                ]
            },
        )

    data = _client(handler).analyze_image(b"\xff\xd8fake", "shirt")
    assert data["dominant_color"] == "Navy"


def test_llm_analyzer_normalises_fields():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "category": "Jacket",
                                    "dominant_color": "Navy",
                                    "style": "Formal",
                                    "pattern": "Striped",
                                }
                            )
                        }
                    }
                ]
            },
        )

    result = LlmVisionAnalyzer(client=_client(handler)).analyze(b"img", "shirt")
    assert isinstance(result, VisionResult)
    assert result.category == "jacket"
    assert result.dominant_color == "navy"
    assert result.style == "formal"
    assert result.pattern == "striped"


def test_llm_analyzer_falls_back_on_failure():
    def handler(request):
        return httpx.Response(500, json={"error": "boom"})

    analyzer = LlmVisionAnalyzer(
        client=_client(handler), fallback=HeuristicVisionAnalyzer()
    )
    result = analyzer.analyze(_image_bytes((41, 91, 200)), "shirt")
    assert result.dominant_color == "blue"


def test_llm_analyzer_raises_without_fallback():
    def handler(request):
        raise httpx.ConnectError("down")

    analyzer = LlmVisionAnalyzer(client=_client(handler), fallback=None)
    with pytest.raises(LlmError):
        analyzer.analyze(b"img", "shirt")


def test_build_vision_analyzer_defaults_to_heuristic(monkeypatch):
    monkeypatch.setattr(config, "VISION_PROVIDER", "heuristic")
    assert isinstance(build_vision_analyzer(), HeuristicVisionAnalyzer)


def test_build_vision_analyzer_uses_llm_when_configured(monkeypatch):
    monkeypatch.setattr(config, "VISION_PROVIDER", "llm")
    monkeypatch.setattr(config, "LLM_API_URL", "https://llm.example/v1")
    monkeypatch.setattr(config, "VISION_FALLBACK_TO_HEURISTIC", False)
    analyzer = build_vision_analyzer()
    assert isinstance(analyzer, LlmVisionAnalyzer)
    assert analyzer.fallback is None


def test_wardrobe_summary_lists_items():
    summary = wardrobe_summary(
        [_Item("shirt", "blue", price=500000, worn=3), _Item("pants", "black")]
    )
    assert "Total active items: 2" in summary
    assert "shirt / blue" in summary
    assert "never worn" in summary


def test_wardrobe_summary_handles_empty():
    assert wardrobe_summary([]) == "The wardrobe is empty."


def test_ask_stylist_uses_llm_when_available():
    def handler(request):
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "  یک ست آبی بپوش  "}}]},
        )

    answer = ask_stylist(
        [_Item("shirt", "blue")], "چه بپوشم؟", client=_client(handler)
    )
    assert answer.source == "llm"
    assert answer.answer == "یک ست آبی بپوش"


def test_ask_stylist_falls_back_to_rules():
    def handler(request):
        return httpx.Response(503, json={})

    answer = ask_stylist(
        [_Item("shirt", "red")], "رنگ غالب کمد من چیست؟", client=_client(handler)
    )
    assert answer.source == "heuristic"
    assert "red" in answer.answer


def _image_bytes(color):
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (16, 16), color=color).save(buf, format="JPEG")
    return buf.getvalue()
