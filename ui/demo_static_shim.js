/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Zero-backend interactive Demo simulator for IdleCrews GitHub Pages Live Demo.
 * Loaded ONLY inside the generated static Web Demo build (dist/web_demo/index.html);
 * never loaded by the local Python server or Windows Desktop Overlay.
 */
(function () {
  "use strict";
  if (typeof window === "undefined" || !window.__IDLECREWS_STATIC_DEMO__) return;

  const RELEASES_URL = "https://github.com/gadzillachannel/IdleCrews/releases/latest";
  const REPO_URL = "https://github.com/gadzillachannel/IdleCrews";
  const bootEpoch = Date.now() / 1000;
  let simStart = bootEpoch;
  let pulseSeq = 1;
  let subSeq = 1;
  let userPickedLang = false;

  const state = {
    mode: "demo",
    privacy_mode: "safe",
    language: "auto",
    style: {
      avatar_theme: "smart_mix",
      outfit_mode: "topic",
      wardrobe_seed: 0,
      theme: "auto",
    },
    renames: {},
    customCrews: [],
    pulses: [],
    extraSubs: [],
    boosts: {},
    subRoleIdx: 0,
    frontDoneAt: 0,
    docsDoneAt: bootEpoch - 75,
    wasDocsWorking: false,
  };

  function nowSec() { return Date.now() / 1000; }

  function addPulse(fromId, toId, kind, label, ttlSec) {
    const t = nowSec();
    state.pulses.push({
      id: `p-${pulseSeq++}`,
      from_id: fromId,
      to_id: toId,
      kind: kind || "ping",
      label: label || "",
      ts: t,
      created_at: t,
      expires_at: t + (ttlSec || 4.0),
    });
    if (state.pulses.length > 24) state.pulses.splice(0, state.pulses.length - 24);
  }

  function safeTrim32(str) {
    const clean = String(str || "").trim();
    if (!clean) return "";
    if (typeof Intl !== "undefined" && typeof Intl.Segmenter === "function") {
      try {
        const seg = new Intl.Segmenter(undefined, { granularity: "grapheme" });
        const out = [];
        for (const item of seg.segment(clean)) {
          out.push(item.segment);
          if (out.length >= 32) break;
        }
        return out.join("");
      } catch (_) {}
    }
    const prim = window.IdleCrewsPrimitives;
    if (prim && typeof prim.trimLabel === "function") return prim.trimLabel(clean, 32);
    return Array.from(clean).slice(0, 32).join("");
  }

  function applyPrivacyName(rawName, slotNum, isSub) {
    if (state.privacy_mode === "minimal") {
      return isSub ? `Sub #${slotNum}` : `Crew #${slotNum}`;
    }
    return rawName;
  }

  function mapPrivacyProjects(list) {
    const slotMap = new Map();
    return list.map((c) => {
      if (state.privacy_mode !== "minimal") return c.project;
      const key = String(c.project || "");
      if (!key) return "";
      if (!slotMap.has(key)) {
        const idx = slotMap.size;
        const lbl = idx < 26 ? `Project ${String.fromCharCode(65 + idx)}` : `Project ${idx + 1}`;
        slotMap.set(key, lbl);
      }
      return slotMap.get(key);
    });
  }

  function buildSnapshot() {
    const t = nowSec();
    const elapsed = (t - simStart) % 40.0;

    state.pulses = state.pulses.filter((p) => p.expires_at > t);
    state.extraSubs = state.extraSubs.filter((s) => s.expires_at > t);
    state.customCrews = state.customCrews.filter((c) => c.expires_at > t);

    const manualArchive = Boolean(state.boosts.ask_archive && state.boosts.ask_archive > t);
    const manualHuddle = Boolean(state.boosts.huddle && state.boosts.huddle > t);
    const isArchive = manualArchive || (!manualHuddle && elapsed >= 22 && elapsed < 30);
    const isHuddle = (!isArchive) && (manualHuddle || (elapsed >= 6 && elapsed < 14));
    const isGpu = (elapsed >= 2 && elapsed < 18) || (state.boosts.local_ai && state.boosts.local_ai > t);
    const isWeb = (elapsed >= 12 && elapsed < 22) || (state.boosts.web && state.boosts.web > t);
    const frontDone = Boolean(state.boosts.done && state.boosts.done > t);
    const docsWorking = elapsed >= 28 && elapsed < 34;
    if (docsWorking) {
      state.wasDocsWorking = true;
    } else if (state.wasDocsWorking) {
      state.wasDocsWorking = false;
      state.docsDoneAt = t;
    }

    const rawCrews = [
      {
        id: "demo-frontend",
        name: "Frontend UI",
        full_name: "Frontend UI",
        project: "WebApp",
        tool: "antigravity",
        source: "demo",
        zone: frontDone ? "ready" : "working",
        activity: frontDone ? "idle" : (isWeb ? "web" : "coding"),
        detail: frontDone ? "Ready at hub" : (isWeb ? "Searching web" : "Editing stage.js"),
        role: "captain",
        color_index: 0,
        progress_pct: frontDone ? 1.0 : (0.45 + 0.4 * Math.abs(Math.sin(elapsed * 0.12))),
        turn_steps: 4,
        turn_started_at: bootEpoch,
        context_tokens: 48200,
        total_output_tokens: 6400,
        tasks_done: frontDone ? 4 : 3,
        updated_at: frontDone ? (state.frontDoneAt || t) : t,
      },
      {
        id: "demo-research",
        name: "Research & QA",
        full_name: "Research & QA",
        project: "Research",
        tool: "claude_code",
        source: "demo",
        zone: "working",
        activity: isHuddle ? "communicating" : "terminal",
        detail: isHuddle ? "Huddling face-to-face" : "Running tests…",
        consulting_peer_id: isHuddle ? "demo-analytics" : null,
        answering_peer_id: null,
        role: "captain",
        color_index: 1,
        progress_pct: 0.62,
        turn_steps: 5,
        turn_started_at: bootEpoch - 12,
        context_tokens: 61500,
        total_output_tokens: 8200,
        tasks_done: 2,
        updated_at: t,
      },
      {
        id: "demo-analytics",
        name: "Web Analytics",
        full_name: "Web Analytics",
        project: "MLStudio",
        tool: "cursor",
        source: "demo",
        zone: "working",
        activity: isArchive ? "reading" : (isHuddle ? "communicating" : "planning"),
        detail: isArchive ? "Checking past log" : (isHuddle ? "Huddling face-to-face" : "Updating plan (2/4)"),
        consulting_peer_id: null,
        answering_peer_id: isHuddle ? "demo-research" : null,
        role: "captain",
        color_index: 2,
        progress_pct: 0.54,
        turn_steps: 3,
        turn_started_at: bootEpoch - 8,
        context_tokens: 34800,
        total_output_tokens: 4100,
        tasks_done: 4,
        updated_at: t,
      },
      {
        id: "demo-ml",
        name: "ML Pipeline",
        full_name: "ML Pipeline",
        project: "MLStudio",
        tool: "local_ai",
        source: "demo",
        zone: "working",
        activity: isGpu ? "local_ai" : "coding",
        detail: isGpu ? "Running ComfyUI GPU" : "Reading specs",
        role: "captain",
        color_index: 3,
        progress_pct: isGpu ? (0.35 + 0.55 * ((elapsed % 12) / 12)) : 0.80,
        turn_steps: 7,
        turn_started_at: bootEpoch - 24,
        context_tokens: 72400,
        total_output_tokens: 9600,
        tasks_done: 5,
        updated_at: t,
      },
      {
        id: "demo-docs",
        name: "Docs & Notes",
        full_name: "Docs & Notes",
        project: "Docs",
        tool: "codex_cli",
        source: "demo",
        zone: docsWorking ? "working" : "ready",
        activity: docsWorking ? "coding" : "idle",
        detail: docsWorking ? "Reading specs" : "Ready at hub",
        role: "captain",
        color_index: 5,
        turn_steps: 2,
        turn_started_at: bootEpoch - 18,
        context_tokens: 21500,
        total_output_tokens: 3300,
        tasks_done: 6,
        updated_at: docsWorking ? t : state.docsDoneAt,
      },
      {
        id: "demo-sub-browser",
        name: "Browser",
        full_name: "Browser",
        project: "Research",
        tool: "antigravity",
        source: "demo",
        zone: "working",
        activity: "web",
        detail: "Checking studio",
        role: "browser",
        is_subagent: true,
        parent_id: "demo-research",
        color_index: 0,
        turn_steps: 2,
        turn_started_at: bootEpoch - 10,
        updated_at: t,
      },
      {
        id: "demo-sub-artist",
        name: "Artist",
        full_name: "Artist",
        project: "MLStudio",
        tool: "local_ai",
        source: "demo",
        zone: "working",
        activity: "local_ai",
        detail: "Running ComfyUI GPU",
        role: "artist",
        is_subagent: true,
        parent_id: "demo-ml",
        color_index: 3,
        turn_steps: 3,
        turn_started_at: bootEpoch - 15,
        updated_at: t,
      },
    ];

    for (const s of state.extraSubs) rawCrews.push(Object.assign({}, s, { updated_at: t }));
    for (const c of state.customCrews) rawCrews.push(Object.assign({}, c, { updated_at: t }));

    const isMin = state.privacy_mode === "minimal";
    const sanitizeList = (arr) => {
      const mappedProjs = mapPrivacyProjects(arr);
      let capSlot = 0;
      let subSlot = 0;
      return arr.map((c, idx) => {
        const customName = isMin ? "" : (state.renames[c.id] || "");
        const isSub = Boolean(c.is_subagent);
        const slotNum = isSub ? (++subSlot) : (++capSlot);
        const name = customName || applyPrivacyName(c.name, slotNum, isSub);
        const full_name = customName || (isMin ? name : (c.full_name || name));
        const project = mappedProjs[idx];
        const detail = isMin ? "" : c.detail;
        const tool = isMin ? "agent" : c.tool;
        const source = isMin ? "agent" : c.source;
        return Object.assign({}, c, { name, full_name, project, detail, tool, source });
      });
    };

    const crews = sanitizeList(rawCrews);
    const activeCrews = state.mode === "live" ? sanitizeList(state.customCrews) : crews;

    const activeCtxTok = activeCrews.reduce((s, c) => s + (Number(c.context_tokens) || 0), 0);
    const cumOutTok = activeCrews.reduce((s, c) => s + (Number(c.total_output_tokens) || 0), 0);

    return {
      ts: t,
      mode: state.mode,
      crews: activeCrews,
      pulses: state.pulses.slice(),
      stats: {
        mode: state.mode,
        source: state.mode === "demo" ? "demo" : "static_web_preview",
        privacy_mode: state.privacy_mode,
        language: state.language,
        avatar_theme: state.style.avatar_theme,
        outfit_mode: state.style.outfit_mode,
        wardrobe_seed: state.style.wardrobe_seed,
        theme: state.style.theme,
        total_crews: activeCrews.length,
        working_crews: activeCrews.filter((c) => c.zone === "working").length,
        ready_crews: activeCrews.filter((c) => c.zone === "ready").length,
      },
      telemetry: {
        idlecrews_app: {
          backend_ram_mb: 0.0,
          backend_cpu_pct: 0.0,
          adapter_poll_ms: 0.0,
        },
        observed_agents: {
          active_context_tokens: activeCtxTok,
          cum_output_tokens: cumOutTok,
        },
        log_file: "static-web-demo (browser only)",
      },
    };
  }

  function triggerDemoAction(action) {
    const t = nowSec();
    if (action === "reset") {
      simStart = t;
      state.extraSubs = [];
      state.pulses = [];
      state.boosts = {};
      state.frontDoneAt = 0;
      state.docsDoneAt = t - 75;
      state.wasDocsWorking = false;
    } else if (action === "huddle" || action === "peer_chat") {
      state.boosts.ask_archive = 0;
      state.boosts.huddle = t + 10;
      addPulse("demo-research", "demo-analytics", "ping", "Can we sync?", 3.2);
    } else if (action === "local_ai") {
      state.boosts.local_ai = t + 12;
      addPulse("demo-ml", "LOCAL_AI", "ping", "Running ComfyUI GPU", 4.0);
    } else if (action === "web" || action === "web_scout") {
      state.boosts.web = t + 10;
      addPulse("demo-frontend", "WEB", "ping", "Searching web", 4.0);
    } else if (action === "ask_archive" || action === "archive") {
      state.boosts.huddle = 0;
      state.boosts.ask_archive = t + 10;
      addPulse("demo-analytics", "ARCHIVE", "ask_archive", "Past Log", 4.2);
    } else if (action === "sub_report" || action === "subagent_done") {
      addPulse("demo-sub-artist", "demo-ml", "report", "Delivered!", 3.5);
    } else if (action === "spawn_subagent" || action === "spawn_sub") {
      const roles = [
        { role: "research", name: "Research", parent: "demo-frontend", act: "reading", col: 2 },
        { role: "clone", name: "Clone", parent: "demo-analytics", act: "coding", col: 4 },
        { role: "browser", name: "Browser", parent: "demo-ml", act: "web", col: 0 },
        { role: "artist", name: "Artist", parent: "demo-research", act: "local_ai", col: 3 },
      ];
      const pick = roles[state.subRoleIdx % roles.length];
      state.subRoleIdx += 1;
      const newId = `demo-extra-sub-${subSeq++}`;
      state.extraSubs = state.extraSubs.slice(-2);
      state.extraSubs.push({
        id: newId,
        name: pick.name,
        full_name: pick.name,
        project: "WebApp",
        tool: "antigravity",
        source: "demo",
        zone: "working",
        activity: pick.act,
        detail: "Subagent working",
        role: pick.role,
        is_subagent: true,
        parent_id: pick.parent,
        color_index: pick.col,
        turn_steps: 1,
        turn_started_at: t,
        expires_at: t + 14,
      });
      addPulse(pick.parent, newId, "spawn", `+${pick.name}`, 3.5);
    } else if (action === "done" || action === "complete") {
      state.boosts.done = t + 8;
      state.frontDoneAt = t;
      addPulse("demo-frontend", "HUB", "complete", "Task done!", 4.0);
    }
    broadcastSnapshot();
  }

  // Mock EventSource for /api/stream
  const activeStreams = new Set();
  function broadcastSnapshot() {
    const payload = JSON.stringify(buildSnapshot());
    for (const es of activeStreams) {
      if (typeof es.onmessage === "function") {
        try { es.onmessage({ data: payload }); } catch (_) {}
      }
    }
  }

  const NativeEventSource = window.EventSource;
  window.EventSource = function MockEventSource(url) {
    if (String(url).indexOf("/api/stream") === -1 && NativeEventSource) {
      return new NativeEventSource(url);
    }
    const inst = {
      url,
      readyState: 1,
      onopen: null,
      onmessage: null,
      onerror: null,
      close() {
        this.readyState = 2;
        activeStreams.delete(this);
      },
    };
    activeStreams.add(inst);
    setTimeout(() => {
      if (inst.readyState !== 1) return;
      if (typeof inst.onopen === "function") {
        try { inst.onopen({}); } catch (_) {}
      }
      broadcastSnapshot();
    }, 30);
    return inst;
  };

  setInterval(() => {
    if (activeStreams.size > 0 && !document.hidden) broadcastSnapshot();
  }, 1000);

  // Intercept /api/* fetch calls in static Web Demo mode
  const nativeFetch = window.fetch ? window.fetch.bind(window) : null;
  function jsonResp(obj, status) {
    return Promise.resolve(new Response(JSON.stringify(obj), {
      status: status || 200,
      headers: { "Content-Type": "application/json" },
    }));
  }

  window.fetch = function mockedFetch(input, init) {
    const url = typeof input === "string" ? input : (input && input.url) || "";
    if (!url.startsWith("/api/")) {
      return nativeFetch ? nativeFetch(input, init) : jsonResp({ ok: false }, 404);
    }
    const method = ((init && init.method) || "GET").toUpperCase();
    let body = {};
    if (init && typeof init.body === "string" && init.body.trim()) {
      try { body = JSON.parse(init.body); } catch (_) {}
    }

    if (url.startsWith("/api/state")) {
      return jsonResp(buildSnapshot());
    }
    if (url.startsWith("/api/style")) {
      if (method === "POST") {
        if (body.avatar_theme) state.style.avatar_theme = String(body.avatar_theme);
        if (body.outfit_mode) state.style.outfit_mode = String(body.outfit_mode);
        if (body.theme) state.style.theme = String(body.theme);
        if (body.shuffle) state.style.wardrobe_seed = (state.style.wardrobe_seed + 1) % 9999;
        broadcastSnapshot();
      }
      return jsonResp(Object.assign({ ok: true }, state.style));
    }
    if (url.startsWith("/api/language")) {
      if (method === "POST" && body.language) {
        state.language = String(body.language);
        userPickedLang = true;
        broadcastSnapshot();
        updateDownloadBannerCopy();
        if (typeof requestAnimationFrame === "function") {
          requestAnimationFrame(() => updateDownloadBannerCopy());
        }
        setTimeout(updateDownloadBannerCopy, 90);
      }
      return jsonResp({ ok: true, language: state.language });
    }
    if (url.startsWith("/api/privacy")) {
      if (method === "POST" && body.mode) {
        state.privacy_mode = String(body.mode);
        broadcastSnapshot();
      }
      return jsonResp({ ok: true, privacy_mode: state.privacy_mode });
    }
    if (url.startsWith("/api/mode")) {
      if (method === "POST" && (body.mode === "demo" || body.mode === "live")) {
        state.mode = body.mode;
        if (state.mode === "demo") simStart = nowSec();
        broadcastSnapshot();
      }
      return jsonResp({ ok: true, mode: state.mode });
    }
    if (url.startsWith("/api/demo")) {
      if (method === "POST" && body.action) triggerDemoAction(String(body.action));
      return jsonResp({ ok: true });
    }
    if (url.startsWith("/api/rename")) {
      if (method === "POST" && body.session_id) {
        const rawVal = body.alias !== undefined ? body.alias : body.name;
        const nextName = String(rawVal || "").trim();
        if (nextName) state.renames[body.session_id] = safeTrim32(nextName);
        else delete state.renames[body.session_id];
        broadcastSnapshot();
      }
      return jsonResp({ ok: true });
    }
    if (url.startsWith("/api/event")) {
      if (method === "POST") {
        const t = nowSec();
        const cid = String(body.id || body.session_id || `test-${subSeq++}`);
        state.customCrews = state.customCrews.filter((c) => c.id !== cid);
        state.customCrews.push({
          id: cid,
          name: String(body.name || "Test Crew"),
          project: String(body.project || "Quick Test"),
          tool: "webhook",
          source: "webhook",
          zone: String(body.zone || "working"),
          activity: String(body.activity || "coding"),
          detail: String(body.detail || "Editing stage.js"),
          role: "captain",
          color_index: 2,
          progress_pct: typeof body.progress_pct === "number" ? body.progress_pct : 0.42,
          expires_at: t + Number(body.ttl || 45),
        });
        broadcastSnapshot();
      }
      return jsonResp({ ok: true });
    }
    if (url.startsWith("/api/detected-tools")) {
      return jsonResp({
        ok: true,
        cursor: false,
        platform: "web",
        frozen: false,
        tools: [
          { label: "Web Demo (Browser Only)", active: true },
          { label: "Antigravity / Claude Code / Codex", active: false },
          { label: "Grok Build (Cursor) / ComfyUI / SD Forge / Ollama / LM Studio", active: false },
        ],
      });
    }
    if (url.startsWith("/api/hooks/")) {
      return jsonResp({ ok: false, installed: false, error: "Desktop app required" }, 400);
    }
    if (url.startsWith("/api/overlay/clipboard")) {
      return jsonResp({ ok: false, available: false }, 400);
    }
    if (url.startsWith("/api/overlay/settings") && method === "POST") {
      return jsonResp({ ok: false, available: false, error: "overlay inactive" }, 400);
    }
    if (url.startsWith("/api/overlay/")) {
      return jsonResp({ ok: true, available: false });
    }
    return jsonResp({ ok: true });
  };

  const CTA_COPY = {
    en: { tag: "Live Web Demo · 0 AI Tokens", dl: "⬇ Download Free" },
    th: { tag: "ทดลองเล่นบนเว็บ · 0 โทเคน", dl: "⬇ โหลดฟรี (Win/Mac/Linux)" },
    ja: { tag: "Webデモ · AIトークン0", dl: "⬇ 無料ダウンロード" },
    zh: { tag: "在线互动演示 · 0 Token", dl: "⬇ 免费下载" },
    ko: { tag: "웹 라이브 데모 · 토큰 0", dl: "⬇ 무료 다운로드" },
  };

  function resolveCtaLang() {
    const qLang = userPickedLang ? "" : (new URLSearchParams(location.search).get("lang") || "").toLowerCase();
    const raw = (state.language && state.language !== "auto" ? state.language : (qLang || navigator.language || "en")).toLowerCase();
    if (raw.startsWith("th")) return "th";
    if (raw.startsWith("ja")) return "ja";
    if (raw.startsWith("zh")) return "zh";
    if (raw.startsWith("ko")) return "ko";
    return "en";
  }

  function updateDownloadBannerCopy() {
    const wrap = document.getElementById("icStaticDemoCta");
    if (!wrap) return;
    const c = CTA_COPY[resolveCtaLang()] || CTA_COPY.en;
    const tagEl = wrap.querySelector("[data-cta-tag]");
    const dlEl = wrap.querySelector("[data-cta-dl]");
    if (tagEl) tagEl.textContent = c.tag;
    if (dlEl) dlEl.textContent = c.dl;
    const tb = document.querySelector(".topbar");
    const tp = document.getElementById("telemetryPill");
    let topPx = tb ? Math.max(52, Math.round(tb.getBoundingClientRect().bottom) + 8) : 52;
    if (window.innerWidth < 860 && tp) {
      const pr = tp.getBoundingClientRect();
      if (pr.height > 0 && pr.bottom > topPx) {
        topPx = Math.round(pr.bottom) + 8;
      }
    }
    wrap.style.top = `${topPx}px`;
  }

  // Inject sleek non-intrusive Download CTA pill tucked below topbar/telemetryPill (never overlaps!)
  function mountDownloadBanner() {
    const q = new URLSearchParams(location.search);
    if (q.get("obs") === "1" || q.get("clean") === "1") return;
    if (document.getElementById("icStaticDemoCta")) return;
    const wrap = document.createElement("div");
    wrap.id = "icStaticDemoCta";
    wrap.style.cssText = [
      "position:fixed",
      "left:14px",
      "top:54px",
      "z-index:13",
      "display:flex",
      "align-items:center",
      "flex-wrap:wrap",
      "gap:8px",
      "max-width:calc(100vw - 28px)",
      "padding:6px 11px",
      "border-radius:999px",
      "background:rgba(12,18,32,0.86)",
      "border:1px solid rgba(56,189,248,0.42)",
      "box-shadow:0 6px 20px rgba(0,0,0,0.32)",
      "backdrop-filter:blur(10px)",
      "font:600 11.5px/1.2 'Segoe UI','Leelawadee UI','Noto Sans Thai',sans-serif",
      "color:#e2e8f0",
    ].join(";");
    wrap.innerHTML =
      `<span style="color:#38bdf8">●</span>` +
      `<span data-cta-tag></span>` +
      `<a data-cta-dl href="${RELEASES_URL}" target="_blank" rel="noopener noreferrer" style="padding:3px 9px;border-radius:999px;background:linear-gradient(135deg,#0284c7,#2563eb);color:#fff;text-decoration:none;font-weight:700"></a>` +
      `<a href="${REPO_URL}" target="_blank" rel="noopener noreferrer" style="color:#94a3b8;text-decoration:none;font-weight:600">GitHub</a>`;
    document.body.appendChild(wrap);
    updateDownloadBannerCopy();
    window.addEventListener("resize", updateDownloadBannerCopy);
    if (typeof ResizeObserver !== "undefined") {
      try {
        const ro = new ResizeObserver(() => updateDownloadBannerCopy());
        const tb = document.querySelector(".topbar");
        const tp = document.getElementById("telemetryPill");
        if (tb) ro.observe(tb);
        if (tp) ro.observe(tp);
      } catch (_) {}
    }
    setTimeout(updateDownloadBannerCopy, 250);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mountDownloadBanner);
  } else {
    mountDownloadBanner();
  }
})();
