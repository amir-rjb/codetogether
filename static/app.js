const editor = document.getElementById("editor");
const lineNumbers = document.getElementById("lineNumbers");
const connection = document.getElementById("connection");
const syncStatus = document.getElementById("syncStatus");
const userList = document.getElementById("userList");
const userCount = document.getElementById("userCount");
const revisionLabel = document.getElementById("revision");
const toast = document.getElementById("toast");
const saveBtn = document.getElementById("saveBtn");

let socket = null, revision = 0, applyingRemoteChange = false, sendTimer = null;
let username = localStorage.getItem("codetogether_username");
if (!username) {
  username = (prompt("Choose a display name:") || "Guest").trim().slice(0, 24) || "Guest";
  localStorage.setItem("codetogether_username", username);
}

function showToast(message) {
  toast.textContent = message;
  toast.classList.add("show");
  setTimeout(() => toast.classList.remove("show"), 2400);
}
function updateLineNumbers() {
  const count = editor.value.split("\\n").length;
  lineNumbers.textContent = Array.from({length:count}, (_,i) => i+1).join("\\n");
  lineNumbers.scrollTop = editor.scrollTop;
}
function setUsers(users) {
  userCount.textContent = users.length;
  userList.replaceChildren();
  if (!users.length) {
    const li = document.createElement("li"); li.className = "muted";
    li.textContent = "No collaborators"; userList.appendChild(li); return;
  }
  users.forEach(name => {
    const li = document.createElement("li");
    const avatar = document.createElement("span"); avatar.className = "avatar";
    avatar.textContent = (name[0] || "?").toUpperCase();
    const label = document.createElement("span"); label.textContent = name;
    li.append(avatar, label); userList.appendChild(li);
  });
}
function connect() {
  const protocol = location.protocol === "https:" ? "wss:" : "ws:";
  socket = new WebSocket(`${protocol}//${location.host}/ws`);
  socket.addEventListener("open", () => {
    connection.className = "connection online";
    connection.innerHTML = "<i></i> Connected";
    syncStatus.textContent = "Joining workspace…";
    editor.disabled = false;
    socket.send(JSON.stringify({type:"join", username}));
  });
  socket.addEventListener("message", event => {
    let message; try { message = JSON.parse(event.data); } catch { return; }
    if (message.type === "init") {
      applyingRemoteChange = true; editor.value = message.content;
      revision = message.revision; applyingRemoteChange = false;
      revisionLabel.textContent = `Revision ${revision}`;
      syncStatus.textContent = "All changes synced";
      setUsers(message.users || []); updateLineNumbers();
    } else if (message.type === "document_update") {
      applyingRemoteChange = true; editor.value = message.content;
      revision = message.revision; applyingRemoteChange = false;
      revisionLabel.textContent = `Revision ${revision}`;
      syncStatus.textContent = `Updated by ${message.by}`; updateLineNumbers();
    } else if (message.type === "presence") setUsers(message.users || []);
    else if (message.type === "error") showToast(message.message || "Server error");
  });
  socket.addEventListener("close", () => {
    connection.className = "connection offline";
    connection.innerHTML = "<i></i> Disconnected — retrying";
    syncStatus.textContent = "Connection lost"; editor.disabled = true;
    setTimeout(connect, 1800);
  });
  socket.addEventListener("error", () => {
    connection.className = "connection offline";
    connection.innerHTML = "<i></i> Connection error";
  });
}
editor.addEventListener("input", () => {
  updateLineNumbers();
  if (applyingRemoteChange || !socket || socket.readyState !== WebSocket.OPEN) return;
  syncStatus.textContent = "Sending changes…"; clearTimeout(sendTimer);
  sendTimer = setTimeout(() => {
    socket.send(JSON.stringify({type:"edit", content:editor.value, base_revision:revision}));
    syncStatus.textContent = "Changes sent";
  }, 100);
});
editor.addEventListener("scroll", () => lineNumbers.scrollTop = editor.scrollTop);
editor.addEventListener("keydown", event => {
  if (event.key === "Tab") {
    event.preventDefault();
    editor.setRangeText("    ", editor.selectionStart, editor.selectionEnd, "end");
    editor.dispatchEvent(new Event("input"));
  }
});
saveBtn.addEventListener("click", async () => {
  try {
    const response = await fetch("/save", {method:"POST",
      headers:{"Content-Type":"application/json"},
      body:JSON.stringify({content:editor.value})});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Save failed");
    showToast(`Saved as ${result.file}`);
  } catch (error) { showToast(error.message); }
});
connect();
