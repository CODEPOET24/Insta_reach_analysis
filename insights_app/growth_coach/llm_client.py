"""Resilient free-tier LLM client with multi-model & multi-provider fallback.

Rotates across independent Groq model rate-limit buckets, tracks per-model
429 cooldowns in Django cache so throttled models are skipped immediately,
supports optional multiple free Groq keys (GROQ_API_KEYS), and optionally falls
back to Google AI Studio (GEMINI_API_KEY) or OpenRouter free tier
(OPENROUTER_API_KEY) — with zero paid services required.
"""
import os
import re
import time

import requests
from django.core.cache import cache

DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
DEFAULT_GROQ_FALLBACKS = (
    "openai/gpt-oss-20b",
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "qwen/qwen3-32b",
    "meta-llama/llama-4-scout-17b-16e-instruct",
)


def _split_csv_env(name):
    raw = os.environ.get(name, "")
    return [item.strip() for item in raw.split(",") if item.strip()]


def get_groq_api_keys():
    keys = []
    primary = os.environ.get("GROQ_API_KEY", "").strip()
    if primary:
        keys.append(primary)
    for k in _split_csv_env("GROQ_API_KEYS"):
        if k not in keys:
            keys.append(k)
    return keys


def get_groq_models():
    primary = os.environ.get("GROQ_MODEL", DEFAULT_GROQ_MODEL).strip() or DEFAULT_GROQ_MODEL
    configured_fallbacks = _split_csv_env("GROQ_FALLBACK_MODELS")
    candidates = [primary] + (configured_fallbacks if configured_fallbacks else list(DEFAULT_GROQ_FALLBACKS))
    ordered = []
    for model in candidates:
        if model and model not in ordered:
            ordered.append(model)
    return ordered


def _cooldown_key(provider, identifier):
    slug = re.sub(r"[^a-z0-9]+", "_", f"{provider}_{identifier}".lower()).strip("_")[:120]
    return f"llm_cooldown_v1_{slug}"


def _is_in_cooldown(provider, identifier):
    return bool(cache.get(_cooldown_key(provider, identifier)))


def _mark_cooldown(provider, identifier, seconds):
    cache.set(_cooldown_key(provider, identifier), True, max(15, int(seconds)))


def _clean_model_text(text):
    cleaned = re.sub(r"<think>.*?</think>", " ", str(text or ""), flags=re.S | re.I)
    return cleaned.strip()


def _parse_retry_after(response, default=60):
    raw = response.headers.get("retry-after", "").strip()
    try:
        val = float(raw)
        if val > 0:
            return val
    except (TypeError, ValueError):
        pass
    return float(default)


def _post_openai_compatible(url, api_key, model, messages, *, temperature=0.3, max_tokens=280, timeout=(6, 22), extra_headers=None):
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    if extra_headers:
        headers.update(extra_headers)
    return requests.post(
        url,
        headers=headers,
        json={
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        },
        timeout=timeout,
    )


def call_free_llm(messages, *, temperature=0.3, max_tokens=280, timeout=(6, 22)):
    """Try Groq models (plus optional free Gemini / OpenRouter) and return (text, meta).

    Returns (answer_text, {"provider": ..., "model": ...}) on success, or
    (None, {"rate_limited": bool, "configured": bool, "error": str}) when all
    configured providers are unavailable or rate-limited.
    """
    groq_keys = get_groq_api_keys()
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    openrouter_key = os.environ.get("OPENROUTER_API_KEY", "").strip()

    configured = bool(groq_keys or gemini_key or openrouter_key)
    if not configured:
        return None, {"configured": False, "rate_limited": False, "error": "No AI API key configured."}

    saw_rate_limit = False
    last_error = ""

    # 1. Try Groq across all active models (and any configured extra free keys)
    if groq_keys:
        models = get_groq_models()
        for key_idx, api_key in enumerate(groq_keys):
            for model in models:
                cooldown_id = f"k{key_idx}_{model}"
                if _is_in_cooldown("groq", cooldown_id):
                    saw_rate_limit = True
                    continue
                try:
                    response = _post_openai_compatible(
                        "https://api.groq.com/openai/v1/chat/completions",
                        api_key,
                        model,
                        messages,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        timeout=timeout,
                    )
                    if response.status_code == 429:
                        wait_s = _parse_retry_after(response, default=65)
                        if 0 < wait_s <= 1.5:
                            time.sleep(wait_s)
                            response = _post_openai_compatible(
                                "https://api.groq.com/openai/v1/chat/completions",
                                api_key,
                                model,
                                messages,
                                temperature=temperature,
                                max_tokens=max_tokens,
                                timeout=timeout,
                            )
                        if response.status_code == 429:
                            saw_rate_limit = True
                            _mark_cooldown("groq", cooldown_id, min(max(wait_s, 45), 600))
                            last_error = "Groq rate limit reached."
                            continue
                    if response.status_code in (400, 404):
                        # Model unavailable/decommissioned on this account -> skip for 1 hour
                        _mark_cooldown("groq", cooldown_id, 3600)
                        last_error = f"Model {model} unavailable (HTTP {response.status_code})."
                        continue
                    if response.status_code in (401, 403):
                        _mark_cooldown("groq", cooldown_id, 600)
                        last_error = f"Groq authentication error (HTTP {response.status_code})."
                        break
                    response.raise_for_status()
                    content = _clean_model_text(response.json()["choices"][0]["message"]["content"])
                    if content:
                        return content, {"provider": "groq", "model": model}
                except (requests.RequestException, ValueError, KeyError, TypeError, IndexError) as exc:
                    last_error = str(exc)[:180]
                    continue

    # 2. Optional free Google AI Studio fallback (GEMINI_API_KEY, no card required)
    if gemini_key:
        for model in ("gemini-2.5-flash", "gemini-2.5-flash-lite"):
            if _is_in_cooldown("gemini", model):
                saw_rate_limit = True
                continue
            try:
                response = _post_openai_compatible(
                    "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
                    gemini_key,
                    model,
                    messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    timeout=timeout,
                )
                if response.status_code == 429:
                    saw_rate_limit = True
                    _mark_cooldown("gemini", model, min(max(_parse_retry_after(response, 60), 30), 600))
                    continue
                if response.status_code in (400, 404):
                    _mark_cooldown("gemini", model, 3600)
                    continue
                response.raise_for_status()
                content = _clean_model_text(response.json()["choices"][0]["message"]["content"])
                if content:
                    return content, {"provider": "gemini", "model": model}
            except (requests.RequestException, ValueError, KeyError, TypeError, IndexError) as exc:
                last_error = str(exc)[:180]
                continue

    # 3. Optional free OpenRouter fallback (OPENROUTER_API_KEY, :free router)
    if openrouter_key and not _is_in_cooldown("openrouter", "free"):
        try:
            response = _post_openai_compatible(
                "https://openrouter.ai/api/v1/chat/completions",
                openrouter_key,
                os.environ.get("OPENROUTER_MODEL", "openrouter/free").strip() or "openrouter/free",
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout=timeout,
            )
            if response.status_code == 429:
                saw_rate_limit = True
                _mark_cooldown("openrouter", "free", min(max(_parse_retry_after(response, 90), 45), 900))
            elif response.ok:
                content = _clean_model_text(response.json()["choices"][0]["message"]["content"])
                if content:
                    return content, {"provider": "openrouter", "model": "openrouter/free"}
        except (requests.RequestException, ValueError, KeyError, TypeError, IndexError) as exc:
            last_error = str(exc)[:180]

    return None, {
        "configured": True,
        "rate_limited": saw_rate_limit,
        "error": last_error or "All free AI models are currently busy or rate-limited.",
    }
