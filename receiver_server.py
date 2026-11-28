"""
GeminiQuotaHUD - 本地轻量 HTTP 接收服务 (http.server.ThreadingHTTPServer)
监听 127.0.0.1:17890，校验 X-HUD-Token 请求头，接收 Gemini 网页版 /usage 官方用量数据与健康检查
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional
from config_manager import config_mgr
from database import db


class HUDRequestHandler(BaseHTTPRequestHandler):
    server_version = "GeminiQuotaHUD/1.0"

    def _send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-HUD-Token")

    def _send_json(self, status_code: int, data: dict):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def _validate_token(self) -> bool:
        req_token = self.headers.get("X-HUD-Token")
        expected_token = config_mgr.local_token
        if not req_token or req_token != expected_token:
            self._send_json(401, {
                "code": 401,
                "error": "unauthorized",
                "message": "Invalid or missing X-HUD-Token header"
            })
            return False
        return True

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self):
        if self.path == "/health":
            self._send_json(200, {
                "status": "ok",
                "app": "GeminiQuotaHUD",
                "version": "1.0.0",
                "server_port": config_mgr.local_port,
                "latest_web_quota": db.get_latest_web_quota_snapshot()
            })
        else:
            self._send_json(404, {"code": 404, "error": "Not Found"})

    def do_POST(self):
        if not self._validate_token():
            return

        content_length = int(self.headers.get("Content-Length", 0))
        if content_length > 1024 * 1024:
            self._send_json(413, {"code": 413, "error": "Payload Too Large"})
            return

        raw_body = self.rfile.read(content_length)
        try:
            payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except Exception as e:
            self._send_json(400, {"code": 400, "error": f"Invalid JSON: {e}"})
            return

        # 1. 接收官方 Gemini 网页版 /usage 用量快照 (当前用量 + 每周限额)
        if self.path == "/api/web_quota":
            curr_pct = float(payload.get("current_usage_percent", 0.0))
            curr_reset = str(payload.get("current_reset_time", "未知"))
            week_pct = float(payload.get("weekly_limit_percent", 0.0))
            week_reset = str(payload.get("weekly_reset_time", "未知"))
            raw_text = str(payload.get("raw_text", ""))
            ts = payload.get("timestamp")

            db.record_web_quota_snapshot(curr_pct, curr_reset, week_pct, week_reset, raw_text, ts)
            latest = db.get_latest_web_quota_snapshot()
            print(f"[ReceiverServer] 收到网页版官方用量同步: 当前={curr_pct}%(重置:{curr_reset}), 每周={week_pct}%(重置:{week_reset})")
            
            self._send_json(200, {
                "code": 0,
                "status": "success",
                "message": "Web quota snapshot recorded",
                "data": latest
            })

        # 2. 兼容历史/单条事件接口
        elif self.path == "/api/event":
            self._send_json(200, {"code": 0, "status": "ok"})

        else:
            self._send_json(404, {"code": 404, "error": "Not Found"})

    def log_message(self, format, *args):
        pass


class ReceiverServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 17890):
        self.host = host
        self.port = port
        self.server: Optional[ThreadingHTTPServer] = None
        self.thread: Optional[threading.Thread] = None
        self._is_running = False

    def start(self, daemon: bool = True):
        if self._is_running:
            return
        try:
            self.server = ThreadingHTTPServer((self.host, self.port), HUDRequestHandler)
            self._is_running = True
            self.thread = threading.Thread(target=self.server.serve_forever, daemon=daemon)
            self.thread.start()
            print(f"[ReceiverServer] 本地接收服务已启动: http://{self.host}:{self.port}")
        except Exception as e:
            print(f"[ReceiverServer] 启动失败: {e}")
            self._is_running = False

    def stop(self):
        if self.server and self._is_running:
            self._is_running = False
            self.server.shutdown()
            self.server.server_close()
            print("[ReceiverServer] 本地接收服务已停止。")


receiver_server = ReceiverServer()
