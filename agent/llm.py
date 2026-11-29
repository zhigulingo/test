"""Optional LLM backend (any OpenAI-compatible API). With no key every role uses templates.

OpenAI:            OPENAI_API_KEY=sk-...
Local Qwen/Ollama: OPENAI_API_KEY=ollama  OPENAI_BASE_URL=http://localhost:11434/v1  OPENAI_MODEL=qwen2.5:7b
LM Studio:         OPENAI_API_KEY=lmstudio OPENAI_BASE_URL=http://localhost:1234/v1   OPENAI_MODEL=<loaded model>
"""
import json, os, urllib.request

KEY = os.environ.get("OPENAI_API_KEY")
MODEL = os.environ.get("OPENAI_MODEL", "gpt-4.1-mini")
BASE = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")


def enabled():
    return bool(KEY)


def chat(system, user, max_tokens=350):
    if not KEY:
        return None
    body = {"model": MODEL, "temperature": 0.4, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    req = urllib.request.Request(BASE + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.loads(r.read())["choices"][0]["message"]["content"].strip()
    except Exception:
        return None  # never block a sale on the LLM
