"use strict";

const $ = (id) => document.getElementById(id);
const keyEl = $("key"), modelEl = $("model"), log = $("log"), statusEl = $("status");
const promptEl = $("prompt"), sendEl = $("send");
let history = [];

// sessionStorage: the key is gone when the tab closes.
keyEl.value = sessionStorage.getItem("apiKey") || "";

function add(role, text) {
  const div = document.createElement("div");
  div.className = "msg " + role;
  div.textContent = text; // never innerHTML: model output is untrusted
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
  return div;
}

function headers() {
  return { "Authorization": "Bearer " + keyEl.value.trim(), "Content-Type": "application/json" };
}

async function errorText(r) {
  if (r.status === 401) return "Invalid or expired API key.";
  if (r.status === 429) return "Rate limit or server busy. Try again shortly.";
  try {
    const body = await r.json();
    return body?.error?.message || r.statusText;
  } catch {
    return r.statusText || "HTTP " + r.status;
  }
}

function setReady(ready) {
  promptEl.disabled = sendEl.disabled = !ready;
}

async function connect() {
  statusEl.textContent = "Checking key...";
  try {
    const r = await fetch("/v1/models", { headers: headers() });
    if (!r.ok) throw new Error(await errorText(r));
    const { data } = await r.json();
    modelEl.replaceChildren(...data.map((m) => new Option(m.id, m.id)));
    sessionStorage.setItem("apiKey", keyEl.value.trim());
    setReady(data.length > 0);
    statusEl.textContent = `Connected, ${data.length} model(s)`;
  } catch (e) {
    statusEl.textContent = "";
    setReady(false);
    add("error", "Could not connect: " + e.message);
  }
}

async function send(e) {
  e.preventDefault();
  const text = promptEl.value.trim();
  if (!text) return;
  promptEl.value = "";
  sendEl.disabled = true;
  add("user", text);
  history.push({ role: "user", content: text });
  const out = add("assistant", "...");
  let reply = "";

  try {
    const r = await fetch("/v1/chat/completions", {
      method: "POST",
      headers: headers(),
      body: JSON.stringify({ model: modelEl.value, messages: history, stream: true }),
    });
    if (!r.ok) throw new Error(await errorText(r));

    // Read the server-sent events stream line by line.
    const reader = r.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop();
      for (const line of lines) {
        if (!line.startsWith("data:")) continue;
        const data = line.slice(5).trim();
        if (!data || data === "[DONE]") continue;
        const msg = JSON.parse(data);
        if (msg.error) throw new Error(msg.error.message || "Stream error");
        const delta = msg.choices?.[0]?.delta?.content;
        if (delta) {
          reply += delta;
          out.textContent = reply;
          log.scrollTop = log.scrollHeight;
        }
      }
    }
    history.push({ role: "assistant", content: reply });
  } catch (err) {
    out.remove();
    history.pop();
    add("error", err.message);
  } finally {
    sendEl.disabled = false;
    promptEl.focus();
  }
}

$("load").addEventListener("click", connect);
$("forget").addEventListener("click", () => {
  sessionStorage.removeItem("apiKey");
  keyEl.value = "";
  modelEl.replaceChildren();
  setReady(false);
  statusEl.textContent = "Key forgotten";
});
$("clear").addEventListener("click", () => { history = []; log.replaceChildren(); });
$("chat").addEventListener("submit", send);
promptEl.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("chat").requestSubmit(); }
});
if (keyEl.value) connect();
