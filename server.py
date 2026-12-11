from flask import Flask, render_template, request, jsonify
from flask_sock import Sock
from threading import Lock
from pathlib import Path
import json

app = Flask(__name__)
sock = Sock(app)

ROOM_FILE = Path("workspace.py")
DEFAULT_CODE = (
    "# Welcome to CodeTogether!\n"
    "# Open this page on another device on the same Wi-Fi network.\n\n"
    "def greet(name):\n"
    '    print(f"Hello, {name}!")\n'
    "greet('world')\n"
)

state_lock = Lock()
clients_lock = Lock()
document = {"content": DEFAULT_CODE, "revision": 0}
clients = {}  # websocket -> username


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
        if ws is exclude:
            continue
        if not safe_send(ws, payload):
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
    with state_lock:
        document["content"] = content
        ROOM_FILE.write_text(content, encoding="utf-8")
    return jsonify({"status": "saved", "file": str(ROOM_FILE)})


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
                if not isinstance(content, str):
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
    # 0.0.0.0 makes the server reachable by other devices on the LAN.
    app.run(host="0.0.0.0", port=5000, threaded=True, debug=False)
