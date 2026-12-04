"""The language model VeroMesh may use, and where each model comes from.

VeroMesh ships no model and picks none: an administrator points it at a model endpoint that
speaks the OpenAI-compatible API (``/v1/models``, ``/v1/chat/completions``): a private gateway
such as Iterate.ai's AgentWatch, an inference server such as Iterate.ai's Lifeboat, vLLM or
Ollama, or a cloud service such as Azure OpenAI. The key, if one is needed, comes from the
install's secrets (``VEROMESH_AI_API_KEY``), never from this setting.

Every model name is placed against the catalogue below, which says who made it, where they are
based and under what licence, and how VeroMesh regards it:

- ``reference``: what VeroMesh is built and tested on, and what VeroMesh would deploy to a
  customer (OpenAI's gpt-oss, IBM's Granite);
- ``allowed``: known, of acceptable origin, its licence fits VeroMesh's policy or is a service
  the customer contracts for;
- ``review``: of acceptable origin, but under a licence of its own to read before use (Llama,
  Gemma);
- ``caution``: from a developer based in the People's Republic of China, or built on such a
  model. The customer may still choose it: VeroMesh warns, asks the administrator to confirm,
  and records the choice on the decision log. VeroMesh's own reference is never one of these;
- ``unknown``: not in the catalogue: the origin cannot be told from the name, so check its
  model card.

A name is matched by the words in it, so a fine-tune names its base (``DeepSeek-R1-Distill-
Llama`` is a DeepSeek model distilled into Llama, and is ``caution``). A gateway can rename a
model, so the gateway's own allowlist and the customer's procurement remain the controls; this
is a warning and a record.
"""

from __future__ import annotations

import re
from typing import Any

SETTING = "ai-model"
STATUSES = ("reference", "allowed", "review", "caution", "unknown")

#: (match words, family, developer, country, licence, status). The first family whose words
#: appear in the name wins, and caution families are checked first, so a fine-tune of one is
#: placed by its base.
CAUTION: list[tuple[tuple[str, ...], str, str]] = [
    (("qwen", "qwq"), "Qwen", "Alibaba Cloud"),
    (("deepseek",), "DeepSeek", "DeepSeek"),
    (("glm", "chatglm", "codegeex", "zhipu"), "GLM", "Zhipu AI"),
    (("kimi", "moonshot"), "Kimi", "Moonshot AI"),
    (("minimax", "abab"), "MiniMax", "MiniMax"),
    (("yi",), "Yi", "01.AI"),
    (("baichuan",), "Baichuan", "Baichuan"),
    (("internlm", "internvl"), "InternLM", "Shanghai AI Laboratory"),
    (("hunyuan",), "Hunyuan", "Tencent"),
    (("ernie",), "ERNIE", "Baidu"),
    (("doubao", "seed-oss"), "Doubao / Seed", "ByteDance"),
    (("step",), "Step", "StepFun"),
]
KNOWN: list[tuple[tuple[str, ...], str, str, str, str, str]] = [
    (("gpt-oss",), "gpt-oss", "OpenAI", "United States", "Apache-2.0", "reference"),
    (("granite",), "Granite", "IBM", "United States", "Apache-2.0", "reference"),
    (
        ("mistral", "mixtral", "ministral", "magistral", "devstral", "codestral", "pixtral"),
        "Mistral",
        "Mistral AI",
        "France",
        "Apache-2.0 for most open models; some under Mistral's own licence: check the model card",
        "allowed",
    ),
    (("phi",), "Phi", "Microsoft", "United States", "MIT", "allowed"),
    (("olmo",), "OLMo", "Allen Institute for AI", "United States", "Apache-2.0", "allowed"),
    (
        ("nemotron",),
        "Nemotron",
        "NVIDIA",
        "United States",
        "NVIDIA open model licence: check the model card",
        "review",
    ),
    (("llama",), "Llama", "Meta", "United States", "Llama community licence (its own terms)", "review"),
    (("gemma",), "Gemma", "Google", "United States", "Gemma terms of use (its own terms)", "review"),
    (
        ("gpt", "o1", "o3", "o4"),
        "GPT (service)",
        "OpenAI",
        "United States",
        "a service the customer contracts for",
        "allowed",
    ),
    (
        ("claude",),
        "Claude (service)",
        "Anthropic",
        "United States",
        "a service the customer contracts for",
        "allowed",
    ),
    (
        ("gemini",),
        "Gemini (service)",
        "Google",
        "United States",
        "a service the customer contracts for",
        "allowed",
    ),
    (
        ("command", "cohere", "aya"),
        "Command",
        "Cohere",
        "Canada",
        "a service, or CC-BY-NC for the open weights: check",
        "review",
    ),
]
#: What VeroMesh builds and tests on, in the order it suggests them.
REFERENCE = [
    {"model": "gpt-oss-20b", "use": "general reading of documents; runs on one GPU with 16 GB"},
    {"model": "gpt-oss-120b", "use": "the larger model, on one 80 GB GPU"},
    {
        "model": "granite-4.0-h-small",
        "use": "IBM's model, Apache-2.0 and ISO 42001 certified; the base for a model trained to read documents",
    },
]


def _words(name: str) -> list[str]:
    """The words of a model name: ``org/Model-Name-7B:latest`` -> ``model``, ``name``, ``7b``..."""
    return [w for w in re.split(r"[^a-z0-9.]+", name.lower()) if w]


def _has(name: str, word: str) -> bool:
    low = name.lower()
    if "-" in word:
        return word in low
    words = _words(name)
    # a family word matches a whole word or the start of one (qwen2.5, granite3.3, phi4, glm4)
    return any(
        w == word
        or (w.startswith(word) and (len(w) == len(word) or w[len(word)].isdigit() or w[len(word)] == "."))
        for w in words
    )


def classify(name: str) -> dict[str, Any]:
    """Where a model comes from and how VeroMesh regards it (see the module notes)."""
    name = (name or "").strip()
    for words, family, developer in CAUTION:
        if any(_has(name, w) for w in words):
            return {
                "model": name,
                "family": family,
                "developer": developer,
                "country": "China",
                "licence": "check the model card",
                "status": "caution",
                "warning": (
                    f"{name} is {'built on ' if not _starts(name, words) else ''}a {family} model, from {developer}, "
                    "a developer based in China. You may use it; VeroMesh does not build on it or deploy it, "
                    "and the choice goes on the decision log."
                ),
            }
    for words, family, developer, country, licence, status in KNOWN:
        if any(_has(name, w) for w in words):
            out = {
                "model": name,
                "family": family,
                "developer": developer,
                "country": country,
                "licence": licence,
                "status": status,
            }
            if status == "review":
                out["warning"] = f"{family} is under {licence}: read its terms before using it."
            return out
    return {
        "model": name,
        "family": None,
        "developer": None,
        "country": None,
        "licence": None,
        "status": "unknown",
        "warning": "VeroMesh cannot tell where this model comes from by its name: check its model card (its developer and its base model).",
    }


def _starts(name: str, words: tuple[str, ...]) -> bool:
    """Whether the name's model part (after any ``org/``) begins with one of the words."""
    model = name.lower().rsplit("/", 1)[-1]
    return any(model.startswith(w) for w in words)


def check(body: dict) -> dict:
    """The setting as given, checked: ``endpoint`` (an http(s) URL ending before ``/v1``, or with
    it), ``model``, and ``enabled``."""
    allowed = {"endpoint", "model", "enabled", "confirm"}
    extra = set(body) - allowed
    if extra:
        raise ValueError(f"Not a setting of the AI model: {', '.join(sorted(extra))}.")
    out: dict[str, Any] = {}
    if "endpoint" in body:
        ep = str(body["endpoint"] or "").strip().rstrip("/")
        if ep and not re.match(r"^https?://[^\s/]+", ep):
            raise ValueError(
                "endpoint is the address of an OpenAI-compatible API, e.g. https://gateway.example.com/v1."
            )
        out["endpoint"] = ep
    if "model" in body:
        m = str(body["model"] or "").strip()
        if len(m) > 200:
            raise ValueError("model is a model's name, as the endpoint lists it.")
        out["model"] = m
    if "enabled" in body:
        out["enabled"] = bool(body["enabled"])
    return out


def base(endpoint: str) -> str:
    """The endpoint's API root, ending in /v1."""
    ep = endpoint.rstrip("/")
    return ep if ep.endswith("/v1") else f"{ep}/v1"


def view(setting: dict | None, has_key: bool) -> dict:
    """The setting as the Administration page shows it."""
    s = setting or {}
    out = {
        "endpoint": s.get("endpoint", ""),
        "model": s.get("model", ""),
        "enabled": bool(s.get("enabled")),
        "keySet": has_key,
        "reference": [{**r, **classify(r["model"])} for r in REFERENCE],
        "statuses": list(STATUSES),
    }
    if s.get("model"):
        out["classification"] = classify(s["model"])
    if s.get("confirmedBy"):
        out["confirmedBy"] = s["confirmedBy"]
        out["confirmedAt"] = s.get("confirmedAt")
    return out


def probe(endpoint: str, model: str, key: str | None, transport: Any = None) -> dict:
    """What the endpoint offers (``/v1/models``, each placed against the catalogue) and whether
    the chosen model answers a one-word question. Errors are reported, not raised."""
    import httpx

    headers = {"Authorization": f"Bearer {key}"} if key else {}
    out: dict[str, Any] = {"endpoint": base(endpoint)}
    with httpx.Client(timeout=20, headers=headers, transport=transport) as client:
        try:
            r = client.get(f"{base(endpoint)}/models")
            r.raise_for_status()
            names = [m.get("id") for m in (r.json().get("data") or []) if m.get("id")]
            out["reachable"] = True
            out["models"] = [classify(n) for n in sorted(names)[:500]]
        except Exception as exc:  # noqa: BLE001 - reported to the administrator
            out["reachable"] = False
            out["error"] = _short(exc)
            return out
        if model:
            try:
                r = client.post(
                    f"{base(endpoint)}/chat/completions",
                    json={
                        "model": model,
                        "messages": [{"role": "user", "content": "Reply with the single word OK."}],
                        "max_tokens": 5,
                    },
                )
                r.raise_for_status()
                reply = ((r.json().get("choices") or [{}])[0].get("message") or {}).get("content") or ""
                out["answer"] = {
                    "ok": True,
                    "reply": reply.strip()[:40],
                    "reportedModel": r.json().get("model"),
                }
                reported = r.json().get("model")
                if reported and reported != model:
                    out["answer"]["reportedClassification"] = classify(reported)
            except Exception as exc:  # noqa: BLE001
                out["answer"] = {"ok": False, "error": _short(exc)}
    return out


def _short(exc: Exception) -> str:
    resp = getattr(exc, "response", None)
    if resp is not None:
        return f"HTTP {resp.status_code}: {resp.text[:200]}"
    return str(exc)[:200] or type(exc).__name__
