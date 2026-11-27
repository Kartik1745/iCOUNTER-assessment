// Nexora Assistant web client (no build step, no dependencies).
import { createCitations, describeSource, escapeAttr, escapeText, renderMarkdown, toolSystem } from "./markdown.js";

const MAX_LEN = 4000;
const CARET = "";
const CITE_KEYS = /\s*\[(?:doc|tool):[^\[\]\n]{1,400}?\]/g;
const SUGGESTIONS = [
  "If Identity Service degrades, which customers are affected and who is on call?",
  "The Payment Service had an incident recently. What was affected, and what does the runbook recommend?",
  "Who owns Project Apollo, and which services does it depend on?",
  "Which tickets are still open for the Search Service?",
];
const ACTIONS = {
  tickets_create: { verb: "Create ticket", ask: "Create this ticket?", done: "Ticket created" },
  tickets_add_comment: { verb: "Add comment", ask: "Add this comment?", done: "Comment added" },
  tickets_update_status: { verb: "Change status", ask: "Change this ticket's status?", done: "Status changed" },
};
const FIELD_LABELS = { title: "Title", description: "Description", team_id: "Team", service_ids: "Services", priority: "Priority",
  incident_id: "Incident", project_id: "Project", assignee_id: "Assignee", ticket_id: "Ticket", status: "New status", body: "Comment" };
const ICONS = {
  trash: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 7h14M10 11v6M14 11v6M7 7l1 12h8l1-12M9 7V4h6v3" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  check: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  alert: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 8v5M12 16.5v.5M10.3 4.2L2.8 17.5A2 2 0 004.5 20.5h15a2 2 0 001.7-3L13.7 4.2a2 2 0 00-3.4 0z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
  info: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M12 11v5M12 8v.5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
};

const $ = (s) => document.querySelector(s);
const el = {
  banner: $("#banner"), bannerText: $("#banner-text"), bannerRetry: $("#banner-retry"), announcer: $("#announcer"),
  loginView: $("#login-view"), loginForm: $("#login-form"), loginSubmit: $("#login-submit"), loginError: $("#login-error"),
  appView: $("#app-view"), sessionList: $("#session-list"), memoryList: $("#memory-list"), whoami: $("#whoami"),
  title: $("#session-title"), scroller: $("#scroller"), messages: $("#messages"), jump: $("#jump"),
  composer: $("#composer"), input: $("#input"), counter: $("#counter"), send: $("#send"), stop: $("#stop"),
};

const state = {
  token: sessionStorage.getItem("nexora.token"),
  user: JSON.parse(sessionStorage.getItem("nexora.user") || "null"),
  sessions: [],
  current: null,
  actions: {},     // action_id -> {status, result, error}
  actionDefs: {},  // action_id -> {tool, args}
  texts: new Map(), // message id -> answer markdown (for copy)
  memories: [],
  stream: null,
  pinned: true,
  health: "ok",
};

// ------------------------------------------------------------------ API
class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

async function api(path, { method = "GET", body, signal } = {}) {
  const headers = {};
  if (body !== undefined) headers["content-type"] = "application/json";
  if (state.token) headers.authorization = `Bearer ${state.token}`;
  let res;
  try {
    res = await fetch(path, { method, headers, signal, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch (err) {
    if (err.name === "AbortError") throw err;
    setHealth("offline");
    throw new ApiError(0, "Can't reach the Nexora server. Check your connection and try again.");
  }
  if (state.health === "offline") setHealth("ok");
  if (res.status === 401 && path !== "/api/login") {
    signOut("Your sign-in expired. Sign in again to continue.");
    throw new ApiError(401, "Signed out");
  }
  if (!res.ok) {
    let detail = res.status >= 500 ? "The server hit an error. Try again in a moment." : res.statusText;
    try {
      const j = await res.json();
      if (typeof j.detail === "string") detail = j.detail;
    } catch { /* non-JSON error body */ }
    throw new ApiError(res.status, detail);
  }
  return res;
}

const getJSON = async (path, opts) => {
  const res = await api(path, opts);
  return res.status === 204 ? null : res.json();
};

// ------------------------------------------------------------------ health banner
let healthTimer = null;
function setHealth(next) {
  state.health = next;
  el.banner.hidden = next === "ok";
  if (next === "offline") el.bannerText.textContent = "Can't reach the Nexora server. Retrying automatically.";
  if (next === "degraded") el.bannerText.textContent = "The assistant's database is unavailable. Conversations can't be loaded or saved right now.";
  clearInterval(healthTimer);
  healthTimer = next === "ok" ? null : setInterval(checkHealth, 8000);
}

async function checkHealth() {
  try {
    const res = await fetch("/api/health", { cache: "no-store" });
    setHealth(res.ok ? "ok" : "degraded");
  } catch {
    setHealth("offline");
  }
}

// ------------------------------------------------------------------ formatting helpers
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const fmtTime = (iso) => {
  const d = iso ? new Date(iso) : new Date();
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
};
function dayGroup(iso) {
  const d = new Date(iso), now = new Date();
  const start = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((start(now) - start(d)) / 86400000);
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  if (days < 7) return "Previous 7 days";
  return "Older";
}
const shortArgs = (input) => {
  if (!input || typeof input !== "object") return "";
  const s = Object.entries(input).map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : typeof v === "object" ? JSON.stringify(v) : v}`).join("  ");
  return s.length > 160 ? `${s.slice(0, 157)}…` : s;
};
function announce(text) {
  el.announcer.textContent = "";
  requestAnimationFrame(() => { el.announcer.textContent = text; });
}

// ------------------------------------------------------------------ answer rendering
function grounding(keys, meta, forced) {
  if (forced) return { state: forced, label: "" };
  const warnings = meta.warnings || [];
  const usedTools = (meta.tool_trace || []).some((t) => !String(t.name).startsWith("memory_"));
  if (meta.redacted) return { state: "error", label: "This response was withheld because it contained internal configuration." };
  if ((meta.rejected_citations || []).length) {
    return keys ? { state: "partial", label: "Some citations were removed because they didn't match any retrieved source." }
      : { state: "unverified", label: "No verifiable sources. Treat this answer as unverified." };
  }
  if (keys) return { state: "verified", label: `${plural(keys, "source")} cited, each checked against what the tools returned` };
  if (usedTools || warnings.some((w) => w.includes("no verifiable citations"))) return { state: "unverified", label: "No verifiable sources. Treat this answer as unverified." };
  return { state: "neutral", label: "" };
}

function sourcesHtml(keys, prefix) {
  if (!keys.length) return "";
  return `<ol class="sources" aria-label="Sources">${keys.map((k, i) => {
    const d = describeSource(k);
    return `<li id="${prefix}-${i + 1}"><span class="n">${i + 1}</span><span><span class="sys">${escapeText(d.system)}</span> <span class="t">${escapeText(d.title)}</span>${d.detail ? ` <span class="d">${escapeText(d.detail)}</span>` : ""}</span></li>`;
  }).join("")}</ol>`;
}

function callHtml(t) {
  const running = t.running;
  const dot = running ? "run" : t.pending_action ? "wait" : t.ok === false ? "bad" : "";
  let meta = "";
  if (running) meta = "running";
  else if (t.pending_action) meta = "awaiting your confirmation";
  else if (t.ok === false) meta = `<span class="err">${escapeText(String(t.error || "failed").replaceAll("_", " "))}</span>`;
  else meta = (t.sources || []).length ? plural(t.sources.length, "source") : "done";
  const extra = [t.duration_ms != null && !running ? `${(t.duration_ms / 1000).toFixed(1)} s` : "", t.attempts > 1 ? `${t.attempts} attempts` : ""]
    .filter(Boolean).join(", ");
  const flag = (t.injection_flags || []).length ? `<span class="flag">Suspicious instructions in this result were ignored</span>` : "";
  return `<li class="call"><span class="dot ${dot}" aria-hidden="true"></span><span><span class="name">${escapeText(t.name)}</span><span class="args">${escapeText(shortArgs(t.input))}</span>${flag}</span><span class="meta">${meta}${extra ? `<br>${escapeText(extra)}` : ""}</span></li>`;
}

function activityHtml(trace, open) {
  if (!trace || !trace.length) return "";
  const failed = trace.filter((t) => t.ok === false && !t.running).length;
  const flagged = trace.some((t) => (t.injection_flags || []).length);
  const summary = [plural(trace.length, "tool call"), failed ? `${failed} failed` : "", flagged ? "suspicious content ignored" : ""].filter(Boolean).join(", ");
  return `<details class="activity"${open ? " open" : ""}><summary>${escapeText(summary)}</summary><ul class="calls">${trace.map(callHtml).join("")}</ul></details>`;
}

function actionHtml(a) {
  state.actionDefs[a.action_id] = { tool: a.tool, args: a.args };
  const info = ACTIONS[a.tool] || { verb: "Confirm", ask: `Run ${a.tool}?`, done: "Change made" };
  const st = state.actions[a.action_id] || { status: "pending" };
  const fields = Object.entries(a.args || {}).filter(([, v]) => v !== null && v !== "" && !(Array.isArray(v) && !v.length))
    .map(([k, v]) => `<dt>${escapeText(FIELD_LABELS[k] || k)}</dt><dd>${escapeText(Array.isArray(v) ? v.join(", ") : String(v))}</dd>`).join("");
  let foot;
  let heading = info.ask;
  if (st.status === "pending") {
    foot = `<div class="buttons"><button type="button" class="btn primary small" data-confirm="${escapeAttr(a.action_id)}">${escapeText(info.verb)}</button><button type="button" class="btn small" data-cancel="${escapeAttr(a.action_id)}">Cancel</button></div>`;
  } else if (st.status === "executing") {
    foot = `<p class="outcome">Working on it…</p>`;
  } else if (st.status === "confirmed") {
    const tid = st.result && st.result.data && (st.result.data.ticket_id || "");
    heading = info.done;
    foot = `<p class="outcome ok">${ICONS.check}${tid ? `Ticket ${escapeText(tid)}` : "Done"}</p>`;
  } else if (st.status === "cancelled") {
    heading = "Change cancelled";
    foot = `<p class="outcome">Nothing was changed.</p>`;
  } else {
    heading = "Change failed";
    const msg = (st.result && st.result.error && st.result.error.message) || st.error || "The change could not be made.";
    foot = `<p class="outcome bad">${escapeText(msg)}</p>`;
  }
  if (st.error && st.status === "pending") foot = `<p class="outcome bad">${escapeText(st.error)}</p>${foot}`;
  return `<section class="action${st.status === "pending" || st.status === "executing" ? "" : " done"}" data-action="${escapeAttr(a.action_id)}" aria-label="Proposed change">
    <h4>${escapeText(heading)}</h4><dl>${fields}</dl>${foot}</section>`;
}

/** One assistant answer. `live` = still streaming. */
function answerHtml({ id, text = "", meta = {}, time, live = false, forced = null, extra = "", activityOpen = true }) {
  const citations = createCitations();
  const prefix = `m${id}`;
  const src = live && !meta.redacted ? `${text}${CARET}` : text;
  let body = renderMarkdown(src, { citations, prefix });
  if (live) body = body.replace(CARET, '<span class="caret" aria-hidden="true"></span>') || '<span class="caret" aria-hidden="true"></span>';
  if (meta.redacted) body = "<p><em>Response withheld.</em></p>";
  if (!live && !body) body = "<p><em>No answer text.</em></p>";
  const g = live ? { state: "streaming", label: "" } : grounding(citations.keys.length, meta, forced);
  const actions = (meta.pending_actions || []).map(actionHtml).join("");
  let foot;
  if (live) {
    const running = (meta.tool_trace || []).filter((t) => t.running);
    const status = running.length ? `Checking ${[...new Set(running.map((t) => toolSystem(t.name)))].join(", ").toLowerCase()}…` : text ? "Writing the answer…" : "Thinking…";
    foot = `<div class="answer-foot"><div class="live"><span class="dot run" aria-hidden="true"></span>${escapeText(status)}</div>${actions}${activityHtml(meta.tool_trace, activityOpen)}</div>`;
  } else {
    const warnings = (meta.warnings || []).filter((w) => !/no verifiable citations|Removed \d+ citation/.test(w));
    foot = `<div class="answer-foot">${actions}
      ${g.label ? `<p class="status">${g.state === "verified" ? ICONS.check : ICONS.alert}${escapeText(g.label)}</p>` : ""}
      ${sourcesHtml(citations.keys, prefix)}
      ${warnings.length ? `<ul class="warnings">${warnings.map((w) => `<li>${escapeText(w)}</li>`).join("")}</ul>` : ""}
      ${extra}
      ${activityHtml(meta.tool_trace, false)}
      <div class="tools-row"><time datetime="${escapeAttr(time || "")}">${escapeText(fmtTime(time))}</time>${text ? `<button type="button" class="link-btn" data-copy="${escapeAttr(id)}">Copy answer</button>` : ""}</div>
    </div>`;
  }
  if (!live) state.texts.set(String(id), text);
  return `<article class="answer" data-state="${g.state}" aria-label="Assistant answer">${`<div class="body">${body}</div>`}${foot}</article>`;
}

const userHtml = (text, time) => `<div class="msg-user" title="${escapeAttr(fmtTime(time))}">${escapeText(text)}</div>`;

function eventHtml(content, meta = {}) {
  const tid = /"ticket_id":\s*"([^"]+)"/.exec(content)?.[1];
  let text = content;
  if (meta.status === "confirmed") {
    text = tid ? `You confirmed the change. Ticket ${tid} was ${/tickets_create/.test(content) ? "created" : "updated"}.` : "You confirmed the change and it was applied.";
  } else if (meta.status === "failed") {
    text = content.replace(/^User confirmed \w+, but it failed:\s*/, "The confirmed change failed: ");
  } else if (meta.status === "cancelled") {
    text = "You cancelled the proposed change. Nothing was changed.";
  }
  return `<div class="msg-event" role="note">${ICONS.info}<span>${escapeText(text)}</span></div>`;
}

function welcomeHtml(note) {
  return `<section class="welcome">
    <h2>What do you need to know about Nexora?</h2>
    <p>${escapeText(note || "Ask about services, incidents, customers, teams, tickets or runbooks. Answers link to the documents and systems they came from.")}</p>
    <div class="suggestions">${SUGGESTIONS.map((s) => `<button type="button" class="suggestion" data-suggest="${escapeAttr(s)}">${escapeText(s)}</button>`).join("")}</div>
  </section>`;
}

// ------------------------------------------------------------------ scrolling
const nearBottom = () => el.scroller.scrollHeight - el.scroller.scrollTop - el.scroller.clientHeight < 96;
function scrollToBottom(force = false) {
  if (force || state.pinned) {
    el.scroller.scrollTop = el.scroller.scrollHeight;
    state.pinned = true;
    el.jump.hidden = true;
  }
}
el.scroller.addEventListener("scroll", () => {
  state.pinned = nearBottom();
  el.jump.hidden = state.pinned || !state.current;
}, { passive: true });
el.jump.addEventListener("click", () => scrollToBottom(true));

// ------------------------------------------------------------------ sessions & memory
function setTitle(title) {
  el.title.textContent = title || "New conversation";
  document.title = `${title || "New conversation"} | Nexora Assistant`;
}

function renderSessions() {
  if (!state.sessions.length) {
    el.sessionList.innerHTML = `<p class="empty-note">No conversations yet. Your questions and answers will be saved here.</p>`;
    return;
  }
  const groups = new Map();
  for (const s of state.sessions) {
    const g = dayGroup(s.updated_at || s.created_at);
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(s);
  }
  el.sessionList.innerHTML = [...groups].map(([label, items]) => `<h3 class="group-label">${label}</h3><ul class="sessions">${items.map((s) => {
    const active = s.session_id === state.current;
    const working = state.stream && state.stream.sessionId === s.session_id;
    const title = s.title || "New conversation";
    return `<li class="session${active ? " active" : ""}"><button type="button" class="open" data-open="${escapeAttr(s.session_id)}"${active ? ' aria-current="page"' : ""} title="${escapeAttr(title)}">${working ? '<span class="working" role="img" aria-label="Answering"></span>' : ""}<span class="title">${escapeText(title)}</span></button><button type="button" class="icon-btn del" data-del="${escapeAttr(s.session_id)}" aria-label="Delete conversation: ${escapeAttr(title)}">${ICONS.trash}</button></li>`;
  }).join("")}</ul>`).join("");
}

async function loadSessions() {
  try {
    state.sessions = await getJSON("/api/sessions");
    renderSessions();
  } catch (err) {
    if (err.status !== 401) el.sessionList.innerHTML = `<p class="empty-note">Couldn't load conversations. ${escapeText(err.message)}</p>`;
  }
}

function renderMemories() {
  if (state.memories === null) {
    el.memoryList.innerHTML = `<li class="empty-note">Couldn't load what I remember right now.</li>`;
  } else if (!state.memories.length) {
    el.memoryList.innerHTML = `<li class="empty-note">Nothing yet. Tell me your team or how you like answers, and I'll remember it next time.</li>`;
  } else {
    el.memoryList.innerHTML = state.memories.map((m) => `<li><span class="text"><span class="kind">${escapeText(m.kind)}</span>${escapeText(m.content)}</span><button type="button" class="icon-btn del" data-forget="${escapeAttr(m.memory_id)}" aria-label="Forget: ${escapeAttr(m.content)}">${ICONS.trash}</button></li>`).join("");
  }
}

async function loadMemories() {
  try {
    state.memories = await getJSON("/api/memories");
  } catch (err) {
    if (err.status === 401) return;
    state.memories = null;
  }
  renderMemories();
}

function showWelcome(note) {
  el.messages.innerHTML = welcomeHtml(note);
  setTitle("New conversation");
  el.jump.hidden = true;
}

function renderHistory(messages) {
  if (!messages.length) return showWelcome();
  el.messages.innerHTML = messages.map((m) => {
    if (m.role === "user") return userHtml(m.content, m.created_at);
    if (m.role === "event") return eventHtml(m.content, m.meta || {});
    return answerHtml({ id: m.message_id, text: m.content, meta: m.meta || {}, time: m.created_at });
  }).join("");
}

async function openSession(id, { keepScroll = false } = {}) {
  state.current = id;
  closeDrawer();
  renderSessions();
  if (!keepScroll) el.messages.innerHTML = `<p class="loading">Loading conversation…</p>`;
  let data;
  try {
    data = await getJSON(`/api/sessions/${encodeURIComponent(id)}`);
  } catch (err) {
    if (state.current !== id || err.status === 401) return;
    if (err.status === 404) {
      state.current = null;
      showWelcome("That conversation no longer exists. Start a new one below.");
      loadSessions();
      return;
    }
    el.messages.innerHTML = `<div class="inline-error">${escapeText(err.message)}<button type="button" class="btn small" data-open="${escapeAttr(id)}">Try again</button></div>`;
    return;
  }
  if (state.current !== id) return; // the user moved on while this loaded
  state.actions = Object.fromEntries((data.actions || []).map((a) => [a.action_id, a]));
  setTitle(data.session.title);
  renderHistory(data.messages);
  if (state.stream && state.stream.sessionId === id) {
    el.messages.append(state.stream.node);
    paint(state.stream);
  }
  scrollToBottom(true);
}

function newConversation() {
  state.current = null;
  closeDrawer();
  renderSessions();
  showWelcome();
  el.input.focus();
}

// ------------------------------------------------------------------ streaming
async function readEvents(res, onEvent) {
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx;
    while ((idx = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      for (const line of chunk.split("\n")) {
        if (!line.startsWith("data: ")) continue;
        try {
          onEvent(JSON.parse(line.slice(6)));
        } catch { /* ignore a malformed event, keep streaming */ }
      }
    }
  }
}

function paint(s) {
  s.raf = 0;
  if (!s.node.isConnected) return;
  if (s.final) {
    s.node.innerHTML = s.final;
  } else {
    const prev = s.node.querySelector("details.activity");  // keep the user's open/closed choice across repaints
    s.node.innerHTML = answerHtml({ id: s.liveId, text: s.text, meta: { tool_trace: s.trace, pending_actions: s.pending, redacted: s.redacted },
      live: true, activityOpen: prev ? prev.open : true });
  }
  scrollToBottom();
}
const schedule = (s) => { if (!s.raf) s.raf = requestAnimationFrame(() => paint(s)); };

function onEvent(s, ev) {
  switch (ev.type) {
    case "token": s.text += ev.text; break;
    case "redact": s.text = ""; s.redacted = true; break;
    case "tool_call": s.trace.push({ id: ev.id, name: ev.name, input: ev.input, running: true }); break;
    case "tool_result": {
      const t = s.trace.find((x) => x.id === ev.id);
      if (t) Object.assign(t, ev, { input: t.input, running: false });
      break;
    }
    case "pending_action":
      s.pending.push({ action_id: ev.action_id, tool: ev.tool, args: ev.args });
      state.actions[ev.action_id] = { status: "pending" };
      break;
    case "done":
      s.done = true;
      s.final = answerHtml({ id: ev.message_id, text: ev.answer, meta: ev, time: new Date().toISOString() });
      announce("Answer ready.");
      break;
    case "error":
      s.failed = ev.message || "The assistant hit an error.";
      break;
    default: return;
  }
  schedule(s);
}

function finish(s, { forced, note }) {
  cancelAnimationFrame(s.raf);
  s.final = answerHtml({ id: s.liveId, text: s.text, meta: { tool_trace: s.trace, pending_actions: s.pending, redacted: s.redacted }, forced, extra: note });
  paint(s);
}

async function send(text) {
  text = text.trim();
  if (state.stream || !text || text.length > MAX_LEN) return;
  let sid = state.current;
  if (!sid) {
    try {
      const s = await getJSON("/api/sessions", { method: "POST" });
      sid = s.session_id;
      state.current = sid;
      state.sessions.unshift(s);
      el.messages.innerHTML = "";
    } catch (err) {
      showToastError(err.message);
      return;
    }
  }
  el.messages.querySelector(".welcome")?.remove();
  el.messages.insertAdjacentHTML("beforeend", userHtml(text, new Date().toISOString()));
  const node = document.createElement("div");
  node.className = "answer-slot";
  el.messages.append(node);
  const s = { sessionId: sid, controller: new AbortController(), node, text: "", trace: [], pending: [], raf: 0,
    liveId: `live${Date.now()}`, done: false, final: null, failed: null, redacted: false, question: text };
  state.stream = s;
  setBusy(true);
  renderSessions();
  paint(s);
  scrollToBottom(true);
  try {
    const res = await api(`/api/sessions/${encodeURIComponent(sid)}/chat`, { method: "POST", body: { message: text }, signal: s.controller.signal });
    await readEvents(res, (ev) => onEvent(s, ev));
    if (s.failed) finish(s, { forced: "error", note: errorNote(s.failed, text) });
    else if (!s.done) finish(s, { forced: "error", note: errorNote("The connection closed before the answer finished.", text, sid) });
  } catch (err) {
    if (err.name === "AbortError") {
      finish(s, { forced: "neutral", note: `<div class="inline-error">Stopped. The assistant may still finish this answer in the background.<button type="button" class="btn small" data-open="${escapeAttr(sid)}">Reload conversation</button></div>` });
    } else if (err.status !== 401) {
      finish(s, { forced: "error", note: errorNote(err.message, text) });
    }
  } finally {
    if (state.stream === s) state.stream = null;
    setBusy(false);
    loadMemories();
    await loadSessions();
    if (state.current === sid) setTitle(state.sessions.find((x) => x.session_id === sid)?.title || text.slice(0, 60));
  }
}

const errorNote = (message, question, reloadSid) => `<div class="inline-error">${escapeText(message)}
  ${reloadSid ? `<button type="button" class="btn small" data-open="${escapeAttr(reloadSid)}">Reload conversation</button>` : ""}
  <button type="button" class="btn small" data-retry="${escapeAttr(question)}">Ask again</button></div>`;

function showToastError(message) {
  el.messages.insertAdjacentHTML("beforeend", `<div class="inline-error" role="alert">${escapeText(message)}</div>`);
  scrollToBottom(true);
}

function setBusy(busy) {
  el.stop.hidden = !busy;
  el.messages.setAttribute("aria-busy", String(busy));
  updateComposer();
}

// ------------------------------------------------------------------ composer
function updateComposer() {
  const len = el.input.value.length;
  el.counter.textContent = len > MAX_LEN * 0.8 ? `${len.toLocaleString()} / ${MAX_LEN.toLocaleString()}` : "";
  el.counter.classList.toggle("over", len > MAX_LEN);
  el.send.disabled = Boolean(state.stream) || !el.input.value.trim() || len > MAX_LEN;
}
function autosize() {
  el.input.style.height = "auto";
  el.input.style.height = `${Math.min(el.input.scrollHeight, 192)}px`;
}
el.input.addEventListener("input", () => { autosize(); updateComposer(); });
el.input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
    e.preventDefault();
    if (!el.send.disabled) el.composer.requestSubmit();
  }
});
el.composer.addEventListener("submit", (e) => {
  e.preventDefault();
  const text = el.input.value;
  if (el.send.disabled) return;
  el.input.value = "";
  autosize();
  updateComposer();
  send(text);
});
el.stop.addEventListener("click", () => state.stream?.controller.abort());

// ------------------------------------------------------------------ actions, copy, delete
async function decideAction(id, confirm) {
  state.actions[id] = { ...(state.actions[id] || {}), status: "executing", error: null };
  rerenderAction(id);
  try {
    const r = await getJSON(`/api/actions/${encodeURIComponent(id)}/${confirm ? "confirm" : "cancel"}`, { method: "POST" });
    state.actions[id] = { status: r.status, result: r.result };
  } catch (err) {
    if (err.status === 401) return;
    if (err.status === 409 || err.status === 404) {  // already decided elsewhere (another tab): show the real state
      if (state.current) openSession(state.current, { keepScroll: true });
      return;
    }
    state.actions[id] = { status: "pending", error: err.message };
  }
  rerenderAction(id);
  if (state.current && state.actions[id].status !== "pending") openSession(state.current, { keepScroll: true });
}
function rerenderAction(id) {
  const node = el.messages.querySelector(`[data-action="${CSS.escape(id)}"]`);
  const def = state.actionDefs[id];
  if (node && def) node.outerHTML = actionHtml({ action_id: id, ...def });
}

async function copyAnswer(id, button) {
  const text = (state.texts.get(String(id)) || "").replace(CITE_KEYS, "").replace(/[ \t]+\n/g, "\n").trim();
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const ta = Object.assign(document.createElement("textarea"), { value: text });
    document.body.append(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
  }
  button.textContent = "Copied";
  setTimeout(() => { button.textContent = "Copy answer"; }, 1500);
}

async function deleteSession(id) {
  const s = state.sessions.find((x) => x.session_id === id);
  if (!window.confirm(`Delete "${s?.title || "this conversation"}"? This can't be undone.`)) return;
  if (state.stream && state.stream.sessionId === id) state.stream.controller.abort();
  try {
    await api(`/api/sessions/${encodeURIComponent(id)}`, { method: "DELETE" });
  } catch (err) {
    if (err.status !== 404 && err.status !== 401) return window.alert(err.message);
  }
  if (state.current === id) newConversation();
  loadSessions();
}

async function forgetMemory(id) {
  const m = (state.memories || []).find((x) => String(x.memory_id) === String(id));
  if (!window.confirm(`Forget this?\n\n"${m?.content || ""}"`)) return;
  try {
    await api(`/api/memories/${encodeURIComponent(id)}`, { method: "DELETE" });
  } catch (err) {
    if (err.status !== 404 && err.status !== 401) return window.alert(err.message);
  }
  loadMemories();
}

document.addEventListener("click", (e) => {
  const t = e.target.closest("button, a.cite");
  if (!t) return;
  const d = t.dataset;
  if (t.matches("a.cite")) {
    e.preventDefault();
    const target = t.closest(".answer")?.querySelector(`#${CSS.escape(t.getAttribute("href").slice(1))}`);
    if (target) {
      target.scrollIntoView({ block: "nearest", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
      target.classList.add("flash");
      setTimeout(() => target.classList.remove("flash"), 1400);
    }
  } else if (d.open) openSession(d.open);
  else if (d.del) deleteSession(d.del);
  else if (d.forget) forgetMemory(d.forget);
  else if (d.suggest || d.retry) { if (!state.stream) send(d.suggest || d.retry); }
  else if (d.confirm || d.cancel) {
    t.closest(".buttons")?.querySelectorAll("button").forEach((b) => { b.disabled = true; });
    decideAction(d.confirm || d.cancel, Boolean(d.confirm));
  } else if (d.copy) copyAnswer(d.copy, t);
});

// ------------------------------------------------------------------ drawer (mobile)
function openDrawer() {
  el.appView.classList.add("drawer-open");
  $("#close-sidebar").focus();
}
function closeDrawer() {
  if (el.appView.classList.contains("drawer-open")) {
    el.appView.classList.remove("drawer-open");
    $("#open-sidebar").focus({ preventScroll: true });
  }
}
$("#open-sidebar").addEventListener("click", openDrawer);
$("#close-sidebar").addEventListener("click", closeDrawer);
$("#scrim").addEventListener("click", closeDrawer);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });
$("#new-session").addEventListener("click", newConversation);

// ------------------------------------------------------------------ auth
function signOut(message = "") {
  state.stream?.controller.abort();
  sessionStorage.removeItem("nexora.token");
  sessionStorage.removeItem("nexora.user");
  Object.assign(state, { token: null, user: null, sessions: [], current: null, actions: {}, actionDefs: {}, memories: [], stream: null });
  state.texts.clear();
  el.appView.hidden = true;
  el.loginView.hidden = false;
  el.loginError.textContent = message;
  el.messages.innerHTML = "";
  document.title = "Nexora Assistant";
  $("#username").focus();
}

async function showApp() {
  el.loginView.hidden = true;
  el.appView.hidden = false;
  el.whoami.textContent = state.user.display_name || state.user.username;
  showWelcome();
  renderSessions();
  renderMemories();
  updateComposer();
  el.input.focus();
  await Promise.all([loadSessions(), loadMemories(), checkHealth()]);
}

el.loginForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = new FormData(el.loginForm);
  const username = String(f.get("username") || "").trim();
  const password = String(f.get("password") || "");
  if (!username || !password) {
    el.loginError.textContent = "Enter your username and password.";
    return;
  }
  el.loginSubmit.disabled = true;
  el.loginSubmit.textContent = "Signing in…";
  el.loginError.textContent = "";
  try {
    const r = await getJSON("/api/login", { method: "POST", body: { username, password } });
    state.token = r.token;
    state.user = r.user;
    sessionStorage.setItem("nexora.token", r.token);
    sessionStorage.setItem("nexora.user", JSON.stringify(r.user));
    el.loginForm.reset();
    await showApp();
  } catch (err) {
    el.loginError.textContent = err.status === 401 ? "That username and password don't match. Check them and try again."
      : err.status === 422 ? "Enter your username and password." : err.message;
  } finally {
    el.loginSubmit.disabled = false;
    el.loginSubmit.textContent = "Sign in";
  }
});
$("#logout").addEventListener("click", () => signOut());
el.bannerRetry.addEventListener("click", checkHealth);
window.addEventListener("online", checkHealth);
window.addEventListener("offline", () => setHealth("offline"));

if (state.token && state.user) showApp();
else signOut();
