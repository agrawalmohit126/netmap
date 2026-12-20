"""
Network Speed & Signal Crowdsourced Map - backend using ONLY the Python standard library.
(http.server + sqlite3 + json + csv). Nothing to pip install, so it works on Termux.

Run:   python -m app.main            (from the netmap folder)
"""
import argparse
import csv
import hmac
import io
import json
import mimetypes
import os
import re
import socket
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import analytics
from .database import db, init_db
from .schemas import NETWORK_TYPES, OPERATORS, validate_reading, validate_status

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"

# Admin PIN for the Admin tab. Change it (on Render: Environment > ADMIN_KEY).
# Local example:  export ADMIN_KEY=mysecret
ADMIN_KEY = os.getenv("ADMIN_KEY", "admin123")

# Headers that stop browsers/proxies from caching speed-test data
NO_STORE = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
}

CHUNK = os.urandom(256 * 1024)  # 256 KB of random bytes, re-sent many times for the download test
MAX_UPLOAD_BYTES = 60 * 1024 * 1024


class ApiError(Exception):
    def __init__(self, status, detail):
        super().__init__(detail)
        self.status = status
        self.detail = detail


# ------------------------------------------------------------------ helpers
def now_ist():
    """Current time in India (IST), without timezone info."""
    return datetime.now(timezone(timedelta(hours=5, minutes=30))).replace(tzinfo=None)


def row_to_dict(row):
    d = dict(row)
    d["area"] = analytics.nearest_area(d["latitude"], d["longitude"])
    d["category"] = analytics.categorize(d["download_mbps"])
    return d


_hits = {}
_hits_lock = threading.Lock()
MAX_SUBMISSIONS_PER_HOUR = 20


def rate_limit(ip):
    """Very small anti-spam: max 20 submissions per hour per IP address."""
    now = time.time()
    with _hits_lock:
        recent = [t for t in _hits.get(ip, []) if now - t < 3600]
        if len(recent) >= MAX_SUBMISSIONS_PER_HOUR:
            raise ApiError(429, "Too many submissions from your device. Try again later.")
        recent.append(now)
        _hits[ip] = recent


def qfloat(q, name, default, lo, hi, required=False):
    raw = q.get(name)
    if raw is None:
        if required:
            raise ApiError(422, f"{name}: field required")
        return default
    try:
        v = float(raw)
    except ValueError:
        raise ApiError(422, f"{name}: must be a number")
    if not (lo <= v <= hi):  # also rejects NaN
        raise ApiError(422, f"{name}: must be between {lo:g} and {hi:g}")
    return v


def csv_text(fieldnames, rows, title=None):
    buf = io.StringIO()
    if title:
        buf.write(title + "\n")
    w = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


# ------------------------------------------------------------------ HTTP handler
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"   # keep-alive = more accurate ping
    server_version = "NetMap"

    def setup(self):
        super().setup()
        try:
            import socket as _s
            self.connection.setsockopt(_s.IPPROTO_TCP, _s.TCP_NODELAY, 1)
        except OSError:
            pass

    def log_message(self, fmt, *args):
        if "/api/speedtest" in self.path or "/api/ping" in self.path or "/static/" in self.path:
            return  # keep the terminal quiet during speed tests
        super().log_message(fmt, *args)

    # ---- sending
    def send_bytes(self, status, body, content_type, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, obj, status=200, headers=None):
        self.send_bytes(status, json.dumps(obj).encode("utf-8"), "application/json", headers)

    def send_csv(self, text, filename):
        self.send_bytes(200, text.encode("utf-8"), "text/csv",
                        {"Content-Disposition": f'attachment; filename="{filename}"'})

    # ---- reading the request body
    def read_body(self, limit=100_000):
        self._consumed = True
        length = int(self.headers.get("Content-Length") or 0)
        if length > limit:
            self.close_connection = True
            raise ApiError(413, "Request body too large")
        return self.rfile.read(length) if length else b""

    def read_json(self):
        body = self.read_body()
        try:
            return json.loads(body.decode("utf-8") or "null")
        except (ValueError, UnicodeDecodeError):
            raise ApiError(422, "Body is not valid JSON")

    def drain_unread_body(self):
        """If we answered with an error before reading the body, skip it so keep-alive stays in sync."""
        if getattr(self, "_consumed", True):
            return
        self._consumed = True
        length = int(self.headers.get("Content-Length") or 0)
        if length > 1_000_000:
            self.close_connection = True
        elif length:
            self.rfile.read(length)

    def client_ip(self):
        """Real visitor IP. On Render every request arrives through a proxy, which adds X-Forwarded-For."""
        forwarded = self.headers.get("X-Forwarded-For")
        if forwarded:
            return forwarded.split(",")[0].strip()
        return self.client_address[0]

    def require_admin(self):
        given = (self.headers.get("X-Admin-Key") or "").encode()
        if not hmac.compare_digest(given, ADMIN_KEY.encode()):
            raise ApiError(401, "Wrong admin PIN")

    # ---- routing
    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def do_DELETE(self):
        self.route("DELETE")

    def route(self, method):
        self._consumed = method == "GET"
        try:
            url = urlsplit(self.path)
            q = {k: v[-1] for k, v in parse_qs(url.query).items()}
            self.dispatch(method, url.path, q)
        except ApiError as e:
            try:
                self.drain_unread_body()
                self.send_json({"detail": e.detail}, e.status)
            except OSError:
                self.close_connection = True
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True   # phone cancelled (normal at the end of a speed test)
        except Exception:
            traceback.print_exc()
            try:
                self.drain_unread_body()
                self.send_json({"detail": "Server error"}, 500)
            except OSError:
                self.close_connection = True

    def dispatch(self, method, path, q):
        # ----- pages and static files
        if method == "GET" and path == "/":
            return self.serve_file(STATIC_DIR / "index.html")
        if method == "GET" and path.startswith("/static/"):
            target = (STATIC_DIR / path[len("/static/"):]).resolve()
            if STATIC_DIR.resolve() not in target.parents:
                raise ApiError(404, "Not found")
            return self.serve_file(target)

        # ----- simple endpoints
        if method == "GET" and path == "/api/health":
            return self.send_json({"status": "ok"})
        if method == "GET" and path == "/api/ping":
            return self.send_json({"pong": time.time()}, headers=NO_STORE)
        if method == "GET" and path == "/api/speedtest/download":
            return self.speedtest_download(q)
        if method == "POST" and path == "/api/speedtest/upload":
            return self.speedtest_upload()

        # ----- readings
        if method == "POST" and path == "/api/readings":
            return self.submit_reading()
        if method == "GET" and path == "/api/readings":
            return self.list_readings(q)

        # ----- analytics
        if method == "GET" and path == "/api/analytics":
            return self.get_analytics()
        if method == "GET" and path == "/api/best-nearby":
            lat = qfloat(q, "lat", None, -90, 90, required=True)
            lng = qfloat(q, "lng", None, -180, 180, required=True)
            radius = qfloat(q, "radius_km", 3, 0.001, 50)
            return self.send_json(analytics.best_nearby(analytics.load_rows(), lat, lng, radius))

        # ----- CSV reports
        if method == "GET" and path == "/api/report/summary.csv":
            return self.report_summary()
        if method == "GET" and path == "/api/report/readings.csv":
            cols = ["id", "operator", "network_type", "download_mbps", "upload_mbps", "ping_ms",
                    "signal_dbm", "latitude", "longitude", "area", "category", "created_at"]
            return self.send_csv(csv_text(cols, analytics.load_rows()), "network_readings.csv")

        # ----- admin
        if path.startswith("/api/admin/"):
            self.require_admin()
            if method == "GET" and path == "/api/admin/readings":
                return self.admin_list(q)
            if method == "POST" and path == "/api/admin/auto-clean":
                return self.admin_auto_clean()
            m = re.fullmatch(r"/api/admin/readings/(\d+)/status", path)
            if method == "POST" and m:
                return self.admin_set_status(int(m.group(1)))
            m = re.fullmatch(r"/api/admin/readings/(\d+)", path)
            if method == "DELETE" and m:
                return self.admin_delete(int(m.group(1)))

        raise ApiError(404, "Not found")

    # ---- static files
    def serve_file(self, file_path):
        if not file_path.is_file():
            raise ApiError(404, "Not found")
        ctype = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self.send_bytes(200, file_path.read_bytes(), ctype, {"Cache-Control": "no-cache"})

    # ---- speed test
    def speedtest_download(self, q):
        """Streams `size_mb` megabytes of dummy data so the browser can time the download."""
        size_mb = qfloat(q, "size_mb", 10, 0.5, 50)
        total = int(size_mb * 1024 * 1024)
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(total))
        for k, v in NO_STORE.items():
            self.send_header(k, v)
        self.end_headers()
        sent = 0
        while sent < total:
            n = min(len(CHUNK), total - sent)
            self.wfile.write(CHUNK if n == len(CHUNK) else CHUNK[:n])
            sent += n

    def speedtest_upload(self):
        """Receives dummy data from the browser and throws it away (we only count bytes)."""
        self._consumed = True
        length = self.headers.get("Content-Length")
        if length is None:
            self.close_connection = True
            raise ApiError(411, "Content-Length required")
        length = int(length)
        if length > MAX_UPLOAD_BYTES:
            self.close_connection = True
            raise ApiError(413, "Upload too large for a speed test")
        received = 0
        while received < length:
            data = self.rfile.read(min(65536, length - received))
            if not data:
                break
            received += len(data)
        self.send_json({"received_bytes": received}, headers=NO_STORE)

    # ---- readings
    def submit_reading(self):
        clean, error = validate_reading(self.read_json())
        if error:
            raise ApiError(422, error)
        rate_limit(self.client_ip())

        now = now_ist()
        one_minute_ago = (now - timedelta(seconds=60)).strftime("%Y-%m-%d %H:%M:%S")
        with db() as conn:
            # Duplicate check: same operator, same spot (~50 m), within the last minute
            dup = conn.execute(
                """SELECT id FROM readings
                   WHERE operator = ? AND ABS(latitude - ?) < 0.0005 AND ABS(longitude - ?) < 0.0005
                     AND created_at >= ? LIMIT 1""",
                (clean["operator"], clean["latitude"], clean["longitude"], one_minute_ago),
            ).fetchone()
            if dup:
                raise ApiError(409, "Duplicate: a reading for this operator and place was just submitted.")
            cur = conn.execute(
                """INSERT INTO readings
                   (operator, network_type, download_mbps, upload_mbps, ping_ms, signal_dbm,
                    latitude, longitude, hour, created_at, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'valid')""",
                (
                    clean["operator"], clean["network_type"],
                    round(clean["download_mbps"], 2), round(clean["upload_mbps"], 2),
                    round(clean["ping_ms"], 1), clean["signal_dbm"],
                    round(clean["latitude"], 6), round(clean["longitude"], 6),
                    now.hour, now.strftime("%Y-%m-%d %H:%M:%S"),
                ),
            )
            new_id = cur.lastrowid
        self.send_json({"id": new_id, "message": "Thank you! Your reading was added to the map."}, 201)

    def list_readings(self, q):
        """Valid readings for the map, with optional filters."""
        operator = q.get("operator", "all")
        time_of_day = q.get("time_of_day", "all")
        network_type = q.get("network_type", "all")
        limit = int(qfloat(q, "limit", 5000, 1, 20000))

        sql = "SELECT * FROM readings WHERE status = 'valid'"
        params = []
        if operator != "all":
            if operator not in OPERATORS:
                raise ApiError(400, "Unknown operator")
            sql += " AND operator = ?"
            params.append(operator)
        if network_type != "all":
            if network_type not in NETWORK_TYPES:
                raise ApiError(400, "Unknown network type")
            sql += " AND network_type = ?"
            params.append(network_type)
        if time_of_day != "all":
            if time_of_day not in analytics.TIME_BUCKETS:
                raise ApiError(400, "Unknown time_of_day")
            hours = analytics.TIME_BUCKETS[time_of_day]
            sql += " AND hour IN (%s)" % ",".join("?" * len(hours))
            params += hours
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)

        with db() as conn:
            rows = conn.execute(sql, params).fetchall()
        self.send_json([row_to_dict(r) for r in rows])

    # ---- analytics + reports
    def get_analytics(self):
        rows = analytics.load_rows()
        with db() as conn:
            flagged = conn.execute("SELECT COUNT(*) FROM readings WHERE status = 'flagged'").fetchone()[0]
        self.send_json({
            "overview": {**analytics.overview(rows), "flagged": flagged},
            "operators": analytics.operator_stats(rows),
            "areas": analytics.area_best(rows),
            "time_of_day": analytics.time_of_day_stats(rows),
            "network_types": analytics.network_type_counts(rows),
        })

    def report_summary(self):
        rows = analytics.load_rows()
        ops = analytics.operator_stats(rows)
        areas = [
            {"area": a["area"], "best_operator": a["best_operator"],
             "best_avg_download_mbps": a["best_avg_download"], "readings": a["readings"]}
            for a in analytics.area_best(rows)
        ]
        text = csv_text(["operator", "count", "avg_download", "avg_upload", "avg_ping", "dead_zone_pct"],
                        ops, title="OPERATOR-WISE SUMMARY")
        text += "\n" + csv_text(["area", "best_operator", "best_avg_download_mbps", "readings"],
                                areas, title="AREA-WISE BEST OPERATOR")
        self.send_csv(text, "network_summary_report.csv")

    # ---- admin actions
    def admin_list(self, q):
        status = q.get("status", "all")
        limit = int(qfloat(q, "limit", 100, 1, 1000))
        sql = "SELECT * FROM readings"
        params = []
        if status in ("valid", "flagged"):
            sql += " WHERE status = ?"
            params.append(status)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with db() as conn:
            rows = conn.execute(sql, params).fetchall()
        self.send_json([row_to_dict(r) for r in rows])

    def admin_set_status(self, reading_id):
        status = validate_status(self.read_json())
        if status is None:
            raise ApiError(422, "status: must be 'valid' or 'flagged'")
        with db() as conn:
            cur = conn.execute("UPDATE readings SET status = ? WHERE id = ?", (status, reading_id))
            if cur.rowcount == 0:
                raise ApiError(404, "Reading not found")
        self.send_json({"id": reading_id, "status": status})

    def admin_delete(self, reading_id):
        with db() as conn:
            cur = conn.execute("DELETE FROM readings WHERE id = ?", (reading_id,))
            if cur.rowcount == 0:
                raise ApiError(404, "Reading not found")
        self.send_json({"deleted": reading_id})

    def admin_auto_clean(self):
        """Flags duplicate submissions and extreme high outliers (they disappear from the map)."""
        self.read_body()  # the browser sends an empty POST; read it to keep the connection in sync
        dup_ids, outlier_ids = analytics.find_suspects(analytics.load_rows())
        ids = dup_ids + outlier_ids
        if ids:
            with db() as conn:
                conn.execute("UPDATE readings SET status = 'flagged' WHERE id IN (%s)" % ",".join("?" * len(ids)), ids)
        self.send_json({"duplicates": len(dup_ids), "outliers": len(outlier_ids)})


# ------------------------------------------------------------------ start the server
class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64
    allow_reuse_address = True


def lan_ip():
    """Best guess of this device's Wi-Fi address (for opening the site from another phone)."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))   # no data is actually sent
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return None


def seed_if_empty():
    """If the database has no readings (first start, or Render wiped the disk), add the Nanded demo data.
    Set AUTO_SEED=0 to switch this off."""
    if os.environ.get("AUTO_SEED", "1") == "0":
        return
    with db() as conn:
        count = conn.execute("SELECT COUNT(*) FROM readings").fetchone()[0]
    if count == 0:
        sys.path.insert(0, str(BASE_DIR))   # so "seed_data.py" in the project root can be imported
        from seed_data import seed
        added, bad, total = seed(count=150, reset=False, bad_rows=True)
        print(f"Database was empty -> added {total} demo readings around Nanded.")


def main():
    parser = argparse.ArgumentParser(description="NetMap server")
    parser.add_argument("--host", default="0.0.0.0")                        # must be 0.0.0.0 on Render
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8000)))  # Render sets PORT
    args = parser.parse_args()

    init_db()
    seed_if_empty()
    server = Server((args.host, args.port), Handler)
    print("NetMap is running. Press Ctrl+C to stop.")
    print(f"  On THIS device : http://localhost:{args.port}")
    ip = lan_ip()
    if ip:
        print(f"  Other devices  : http://{ip}:{args.port}   (same Wi-Fi / hotspot)")
    print(f"  Admin PIN      : {ADMIN_KEY}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
