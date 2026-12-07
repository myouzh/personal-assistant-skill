from contextlib import closing

import json
import logging
import sqlite3
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

from assistantctl import apply, clear_imported, import_settings, read_state, rescan
from conversations import conversation
from core import Conflict, connect, rows, today

ASSETS = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}


def serve(home, port, open_page):
    address = f"127.0.0.1:{port}"
    url = "http://" + address
    log = logging.getLogger("assistant")
    from logging.handlers import RotatingFileHandler

    handler = RotatingFileHandler(
        home / "service.log", maxBytes=512000, backupCount=1, encoding="utf-8"
    )
    log.addHandler(handler)
    log.setLevel(logging.INFO)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            if str(args[1] if len(args) > 1 else "").startswith("5"):
                log.error(fmt, *args)

        def send(self, status, payload, kind="application/json"):
            body = (
                payload
                if isinstance(payload, bytes)
                else json.dumps(payload, ensure_ascii=False).encode()
            )
            self.send_response(status)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
            )
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.headers.get("Host") != address:
                return self.send(403, {"error": "请通过本机地址访问"})
            params = urlsplit(self.path)
            query = parse_qs(params.query)
            try:
                if params.path in ASSETS:
                    file, kind = ASSETS[params.path]
                    return self.send(200, (home / "web" / file).read_bytes(), kind)
                if params.path == "/api/health":
                    return self.send(200, {"home": str(home)})
                if params.path == "/api/conversation-tasks":
                    with closing(connect(home)) as db:
                        tasks = rows(db, """SELECT t.id,t.title,t.scheduled,t.status,g.title goal
                            FROM tasks t LEFT JOIN goals g ON g.id=t.goal
                            ORDER BY t.status='done',t.scheduled DESC,t.id DESC""")
                    return self.send(200, tasks)
                if params.path == "/api/conversation":
                    return self.send(200, conversation(home, int(query.get("id", ["0"])[0])))
                if params.path == "/api/state":
                    when = query.get("day", [today()])[0]
                    year = query.get("year", [when[:4]])[0]
                    month = query.get("review_month", [None])[0]
                    return self.send(200, read_state(home, when, year, query.get("reviews") == ["1"], month,
                        query.get("scans") == ["1"]))
                return self.send(404, {"error": "不存在的页面"})
            except (ValueError, OverflowError) as exc:
                return self.send(400, {"error": str(exc)})
            except (sqlite3.Error, OSError):
                log.exception("读取失败")
                return self.send(500, {"error": "读取失败，请查看个人助理目录的 service.log"})

        def do_POST(self):
            if self.headers.get("Host") != address or self.headers.get("Origin", url) != url:
                return self.send(403, {"error": "仅接受本机同源请求"})
            if self.headers.get_content_type() != "application/json":
                return self.send(415, {"error": "请提交 JSON"})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 65536:
                    return self.send(400, {"error": "无效的请求大小"})
                body = json.loads(self.rfile.read(size))
                if self.path == "/api/scan/settings" and isinstance(body, dict):
                    return self.send(200, import_settings(home, body))
                if self.path == "/api/scan/clear" and isinstance(body, dict):
                    return self.send(200, clear_imported(home, body))
                if self.path == "/api/scan":
                    return self.send(200, {"scan_errors": rescan(home)})
                if self.path == "/api/apply" and isinstance(body, dict):
                    return self.send(200, apply(home, body["op"], body["data"]))
                return self.send(404, {"error": "不存在的操作"})
            except Conflict as exc:
                return self.send(409, {"error": str(exc)})
            except (ValueError, KeyError, TypeError, OverflowError, sqlite3.IntegrityError) as exc:
                return self.send(400, {"error": str(exc)})
            except (sqlite3.Error, OSError):
                log.exception("保存失败")
                return self.send(500, {"error": "保存失败，请查看个人助理目录的 service.log"})

    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError:
        try:
            with urlopen(url + "/api/health", timeout=2) as response:
                same = json.load(response).get("home") == str(home)
        except (ValueError, OSError):
            same = False
        if not same:
            raise ValueError(f"端口 {port} 已占用，可使用 serve --port 指定其他端口")
        if open_page:
            webbrowser.open(url)
        print(url, flush=True)
        return
    stop = threading.Event()

    def watch():
        while not stop.is_set():
            try:
                errors = rescan(home)
                for error in errors:
                    log.warning("%s", error)
            except Exception:
                log.exception("扫描失败")
            stop.wait(60)

    threading.Thread(target=watch, daemon=True).start()
    print(url, flush=True)
    if open_page:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
