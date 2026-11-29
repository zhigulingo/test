"""Minimal Global Connect sandbox client. Auth header is injected by the proxy
(or set SANDBOX_API_KEY locally)."""
import json, os, sys, uuid, urllib.request, urllib.error

BASE = os.environ.get("SANDBOX_BASE", "https://hackathon.girisimciler.co/api/v1")
KEY = os.environ.get("SANDBOX_API_KEY", "proxy-injected")


def call(method, path, body=None, idem=None, headers=None):
    h = {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"}
    if method in ("POST", "PATCH", "DELETE"):
        h["Idempotency-Key"] = idem or str(uuid.uuid4())
    h.update(headers or {})
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None), dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw), dict(e.headers)
        except Exception:
            return e.code, {"raw": raw.decode(errors="ignore")}, dict(e.headers)


if __name__ == "__main__":  # usage: sbx.py METHOD PATH [json-body]
    m, p = sys.argv[1], sys.argv[2]
    b = json.loads(sys.argv[3]) if len(sys.argv) > 3 else None
    s, j, _ = call(m, p, b)
    print(s)
    print(json.dumps(j, ensure_ascii=False, indent=1))
