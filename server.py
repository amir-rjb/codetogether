from flask import Flask, render_template, request, jsonify
from flask_sock import Sock
from pathlib import Path
from threading import Lock
import json

from runner import run_code, RunnerError

app = Flask(__name__)
sock = Sock(app)

ROOM_FILE = Path("workspace.py")
MAX_CODE_BYTES = 50_000
DEFAULT_CODE = (
    "# Welcome to CodeTogether!\\n"
    "# Share this editor with another device on your trusted LAN.\\n\\n"
    "def greet(name):\\n"
    '    print(f"Hello, {name}!")\\n'
    "greet('world')\\n"
)

state_lock = Lock()
clients_lock = Lock()
run_lock = Lock()
document = {"content": DEFAULT_CODE, "revision": 0}
clients = {}
active_runs = 0
MAX_CONCURRENT_RUNS = 2


def safe_send(ws, payload):
    try:
        ws.send(json.dumps(payload, ensure_ascii=False))
        return True
    except Exception:
        return False


def online_users():
    with clients_lock:
        return sorted(set(clients.values()))


def broadcast(payload, exclude=None):
    with clients_lock:
        recipients = list(clients.items())
    dead = []
    for ws, _username in recipients:
        if ws is not exclude and not safe_send(ws, payload):
            dead.append(ws)
    if dead:
        with clients_lock:
            for ws in dead:
                clients.pop(ws, None)


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/health")
def health():
    return jsonify({"status": "ok", "revision": document["revision"]})


@app.post("/save")
def save_document():
    data = request.get_json(silent=True) or {}
    content = data.get("content")
    if not isinstance(content, str):
        return jsonify({"error": "A text document is required."}), 400
    if len(content.encode("utf-8")) > MAX_CODE_BYTES:
        return jsonify({"error": "The document is too large (50 KB maximum)."}), 413
    with state_lock:
        document["content"] = content
        ROOM_FILE.write_text(content, encoding="utf-8")
    return jsonify({"status": "saved", "file": str(ROOM_FILE)})


@app.post("/run")
def execute_code():
    global active_runs
    data = request.get_json(silent=True) or {}
    language = data.get("language")
    source = data.get("code")
    stdin = data.get("stdin", "")

    if not isinstance(source, str) or not source.strip():
        return jsonify({"error": "Write some code before running it."}), 400
    if not isinstance(stdin, str):
        return jsonify({"error": "Program input must be text."}), 400
    if len(source.encode("utf-8")) > MAX_CODE_BYTES or len(stdin.encode("utf-8")) > 8_000:
        return jsonify({"error": "Code limit is 50 KB and input limit is 8 KB."}), 413

    with run_lock:
        if active_runs >= MAX_CONCURRENT_RUNS:
            return jsonify({"error": "The execution queue is busy. Try again shortly."}), 429
        active_runs += 1
    try:
        return jsonify(run_code(language, source, stdin))
    except RunnerError as exc:
        return jsonify({"error": str(exc)}), 400
    finally:
        with run_lock:
            active_runs -= 1


@sock.route("/ws")
def websocket_connection(ws):
    username = "Guest"
    joined = False
    try:
        while True:
            raw = ws.receive()
            if raw is None:
                break
            try:
                message = json.loads(raw)
            except (TypeError, json.JSONDecodeError):
                safe_send(ws, {"type": "error", "message": "Invalid JSON"})
                continue

            kind = message.get("type")
            if kind == "join":
                requested_name = str(message.get("username", "Guest")).strip()
                username = requested_name[:24] or "Guest"
                with clients_lock:
                    clients[ws] = username
                joined = True
                with state_lock:
                    snapshot = dict(document)
                safe_send(ws, {
                    "type": "init",
                    "content": snapshot["content"],
                    "revision": snapshot["revision"],
                    "users": online_users()
                })
                broadcast({"type": "presence", "users": online_users()}, exclude=ws)

            elif kind == "edit" and joined:
                content = message.get("content")
                if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_CODE_BYTES:
                    continue
                with state_lock:
                    document["content"] = content
                    document["revision"] += 1
                    revision = document["revision"]
                broadcast({
                    "type": "document_update",
                    "content": content,
                    "revision": revision,
                    "by": username
                }, exclude=ws)

            elif kind == "ping":
                safe_send(ws, {"type": "pong"})

    except Exception as exc:
        app.logger.info("WebSocket ended: %s", exc)
    finally:
        if joined:
            with clients_lock:
                clients.pop(ws, None)
            broadcast({"type": "presence", "users": online_users()})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, threaded=True, debug=False)
