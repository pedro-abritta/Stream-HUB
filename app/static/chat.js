"use strict";
// Chat unificado + feed de atividades. Usa utilidades do app.js (esc, LABEL, PLATFORMS, api, badge, refresh...).

const MAX_MESSAGES = 300;
const MAX_ACTIVITY = 100;

const chat = {
  ws: null,
  retry: 1000,
  filters: JSON.parse(localStorage.getItem("sh.chatFilters") || '{"twitch":true,"kick":true}'),
  connections: {},
  activity: [],
};

const ACT_ICON = { follow: "♥", sub: "★", resub: "★", gift: "🎁", cheer: "◆", raid: "⚑", kicks: "◆", share: "↗" };
const SHORT = { twitch: "TW", kick: "KK", tiktok: "TT" };

// ---------------- cores dos nomes ----------------
function hashColor(name) {
  let h = 0;
  for (const ch of name) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return `hsl(${h % 360} 70% 68%)`;
}
function readableColor(color, name) {
  const m = /^#?([0-9a-f]{6})$/i.exec(color || "");
  if (!m) return hashColor(name);
  const n = parseInt(m[1], 16);
  const [r, g, b] = [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  const lum = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255;
  return lum < 0.3 ? hashColor(name) : `#${m[1]}`;
}

// ---------------- mensagens ----------------
const chatList = () => document.getElementById("chat-list");

function nearBottom(el) {
  return el.scrollHeight - el.scrollTop - el.clientHeight < 60;
}

function renderMessage(ev) {
  const div = document.createElement("div");
  div.className = `msg p-${ev.platform}`;
  div.dataset.platform = ev.platform;
  div.hidden = chat.filters[ev.platform] === false;
  const roles = (ev.user.roles || []).map((r) => `<span class="role ${esc(r)}">${esc(r)}</span>`).join("");
  const text = (ev.fragments || []).map((f) =>
    f.type === "emote"
      ? `<img class="emote" src="${esc(f.url)}" alt="${esc(f.name)}" title="${esc(f.name)}">`
      : esc(f.text)
  ).join("");
  const short = SHORT[ev.platform] || ev.platform.slice(0, 2).toUpperCase();
  div.innerHTML = `<span class="badge ${ev.platform}">${short}</span>${roles}<span class="user" style="color:${readableColor(ev.user.color, ev.user.name)}">${esc(ev.user.name)}</span>: ${text}`;
  return div;
}

function addMessages(events, { replace = false } = {}) {
  const list = chatList();
  const stick = replace || nearBottom(list);
  if (replace) list.innerHTML = "";
  list.querySelector(".chat-empty")?.remove();
  const frag = document.createDocumentFragment();
  for (const ev of events) frag.appendChild(renderMessage(ev));
  list.appendChild(frag);
  while (list.children.length > MAX_MESSAGES) list.firstElementChild.remove();
  if (!list.children.length) list.innerHTML = `<div class="chat-empty">As mensagens da Twitch, da Kick e do TikTok aparecem aqui.</div>`;
  if (stick) {
    list.scrollTop = list.scrollHeight;
    document.getElementById("chat-more").hidden = true;
  } else if (events.length) {
    document.getElementById("chat-more").hidden = false;
  }
}

function renderFilters() {
  document.getElementById("chat-filters").innerHTML = PLATFORMS.map((p) =>
    `<button type="button" class="filter ${p} ${chat.filters[p] !== false ? "on" : ""}" data-filter="${p}" title="Mostrar/esconder ${LABEL[p]}">${LABEL[p]}</button>`
  ).join("");
}

function applyFilters() {
  chatList().querySelectorAll(".msg[data-platform]").forEach((m) => (m.hidden = chat.filters[m.dataset.platform] === false));
  renderActivity();
}

// ---------------- atividades ----------------
function timeAgo(ts) {
  const s = Math.max(0, Math.floor(Date.now() / 1000 - ts));
  if (s < 60) return "agora";
  if (s < 3600) return `${Math.floor(s / 60)} min`;
  if (s < 86400) return `${Math.floor(s / 3600)} h`;
  return `${Math.floor(s / 86400)} d`;
}

function fullDate(ts) {
  return new Date(ts * 1000).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" });
}

// Os follows buscados depois (com o hub fechado) chegam fora de ordem: sempre ordena pelo horário.
const byTime = (a, b) => a.ts - b.ts;

function renderActivity() {
  const el = document.getElementById("activity-list");
  const items = chat.activity.filter((a) => chat.filters[a.platform] !== false);
  if (!items.length) {
    el.innerHTML = `<div class="chat-empty">Follows, subs, raids, bits e presentes de todas as plataformas aparecem aqui.</div>`;
    return;
  }
  el.innerHTML = items.slice().sort(byTime).reverse().map((a) => `
    <div class="act ${a.platform}${a.missed ? " missed" : ""}">
      <div class="top"><span class="ico">${ACT_ICON[a.type] || "•"}</span>${badge(a.platform)}
        ${a.missed ? `<span class="tag-missed" title="Chegou enquanto o StreamHub estava fechado">offline</span>` : ""}
        <span class="when" title="${fullDate(a.ts)}">${timeAgo(a.ts)}</span></div>
      <div><span class="who">${esc(a.user)}</span> <span class="what">${esc(a.text)}</span></div>
      ${a.message ? `<div class="note">“${esc(a.message)}”</div>` : ""}
    </div>`).join("");
}

function addActivity(ev) {
  chat.activity.push(ev);
  if (chat.activity.length > MAX_ACTIVITY) {
    chat.activity.sort(byTime);
    chat.activity.splice(0, chat.activity.length - MAX_ACTIVITY);  // descarta os mais antigos
  }
  renderActivity();
}

// ---------------- conexões ----------------
const CONN_TEXT = {
  ok: "conectado", waiting: "esperando", connecting: "conectando", error: "erro", off: "desligado",
};

function renderConnections() {
  const c = chat.connections;
  const item = (label, st) => st
    ? `<span class="conn ${esc(st.status)}" title="${esc(st.detail || "")}"><i></i>${label}: ${esc(st.detail || CONN_TEXT[st.status] || st.status)}</span>`
    : "";
  document.getElementById("conn-bar").innerHTML =
    (isConnected("twitch") ? item("Twitch", c.twitch_chat) : "") +
    (isConnected("kick") ? item("Kick", c.kick_webhook) : "") +
    (state.platforms.tiktok?.configured ? item("TikTok", c.tiktok) : "");
  renderKickSetup();
}

function renderKickSetup() {
  const box = document.getElementById("kick-setup");
  const hook = chat.connections.kick_webhook;
  const tunnel = chat.connections.tunnel || {};
  if (!isConnected("kick") || (hook && hook.status === "ok")) {
    box.hidden = true;
    return;
  }
  box.hidden = false;
  if (tunnel.status !== "ok" || !tunnel.url) {
    box.innerHTML = `<strong>Chat da Kick: túnel ainda não está pronto</strong>
      <span class="muted">${esc(tunnel.detail || "abrindo túnel…")}</span>`;
    return;
  }
  const url = `${tunnel.url}/webhooks/kick`;
  box.innerHTML = `<strong>Pra o chat da Kick aparecer, cole esta URL no seu app da Kick</strong>
    <span class="muted">kick.com/settings/developer → seu app → <code>Enable webhooks</code> ligado → cole no campo de URL → salve.</span>
    <div class="row"><input type="text" readonly value="${esc(url)}" id="kick-hook-url"><button type="button" class="ghost small" id="copy-hook">Copiar</button>
    <button type="button" class="ghost small" id="resub-kick" title="Inscrever os eventos de novo">Reinscrever</button></div>
    ${String(tunnel.detail || "").includes("muda") ? `<span class="muted">⚠ Túnel rápido: essa URL muda toda vez que o StreamHub reinicia. Pra uma URL fixa, veja "Túnel fixo" no README.</span>` : ""}`;
}

// ---------------- WebSocket ----------------
function connectWs() {
  const ws = new WebSocket(`ws://${location.host}/ws`);
  chat.ws = ws;
  ws.onopen = () => { chat.retry = 1000; };
  ws.onmessage = (e) => {
    const ev = JSON.parse(e.data);
    switch (ev.kind) {
      case "snapshot":
        chat.connections = ev.connections || {};
        chat.activity = ev.activity || [];
        addMessages(ev.chat || [], { replace: true });
        renderActivity();
        renderConnections();
        break;
      case "chat":
        addMessages([ev]);
        break;
      case "activity":
        addActivity(ev);
        break;
      case "connection":
        chat.connections[ev.key] = ev.state;
        renderConnections();
        break;
      case "status":
        setTimeout(() => refresh(false), 3000);
        break;
    }
  };
  ws.onclose = () => {
    setTimeout(connectWs, chat.retry);
    chat.retry = Math.min(chat.retry * 2, 15000);
  };
}

// ---------------- enviar ----------------
async function sendChat(e) {
  e.preventDefault();
  const input = document.getElementById("chat-input");
  const message = input.value.trim();
  const out = document.getElementById("chat-result");
  if (!message) return;
  const choice = document.getElementById("chat-target").value;
  const targets = (choice === "all" ? EDITABLE : [choice]).filter(isConnected);
  if (!targets.length) {
    out.innerHTML = `<span class="fail">Nenhuma plataforma conectada pra enviar.</span>`;
    return;
  }
  input.disabled = true;
  try {
    const r = await api("/api/chat/send", { method: "POST", body: JSON.stringify({ message, targets }) });
    if (r.error) throw new Error(r.error);
    const fails = Object.entries(r.results).filter(([, v]) => !v.ok);
    out.innerHTML = fails.map(([n, v]) => `<span class="fail">✗ ${LABEL[n]}: ${esc(v.error)}</span>`).join("");
    if (fails.length < Object.keys(r.results).length) input.value = "";
  } catch (err) {
    out.innerHTML = `<span class="fail">✗ ${esc(err.message)}</span>`;
  } finally {
    input.disabled = false;
    input.focus();
  }
}

// ---------------- eventos da tela ----------------
document.getElementById("chat-form").addEventListener("submit", sendChat);
document.getElementById("chat-more").addEventListener("click", () => {
  const list = chatList();
  list.scrollTop = list.scrollHeight;
  document.getElementById("chat-more").hidden = true;
});
chatList().addEventListener("scroll", () => {
  if (nearBottom(chatList())) document.getElementById("chat-more").hidden = true;
});
document.getElementById("activity-clear").addEventListener("click", () => { chat.activity = []; renderActivity(); });

document.addEventListener("click", async (e) => {
  const t = e.target;
  if (t.dataset.filter) {
    chat.filters[t.dataset.filter] = chat.filters[t.dataset.filter] === false;
    localStorage.setItem("sh.chatFilters", JSON.stringify(chat.filters));
    renderFilters();
    applyFilters();
  } else if (t.id === "copy-hook") {
    const input = document.getElementById("kick-hook-url");
    input.select();
    try { await navigator.clipboard.writeText(input.value); } catch { document.execCommand("copy"); }
    t.textContent = "Copiado!";
    setTimeout(() => (t.textContent = "Copiar"), 1500);
  } else if (t.id === "resub-kick") {
    t.textContent = "…";
    await api("/api/kick/resubscribe", { method: "POST" }).catch(() => {});
    t.textContent = "Reinscrever";
  }
});

const details = document.getElementById("info-details");
details.open = VIEW === "info" || localStorage.getItem("sh.infoOpen") !== "false";
details.addEventListener("toggle", () => localStorage.setItem("sh.infoOpen", String(details.open)));

// Contas mudam (login/logout) → redesenha a barra de conexões
const _origRenderAccounts = renderAccounts;
renderAccounts = function () { _origRenderAccounts(); renderConnections(); };  // eslint-disable-line no-global-assign

renderFilters();
addMessages([], { replace: true });
renderActivity();
connectWs();
setInterval(renderActivity, 30000);
