"""Global Connect sandbox API client.

Auth: `SANDBOX_API_KEY` from env / .env. In the cloud session the proxy injects
the real key, so the placeholder value is fine there.
Retries 429 / 409 IDEMPOTENCY_IN_PROGRESS / 5xx / network errors with the SAME
Idempotency-Key, so a retried write can never create a duplicate.
"""
import json, os, ssl, sys, time, uuid, urllib.request, urllib.error

_SSL = ssl.create_default_context()  # honours SSL_CERT_FILE and system CAs
if sys.platform == "darwin" and not os.environ.get("SSL_CERT_FILE"):
    try:  # python.org builds on macOS often ship without CA certs
        import certifi
        _SSL = ssl.create_default_context(cafile=certifi.where())
    except Exception:
        pass


def _load_dotenv():
    for path in (".env", os.path.join(os.path.dirname(__file__), "..", ".env")):
        if os.path.exists(path):
            for line in open(path, encoding="utf-8"):
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()
BASE = os.environ.get("SANDBOX_BASE", "https://hackathon.girisimciler.co/api/v1")
KEY = os.environ.get("SANDBOX_API_KEY", "proxy-injected")


class ApiError(Exception):
    def __init__(self, status, body):
        self.status, self.body = status, body or {}
        err = self.body.get("error", {}) if isinstance(self.body, dict) else {}
        self.code = err.get("code")
        super().__init__(f"{status} {self.code}: {err.get('message')}")


def call(method, path, body=None, idem=None, headers=None, retries=5):
    h = {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"}
    if method in ("POST", "PATCH", "DELETE"):
        h["Idempotency-Key"] = idem or str(uuid.uuid4())
    h.update(headers or {})
    data = json.dumps(body).encode() if body is not None else None
    for attempt in range(retries + 1):
        req = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=60, context=_SSL) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if raw else None), dict(r.headers)
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                j = json.loads(raw)
            except Exception:
                j = {"raw": raw.decode(errors="ignore")}
            code = (j.get("error") or {}).get("code") if isinstance(j, dict) else None
            retryable = e.code == 429 or e.code >= 500 or code == "IDEMPOTENCY_IN_PROGRESS"
            if retryable and attempt < retries:
                wait = float(e.headers.get("Retry-After") or 0) or min(2 ** attempt, 10)
                time.sleep(wait)
                continue
            return e.code, j, dict(e.headers)
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt < retries:
                time.sleep(min(2 ** attempt, 10))
                continue
            raise


def ok(method, path, body=None, idem=None, headers=None):
    """Like call() but raises ApiError on non-2xx and returns only the JSON."""
    s, j, _ = call(method, path, body, idem, headers)
    if s >= 300:
        raise ApiError(s, j)
    return j


if __name__ == "__main__":  # usage: python sbx.py METHOD PATH [json-body]
    m, p = sys.argv[1], sys.argv[2]
    b = json.loads(sys.argv[3]) if len(sys.argv) > 3 else None
    s, j, _ = call(m, p, b)
    print(s)
    print(json.dumps(j, ensure_ascii=False, indent=1))
