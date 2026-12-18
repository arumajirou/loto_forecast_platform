"""OpenAI-compatible endpoint adapter built on the Python standard library.

The adapter speaks ``/chat/completions`` over ``urllib.request``. Credentials
come from ``LOTO_BENCHMARK_API_KEY`` when set; the value is never logged and
every persisted endpoint string is redacted.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from http.client import HTTPResponse

from .exceptions import InfrastructureError, ModelTimeoutError
from .redaction import API_KEY_ENV_VAR, redact_value


@dataclass(frozen=True)
class ChatMessage:
    role: str
    content: str


@dataclass(frozen=True)
class ModelReply:
    content: str
    finish_reason: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    ttft_seconds: float | None = None
    decode_seconds: float | None = None
    raw_request_redacted: dict[str, object] = field(default_factory=dict)


def redact_endpoint(base_url: str) -> str:
    parsed = urllib.parse.urlsplit(base_url)
    host = parsed.hostname or ""
    if parsed.username or parsed.password:
        host = f"[REDACTED]@{host}"
    netloc = host
    if parsed.port:
        netloc = f"{host}:{parsed.port}"
    path = urllib.parse.quote(parsed.path)
    return urllib.parse.urlunsplit((parsed.scheme, netloc, path, "", ""))


class OpenAICompatibleAdapter:
    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        api_key: str | None = None,
        timeout_seconds: float = 120.0,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key if api_key is not None else os.environ.get(API_KEY_ENV_VAR)
        self.timeout_seconds = timeout_seconds

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _payload(
        self,
        messages: list[ChatMessage],
        *,
        max_tokens: int,
        temperature: float,
        top_p: float,
        seed: int | None,
        stop: list[str] | None,
        stream: bool,
    ) -> dict[str, object]:
        payload: dict[str, object] = {
            "model": self.model,
            "messages": [
                {"role": message.role, "content": message.content} for message in messages
            ],
            "max_tokens": max_tokens,
            "temperature": temperature,
            "top_p": top_p,
            "stream": stream,
        }
        if seed is not None:
            payload["seed"] = seed
        if stop:
            payload["stop"] = stop
        return payload

    def chat(
        self,
        messages: list[ChatMessage],
        *,
        max_tokens: int = 512,
        temperature: float = 0.0,
        top_p: float = 1.0,
        seed: int | None = None,
        stop: list[str] | None = None,
        stream: bool = False,
    ) -> ModelReply:
        payload = self._payload(
            messages,
            max_tokens=max_tokens,
            temperature=temperature,
            top_p=top_p,
            seed=seed,
            stop=stop,
            stream=stream,
        )
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers=self._headers(),
            method="POST",
        )
        started = time.monotonic()
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                if stream:
                    return self._read_stream(response, started, payload)
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            raise InfrastructureError(
                f"endpoint returned HTTP {exc.code}: {redact_value(detail, self.api_key)}"
            ) from exc
        except urllib.error.URLError as exc:
            reason = redact_value(str(exc.reason), self.api_key)
            raise InfrastructureError(f"endpoint unreachable: {reason}") from exc
        except TimeoutError as exc:
            raise ModelTimeoutError("endpoint request timed out") from exc
        elapsed = time.monotonic() - started
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError as exc:
            raise InfrastructureError(f"invalid JSON from endpoint: {exc}") from exc
        return self._parse_response(parsed, elapsed, payload)

    def _read_stream(
        self, response: HTTPResponse, started: float, payload: dict[str, object]
    ) -> ModelReply:
        content_parts: list[str] = []
        finish_reason: str | None = None
        ttft: float | None = None
        usage: dict[str, object] = {}
        for raw_line in response:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line or not line.startswith("data:"):
                continue
            data = line[len("data:") :].strip()
            if data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                raise InfrastructureError("malformed streaming chunk from endpoint") from None
            if not isinstance(chunk, dict):
                continue
            usage_candidate = chunk.get("usage")
            if isinstance(usage_candidate, dict):
                usage = usage_candidate
            choices = chunk.get("choices")
            if not isinstance(choices, list) or not choices:
                continue
            choice = choices[0]
            if not isinstance(choice, dict):
                continue
            delta = choice.get("delta")
            if isinstance(delta, dict):
                piece = delta.get("content")
                if isinstance(piece, str) and piece:
                    if ttft is None:
                        ttft = time.monotonic() - started
                    content_parts.append(piece)
            reason = choice.get("finish_reason")
            if isinstance(reason, str):
                finish_reason = reason
        elapsed = time.monotonic() - started
        raw_prompt = usage.get("prompt_tokens")
        raw_completion = usage.get("completion_tokens")
        prompt_tokens = int(raw_prompt) if isinstance(raw_prompt, (int, float)) else 0
        completion_tokens = (
            int(raw_completion) if isinstance(raw_completion, (int, float)) else 0
        )
        return ModelReply(
            content="".join(content_parts),
            finish_reason=finish_reason,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            ttft_seconds=ttft,
            decode_seconds=elapsed if ttft is None else max(elapsed - ttft, 0.0),
            raw_request_redacted={"stream": True, "model": payload.get("model")},
        )

    def _parse_response(
        self, parsed: dict[str, object], elapsed: float, payload: dict[str, object]
    ) -> ModelReply:
        choices = parsed.get("choices")
        if not isinstance(choices, list) or not choices:
            raise InfrastructureError("endpoint response contained no choices")
        first = choices[0]
        if not isinstance(first, dict):
            raise InfrastructureError("endpoint response choice is not an object")
        message = first.get("message")
        content = ""
        if isinstance(message, dict):
            raw_content = message.get("content")
            if isinstance(raw_content, str):
                content = raw_content
        finish_reason = first.get("finish_reason")
        usage = parsed.get("usage")
        prompt_tokens = 0
        completion_tokens = 0
        if isinstance(usage, dict):
            raw_prompt = usage.get("prompt_tokens")
            raw_completion = usage.get("completion_tokens")
            if isinstance(raw_prompt, (int, float)):
                prompt_tokens = int(raw_prompt)
            if isinstance(raw_completion, (int, float)):
                completion_tokens = int(raw_completion)
        return ModelReply(
            content=content,
            finish_reason=finish_reason if isinstance(finish_reason, str) else None,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            ttft_seconds=None,
            decode_seconds=elapsed,
            raw_request_redacted={
                "stream": False,
                "model": payload.get("model"),
                "max_tokens": payload.get("max_tokens"),
            },
        )