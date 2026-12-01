"""Thin client for the Google Gemini API (free tier), over plain REST.

Two modes:
  * generate_json(): structured output (no web access)
  * grounded(): answer using Google Search grounding; returns text + web sources
"""
from __future__ import annotations

import json
import logging
import re
import time

import requests

from .config import secret

log = logging.getLogger(__name__)
API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class LLMUnavailable(RuntimeError):
    pass


class Gemini:
    def __init__(self, models: list[str], api_key: str | None = None):
        self.key = api_key or secret("GEMINI_API_KEY")
        self.models = models

    @property
    def available(self) -> bool:
        return bool(self.key)

    _last_call = 0.0
    MIN_GAP = 7.0  # seconds between calls: stays under the free tier's per-minute limit

    def _call(self, body: dict) -> tuple[dict, str]:
        wait = Gemini._last_call + self.MIN_GAP - time.time()
        if wait > 0:
            time.sleep(wait)
        Gemini._last_call = time.time()
        if not self.key:
            raise LLMUnavailable("GEMINI_API_KEY is not set")
        last = None
        models = list(self.models)
        for rnd in range(4):  # rounds over all models: a busy (503) or rate-limited model is skipped for now
            for model in list(models):
                try:
                    r = requests.post(API.format(model=model), params={"key": self.key},
                                      json=body, timeout=180)
                except requests.RequestException as e:
                    last = f"{model}: {e}"
                    continue
                if r.status_code == 200:
                    data = r.json()
                    if data.get("candidates"):
                        return data, model
                    last = f"{model}: empty response {str(data)[:300]}"
                    continue
                last = f"{model}: HTTP {r.status_code} {r.text[:200]}"
                log.warning("Gemini %s", last.split("\n")[0][:160])
                if r.status_code not in (429, 500, 502, 503, 504):
                    models.remove(model)  # unknown or retired model id: stop trying it
            if not models:
                break
            time.sleep(20 * (rnd + 1))
        raise LLMUnavailable(last or "no model answered")

    @staticmethod
    def _text(data: dict) -> str:
        parts = data["candidates"][0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts)

    def generate_json(self, prompt: str, system: str | None = None, temperature: float = 0.6):
        body = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": temperature,
                                 "responseMimeType": "application/json"},
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        data, model = self._call(body)
        log.info("Gemini JSON answer from %s", model)
        return parse_json(self._text(data))

    def grounded(self, prompt: str, system: str | None = None) -> tuple[str, list[dict]]:
        body = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "tools": [{"google_search": {}}],
            "generationConfig": {"temperature": 0.2},
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        data, model = self._call(body)
        meta = data["candidates"][0].get("groundingMetadata", {}) or {}
        sources = []
        for ch in meta.get("groundingChunks", []) or []:
            web = ch.get("web") or {}
            if web.get("uri"):
                sources.append({"title": web.get("title", ""), "url": web["uri"]})
        log.info("Gemini grounded answer from %s with %d sources", model, len(sources))
        return self._text(data), sources


def parse_json(text: str):
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # take the outermost {...} or [...]
        for open_c, close_c in (("{", "}"), ("[", "]")):
            a, b = text.find(open_c), text.rfind(close_c)
            if a != -1 and b > a:
                try:
                    return json.loads(text[a:b + 1])
                except json.JSONDecodeError:
                    continue
        raise
