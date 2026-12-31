"use strict";

const PLATFORMS = ["twitch", "kick", "tiktok"];
// TikTok não tem API pra mudar título/jogo nem pra mandar mensagem: entra só nos números, chat e atividades
const EDITABLE = ["twitch", "kick"];
const LABEL = { twitch: "Twitch", kick: "Kick", tiktok: "TikTok" };
const TITLE_LIMIT = { twitch: 140, kick: null };
const POLL_MS = 30000;

const $ = (sel, el = document) => el.querySelector(sel);

// Modo dock: ?view=chat | atividades | info | numeros  → mostra só essa parte, ocupando a tela toda
const VIEW_ALIASES = { chat: "chat", atividades: "activity", activity: "activity", info: "info", numeros: "stats", stats: "stats" };
const VIEW = VIEW_ALIASES[(new URLSearchParams(location.search).get("view") || "").toLowerCase()] || null;
if (VIEW) document.body.dataset.view = VIEW;

const state = {
  platforms: {},
  clockOffset: 0,
  loadedOnce: false,
  mode: localStorage.getItem("sh.mode") || "unified",
  applyTo: JSON.parse(localStorage.getItem("sh.applyTo") || '{"twitch":true,"kick":true}'),
  unified: { gameName: "", picks: { twitch: null, kick: null }, overrideOpen: {} },
  split: { twitch: { category: null }, kick: { category: null } },
};
const splitBlocks = {};

// ---------------- utilidades ----------------
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function norm(s) {
  return String(s || "").toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/[^a-z0-9]/g, "");
}
async function api(path, opts = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  if (!res.ok) throw new Error(`${res.status} ${(await res.text()).slice(0, 200)}`);
  return res.json();
}
const isConnected = (name) => !!state.platforms[name]?.connected;
const connectedList = () => PLATFORMS.filter(isConnected);
const editableList = () => EDITABLE.filter(isConnected);

let toastTimer = null;
function toast(msg, isError = false) {
  const el = $("#toast");
  el.textContent = msg;
  el.className = "toast" + (isError ? " error" : "");
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.hidden = true), 6000);
}

function thumb(url) {
  return url ? `<img src="${esc(url)}" alt="" loading="lazy">` : `<span class="noimg"></span>`;
}
function badge(name) {
  return `<span class="badge ${name}">${LABEL[name]}</span>`;
}
function fmtDuration(ms) {
  const s = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  const mm = String(m).padStart(2, "0"), ss = String(sec).padStart(2, "0");
  return h > 0 ? `${h}h ${mm}min ${ss}s` : `${m}min ${ss}s`;
}

// ---------------- contas ----------------
function renderAccounts() {
  $("#accounts").innerHTML = PLATFORMS.map((name) => {
    const p = state.platforms[name] || {};
    if (p.readonly) {
      if (!p.configured) return "";
      return `<span class="account" title="Só leitura: chat, presentes e espectadores"><span class="dot ${name}"></span><span>${esc(p.user?.name || LABEL[name])}</span></span>`;
    }
    if (p.connected) {
      const u = p.user || {};
      return `<span class="account"><span class="dot ${name}"></span>${u.avatar ? `<img src="${esc(u.avatar)}" alt="">` : ""}
        <span>${esc(u.name || LABEL[name])}</span>
        <button type="button" class="link" data-logout="${name}" title="Desconectar ${LABEL[name]}">sair</button></span>`;
    }
    return `<a class="account connect" href="/auth/${name}/login"><span class="dot ${name}"></span>Conectar ${LABEL[name]}</a>`;
  }).join("");
}

// ---------------- números ----------------
function renderStats() {
  let total = 0, liveCount = 0;
  const cards = PLATFORMS.map((name) => {
    const p = state.platforms[name] || {};
    let body;
    if (!p.configured) {
      const what = name === "tiktok" ? "Coloque TIKTOK_USERNAME no .env" : "Configure no arquivo .env";
      body = `<div class="stat-value off">—</div><div class="stat-sub">${what}</div>`;
    } else if (!p.connected) {
      body = `<a class="connect-link" href="/auth/${name}/login">Conectar ${LABEL[name]} →</a>`;
    } else if (p.error) {
      body = `<div class="error">${esc(p.error)}</div>`;
    } else if (p.info?.live?.is_live) {
      const live = p.info.live;
      total += live.viewers;
      liveCount++;
      body = `<div class="stat-value">${live.viewers.toLocaleString("pt-BR")}</div>
        <div class="stat-sub">⏱ <span data-started="${esc(live.started_at || "")}">—</span>${p.info.likes ? ` · ♥ ${p.info.likes.toLocaleString("pt-BR")}` : ""}</div>`;
    } else {
      body = `<div class="stat-value off">offline</div><div class="stat-sub">${esc(p.info?.category?.name || (p.readonly ? p.user?.name : "") || "")}</div>`;
    }
    const pill = p.info?.live?.is_live ? `<span class="live-pill">AO VIVO</span>` : p.connected ? `<span class="off-pill">offline</span>` : "";
    return `<div class="stat ${name}"><div class="stat-head">${badge(name)}${pill}</div>${body}</div>`;
  });

  cards.push(`<div class="stat"><div class="stat-head"><span class="badge" style="background:var(--panel-2);color:var(--muted)">Total</span></div>
    <div class="stat-value ${liveCount ? "" : "off"}">${liveCount ? total.toLocaleString("pt-BR") : "—"}</div>
    <div class="stat-sub">${liveCount} de ${connectedList().length || 0} ao vivo</div></div>`);

  $("#stats").innerHTML = cards.join("");
  tickUptime();
}

function tickUptime() {
  const now = Date.now() + state.clockOffset;
  document.querySelectorAll("[data-started]").forEach((el) => {
    const started = Date.parse(el.dataset.started);
    el.textContent = Number.isNaN(started) ? "—" : fmtDuration(now - started);
  });
}

// ---------------- autocomplete ----------------
function makeCombo(root, { search, render, onPick }) {
  const input = root.querySelector("input");
  const list = root.querySelector(".suggestions");
  let items = [], active = -1, timer = null, seq = 0;

  const close = () => { list.hidden = true; active = -1; };
  const draw = () => {
    list.innerHTML = items.length
      ? items.map((it, i) => `<li data-i="${i}" class="${i === active ? "active" : ""}">${render(it)}</li>`).join("")
      : `<li class="empty">Nada encontrado</li>`;
    list.hidden = false;
  };
  const pick = (it) => { close(); onPick(it, input); };

  input.addEventListener("input", () => {
    clearTimeout(timer);
    const q = input.value.trim();
    if (q.length < 2) return close();
    timer = setTimeout(async () => {
      const my = ++seq;
      list.innerHTML = `<li class="empty">Buscando…</li>`;
      list.hidden = false;
      try {
        const result = await search(q);
        if (my !== seq) return;
        items = result;
        active = -1;
        draw();
      } catch (e) {
        if (my !== seq) return;
        list.innerHTML = `<li class="empty">${esc(e.message)}</li>`;
      }
    }, 300);
  });
  input.addEventListener("keydown", (e) => {
    if (list.hidden) return;
    if (e.key === "ArrowDown") { active = Math.min(active + 1, items.length - 1); draw(); e.preventDefault(); }
    else if (e.key === "ArrowUp") { active = Math.max(active - 1, 0); draw(); e.preventDefault(); }
    else if (e.key === "Enter" && active >= 0) { pick(items[active]); e.preventDefault(); }
    else if (e.key === "Escape") close();
  });
  list.addEventListener("mousedown", (e) => {
    const li = e.target.closest("li[data-i]");
    if (!li) return;
    e.preventDefault();
    pick(items[Number(li.dataset.i)]);
  });
  input.addEventListener("blur", () => setTimeout(close, 150));
  return { input };
}

async function searchPlatform(name, q) {
  const r = await api(`/api/categories?platform=${name}&q=${encodeURIComponent(q)}`);
  if (r.error) throw new Error(`${LABEL[name]}: ${r.error}`);
  return r.results;
}

// Busca o mesmo jogo nas plataformas conectadas e junta pelo nome.
async function searchUnified(q) {
  const names = editableList();
  if (!names.length) throw new Error("Conecte uma plataforma primeiro");
  const settled = await Promise.allSettled(names.map((n) => searchPlatform(n, q)));
  const merged = new Map();
  const errors = [];
  settled.forEach((s, i) => {
    const n = names[i];
    if (s.status !== "fulfilled") return errors.push(s.reason.message);
    for (const c of s.value) {
      const key = norm(c.name);
      if (!merged.has(key)) merged.set(key, { name: c.name, image: c.image, matches: {} });
      const m = merged.get(key);
      if (!m.matches[n]) m.matches[n] = c;
      if (!m.image && c.image) m.image = c.image;
    }
  });
  const list = [...merged.values()];
  if (!list.length && errors.length) throw new Error(errors.join(" · "));
  return list;
}

const renderCategory = (c) => `${thumb(c.image)}<span class="name">${esc(c.name)}</span>`;
const renderUnifiedItem = (it) =>
  `${thumb(it.image)}<span class="name">${esc(it.name)}</span>
   <span class="avail">${editableList().map((n) => (it.matches[n] ? badge(n) : "")).join("")}</span>`;

// ---------------- modo unificado ----------------
async function pickUnified(item, input) {
  input.value = item.name;
  state.unified.gameName = item.name;
  const names = editableList();
  for (const n of names) state.unified.picks[n] = item.matches[n] || "loading";
  renderResolved();
  await Promise.all(names.map(async (n) => {
    if (state.unified.picks[n] !== "loading") return;
    try {
      const r = await searchPlatform(n, item.name);
      state.unified.picks[n] = r.find((x) => norm(x.name) === norm(item.name)) || null;
    } catch {
      state.unified.picks[n] = null;
    }
  }));
  renderResolved();
}

function renderResolved() {
  const el = $("#u-resolved");
  const names = editableList();
  if (!names.length) { el.innerHTML = ""; return; }

  el.innerHTML = names.map((n) => {
    const pick = state.unified.picks[n];
    if (state.unified.overrideOpen[n]) {
      return `<div class="resolved-row">${badge(n)}
        <div class="combo" data-override="${n}"><input type="text" placeholder="Buscar só na ${LABEL[n]}" autocomplete="off"><ul class="suggestions" hidden></ul></div>
        <button type="button" data-cancel-override="${n}">cancelar</button></div>`;
    }
    let what;
    if (pick === "loading") what = `<span class="what">procurando…</span>`;
    else if (pick) what = `<span class="what">${esc(pick.name)}</span>`;
    else if ($("#u-game").value.trim()) what = `<span class="what missing">não encontrado nessa plataforma</span>`;
    else what = `<span class="what">sem categoria</span>`;
    return `<div class="resolved-row">${badge(n)}${what}<button type="button" data-open-override="${n}">trocar</button></div>`;
  }).join("");

  el.querySelectorAll("[data-override]").forEach((root) => {
    const n = root.dataset.override;
    const { input } = makeCombo(root, {
      search: (q) => searchPlatform(n, q),
      render: renderCategory,
      onPick: (c) => { state.unified.picks[n] = c; state.unified.overrideOpen[n] = false; renderResolved(); },
    });
    input.focus();
  });
}

// ---------------- modo separado ----------------
function buildSplitBlocks() {
  const container = $("#split-form");
  const tpl = $("#tpl-split-block");
  for (const name of EDITABLE) {
    const node = tpl.content.firstElementChild.cloneNode(true);
    node.querySelector(".badge").classList.add(name);
    node.querySelector(".badge").textContent = LABEL[name];
    const title = node.querySelector(".s-title");
    if (TITLE_LIMIT[name]) title.maxLength = TITLE_LIMIT[name];
    const counter = node.querySelector(".counter");
    title.addEventListener("input", updateCounters);
    makeCombo(node.querySelector(".combo"), {
      search: (q) => searchPlatform(name, q),
      render: renderCategory,
      onPick: (c, input) => { input.value = c.name; state.split[name].category = c; },
    });
    container.appendChild(node);
    splitBlocks[name] = { el: node, title, game: node.querySelector(".s-game"), counter };
  }
}

function updateCounters() {
  const u = $("#u-title");
  const uc = $("#u-count");
  uc.textContent = `${u.value.length}/140`;
  uc.classList.toggle("warn", u.value.length >= 140);
  for (const name of EDITABLE) {
    const b = splitBlocks[name];
    const limit = TITLE_LIMIT[name];
    b.counter.textContent = limit ? `${b.title.value.length}/${limit}` : `${b.title.value.length}`;
    b.counter.classList.toggle("warn", !!limit && b.title.value.length >= limit);
  }
}

// ---------------- preencher com o que está na live ----------------
function fillFormsFromInfo() {
  const tw = state.platforms.twitch?.info;
  const kk = state.platforms.kick?.info;
  const primary = tw || kk;

  $("#u-title").value = primary?.title || "";
  $("#u-game").value = primary?.category?.name || "";
  state.unified.gameName = primary?.category?.name || "";
  state.unified.picks = { twitch: tw?.category || null, kick: kk?.category || null };
  state.unified.overrideOpen = {};

  for (const name of EDITABLE) {
    const info = state.platforms[name]?.info;
    splitBlocks[name].title.value = info?.title || "";
    splitBlocks[name].game.value = info?.category?.name || "";
    state.split[name].category = info?.category || null;
  }

  const hint = $("#u-hint");
  const differs = tw && kk && (tw.title !== kk.title || norm(tw.category?.name) !== norm(kk.category?.name));
  hint.hidden = !differs;
  hint.textContent = differs
    ? 'Hoje o título ou o jogo estão diferentes entre Twitch e Kick. No modo "Igual nas duas", o que estiver aqui vai pras duas.'
    : "";

  updateCounters();
  renderResolved();
}

// ---------------- aplicar em ----------------
function renderApplyTo() {
  $("#apply-to").innerHTML = EDITABLE.map((n) => {
    const ok = isConnected(n);
    const checked = ok && state.applyTo[n] !== false;
    return `<label class="${ok ? "" : "disabled"}"><input type="checkbox" data-apply="${n}" ${checked ? "checked" : ""} ${ok ? "" : "disabled"}> ${LABEL[n]}</label>`;
  }).join("");
  for (const n of EDITABLE) splitBlocks[n]?.el.classList.toggle("disabled", !isConnected(n));
}

function setMode(mode) {
  state.mode = mode;
  localStorage.setItem("sh.mode", mode);
  $("#result").innerHTML = "";
  $("#unified-form").hidden = mode !== "unified";
  $("#split-form").hidden = mode !== "split";
  document.querySelectorAll(".segmented button").forEach((b) => b.classList.toggle("active", b.dataset.mode === mode));
}

// ---------------- enviar ----------------
function buildTargets() {
  const targets = {};
  const problems = [];
  for (const n of editableList()) {
    if (state.applyTo[n] === false) continue;
    let title, categoryId = null;

    if (state.mode === "unified") {
      title = $("#u-title").value.trim();
      const gameText = $("#u-game").value.trim();
      const pick = state.unified.picks[n];
      if (gameText) {
        if (norm(gameText) !== norm(state.unified.gameName)) problems.push("Escolha o jogo na lista de sugestões.");
        else if (pick === "loading") problems.push(`${LABEL[n]}: ainda procurando o jogo, espere um segundo.`);
        else if (!pick) problems.push(`${LABEL[n]}: jogo não encontrado, use "trocar" pra escolher.`);
        else categoryId = pick.id;
      }
    } else {
      const b = splitBlocks[n];
      title = b.title.value.trim();
      const gameText = b.game.value.trim();
      const cat = state.split[n].category;
      if (gameText) {
        if (!cat || norm(cat.name) !== norm(gameText)) problems.push(`${LABEL[n]}: escolha o jogo na lista de sugestões.`);
        else categoryId = cat.id;
      }
    }
    if (!title) problems.push(`${LABEL[n]}: o título está vazio.`);
    targets[n] = { title, category_id: categoryId };
  }
  return { targets, problems: [...new Set(problems)] };
}

async function apply() {
  const resultEl = $("#result");
  const { targets, problems } = buildTargets();
  if (!Object.keys(targets).length) {
    resultEl.innerHTML = `<span class="fail">Nenhuma plataforma selecionada ou conectada.</span>`;
    return;
  }
  if (problems.length) {
    resultEl.innerHTML = problems.map((p) => `<span class="fail">✗ ${esc(p)}</span>`).join("");
    return;
  }
  const btn = $("#btn-apply");
  btn.disabled = true;
  btn.textContent = "Atualizando…";
  try {
    const r = await api("/api/update", { method: "POST", body: JSON.stringify({ targets }) });
    resultEl.innerHTML = Object.entries(r.results).map(([n, res]) =>
      res.ok
        ? `<span class="ok">✓ ${LABEL[n]} atualizada</span>`
        : `<span class="fail">✗ ${LABEL[n]}: ${esc(res.error)}</span>`
    ).join("");
    setTimeout(() => refresh(false), 1500);
  } catch (e) {
    resultEl.innerHTML = `<span class="fail">✗ ${esc(e.message)}</span>`;
  } finally {
    btn.disabled = false;
    btn.textContent = "Atualizar live";
  }
}

// ---------------- atualização periódica ----------------
async function refresh(fillForms) {
  try {
    const data = await api("/api/info");
    state.clockOffset = data.server_time * 1000 - Date.now();
    state.platforms = Object.fromEntries(data.platforms.map((p) => [p.platform, p]));
  } catch (e) {
    toast(`Não consegui falar com o StreamHub: ${e.message}`, true);
    return;
  }
  renderAccounts();
  renderStats();
  renderApplyTo();
  if (fillForms || !state.loadedOnce) {
    fillFormsFromInfo();
    state.loadedOnce = true;
  }
}

// ---------------- eventos ----------------
function bindEvents() {
  document.querySelectorAll(".segmented button").forEach((b) => b.addEventListener("click", () => setMode(b.dataset.mode)));
  $("#u-title").addEventListener("input", updateCounters);
  $("#u-game").addEventListener("input", () => { if (!$("#u-game").value.trim()) renderResolved(); });
  $("#btn-apply").addEventListener("click", apply);
  $("#btn-reload").addEventListener("click", () => { $("#result").innerHTML = ""; refresh(true); });

  makeCombo($('[data-combo="unified"]'), { search: searchUnified, render: renderUnifiedItem, onPick: pickUnified });

  document.addEventListener("click", async (e) => {
    const t = e.target;
    if (t.dataset.logout) {
      await api(`/auth/${t.dataset.logout}/logout`, { method: "POST" });
      refresh(false);
    } else if (t.dataset.openOverride) {
      state.unified.overrideOpen[t.dataset.openOverride] = true;
      renderResolved();
    } else if (t.dataset.cancelOverride) {
      state.unified.overrideOpen[t.dataset.cancelOverride] = false;
      renderResolved();
    }
  });
  document.addEventListener("change", (e) => {
    const n = e.target.dataset.apply;
    if (!n) return;
    state.applyTo[n] = e.target.checked;
    localStorage.setItem("sh.applyTo", JSON.stringify(state.applyTo));
  });
}

function handleUrlMessages() {
  const params = new URLSearchParams(location.search);
  if (params.get("connected")) toast(`${LABEL[params.get("connected")] || params.get("connected")} conectada!`);
  if (params.get("error")) toast(`Erro no login: ${params.get("error")}`, true);
  if (params.has("connected") || params.has("error")) {
    history.replaceState(null, "", VIEW ? `/?view=${params.get("view")}` : "/");
  }
}

// ---------------- início ----------------
buildSplitBlocks();
bindEvents();
setMode(state.mode);
handleUrlMessages();
refresh(true);
setInterval(() => refresh(false), POLL_MS);
setInterval(tickUptime, 1000);
