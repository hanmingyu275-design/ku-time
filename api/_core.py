"""건대 등교 도우미 서버. 실행: python3 server.py → http://localhost:8017"""
import json
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PORT = 8017
CACHE_SECONDS = 20  # 접속자가 늘어도 서울시 API는 20초에 한 번만 호출
OWN_KEY_SECONDS = 60  # 발급받은 키는 하루 1,000번까지라 노선마다 1분에 한 번만 호출
API = "http://swopenapi.seoul.go.kr/api/subway/{key}/json/realtimePosition/0/{end}/{line}"
CROWD_SECONDS = 30  # 칸별 혼잡도는 하루 10,000번까지 부를 수 있어 노선마다 30초에 한 번만 호출
CROWD_API = "https://apis.data.go.kr/B553766/congestion/getLine{line}?serviceKey={key}&pageNo=1&numOfRows=300&dataType=JSON"
CARS = {"2": 10, "4": 10, "5": 8, "7": 8}  # 칸별 실시간 혼잡도를 공개하는 노선
SYSTEM_CERTS = Path("/etc/ssl/cert.pem")  # 맥용 파이썬은 인증서가 비어 있을 수 있어 시스템 것을 쓴다
TLS = ssl.create_default_context(cafile=str(SYSTEM_CERTS) if SYSTEM_CERTS.exists() else None)

lock = threading.Lock()
crowd_cache = {line: {"at": 0.0, "rows": [], "status": "off"} for line in CARS}
cache = {line: {"at": 0.0, "body": None} for line in ("2", "7")}
# 갈아타기 전에 타는 노선. 열차번호와 역 이름만 넘기고 시간표 비교는 화면에서 한다
OTHER = {**{str(n): f"{n}호선" for n in range(1, 10)}, "11": "수인분당선", "12": "경의중앙선", "13": "경춘선", "14": "서해선", "17": "경강선", "15": "신분당선", "16": "공항철도", "1092": "우이신설선", "1094": "신림선", "1032": "GTX-A"}
# 전체 노선도가 쓰는 번호 → 위 번호
MAP = {"1063": "12", "1075": "11", "1077": "15", "1065": "16", "1067": "13", "1093": "14", "1081": "17"}
other_cache = {line: {"at": 0.0, "rows": []} for line in OTHER}


def api_key(wanted="SEOUL_API_KEY", default="sample"):
    if os.environ.get(wanted, "").strip():  # 웹사이트용 서버는 .env 대신 환경 변수에서 읽는다
        return os.environ[wanted].strip().strip("\"'")
    env = ROOT / ".env"
    if env.exists():
        for row in env.read_text(encoding="utf-8").splitlines():
            name, _, value = row.partition("=")
            if name.strip() == wanted and value.strip():
                return value.strip().strip("\"'")
    return default


LINE2 = "시청 을지로입구 을지로3가 을지로4가 동대문역사문화공원 신당 상왕십리 왕십리 한양대 뚝섬 성수 건대입구 구의 강변 잠실나루 잠실 잠실새내 종합운동장 삼성 선릉 역삼 강남 교대 서초 방배 사당 낙성대 서울대입구 봉천 신림 신대방 구로디지털단지 대림 신도림 문래 영등포구청 당산 합정 홍대입구 신촌 이대 아현 충정로".split()
LINE7 = "장암 도봉산 수락산 마들 노원 중계 하계 공릉 태릉입구 먹골 중화 상봉 면목 사가정 용마산 중곡 군자 어린이대공원 건대입구 자양 청담 강남구청 학동 논현 반포 고속터미널 내방 이수 남성 숭실대입구 상도 장승배기 신대방삼거리 보라매 신풍 대림 남구로 가산디지털단지 철산 광명사거리 천왕 온수 까치울 부천종합운동장 춘의 신중동 부천시청 상동 삼산체육관 굴포천 부평구청 산곡 석남".split()
BRANCHES = (("성수 용답 신답 용두 신설동".split(), 2110, 211, "1"),
            ("신도림 도림천 양천구청 신정네거리 까치산".split(), 2340, 234, "5"))
PHASES = {0: "진입", 1: "도착", 2: "출발", 3: "전역 출발"}


def locate(line, r):
    """API 한 행 → [시각, 번호, 구간 시작역, 구간 끝역, 상태, 기준역, 행선지, 종착 여부, 급행]. 알 수 없으면 None"""
    sid, no = int(r["statnId"]) % 1000000, r["trainNo"].lstrip("0")
    dest = r["statnTnm"].split("(")[0].removesuffix("종착").removesuffix("행").removesuffix("지선").strip()
    status, loop = int(r["trainSttus"]), False
    if line == "7":
        route, i, way = LINE7, sid - 709, -1 if r["updnLine"] == "0" else 1
    else:
        route, i, way, loop = LINE2, sid - 201, 1 if r["updnLine"] == "0" else -1, True
        for names, base, root, prefix in BRANCHES:
            if base < sid < base + 5 or (sid == root and no.startswith(prefix)):
                route, loop = names, False
                i, way = max(0, sid - base) if sid != root else 0, 1 if dest == names[-1] else -1
    if not 0 <= i < len(route) or status not in PHASES:
        return None
    n = len(route)
    near = lambda k: route[k % n] if loop else (route[k] if 0 <= k < n else None)
    here, ahead, behind = route[i], near(i + way), near(i - way)
    ends = ahead is None or (not loop and dest == here)
    # 도착·출발은 다음 역으로 가는 구간, 진입·전역 출발은 이 역으로 들어오는 구간 위에 놓는다
    a, b = (here, ahead) if status in (1, 2) and not ends else (behind, here)
    if a is None or b is None:
        return None
    stamp = int(datetime.fromisoformat(r["recptnDt"] + "+09:00").timestamp())
    kind = int(r["directAt"]) if r["directAt"] in ("0", "1", "7") else 0
    return [stamp, no, a, b, PHASES[status], here, dest, ends and status == 1, kind]


def fetch_trains(line, key):
    demo = key == "sample"
    url = API.format(key=urllib.parse.quote(key, safe=""), end=5 if demo else 100,
                     line=urllib.parse.quote(line + "호선"))
    with urllib.request.urlopen(url, timeout=10) as res:
        data = json.load(res)
    status = data.get("errorMessage") or data
    if status.get("code") not in ("INFO-000", "INFO-200"):  # INFO-200: 운행 중인 열차 없음
        print("서울시 API 오류:", status.get("code"))
        raise RuntimeError
    rows = []
    for r in data.get("realtimePositionList") or []:
        try:
            rows.append(locate(line, r))
        except (KeyError, ValueError, TypeError):
            continue  # 형식이 깨진 행은 건너뜀
    return {"positions": [r for r in rows if r], "status": "cache", "demo": demo, "total": status.get("total", 0)}


def crowd_items(raw):
    """공공데이터포털 응답(JSON 또는 XML)에서 열차 목록을 꺼낸다. 오류 응답이면 결과 코드만 담아 예외를 낸다"""
    text = raw.decode("utf-8", "replace").strip()
    if text.startswith("<"):
        root = ET.fromstring(text)
        code = root.findtext(".//resultCode") or root.findtext(".//returnReasonCode") or "?"
        items = [{c.tag: c.text for c in item} for item in root.iter("item")]
    else:
        data = json.loads(text)
        fault = (data.get("OpenAPI_ServiceResponse") or {}).get("cmmMsgHeader")
        if fault:
            raise RuntimeError("코드 " + re.sub(r"\W", "", str(fault.get("returnReasonCode")))[:12])
        data = data.get("response", data)
        code = str((data.get("header") or {}).get("resultCode", "?"))
        items = (data.get("body") or {}).get("items") or []
        items = items.get("item", []) if isinstance(items, dict) else items
        items = [items] if isinstance(items, dict) else items
    if code not in ("0", "00", "0000"):
        raise RuntimeError("코드 " + re.sub(r"\W", "", code)[:12])
    return items


def measured_at(item):
    """측정 시각. 날짜만 있고 시각이 없으면 지금 값인지 알 수 없으므로 None"""
    for name in sorted(item, key=lambda k: k != "occrDt"):
        digits = re.sub(r"\D", "", str(item[name] or "")) if name.lower().endswith(("dt", "dttm", "tm")) else ""
        if len(digits) >= 14:
            return int(datetime.strptime(digits[:14] + "+0900", "%Y%m%d%H%M%S%z").timestamp())
    return None


def crowd_rows(line, items):
    """열차마다 가장 최근 값 하나 → [측정 시각, 열차번호, 현재역, 다음역, 칸별 혼잡률]"""
    latest = {}
    for item in items:
        try:
            stamp, no = measured_at(item), str(item["trainNo"]).strip().lstrip("0")
            cars = [float(item[f"congRateScar{i}"]) for i in range(1, CARS[line] + 1)]
            row = [stamp, no, item["nowStnNm"].strip(), item["nextStnNm"].strip(), cars]
        except (KeyError, ValueError, TypeError, AttributeError):
            continue  # 칸 값이 비었거나 형식이 깨진 열차는 건너뜀
        if stamp and no.isdigit() and any(cars) and (no not in latest or latest[no][0] < stamp):
            latest[no] = row
    return list(latest.values())


def crowd(line):
    slot, key = crowd_cache[line], api_key("DATA_GO_KR_KEY", "")
    if not key:
        slot.update(at=0.0, rows=[], status="off")
    elif time.time() - slot["at"] >= CROWD_SECONDS:
        slot["at"] = time.time()
        try:
            # 포털은 이미 인코딩된 키와 원래 키를 함께 주므로 어느 쪽을 넣어도 되게 맞춘다
            url = CROWD_API.format(line=line, key=urllib.parse.quote(urllib.parse.unquote(key), safe=""))
            try:
                with urllib.request.urlopen(url, timeout=6, context=TLS) as res:
                    raw = res.read()
            except urllib.error.HTTPError as e:  # 키 오류는 403과 함께 이유가 본문에 온다
                raw = e.read()
            items = crowd_items(raw)
            slot["rows"] = crowd_rows(line, items)
            slot["status"] = "ok" if slot["rows"] else "empty"
            slot["reason"] = ""
            print(f"{line}호선 혼잡도: {len(items)}건 받음, {len(slot['rows'])}대 사용", flush=True)
        except Exception as e:  # URL에 키가 있으므로 상세 내용은 남기지 않음
            slot.update(rows=[], status="error")
            detail = str(e) if type(e) is RuntimeError else getattr(e, "code", "")
            slot["reason"] = detail
            print(f"{line}호선 혼잡도를 받지 못함:", type(e).__name__, detail, flush=True)
    return slot


def positions(line):
    with lock:
        slot = cache[line]
        key = api_key()
        if time.time() - slot["at"] >= (CACHE_SECONDS if key == "sample" else OWN_KEY_SECONDS):
            slot["at"] = time.time()
            try:
                try:
                    slot["body"] = fetch_trains(line, key)
                except Exception:
                    if key == "sample":
                        raise
                    slot["body"] = fetch_trains(line, "sample")  # 하루 한도를 넘으면 공개용 5대로 계속
            except Exception as e:  # URL에 키가 있으므로 상세 내용은 남기지 않음
                print("열차 위치를 받지 못함:", type(e).__name__)
                slot["body"] = {**(slot["body"] or {"positions": [], "demo": False, "total": 0}), "status": "error"}
        live = crowd(line)
        now = int(time.time())
        body = slot["body"]
        # 서울시 서버 시계가 조금 빠르면 미래 시각이 올 수 있어 현재 시각으로 맞춘다
        rows = [[min(p[0], now), *p[1:]] for p in body["positions"]]
        return {**body, "positions": rows, "line": int(line), "now": now, "crowd": live["status"],
                "rows": [[min(r[0], now), *r[1:]] for r in live["rows"]]}


def other_rows(data):
    """[시각, 열차번호, 역, 상태, 행선지, 상행 여부, 급행]"""
    out = []
    for r in data.get("realtimePositionList") or []:
        try:
            stamp = int(datetime.fromisoformat(r["recptnDt"] + "+09:00").timestamp())
            no, phase = re.sub(r"\D", "", r["trainNo"]), PHASES[int(r["trainSttus"])]
            dest = str(r.get("statnTnm") or "").split("(")[0].removesuffix("종착").removesuffix("행").strip()
            out.append([stamp, no, r["statnNm"].split("(")[0].strip(), phase, dest, r.get("updnLine") == "0", int(r["directAt"]) if r.get("directAt") in ("0", "1", "7") else 0])
        except (KeyError, ValueError, TypeError):
            continue
    return out


def other_positions(line):
    with lock:
        slot, key = other_cache[line], api_key()
        if time.time() - slot["at"] >= OWN_KEY_SECONDS:
            slot["at"] = time.time()
            try:
                url = API.format(key=urllib.parse.quote(key, safe=""), end=5 if key == "sample" else 200, line=urllib.parse.quote(OTHER[line]))
                with urllib.request.urlopen(url, timeout=8) as res:
                    slot["rows"] = other_rows(json.load(res))
            except Exception as e:  # URL에 키가 있으므로 상세 내용은 남기지 않음
                print("환승 노선 위치를 받지 못함:", type(e).__name__)
                slot["rows"] = []
        return {"positions": slot["rows"]}


def map_positions(line):
    """전체 노선도용. 어느 구간에 놓을지는 노선 모양을 아는 화면이 정한다"""
    raw = other_positions(MAP.get(line, line))["positions"]
    with lock:
        live = crowd(line) if line in CARS else {"rows": [], "status": "off"}
    now = int(time.time())
    return {"line": int(line), "now": now, "status": "cache", "positions": [], "raw": [[min(r[0], now), *r[1:]] for r in raw],
            "crowd": live["status"], "rows": [[min(r[0], now), *r[1:]] for r in live["rows"]]}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        files = {"/": ("index.html", "text/html")}
        if url.path in files:
            name, kind = files[url.path]
            self.reply(200, kind, (ROOT / name).read_bytes())
        elif url.path == "/api/positions":
            line = urllib.parse.parse_qs(url.query).get("line", ["2"])[0]
            if line not in cache and MAP.get(line, line) not in OTHER:
                return self.reply(400, "text/plain", "지원하지 않는 노선이에요".encode())
            body = positions(line) if line in cache else map_positions(line)
            self.reply(200, "application/json", json.dumps(body, ensure_ascii=False).encode())
        elif url.path == "/api/live":
            line = urllib.parse.parse_qs(url.query).get("line", [""])[0]
            if line not in OTHER:
                return self.reply(400, "text/plain", "지원하지 않는 노선이에요".encode())
            self.reply(200, "application/json", json.dumps(other_positions(line), ensure_ascii=False).encode())
        else:
            self.reply(404, "text/plain", b"not found")

    def reply(self, code, kind, body):
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    print(f"http://localhost:{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
