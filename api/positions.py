"""노선도에 놓을 열차 위치와 칸별 혼잡도"""
import json
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _core as core

PAGE = "https://hanmingyu275-design.github.io"


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        line = parse_qs(urlsplit(self.path).query).get("line", [""])[0]
        if line not in core.cache and core.MAP.get(line, line) not in core.OTHER:
            return self.reply(400, {"error": "지원하지 않는 노선이에요"}, 3600)
        body = core.positions(line) if line in core.cache else core.map_positions(line)
        self.reply(200, body, 60 if body.get("raw") or body.get("positions") or body.get("rows") else 30)

    def reply(self, code, body, keep):
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", PAGE)
        # 여러 명이 열어도 노선마다 1분에 한 번만 서울시에 묻는다(하루 1,000번 한도)
        self.send_header("Cache-Control", f"public, max-age=0, s-maxage={keep}")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass
