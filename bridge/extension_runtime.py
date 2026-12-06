#!/usr/bin/env python3
"""Managed xangi Extension runtime for the Even G2 bridge and STT service."""

from __future__ import annotations

import argparse
import hmac
import http.client
import json
import logging
import os
import signal
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path

if __package__:
    from .even_ai_settings import read_agent_id, request_even_ai_new_session, write_json
else:
    from even_ai_settings import read_agent_id, request_even_ai_new_session, write_json

EXTENSION_ID = "xangi-even-g2"
SESSION_RESET_PATH = "/api/session/reset"
SETTINGS_PATHS = {"/ui", "/api/settings", SESSION_RESET_PATH}


def load_env_file(path: Path, environ: dict[str, str]) -> None:
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if key:
            environ.setdefault(key, value)


def is_enabled(value: str | None, default: bool = True) -> bool:
    if value is None:
        return default
    return value.strip().lower() not in {"0", "false", "no", "off"}


def probe_json(url: str, token: str = "", timeout: float = 0.4) -> dict | None:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        with urllib.request.urlopen(
            urllib.request.Request(url, headers=headers), timeout=timeout
        ) as response:
            return json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError):
        return None


class Runtime:
    def __init__(self, repo_dir: Path, workspace: Path, environ: dict[str, str]):
        self.repo_dir = repo_dir
        self.workspace = workspace
        self.environ = environ
        self.settings_file = workspace / ".xangi" / EXTENSION_ID / "even-ai-settings.json"
        self.log_threads: list[threading.Thread] = []
        self.bridge: subprocess.Popen[bytes] | None = None
        self.stt: subprocess.Popen[bytes] | None = None
        self.startup_state = "initializing"
        self.stt_enabled = is_enabled(environ.get("EVEN_EXTENSION_STT_ENABLED"))

    def start(self) -> None:
        bridge_dir = self.repo_dir / "bridge"
        child_env = dict(self.environ)
        bridge_token = child_env.get("DEVICE_BRIDGE_TOKEN", child_env.get("EVEN_BRIDGE_TOKEN", "")).strip()
        if not bridge_token:
            raise RuntimeError("EVEN_BRIDGE_TOKEN is required for managed device access")
        child_env["EVEN_BRIDGE_TOKEN"] = bridge_token
        child_env["EVEN_AI_SETTINGS_FILE"] = str(self.settings_file)
        child_env.setdefault(
            "EVEN_AI_SESSION_FILE",
            str(self.workspace / ".xangi" / "xangi-even-g2" / "even-ai-session.json"),
        )
        child_env["EVEN_BRIDGE_HOST"] = "127.0.0.1"
        child_env["EVEN_STT_HOST"] = "127.0.0.1"
        host_url = child_env.get("XANGI_EXTENSION_HOST_URL", "").rstrip("/")
        if host_url:
            child_env["XANGI_BASE_URL"] = host_url
        child_env["PYTHONUNBUFFERED"] = "1"
        # Hold bound sockets until inherited by the child: no free-port race.
        try:
            if self.stt_enabled:
                self.stt = self.start_bound_child("stt", bridge_dir / "stt_server.py", child_env, "EVEN_STT")
                child_env["EVEN_STT_URL"] = f"http://127.0.0.1:{child_env['EVEN_STT_PORT']}/transcribe"
            self.bridge = self.start_bound_child("bridge", bridge_dir / "even_g2_bridge.py", child_env, "EVEN_BRIDGE")
            self.environ = child_env
        except Exception:
            self.stop()
            raise

    def list_agents(self) -> list[dict[str, str]]:
        host = (
            self.environ.get("XANGI_EXTENSION_HOST_URL")
            or self.environ.get("XANGI_BASE_URL")
            or "http://127.0.0.1:3100"
        ).rstrip("/")
        response = probe_json(f"{host}/api/agents", timeout=5.0)
        agents = response.get("agents") if isinstance(response, dict) else None
        if not isinstance(agents, list):
            raise RuntimeError("xangi agent list unavailable")
        return [
            {"id": agent["id"], "name": agent["name"]}
            for agent in agents
            if isinstance(agent, dict)
            and isinstance(agent.get("id"), str)
            and agent["id"]
            and isinstance(agent.get("name"), str)
        ]

    def start_bound_child(self, name: str, script: Path, env: dict[str, str], prefix: str) -> subprocess.Popen:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            env[f"{prefix}_PORT"] = str(listener.getsockname()[1])
            child_env = dict(env)
            child_env["EVEN_LISTEN_FD"] = str(listener.fileno())
            return self.start_logged_child(name, script, child_env, pass_fds=(listener.fileno(),))

    def start_logged_child(self, name: str, script: Path, env: dict[str, str], pass_fds: tuple[int, ...] = ()) -> subprocess.Popen:
        log_dir = self.workspace / ".xangi" / "logs" / EXTENSION_ID
        log_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        log_path = log_dir / f"{name}.log"
        fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        os.close(fd)
        handler = RotatingFileHandler(log_path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        try:
            process = subprocess.Popen(
                [sys.executable, str(script)], cwd=script.parent, env=env,
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, pass_fds=pass_fds,
            )
        except Exception:
            handler.close()
            raise

        def save_logs() -> None:
            try:
                assert process.stderr is not None
                for line in process.stderr:
                    record = logging.LogRecord(name, logging.INFO, "", 0, line.decode("utf-8", "replace").rstrip(), (), None)
                    handler.handle(record)
            finally:
                if process.stderr:
                    process.stderr.close()
                handler.close()

        thread = threading.Thread(target=save_logs, daemon=True)
        thread.start()
        self.log_threads.append(thread)
        return process

    @staticmethod
    def _running(process: subprocess.Popen[bytes] | None) -> bool:
        return process is not None and process.poll() is None

    def health(self) -> dict:
        bridge_host = self.environ.get("EVEN_BRIDGE_HOST", "0.0.0.0")
        bridge_probe_host = "127.0.0.1" if bridge_host in {"0.0.0.0", "::", "*"} else bridge_host
        bridge_port = int(self.environ.get("EVEN_BRIDGE_PORT", "8791"))
        bridge_health = probe_json(
            f"http://{bridge_probe_host}:{bridge_port}/health",
            self.environ.get("EVEN_BRIDGE_TOKEN", ""),
        )
        stt_host = self.environ.get("EVEN_STT_HOST", "127.0.0.1")
        stt_probe_host = "127.0.0.1" if stt_host in {"0.0.0.0", "::", "*"} else stt_host
        stt_port = int(self.environ.get("EVEN_STT_PORT", "8792"))
        stt_health = (
            probe_json(f"http://{stt_probe_host}:{stt_port}/health")
            if self.stt_enabled
            else {"ok": True, "disabled": True}
        )
        bridge_ready = self._running(self.bridge) and bool(bridge_health and bridge_health.get("ok"))
        stt_ready = (
            not self.stt_enabled
            or (self._running(self.stt) and bool(stt_health and stt_health.get("ok")))
        )
        # Model initialization is independent of bridge/device connectivity.
        if self.startup_state == "initializing":
            if stt_ready:
                self.startup_state = "complete"
            elif self.stt is not None and self.stt.poll() is not None:
                self.startup_state = "failed"
        ready = bridge_ready and stt_ready
        return {
            "startup": {"state": self.startup_state},
            "ok": ready,
            "ready": ready,
            "detail": "ready" if ready else "bridge or speech-to-text service is warming up",
            "bridge": {
                "running": self._running(self.bridge),
                "host": bridge_host,
                "port": bridge_port,
                "healthy": bridge_ready,
            },
            "stt": {
                "enabled": self.stt_enabled,
                "host": stt_host,
                "port": stt_port if self.stt_enabled else None,
                "running": self._running(self.stt) if self.stt_enabled else False,
                "healthy": stt_ready,
                **(
                    {
                        "model": stt_health.get("model"),
                        "device": stt_health.get("device"),
                    }
                    if isinstance(stt_health, dict)
                    else {}
                ),
            },
        }

    def stop(self) -> None:
        for process in (self.stt, self.bridge):
            if process is not None and process.poll() is None:
                process.terminate()
        for process in (self.stt, self.bridge):
            if process is None or process.poll() is not None:
                continue
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)

        for thread in self.log_threads:
            thread.join(timeout=2)


def make_handler(runtime: Runtime, token: str):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, _format: str, *_args: object) -> None:
            # EventSource query strings can contain device credentials.
            return

        def do_GET(self) -> None:  # noqa: N802
            self.handle_request()

        def do_POST(self) -> None:  # noqa: N802
            self.handle_request()

        def send_content(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if content_type.startswith("text/html"):
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                    "connect-src 'self'; form-action 'none'; frame-ancestors 'self'; base-uri 'self'",
                )
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, status: int, value: dict) -> None:
            body = json.dumps(value, ensure_ascii=False).encode("utf-8")
            self.send_content(status, body, "application/json; charset=utf-8")

        def handle_settings(self) -> None:
            if self.command == "GET":
                try:
                    agents = runtime.list_agents()
                except RuntimeError:
                    self.send_json(502, {"error": "エージェント一覧を読み込めませんでした。"})
                    return
                try:
                    agent_id = read_agent_id(
                        runtime.settings_file, runtime.environ.get("EVEN_AI_AGENT_ID", "").strip()
                    )
                except (OSError, ValueError):
                    self.send_json(500, {"error": "担当設定を読み込めませんでした。"})
                    return
                self.send_json(200, {"agentId": agent_id, "agents": agents})
                return

            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 4096 or self.headers.get_content_type() != "application/json":
                    raise ValueError("Invalid settings request")
                settings = json.loads(self.rfile.read(length))
                if not isinstance(settings, dict) or settings.keys() != {"agentId"}:
                    raise ValueError("Invalid settings fields")
                agent_id = settings["agentId"]
                if not isinstance(agent_id, str):
                    raise ValueError("Invalid agent ID")
            except ValueError:
                self.send_json(400, {"error": "担当の指定が無効です。"})
                return
            if agent_id:
                try:
                    agents = runtime.list_agents()
                except RuntimeError:
                    self.send_json(502, {"error": "エージェント一覧を読み込めませんでした。"})
                    return
                if not any(agent["id"] == agent_id for agent in agents):
                    self.send_json(400, {"error": "登録済みのエージェントを選択してください。"})
                    return
            try:
                write_json(runtime.settings_file, settings)
            except (OSError, ValueError):
                self.send_json(500, {"error": "担当設定を保存できませんでした。"})
                return
            self.send_json(200, settings)

        def handle_session_reset(self) -> None:
            if self.command != "POST":
                self.send_error(405)
                return
            try:
                request_even_ai_new_session(Path(runtime.environ["EVEN_AI_SESSION_FILE"]))
            except (OSError, ValueError):
                self.send_json(500, {"error": "新しい会話を開始できませんでした。"})
                return
            self.send_json(200, {"ok": True})

        def handle_request(self) -> None:
            if not hmac.compare_digest(self.headers.get("Authorization", "").encode(), f"Bearer {token}".encode()):
                self.send_error(401)
                return
            if self.path == "/health" and self.command == "GET":
                self.send_json(200, runtime.health())
                return
            if self.path in SETTINGS_PATHS:
                if "X-Xangi-Device-Authorization" in self.headers:
                    self.send_error(404)
                    return
                if self.path == "/api/settings":
                    self.handle_settings()
                elif self.path == SESSION_RESET_PATH:
                    self.handle_session_reset()
                elif self.command == "GET":
                    try:
                        html = (runtime.repo_dir / "bridge" / "settings.html").read_bytes()
                    except OSError:
                        self.send_error(500, "Settings page unavailable")
                    else:
                        self.send_content(200, html, "text/html; charset=utf-8")
                else:
                    self.send_error(405)
                return
            if not self.path.startswith("/device/"):
                self.send_error(404)
                return
            path = self.path[len("/device"):]
            parsed = urllib.parse.urlsplit(path)
            auth = self.headers.get("X-Xangi-Device-Authorization", "")
            given = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
            if parsed.path == "/terminal/events":
                given = given or urllib.parse.parse_qs(parsed.query).get("token", [""])[0].strip()
                query = urllib.parse.urlencode([
                    (key, value) for key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
                    if key != "token"
                ])
                path = urllib.parse.urlunsplit(("", "", parsed.path, query, ""))
            expected = runtime.environ.get("EVEN_BRIDGE_TOKEN", "").strip()
            if not expected or not hmac.compare_digest(given.encode(), expected.encode()):
                self.send_error(401)
                return
            if parsed.path in SETTINGS_PATHS:
                self.send_error(404)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 0 or length > 32 * 1024 * 1024:
                    self.send_error(413)
                    return
            except ValueError:
                self.send_error(400)
                return
            connection = http.client.HTTPConnection("127.0.0.1", int(runtime.environ["EVEN_BRIDGE_PORT"]), timeout=65)
            started = False
            try:
                connection.request(self.command, path, body=self.rfile.read(length), headers={
                    "Authorization": f"Bearer {expected}",
                    "Content-Type": self.headers.get("Content-Type", "application/json"),
                })
                response = connection.getresponse()
                self.send_response(response.status)
                for name in ("Content-Type", "Content-Length", "Cache-Control"):
                    value = response.getheader(name)
                    if value is not None:
                        self.send_header(name, value)
                self.end_headers()
                started = True
                while chunk := response.read1(65536):
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except (OSError, http.client.HTTPException):
                if not started:
                    self.send_error(502, "Device bridge unavailable")
            finally:
                connection.close()

    return Handler


def serve(workspace: Path) -> None:
    token = os.environ.get("XANGI_EXTENSION_AUTH_TOKEN", "").strip()
    if not token:
        raise RuntimeError("XANGI_EXTENSION_AUTH_TOKEN is required")

    repo_dir = Path(__file__).resolve().parent.parent
    child_env = dict(os.environ)
    load_env_file(repo_dir / "bridge" / ".env", child_env)
    runtime = Runtime(repo_dir, workspace.resolve(), child_env)
    runtime.start()

    Handler = make_handler(runtime, token)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    stopped = threading.Event()

    def shutdown() -> None:
        if stopped.is_set():
            return
        stopped.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, lambda *_: shutdown())
    signal.signal(signal.SIGINT, lambda *_: shutdown())

    def watch_parent() -> None:
        try:
            sys.stdin.buffer.read()
        finally:
            shutdown()

    threading.Thread(target=watch_parent, daemon=True).start()
    print(
        json.dumps(
            {
                "schemaVersion": 2,
                "event": "ready",
                "id": EXTENSION_ID,
                "baseUrl": f"http://127.0.0.1:{server.server_port}",
                "workspace": str(workspace.resolve()),
                "pid": os.getpid(),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    try:
        server.serve_forever()
    finally:
        server.server_close()
        runtime.stop()


def main() -> None:
    parser = argparse.ArgumentParser(prog="xangi-even-g2-extension")
    parser.add_argument("action", choices=["serve"])
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    args = parser.parse_args()
    serve(args.workspace)


if __name__ == "__main__":
    main()
