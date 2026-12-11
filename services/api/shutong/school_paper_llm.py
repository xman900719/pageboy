"""DeepSeek / OpenAI 兼容视觉与文本模型客户端及配置加载。"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
import re
from typing import Any
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

class VisionParserConfigError(RuntimeError):
    """视觉/AI 解析配置缺失或格式非法。"""


class VisionParserUnavailableError(RuntimeError):
    """上游 DeepSeek 多模态或文本接口调用失败/超时。"""


@dataclass(frozen=True)
class VisionParserConfig:
    """DeepSeek（及 OpenAI 兼容多模态/文本网关）解析配置。"""

    base_url: str
    api_key: str
    vision_model: str
    text_model: str
    timeout_seconds: float


def load_vision_config(*, require_key: bool = True) -> VisionParserConfig | None:
    """加载视觉与语义解析配置；依次复用 SHUTONG_VISION_* / SHUTONG_AI_* / DEEPSEEK_*，缺失密钥时 Fail-Closed。"""
    base_url = (
        os.getenv("SHUTONG_VISION_BASE_URL")
        or os.getenv("SHUTONG_AI_BASE_URL")
        or os.getenv("DEEPSEEK_BASE_URL")
        or "https://api.deepseek.com"
    ).strip().rstrip("/")

    if base_url.endswith("/anthropic"):
        base_url = base_url[: -len("/anthropic")].rstrip("/") or "https://api.deepseek.com"
    api_key = (
        os.getenv("SHUTONG_VISION_API_KEY")
        or os.getenv("SHUTONG_AI_API_KEY")
        or os.getenv("DEEPSEEK_API_KEY")
        or ""
    ).strip()
    vision_model = (os.getenv("SHUTONG_VISION_MODEL") or "deepseek-flash").strip() or "deepseek-flash"
    text_model = (
        os.getenv("SHUTONG_TEXT_ENRICH_MODEL")
        or os.getenv("SHUTONG_AI_MODEL")
        or "deepseek-chat"
    ).strip() or "deepseek-chat"
    raw_timeout = (os.getenv("SHUTONG_VISION_TIMEOUT_SECONDS") or "60").strip()
    try:
        timeout_seconds = max(5.0, float(raw_timeout))
    except ValueError:
        timeout_seconds = 60.0

    if not api_key:
        if require_key:
            raise VisionParserConfigError("VISION_PARSER_NOT_CONFIGURED")
        return None
    if not base_url.startswith(("http://", "https://")):
        raise VisionParserConfigError("VISION_BASE_URL_INVALID")
    return VisionParserConfig(
        base_url=base_url,
        api_key=api_key,
        vision_model=vision_model,
        text_model=text_model,
        timeout_seconds=timeout_seconds,
    )


def _open_httpx_client(timeout: float | httpx.Timeout, *, trust_env: bool) -> httpx.Client:
    """构造 httpx 客户端；宿主机若开启 socks5 全局代理但缺 socksio 则回退直连上游。"""
    try:
        return httpx.Client(timeout=timeout, trust_env=trust_env)
    except ImportError:
        return httpx.Client(timeout=timeout, trust_env=False)


_INVALID_JSON_ESCAPE_RE = re.compile(r'\\(?!["\\/bfnrtu])')


def parse_model_json_content(raw_content: str) -> dict[str, Any]:
    """容错解析模型返回的 JSON 文本（剥离 Markdown 围栏、提取对象并修复未双写的 LaTeX 反斜杠）。"""
    text = (raw_content or "").strip()
    if not text:
        raise ValueError("empty json content")


    m_fence = re.search(r"```(?:json)?\s*(.*?)\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if m_fence:
        text = m_fence.group(1).strip()

    if not text.startswith("{"):
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]

    try:
        parsed = json.loads(text)
    except ValueError:

        repaired = _INVALID_JSON_ESCAPE_RE.sub(r"\\\\", text)
        parsed = json.loads(repaired)

    if not isinstance(parsed, dict):
        raise ValueError("json root is not object")
    return parsed


def _post_deepseek_json(
    cfg: VisionParserConfig,
    *,
    model: str,
    messages: list[dict[str, Any]],
    max_tokens: int = 8192,
    timeout_override: float | httpx.Timeout | None = None,
) -> dict[str, Any]:
    """向 DeepSeek / OpenAI 兼容端点发送结构化 JSON 请求并做统一错误处理。"""
    endpoint = f"{cfg.base_url}/chat/completions" if cfg.base_url.endswith("/v1") else f"{cfg.base_url}/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {cfg.api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0.1,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
    }
    is_loopback = (urlparse(endpoint).hostname or "") in {"127.0.0.1", "localhost", "::1"}
    effective_timeout = timeout_override if timeout_override is not None else cfg.timeout_seconds
    try:
        with _open_httpx_client(effective_timeout, trust_env=not is_loopback) as client:
            resp = client.post(endpoint, headers=headers, json=payload)
            resp.raise_for_status()
            body = resp.json()
    except httpx.TimeoutException as exc:
        raise VisionParserUnavailableError("VISION_PARSER_TIMEOUT") from exc
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code if exc.response is not None else 0
        raise VisionParserUnavailableError(f"VISION_PARSER_HTTP_{code}") from exc
    except (httpx.RequestError, ValueError) as exc:
        raise VisionParserUnavailableError("VISION_PARSER_UNAVAILABLE") from exc

    choices = body.get("choices") or []
    first = choices[0] if choices and isinstance(choices[0], dict) else {}
    finish_reason = first.get("finish_reason")
    msg_obj = first.get("message") or {}
    content = str(msg_obj.get("content") or "")
    try:
        return parse_model_json_content(content)
    except (AttributeError, IndexError, TypeError, ValueError) as exc:
        logger.warning(
            "DeepSeek returned invalid JSON: model=%s finish_reason=%s len=%s has_reasoning=%s head=%r",
            model,
            finish_reason,
            len(content),
            bool(msg_obj.get("reasoning_content")),
            content[:240],
        )
        if finish_reason == "length":
            raise VisionParserUnavailableError("VISION_PARSER_TRUNCATED") from exc
        raise VisionParserUnavailableError("VISION_PARSER_INVALID_JSON") from exc

