"""Client for the raw completion API of Basalt, which lets us write inside the thinking."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from ..benchmark.safety import assert_loopback_url

THINK_CLOSE = "</think>"


class ServerError(RuntimeError):
    pass


@dataclass(frozen=True)
class Completion:
    text: str
    finish: str
    prompt_tokens: int
    completion_tokens: int
    seconds: float
    first_token_seconds: float


class RawClient:
    """Talks to one model. `base_url` is the server itself, or llama-swap's /upstream/<model>."""

    def __init__(self, base_url: str, model: str, timeout: float = 900.0) -> None:
        assert_loopback_url(base_url)
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self._open = urllib.request.build_opener(urllib.request.ProxyHandler({})).open

    def _request(self, path: str, body: dict[str, Any] | None) -> Any:
        data = None if body is None else json.dumps({"model": self.model, **body}).encode()
        request = urllib.request.Request(
            self.base_url + path, data, {"Content-Type": "application/json"}
        )
        try:
            return self._open(request, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:500]
            raise ServerError(f"{path}: HTTP {exc.code}: {detail}") from exc
        except OSError as exc:
            raise ServerError(f"{path}: {exc}") from exc

    def _json(self, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            with self._request(path, body) as response:
                value = json.load(response)
        except (OSError, ValueError) as exc:
            raise ServerError(f"{path}: {exc}") from exc
        if not isinstance(value, dict):
            raise ServerError(f"{path}: not a JSON object")
        return value

    def models(self) -> dict[str, Any]:
        return self._json("/v1/models")

    def tokenize(self, text: str) -> list[int]:
        return list(self._json("/tokenize", {"content": text})["tokens"]) if text else []

    def render(self, messages: list[dict[str, str]], effort: str) -> str:
        return str(
            self._json("/apply-template", {"messages": messages, "reasoning_effort": effort})[
                "prompt"
            ]
        )

    def complete(
        self,
        prompt: str,
        max_tokens: int,
        seed: int,
        grammar: str | None = None,
        model: str = "",
    ) -> Completion:
        body: dict[str, Any] = {
            "model": model or self.model,
            "prompt": prompt,
            "max_tokens": max_tokens,
            "seed": seed,
            "stream": True,
        }
        if grammar:
            body["grammar"] = grammar
        started = time.monotonic()
        first = 0.0
        parts: list[str] = []
        finish: str | None = None
        usage: dict[str, int] = {}
        try:
            with self._request("/v1/completions", body) as response:
                for raw in response:
                    line = raw.strip()
                    if not line.startswith(b"data:") or line == b"data: [DONE]":
                        continue
                    chunk = json.loads(line[5:])
                    if "error" in chunk:
                        raise ServerError(f"/v1/completions: {chunk['error']}")
                    choice = chunk["choices"][0]
                    if choice.get("text"):
                        first = first or time.monotonic() - started
                        parts.append(choice["text"])
                    finish = choice.get("finish_reason") or finish
                    usage = chunk.get("usage") or usage
        except (OSError, ValueError, KeyError) as exc:
            raise ServerError(f"/v1/completions: {exc!r}") from exc
        if finish is None or not usage:
            raise ServerError("/v1/completions: the stream ended early")
        return Completion(
            "".join(parts),
            finish,
            usage["prompt_tokens"],
            usage["completion_tokens"],
            time.monotonic() - started,
            first,
        )
