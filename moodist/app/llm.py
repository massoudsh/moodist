"""Client for an OpenAI-compatible chat-completions endpoint.

Both image analysis and the stylist chat go through this single client so the
provider can be swapped by changing ``MOODIST_LLM_API_URL`` / ``MOODIST_LLM_MODEL``
without touching application code. No vendor is hardcoded here.
"""

import base64
import json
import logging

import httpx

from app import config

logger = logging.getLogger(__name__)

VISION_SYSTEM_PROMPT = (
    "You analyse photographs of clothing. Reply with a single JSON object and nothing else. "
    'Schema: {"category": string, "dominant_color": string, "style": string, "pattern": string}. '
    "dominant_color must be one of: black, white, gray, red, orange, yellow, green, blue, "
    "navy, purple, pink, brown, beige, unknown. "
    "style must be a short lowercase label such as casual, formal, sport, minimal, classic. "
    "pattern must be a short lowercase label such as solid, striped, checked, floral, print."
)


class LlmError(RuntimeError):
    """Raised when the model endpoint is unreachable or returns unusable output."""


def _extract_json(text: str) -> dict:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1]
        if cleaned.rstrip().endswith("```"):
            cleaned = cleaned.rstrip()[:-3]
    cleaned = cleaned.strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise LlmError("پاسخ مدل شامل JSON نبود")
    try:
        parsed = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError as exc:
        raise LlmError("JSON پاسخ مدل قابل خواندن نبود") from exc
    if not isinstance(parsed, dict):
        raise LlmError("JSON پاسخ مدل از نوع object نبود")
    return parsed


class LlmClient:
    """Thin synchronous client for a chat-completions compatible gateway."""

    def __init__(
        self,
        api_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.api_url = (api_url or config.LLM_API_URL).rstrip("/")
        self.api_key = api_key or config.LLM_API_KEY
        self.model = model or config.LLM_MODEL
        self.timeout = timeout if timeout is not None else config.VISION_TIMEOUT_SECONDS
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self.api_url and self.api_key and self.model)

    def _chat(self, messages: list[dict], max_tokens: int = 512) -> str:
        if not self.configured:
            raise LlmError("مدل زبانی پیکربندی نشده است")
        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": 0,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        try:
            with httpx.Client(timeout=self.timeout, transport=self._transport) as client:
                response = client.post(
                    f"{self.api_url}/chat/completions", json=payload, headers=headers
                )
        except httpx.HTTPError as exc:
            raise LlmError("تماس با مدل زبانی ناموفق بود") from exc

        if response.status_code != 200:
            logger.warning("LLM returned status %s", response.status_code)
            raise LlmError(f"مدل زبانی خطا برگرداند ({response.status_code})")

        try:
            body = response.json()
            return body["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LlmError("ساختار پاسخ مدل زبانی نامعتبر بود") from exc

    def analyze_image(
        self, image_bytes: bytes, category_hint: str, mime_type: str = "image/jpeg"
    ) -> dict:
        encoded = base64.b64encode(image_bytes).decode("ascii")
        messages = [
            {"role": "system", "content": VISION_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": f"Category hint from the user: {category_hint}",
                    },
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime_type};base64,{encoded}"},
                    },
                ],
            },
        ]
        return _extract_json(self._chat(messages, max_tokens=300))

    def chat(self, system_prompt: str, user_prompt: str) -> str:
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        answer = self._chat(messages, max_tokens=600).strip()
        if not answer:
            raise LlmError("پاسخ مدل زبانی خالی بود")
        return answer
