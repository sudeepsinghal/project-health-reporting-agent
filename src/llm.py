"""Thin, defensive wrapper around a local open-source LLM served by Ollama.

Design rules that keep the system trustworthy:
  * The LLM NEVER computes or changes the RAG colour. It only reads free text
    and writes prose. All numbers come from the deterministic engine.
  * temperature=0 for reproducible wording.
  * Every structured call requests JSON and validates it; on any failure we
    fall back to a deterministic template so the pipeline never crashes and
    never blocks on the model being unavailable.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

import requests

from . import config


@dataclass
class LLMStatus:
    available: bool
    model: str
    detail: str


def _list_models(host: str) -> list[str]:
    try:
        r = requests.get(f"{host}/api/tags", timeout=5)
        r.raise_for_status()
        return [m["name"] for m in r.json().get("models", [])]
    except Exception:
        return []


def resolve_model() -> LLMStatus:
    """Pick the configured model, or its fallback, or report unavailable."""
    host = config.LLM["host"]
    models = _list_models(host)
    if not models:
        return LLMStatus(False, config.LLM["model"],
                         "Ollama not reachable; using deterministic templates.")
    for want in (config.LLM["model"], config.LLM["fallback_model"]):
        # Prefer an exact tag match; fall back to the model family prefix.
        if want in models:
            return LLMStatus(True, want, f"Using local model '{want}'.")
        prefix = want.split(":")[0]
        match = next((m for m in models if m.startswith(prefix)), None)
        if match:
            return LLMStatus(True, match, f"Using local model '{match}'.")
    return LLMStatus(True, models[0], f"Using available model '{models[0]}'.")


class LLMClient:
    """Generates text / JSON from the local model, with a hard fallback path."""

    def __init__(self, status: LLMStatus | None = None):
        self.status = status or resolve_model()
        self.host = config.LLM["host"]

    @property
    def available(self) -> bool:
        return self.status.available

    def _generate(self, prompt: str, system: str = "", json_mode: bool = False) -> str:
        payload = {
            "model": self.status.model,
            "prompt": prompt,
            "system": system,
            "stream": False,
            "options": {
                "temperature": config.LLM["temperature"],
                "num_predict": config.LLM["num_predict"],
            },
        }
        if json_mode:
            payload["format"] = "json"
        r = requests.post(f"{self.host}/api/generate", json=payload,
                          timeout=config.LLM["timeout_s"])
        r.raise_for_status()
        return r.json().get("response", "").strip()

    # -- public helpers ---------------------------------------------------- #
    def complete(self, prompt: str, system: str = "", fallback: str = "") -> str:
        """Free-text generation. Returns `fallback` if the model is unavailable
        or errors."""
        if not self.available:
            return fallback
        try:
            out = self._generate(prompt, system)
            return out or fallback
        except Exception:
            return fallback

    def complete_json(self, prompt: str, system: str = "",
                      fallback: dict | None = None) -> dict:
        """Structured generation with validation. Always returns a dict."""
        fallback = fallback or {}
        if not self.available:
            return fallback
        try:
            raw = self._generate(prompt, system, json_mode=True)
            return _extract_json(raw) or fallback
        except Exception:
            return fallback


def _extract_json(text: str) -> dict | None:
    """Parse JSON, tolerating stray prose around the object."""
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group())
        except json.JSONDecodeError:
            return None
    return None
