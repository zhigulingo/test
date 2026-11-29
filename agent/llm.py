"""Optional LLM backend (any OpenAI-compatible API). With no key every role uses templates.

OpenAI:            OPENAI_API_KEY=sk-...
Local Qwen/Ollama: OPENAI_API_KEY=ollama  OPENAI_BASE_URL=http://localhost:11434/v1  OPENAI_MODEL=qwen2.5:7b
LM Studio:         OPENAI_API_KEY=lmstudio OPENAI_BASE_URL=http://localhost:1234/v1   OPENAI_MODEL=<loaded model>
"""
import json, os, shutil, subprocess, urllib.request

KEY = os.environ.get("OPENAI_API_KEY")
MODEL = os.environ.get("OPENAI_MODEL", "gpt-4.1-mini")
BASE = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")


# Claude Code headless mode as the model (uses the logged-in Claude subscription on this machine):
#   LLM_BACKEND=claude-cli   (optional LLM_CLI=/path/to/claude)
BACKEND = os.environ.get("LLM_BACKEND", "openai" if KEY else "none")
CLI = os.environ.get("LLM_CLI") or shutil.which("claude") or "claude"


def enabled():
    return BACKEND == "claude-cli" or bool(KEY)


def polish_enabled():
    """Rephrasing every message is cheap on an API, too slow/costly through the CLI."""
    return enabled() and (BACKEND != "claude-cli" or os.environ.get("LLM_POLISH") == "1")


def chat(system, user, max_tokens=350):
    if BACKEND == "claude-cli":
        try:
            r = subprocess.run([CLI, "-p", f"{system}\n\n{user}", "--output-format", "text"],
                               capture_output=True, text=True, timeout=45)
            out = r.stdout.strip()
            return out if r.returncode == 0 and out else None
        except Exception:
            return None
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
