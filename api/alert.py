"""출발 알림. 울릴 시각을 QStash에 예약하고, 그 시각이 되면 폰에 신호를 보낸다.
알림 문구와 시간표는 폰에만 있고 여기에는 시각과 폰의 알림 주소만 온다. 따로 저장하지 않는다."""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler
from urllib.parse import quote, urlsplit

PAGE = "https://hanmingyu275-design.github.io"
SELF = "https://ku-time.vercel.app/api/alert"
HOSTS = re.compile(r"(fcm\.googleapis\.com|jmt17\.google\.com|([a-z0-9-]+\.)*push\.apple\.com|updates\.push\.services\.mozilla\.com|([a-z0-9-]+\.)+notify\.windows\.com)")
WEEK = 7 * 86400 - 3600  # 무료로는 7일 뒤까지만 예약할 수 있다
b64 = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

# ── 알림 서명(VAPID, ES256): 추가 프로그램 없이 P-256 곡선을 직접 계산한다 ──
P = 0xffffffff00000001000000000000000000000000ffffffffffffffffffffffff
N = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551
G = (0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296, 0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5)


def add(a, b):
    if a is None or b is None:
        return a or b
    if a[0] == b[0]:
        if (a[1] + b[1]) % P == 0:
            return None
        m = (3 * a[0] * a[0] - 3) * pow(2 * a[1], -1, P) % P
    else:
        m = (b[1] - a[1]) * pow(b[0] - a[0], -1, P) % P
    x = (m * m - a[0] - b[0]) % P
    return x, (m * (a[0] - x) - a[1]) % P


def times(k, point=G):
    out = None
    while k:
        if k & 1:
            out = add(out, point)
        point, k = add(point, point), k >> 1
    return out


def private_key():
    seed = os.environ.get("VAPID_SEED") or os.environ["QSTASH_TOKEN"]
    return int.from_bytes(hashlib.sha512(b"ku-time vapid " + seed.encode()).digest(), "big") % (N - 1) + 1


def public_key():
    x, y = times(private_key())
    return b64(b"\x04" + x.to_bytes(32, "big") + y.to_bytes(32, "big"))


def sign(text):
    z, d = int.from_bytes(hashlib.sha256(text.encode()).digest(), "big"), private_key()
    while True:
        k = secrets.randbelow(N - 1) + 1
        r = times(k)[0] % N
        s = pow(k, -1, N) * (z + r * d) % N
        if r and s:
            return b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))


def push(endpoint):
    """내용 없이 신호만 보낸다. 문구는 폰이 스스로 고른다"""
    u = urlsplit(endpoint)
    head = b64(b'{"typ":"JWT","alg":"ES256"}') + "." + b64(json.dumps({"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 43200, "sub": PAGE + "/ku-time/"}).encode())
    ask = urllib.request.Request(endpoint, data=b"", method="POST", headers={
        "Authorization": f"vapid t={head}.{sign(head)}, k={public_key()}", "TTL": "900", "Urgency": "high", "Content-Length": "0"})
    try:
        with urllib.request.urlopen(ask, timeout=10) as res:
            return res.status
    except urllib.error.HTTPError as e:
        return e.code


def queue(method, path, headers=None, body=None):
    base = os.environ.get("QSTASH_URL", "https://qstash.upstash.io").rstrip("/")
    ask = urllib.request.Request(base + path, data=body, method=method, headers={"Authorization": "Bearer " + os.environ["QSTASH_TOKEN"], **(headers or {})})
    with urllib.request.urlopen(ask, timeout=10) as res:
        return json.load(res)


def from_queue(token, body):
    """예약 서비스가 보낸 요청이 맞는지 확인한다"""
    try:
        head, claims, mark = token.split(".")
        pad = lambda x: base64.urlsafe_b64decode(x + "=" * (-len(x) % 4))
        keys = [os.environ.get(k, "") for k in ("QSTASH_CURRENT_SIGNING_KEY", "QSTASH_NEXT_SIGNING_KEY")]
        good = any(k and hmac.compare_digest(hmac.new(k.encode(), f"{head}.{claims}".encode(), hashlib.sha256).digest(), pad(mark)) for k in keys)
        c, now = json.loads(pad(claims)), time.time()
        return good and c["iss"] == "Upstash" and c["sub"] == SELF and c["nbf"] - 30 <= now <= c["exp"] + 30 and c["body"].rstrip("=") == b64(hashlib.sha256(body).digest())
    except (ValueError, KeyError, TypeError):
        return False


def valid(endpoint):
    u = urlsplit(endpoint) if isinstance(endpoint, str) and len(endpoint) < 1000 else None
    return bool(u and u.scheme == "https" and HOSTS.fullmatch(u.netloc))


class handler(BaseHTTPRequestHandler):
    def do_OPTIONS(self):
        self.reply(204, None)

    def do_GET(self):
        ready = os.environ.get("QSTASH_TOKEN") and os.environ.get("QSTASH_CURRENT_SIGNING_KEY")
        self.reply(200, {"key": public_key() if ready else ""})

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        if size > 8000 or not os.environ.get("QSTASH_TOKEN"):
            return self.reply(413 if size > 8000 else 503, {})
        raw = self.rfile.read(size)
        token = self.headers.get("Upstash-Signature")
        try:
            body = json.loads(raw)
            endpoint = body["endpoint"]
        except (ValueError, KeyError, TypeError):
            return self.reply(400, {})
        if not valid(endpoint):
            return self.reply(400, {})
        if token:
            if not from_queue(token, raw):
                return self.reply(401, {})
            code = push(endpoint)
            print("알림 신호:", code)
            # 알림을 끈 폰(404·410)은 다시 보내지 않는다
            return self.reply(502 if code == 429 or code >= 500 else 200, {})
        if self.headers.get("Origin") != PAGE:
            return self.reply(403, {})
        now, ids = time.time(), {}
        for old in [x for x in body.get("cancel", [])[:20] if isinstance(x, str) and re.fullmatch(r"[\w-]{5,200}", x)]:
            try:
                queue("DELETE", "/v2/messages/" + quote(old))
            except urllib.error.HTTPError:
                pass  # 이미 보냈거나 없는 예약
        for at in [x for x in body.get("times", [])[:8] if isinstance(x, int) and now < x < now + WEEK]:
            made = queue("POST", "/v2/publish/" + SELF, {"Content-Type": "application/json", "Upstash-Not-Before": str(at), "Upstash-Retries": "1"},
                         json.dumps({"endpoint": endpoint}).encode())
            ids[str(at)] = made["messageId"]
        self.reply(200, {"ids": ids})

    def reply(self, code, body):
        data = b"" if body is None else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Access-Control-Allow-Origin", PAGE)
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass
