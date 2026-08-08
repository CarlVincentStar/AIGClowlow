"""OpenAI-compatible chat-completions provider.

ProviderA talks to any service that implements the OpenAI ``/chat/completions``
contract (OpenAI, DeepSeek, Moonshot, vLLM, Ollama's OpenAI shim, etc.). The
caller supplies a ``base_url``, ``api_key`` and ``model``; the strategy system
prompt is injected as the ``system`` message and the segment text becomes the
``user`` message.

The API key only ever travels in the ``Authorization`` header. It is never put
into the payload, the ``raw`` echo, the task logs, or any error message.
"""

import re
from typing import Any

import httpx

from app.models.provider import RewriteResult
from app.providers.base import RewriteProvider
from app.services.strategy import load_system_prompt

CHAT_COMPLETIONS_SUFFIX = "/chat/completions"


def _chat_completions_url(base_url: str) -> str:
    base = base_url.rstrip("/")
    if base.endswith(CHAT_COMPLETIONS_SUFFIX):
        return base
    return f"{base}{CHAT_COMPLETIONS_SUFFIX}"


def build_user_message(
    text: str,
    language: str,
    strength: str,
    options: dict[str, Any],
) -> str:
    """Wrap a single segment in an explicit, output-disciplined user message.

    The raw segment goes inside a ``<source>`` boundary so the model can tell the
    text-to-rewrite apart from instructions and context. Nearby segments (for
    coherence) and any quality retry feedback are passed as separate, clearly
    labelled blocks that must NOT be rewritten into the output.
    """
    seg_id = options.get("seg_id", "")
    segment_type = options.get("segment_type", "paragraph")
    context_before = (options.get("context_before") or "").strip()
    context_after = (options.get("context_after") or "").strip()
    retry_hint = (options.get("quality_retry_hint") or "").strip()
    section_kind = (options.get("section_kind") or "unknown").strip()
    section_heading = (options.get("section_heading") or "").strip()
    humanizer_profile = (options.get("humanizer_profile") or "").strip()
    preset = (options.get("preset") or "").strip()
    protected_terms = options.get("protected_terms") or []
    style_profile = (options.get("style_profile") or "").strip()
    change_density = (options.get("change_density") or "").strip()
    style_sample_configured = bool(options.get("style_sample_configured"))
    candidate_index = options.get("candidate_index")
    candidate_count = options.get("candidate_count")
    candidate_goal = (options.get("candidate_goal") or "").strip()

    if language == "en":
        instruction = (
            "Rewrite only the text inside <source>. Output only the rewritten body text. "
            "Do not explain, summarize, add labels, use Markdown fences, or include the context."
        )
        context_label = "Context for coherence only; do not rewrite it into the output."
        feedback_label = "Quality feedback for this retry"
    else:
        instruction = (
            "只改写 <source> 标签内的正文。只输出改写后的正文，不要解释、不要总结、不要添加标签、"
            "不要使用 Markdown 代码块、不要把上下文写进输出。"
        )
        context_label = "以下内容仅供理解上下文，不要改写进输出。"
        feedback_label = "本次重试的质量反馈"

    parts = [instruction]
    if context_before or context_after:
        parts.append(
            f"<context note=\"{context_label}\">\n"
            f"<before>{context_before}</before>\n"
            f"<after>{context_after}</after>\n"
            f"</context>"
        )
    if retry_hint:
        parts.append(f"<quality_feedback>{feedback_label}：{retry_hint}</quality_feedback>")
    if section_kind != "unknown" or humanizer_profile:
        parts.append(
            f"<strategy note=\"只读策略信息，不要输出到结果中\">"
            f"section_kind={section_kind}; "
            f"section_heading={section_heading}; "
            f"humanizer_profile={humanizer_profile}"
            f"</strategy>"
        )
    if preset or protected_terms or style_profile or change_density:
        terms = "、".join(str(term) for term in protected_terms)
        # Style controls are metadata only; the distilled style guidance already
        # lives in the system prompt. The raw style sample is never included here —
        # only a boolean that one was configured.
        parts.append(
            f"<user_controls note=\"只读控制信息，不要输出到结果中\">"
            f"preset={preset}; protected_terms={terms}; "
            f"style_profile={style_profile}; change_density={change_density}; "
            f"style_sample_configured={'true' if style_sample_configured else 'false'}"
            f"</user_controls>"
        )
    if candidate_index and candidate_count and candidate_goal:
        parts.append(
            f"<candidate note=\"只读候选目标，不要输出到结果中\">"
            f"candidate_index={candidate_index}/{candidate_count}; "
            f"goal={candidate_goal}"
            f"</candidate>"
        )
    parts.append(
        f"<source seg_id={seg_id} segment_type={segment_type} language={language} strength={strength}>\n"
        f"{text}\n"
        f"</source>"
    )
    return "\n\n".join(parts)


WRAPPER_PREFIXES = (
    "改写后：",
    "改写后的文本：",
    "润色后：",
    "润色后的文本：",
    "以下是改写后的文本：",
    "Here is the rewritten text:",
    "Rewritten text:",
)

# Model explanation / rewrite-notes blocks that must never reach a stored
# rewrite. These catch leaked "改写说明" sections, numbered operation lists, and
# 原文/改写后 comparison labels that ProviderA sometimes appends to the body.
EXPLANATION_LEAK_PATTERNS = (
    r"(?m)^#{1,6}\s*(主要改写|改写说明|修改说明|操作说明)",
    r"(?m)^\s*\d+[.、]\s*\*\*(句法|词汇|逻辑|结构|语气)",
    r"(?m)^\s*[-*]\s*原文[：:]",
    r"(?m)^\s*[-*]\s*改写后[：:]",
    r"(?m)^\s*原文[：:].*\n\s*(修改后|改写后)[：:]",
    r"(?m)^\s*(修改后|改写后)[：:].*\n\s*(说明|分析)[：:]",
)

# Inline (non-line-start) explanation-notes markers. ProviderA sometimes appends
# a rewrite-notes block directly after the body on the same line, e.g.
# ``…变化。### 主要改写操作说明1. **句法深度重组**：* 原文“…”``. The line-anchored
# patterns above miss these, so they are matched as plain substrings.
INLINE_EXPLANATION_LEAK_MARKERS = (
    "### 主要改写",
    "主要改写操作说明",
    "句法深度重组",
    "词汇降维",
    "逻辑连接",
    "结构调整",
    "原文“",
    "原文：",
    "修改后：",
    "改写后：",
)

SOURCE_ECHO_RE = re.compile(
    r"^<source\b[^>]*>\s*(?P<body>.*?)\s*</source>$",
    flags=re.IGNORECASE | re.DOTALL,
)

CONTROL_TAG_RE = re.compile(
    r"</?(?:context|before|after|strategy|user_controls|quality_feedback|candidate|source)\b",
    flags=re.IGNORECASE,
)


def _has_explanation_leak(cleaned: str) -> bool:
    if any(re.search(pattern, cleaned) for pattern in EXPLANATION_LEAK_PATTERNS):
        return True

    marker_hits = [marker for marker in INLINE_EXPLANATION_LEAK_MARKERS if marker in cleaned]
    if "###" in cleaned and marker_hits:
        return True
    if "主要改写操作说明" in cleaned or "句法深度重组" in cleaned:
        return True
    if ("原文“" in cleaned or "原文：" in cleaned) and (
        "改写" in cleaned or "修改后" in cleaned or "调整" in cleaned
    ):
        return True
    return False


def clean_rewritten_text(content: str, original: str) -> str:
    """Strip common model-style wrappers from a rewrite response.

    Removes leading/trailing Markdown fences, surrounding quotes, and known
    "改写后：" style labels. Rejects responses that are only a meta explanation
    ("我已经根据要求...") rather than actual rewritten body text.
    """
    cleaned = (content or "").strip()
    cleaned = re.sub(r"^```(?:text|markdown)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    cleaned = cleaned.strip().strip("\"'“”")

    for prefix in WRAPPER_PREFIXES:
        if cleaned.lower().startswith(prefix.lower()):
            cleaned = cleaned[len(prefix):].strip()
            break

    source_echo = SOURCE_ECHO_RE.match(cleaned)
    if source_echo:
        cleaned = source_echo.group("body").strip()

    if CONTROL_TAG_RE.search(cleaned):
        raise ValueError("ProviderA returned control/context tags instead of pure rewritten text")

    if _has_explanation_leak(cleaned):
        raise ValueError(
            "ProviderA returned explanation/wrapper labels instead of pure rewritten text"
        )

    explanation_patterns = (
        "我已经根据要求",
        "以上是",
        "如果你需要",
        "Here is",
        "I have rewritten",
    )
    if any(p.lower() in cleaned.lower() for p in explanation_patterns) and len(cleaned) < 80:
        raise ValueError("ProviderA returned explanation instead of rewritten text")

    if not cleaned:
        raise ValueError("ProviderA returned empty rewritten_text")
    return cleaned


class ProviderA(RewriteProvider):
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str = "deepseek-chat",
        timeout: int = 60,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    async def rewrite(
        self,
        text: str,
        language: str,
        strength: str,
        options: dict[str, Any],
    ) -> RewriteResult:
        prompt_profile = options.get("prompt_profile")
        system_prompt = options.get("system_prompt")
        if not system_prompt and isinstance(prompt_profile, str):
            system_prompt = load_system_prompt(prompt_profile)

        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})

        messages.append(
            {
                "role": "user",
                "content": build_user_message(
                    text, language=language, strength=strength, options=options
                ),
            }
        )

        # Standard OpenAI chat-completions payload. Sampling params come from the
        # strategy options (mapped per strength); the API key stays in headers.
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
        }
        temperature = options.get("temperature")
        if temperature is not None:
            payload["temperature"] = temperature
        top_p = options.get("top_p")
        if top_p is not None:
            payload["top_p"] = top_p

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        url = _chat_completions_url(self.base_url)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(url, json=payload, headers=headers)
            response.raise_for_status()
            data = response.json()

        rewritten_text = _extract_message_content(data)
        if not isinstance(rewritten_text, str):
            raise ValueError("ProviderA returned empty rewritten_text")
        rewritten_text = clean_rewritten_text(rewritten_text, text)

        usage = data.get("usage") or {}
        return RewriteResult(
            rewritten_text=rewritten_text,
            raw=data,
            tokens_used=usage.get("total_tokens"),
            provider="provider_a",
        )


def _extract_message_content(data: dict[str, Any]) -> str | None:
    """Pull the assistant message out of an OpenAI-compatible response."""
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return None
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    if not isinstance(message, dict):
        return None
    content = message.get("content")
    return content if isinstance(content, str) else None


async def probe_provider_a(
    base_url: str, api_key: str, model: str, timeout: int = 15
) -> dict[str, Any]:
    """Lightweight reachability/auth/format check for the test-connection UI.

    Returns ``{"ok": bool, "message": str, "error_code": str | None}`` instead of
    raising, so the caller can show a human-readable result. The API key is only
    sent in the ``Authorization`` header and is never echoed back.
    """
    url = _chat_completions_url(base_url)
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": "ping"}],
        "max_tokens": 1,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(url, json=payload, headers=headers)
    except (httpx.ConnectError, httpx.ConnectTimeout):
        return {
            "ok": False,
            "error_code": "service_unreachable",
            "message": f"无法连接到服务（{base_url}），请检查 Base URL 与网络。",
        }
    except httpx.TimeoutException:
        return {
            "ok": False,
            "error_code": "timeout",
            "message": "请求超时，服务可能不可达或响应过慢。",
        }
    except httpx.InvalidURL:
        return {
            "ok": False,
            "error_code": "invalid_base_url",
            "message": "Base URL 格式无效，请填写完整地址（如 https://api.deepseek.com/v1）。",
        }
    except httpx.HTTPError:
        return {
            "ok": False,
            "error_code": "service_unreachable",
            "message": "发起请求时出错，请检查 Base URL 与网络。",
        }

    if response.status_code in (401, 403):
        return {
            "ok": False,
            "error_code": "auth_failed",
            "message": "鉴权失败（401/403），请检查 API Key 是否正确。",
        }
    if response.status_code == 404:
        return {
            "ok": False,
            "error_code": "not_found",
            "message": "接口返回 404，请确认 Base URL 指向 OpenAI 兼容的 /chat/completions 根地址。",
        }
    if response.status_code >= 400:
        return {
            "ok": False,
            "error_code": "http_error",
            "message": f"服务返回错误状态码 {response.status_code}。",
        }

    try:
        data = response.json()
    except ValueError:
        return {
            "ok": False,
            "error_code": "incompatible_response",
            "message": "响应不是 JSON，可能不是 OpenAI 兼容接口。",
        }
    if _extract_message_content(data) is None:
        return {
            "ok": False,
            "error_code": "incompatible_response",
            "message": "响应缺少 choices[].message.content，格式与 OpenAI 兼容接口不符。",
        }
    return {
        "ok": True,
        "error_code": None,
        "message": "连接成功，接口可用。",
    }
