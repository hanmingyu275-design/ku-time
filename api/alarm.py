"""출발 시각을 폰 캘린더에 넣는 파일. 받은 시각은 저장하지 않는다"""
import re
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit


def calendar(before, times):
    utc = lambda minute: datetime.fromtimestamp(minute * 60, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    rows = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//KU Commute//KO", "METHOD:PUBLISH"]
    for go, long in times:
        rows += ["BEGIN:VEVENT", f"UID:{go}@ku-commute", f"DTSTAMP:{now}", f"DTSTART:{utc(go)}", f"DTEND:{utc(go + long)}",
                 "SUMMARY:집에서 출발", "DESCRIPTION:학교 갈 시간이쿠나", "BEGIN:VALARM", "ACTION:DISPLAY",
                 f"DESCRIPTION:{before}분 뒤 출발", f"TRIGGER:-PT{before}M", "END:VALARM", "END:VEVENT"]
    return "\r\n".join(rows + ["END:VCALENDAR", ""])


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        q = parse_qs(urlsplit(self.path).query)
        before, times = q.get("b", [""])[0], q.get("t", [""])[0]
        ok = before in ("5", "10", "20", "30") and re.fullmatch(r"\d{8}-\d{1,3}(\.\d{8}-\d{1,3}){0,13}", times)
        body = calendar(before, [tuple(map(int, x.split("-"))) for x in times.split(".")]) if ok else "시각을 읽지 못했어요"
        data = body.encode()
        self.send_response(200 if ok else 400)
        self.send_header("Content-Type", ("text/calendar" if ok else "text/plain") + "; charset=utf-8")
        if ok:
            self.send_header("Content-Disposition", 'inline; filename="ku-alarm.ics"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass
