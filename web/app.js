const $ = (id) => document.getElementById(id);

const state = {
  runId: null,
  es: null,
  steps: new Map(),
  dossier: "",
  awaiting: false,
  sources: [],
  outline: [],
  seenKeys: new Set(),
};

async function boot() {
  try {
    const health = await fetch("/api/healthz").then((r) => r.json());
    $("runtimeMode").textContent = `mode: ${health.mode}`;
    $("synthMode").textContent = `synthesis: ${health.synthesis_mode}`;
  } catch {
    $("runtimeMode").textContent = "mode: unknown";
  }

  const params = new URLSearchParams(location.search);
  const existing = params.get("run");
  if (existing) {
    state.runId = existing;
    $("runIdLabel").textContent = existing;
    subscribe(existing);
    const snap = await fetch(`/api/runs/${existing}/state`).then((r) => r.json());
    applySnapshot(snap.state || {});
  }

  $("startBtn").addEventListener("click", startResearch);
  $("approveBtn").addEventListener("click", approveSources);
}

function applySnapshot(snap) {
  if (!snap) return;
  if (snap.synthesis_mode) {
    $("synthMode").textContent = `synthesis: ${snap.synthesis_mode}`;
  }
  if (snap.mode) {
    $("runtimeMode").textContent = `mode: ${snap.mode}`;
  }
  if (Array.isArray(snap.steps)) {
    for (const step of snap.steps) {
      upsertStep(step.name || step.step || "step", step.cache || "fresh");
    }
  }
  if (snap.sources) state.sources = snap.sources;
  if (snap.outline) state.outline = snap.outline;
  state.awaiting = !!snap.awaiting_approval;
  renderHitl();
  if (snap.dossier) {
    state.dossier = snap.dossier;
    renderDossier();
  }
  if (snap.question && !$("question").value) {
    $("question").value = snap.question;
  }
}

function upsertStep(name, cache) {
  const prev = state.steps.get(name);
  // Prefer replayed badge if we learn later; never downgrade fresh→replayed incorrectly on first paint.
  const next = prev === "replayed" ? "replayed" : cache;
  state.steps.set(name, next);
  renderTimeline();
}

function renderTimeline() {
  const ol = $("timeline");
  ol.innerHTML = "";
  for (const [name, cache] of state.steps.entries()) {
    const li = document.createElement("li");
    const label = document.createElement("span");
    label.textContent = name;
    const pill = document.createElement("span");
    pill.className = `pill ${cache === "fresh" ? "fresh" : "replayed"}`;
    pill.textContent = cache === "fresh" ? "fresh call" : "journal replay";
    li.append(label, pill);
    ol.appendChild(li);
  }
}

function renderHitl() {
  const el = $("hitl");
  const btn = $("approveBtn");
  if (!state.sources.length) {
    el.classList.add("muted");
    el.textContent = state.awaiting
      ? "Awaiting approval (sources pending in stream)…"
      : "Waiting for crawl to finish…";
    btn.disabled = true;
    return;
  }
  el.classList.remove("muted");
  const items = state.sources
    .map((s, i) => `<li><strong>${escapeHtml(s.title)}</strong><br/><code>${escapeHtml(s.url)}</code></li>`)
    .join("");
  const outline = (state.outline || []).map((o) => `<li>${escapeHtml(o)}</li>`).join("");
  el.innerHTML = `
    <p>${state.awaiting ? "Review sources, then approve to continue synthesis." : "Sources locked in."}</p>
    <p><strong>Sources</strong></p>
    <ul>${items}</ul>
    <p><strong>Outline</strong></p>
    <ul>${outline}</ul>
  `;
  btn.disabled = !state.awaiting;
}

function renderDossier() {
  const el = $("dossier");
  el.textContent = state.dossier || "";
  el.classList.toggle("ready", !!state.dossier);
  el.classList.toggle("muted", !state.dossier);
}

function escapeHtml(s) {
  return String(s)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

async function startResearch() {
  const question = $("question").value.trim();
  if (!question) {
    $("question").focus();
    return;
  }
  resetView();
  $("startBtn").disabled = true;
  try {
    const res = await fetch("/api/research", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ question, max_sources: 3 }),
    }).then((r) => r.json());
    state.runId = res.run_id;
    $("runIdLabel").textContent = res.run_id;
    $("synthMode").textContent = `synthesis: ${res.synthesis_mode}`;
    $("runtimeMode").textContent = `mode: ${res.mode}`;
    const url = new URL(location.href);
    url.searchParams.set("run", res.run_id);
    history.replaceState({}, "", url);
    subscribe(res.run_id);
  } catch (err) {
    alert(`Failed to start: ${err}`);
  } finally {
    $("startBtn").disabled = false;
  }
}

function resetView() {
  if (state.es) state.es.close();
  state.steps.clear();
  state.seenKeys.clear();
  state.dossier = "";
  state.sources = [];
  state.outline = [];
  state.awaiting = false;
  renderTimeline();
  renderHitl();
  renderDossier();
}

function subscribe(runId) {
  if (state.es) state.es.close();
  const es = new EventSource(`/api/runs/${runId}/events`);
  state.es = es;
  es.onmessage = (msg) => {
    if (!msg.data) return;
    let event;
    try {
      event = JSON.parse(msg.data);
    } catch {
      return;
    }
    handleEvent(event);
  };
  es.onerror = () => {
    // Browser will retry; also pull snapshot for HITL rehydrate.
    fetch(`/api/runs/${runId}/state`)
      .then((r) => r.json())
      .then((snap) => applySnapshot(snap.state || {}))
      .catch(() => {});
  };
}

function handleEvent(event) {
  const key = event._event_key;
  if (key) {
    if (state.seenKeys.has(key)) return;
    state.seenKeys.add(key);
  }

  switch (event.type) {
    case "STATE_SNAPSHOT":
      applySnapshot(event.snapshot || {});
      break;
    case "STEP_STARTED":
      upsertStep(event.stepName || event.step_name, "fresh");
      break;
    case "STEP_FINISHED":
      upsertStep(event.stepName || event.step_name, "fresh");
      break;
    case "CUSTOM":
      if (event.name === "cache_badge" && event.value) {
        upsertStep(event.value.step, event.value.cache || "fresh");
      }
      if (event.name === "hitl_approve_sources" && event.value) {
        state.sources = event.value.sources || [];
        state.outline = event.value.outline || [];
        state.awaiting = true;
        renderHitl();
      }
      if (event.name === "hitl_status" && event.value?.status === "waiting_for_approval") {
        state.awaiting = true;
        renderHitl();
      }
      if (event.name === "journal_resume" && event.value?.steps) {
        for (const step of event.value.steps) {
          upsertStep(step, "replayed");
        }
      }
      break;
    case "TEXT_MESSAGE_CONTENT":
      state.dossier += event.delta || "";
      renderDossier();
      break;
    case "TEXT_MESSAGE_START":
      state.dossier = "";
      break;
    case "RUN_FINISHED":
      state.awaiting = false;
      renderHitl();
      break;
    default:
      break;
  }
}

async function approveSources() {
  if (!state.runId) return;
  $("approveBtn").disabled = true;
  await fetch(`/api/runs/${state.runId}/approve`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ approved: true }),
  });
  state.awaiting = false;
  renderHitl();
}

boot();
