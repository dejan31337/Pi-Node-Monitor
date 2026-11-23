import os
import json
import hmac
import subprocess
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = BASE_DIR / ".env"

if ENV_FILE.exists():
    for line in ENV_FILE.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))

TOKEN = os.getenv("NODE_STATUS_TOKEN", "")
CONTAINER = os.getenv("NODE_CONTAINER", "testnet2")
PORT = 18765

SERVICES = ("horizon", "stellar-core", "postgresql", "rpc")
LINE_COUNTS = ("100", "250", "500", "1000")

COMMAND = [
    "docker", "exec", CONTAINER, "node-status",
    "--services", "--protocol", "--horizon", "--peers", "--system"
]

if not TOKEN:
    raise RuntimeError("NODE_STATUS_TOKEN missing in C:\\infoo\\.env")


class Handler(BaseHTTPRequestHandler):
    def send_json(self, code, data):
        body = json.dumps(data).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def authorized(self):
        supplied = self.headers.get("Authorization", "")
        return hmac.compare_digest(supplied, "Bearer " + TOKEN)

    def run_command(self, command, timeout=45):
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout
            )
            output = (result.stdout or "").strip()
            error = (result.stderr or "").strip()

            if result.returncode != 0:
                return {
                    "ok": False,
                    "error": error or output or "Command failed",
                    "output": output
                }

            return {"ok": True, "output": output}

        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "Command timed out"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/health":
            return self.send_json(200, {
                "ok": True,
                "service": "windows-helper"
            })

        if not self.authorized():
            return self.send_json(401, {
                "ok": False,
                "error": "Unauthorized"
            })

        if path == "/status":
            result = self.run_command(COMMAND, timeout=22)
            if not result["ok"]:
                return self.send_json(502, result)
            return self.send_json(200, {
                "ok": True,
                "status": result["output"],
                "container": CONTAINER
            })

        if path == "/peers":
            result = self.run_command([
                "docker", "exec", CONTAINER,
                "stellar-core", "http-command", "peers"
            ], timeout=45)
            if not result["ok"]:
                return self.send_json(502, result)
            return self.send_json(200, {
                "ok": True,
                "output": result["output"],
                "container": CONTAINER
            })

        if path == "/services":
            result = self.run_command([
                "docker", "exec", CONTAINER,
                "supervisorctl", "status"
            ])
            output = result.get("output") or result.get("error", "")
            if not output or not all(name in output for name in SERVICES):
                return self.send_json(502, result)
            return self.send_json(200, {
                "ok": True,
                "output": output
            })

        if path == "/logs":
            params = parse_qs(parsed.query)
            service = (params.get("service", [""])[0] or "").strip()
            lines = (params.get("lines", ["500"])[0] or "500").strip()

            if service not in SERVICES:
                return self.send_json(400, {
                    "ok": False,
                    "error": "Invalid service"
                })

            if lines not in LINE_COUNTS:
                return self.send_json(400, {
                    "ok": False,
                    "error": "Invalid line count"
                })

            byte_count = int(lines) * 1024
            result = self.run_command([
                "docker", "exec", CONTAINER,
                "supervisorctl", "tail", "-" + str(byte_count), service
            ])

            if not result["ok"]:
                return self.send_json(502, result)

            output = "\n".join(result["output"].splitlines()[-int(lines):])
            return self.send_json(200, {
                "ok": True,
                "output": output,
                "message": service + " logs retrieved"
            })

        return self.send_json(404, {
            "ok": False,
            "error": "Not found"
        })

    def do_POST(self):
        if not self.authorized():
            return self.send_json(401, {
                "ok": False,
                "error": "Unauthorized"
            })

        parts = urlparse(self.path).path.strip("/").split("/")

        if len(parts) == 3 and parts[0] == "service":
            service, action = parts[1], parts[2]

            if service not in SERVICES or action not in ("start", "stop", "restart"):
                return self.send_json(400, {
                    "ok": False,
                    "error": "Invalid service action"
                })

            result = self.run_command([
                "docker", "exec", CONTAINER,
                "supervisorctl", action, service
            ])

            return self.send_json(200 if result["ok"] else 502, result)

        if len(parts) == 2 and parts[0] == "services":
            action = parts[1]

            if action not in ("start", "stop", "restart"):
                return self.send_json(400, {
                    "ok": False,
                    "error": "Invalid services action"
                })

            result = self.run_command([
                "docker", "exec", CONTAINER,
                "supervisorctl", action, "all"
            ])

            return self.send_json(200 if result["ok"] else 502, result)

        return self.send_json(404, {
            "ok": False,
            "error": "Not found"
        })

    def log_message(self, fmt, *args):
        print("[Windows Helper] " + (fmt % args), flush=True)


if __name__ == "__main__":
    print("Pi Windows Helper starting...")
    print("Listening on 0.0.0.0:18765")
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.serve_forever()
