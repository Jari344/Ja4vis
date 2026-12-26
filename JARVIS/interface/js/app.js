/* JARVIS AI — Frontend Command Center Controller */
(() => {
  "use strict";

  const state = {
    conversationId: "default",
    settings: null,
    secrets: {},
    voices: [],
    systemInfo: null,
    lastReply: "",
    currentPath: "",
    parentPath: "",
    ws: null,
    stopped: false,
    browserBattery: null,
  };

  const $ = (id) => document.getElementById(id);

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function renderMarkdownSafe(text) {
    let s = escapeHtml(text || "");
    // Code blocks
    s = s.replace(/```(\w*)\n?([\s\S]*?)```/g, (_, _lang, code) => `<pre><code>${code.trim()}</code></pre>`);
    // Inline code
    s = s.replace(/`([^`\n]+)`/g, "<code>$1</code>");
    // Bold / italic
    s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/\*([^*\n]+)\*/g, "<em>$1</em>");
    // Safe http/https links only
    s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    // Line breaks outside <pre>
    return s.split(/(<pre>[\s\S]*?<\/pre>)/g).map((part) => (part.startsWith("<pre>") ? part : part.replace(/\n/g, "<br>"))).join("");
  }

  function toast(message, kind = "info") {
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = message;
    $("toasts").appendChild(el);
    setTimeout(() => el.remove(), 4200);
  }

  async function api(url, opts = {}) {
    const headers = Object.assign({ "Content-Type": "application/json" }, opts.headers || {});
    const res = await fetch(url, Object.assign({}, opts, { headers }));
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || data.error || `HTTP ${res.status}`);
    }
    return data;
  }

  // --- Core Visualizer & Voice ---
  const visualizer = new window.JarvisCoreVisualizer($("coreCanvas"));
  visualizer.start();
  window.addEventListener("resize", () => visualizer.resize());

  function setCoreState(st) {
    const effective = state.stopped ? "stopped" : st;
    visualizer.setState(effective);
    const badge = $("coreStateBadge");
    badge.textContent = effective === "stopped" ? "HALTED" : effective.toUpperCase();
    badge.className = `core-state ${effective}`;
  }

  const voice = new window.JarvisVoiceEngine({
    getConfig: () => (state.settings && state.settings.voice) || {
      enabled: true, mic_allowed: true, language: "en-IN", wake_word: "hey jarvis",
      wake_word_enabled: true, interrupt_on_speech: true, speech_rate: 1.0,
    },
    onState: (s) => {
      setCoreState(s);
      const micBtn = $("micToggleBtn");
      micBtn.classList.toggle("active", voice.isListening);
      $("micLabel").textContent = voice.isListening ? "LISTENING — TAP TO STOP" : "ACTIVATE MIC";
      $("contToggleBtn").textContent = `Wake Loop: ${voice.shouldAutoRestart ? "ON" : "OFF"}`;
    },
    onAudioLevel: (lvl) => visualizer.setAudioLevel(lvl),
    onTranscript: (text, isErr) => {
      $("transcriptLabel").textContent = isErr ? "Voice Notice" : "What JARVIS hears";
      $("transcriptText").textContent = text;
    },
    onCommand: (text, src) => sendChat(text, src),
  });

  // --- Navigation Tabs ---
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.tab;
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b === btn));
      document.querySelectorAll(".view-pane").forEach((p) => p.classList.toggle("active", p.id === `view-${target}`));
      if (target === "personal") refreshPersonal();
      if (target === "files") { loadFiles(state.currentPath); loadApps(); loadWorkflows(); loadAllowlist(); }
      if (target === "dev") { loadGit("status"); }
      if (target === "memory") loadMemories();
      if (target === "security") { loadApprovals(); loadAudit(); renderCapabilities(); }
      if (target === "settings") loadSettings();
    });
  });

  // --- Clock ---
  setInterval(() => {
    $("chipClock").textContent = new Date().toLocaleTimeString();
  }, 1000);

  // --- Browser Battery API fallback ---
  if (navigator.getBattery) {
    navigator.getBattery().then((bat) => {
      const sync = () => {
        state.browserBattery = { pct: Math.round(bat.level * 100), charging: bat.charging };
        updateBatteryDisplay();
      };
      bat.addEventListener("levelchange", sync);
      bat.addEventListener("chargingchange", sync);
      sync();
    }).catch(() => {});
  }

  function updateBatteryDisplay() {
    const backendBat = state.systemInfo && state.systemInfo.battery;
    if (backendBat && backendBat.available && backendBat.percentage != null) {
      const txt = `${backendBat.percentage}%`;
      $("chipBattery").textContent = `BAT: ${txt}`;
      $("batDetail").textContent = `${txt} (${backendBat.status})`;
      $("batBar").style.width = `${backendBat.percentage}%`;
    } else if (state.browserBattery) {
      const b = state.browserBattery;
      const ch = b.charging ? "CHG" : "DIS";
      $("chipBattery").textContent = `BAT: ${b.pct}%`;
      $("batDetail").textContent = `${b.pct}% (${ch} · Browser)`;
      $("batBar").style.width = `${b.pct}%`;
    } else {
      $("chipBattery").textContent = "BAT: N/A";
      $("batDetail").textContent = "Install Termux:API";
      $("batBar").style.width = "0%";
    }
  }

  async function refreshTelemetry() {
    try {
      const info = await api("/api/system");
      state.systemInfo = info;
      $("chipDevice").textContent = info.is_android ? `ANDROID ${info.android_version || ""}`.trim() : info.os.toUpperCase();
      const mem = info.memory || {};
      if (mem.available) {
        $("chipRam").textContent = `RAM: ${mem.percent}%`;
        $("ramDetail").textContent = `${mem.used_gb}/${mem.total_gb} GB`;
        $("ramBar").style.width = `${mem.percent}%`;
      }
      const disk = info.disk || {};
      $("diskDetail").textContent = `${disk.free_gb} GB free`;
      $("diskBar").style.width = `${disk.percent || 0}%`;
      $("chipNet").textContent = info.network && info.network.online ? "NET: ONLINE" : "NET: OFFLINE";
      $("chipNet").className = `chip ${info.network && info.network.online ? "" : "warn"}`;
      $("sysExtraLine").textContent = `Uptime: ${info.uptime} · Python ${info.python_version}`;
      updateBatteryDisplay();
      renderCapabilities();
    } catch (_) {}

    try {
      const h = await api("/api/health");
      state.stopped = h.stop_state && h.stop_state.stopped;
      $("chipProvider").textContent = `AI: ${String(h.provider || "offline").toUpperCase()}`;
      $("statusText").textContent = state.stopped ? "HALTED" : "ONLINE";
      $("chipStatus").className = `chip ${state.stopped ? "danger" : ""}`;
      $("stopBanner").classList.toggle("hidden", !state.stopped);
      $("estopBtn").textContent = state.stopped ? "RESUME" : "STOP";
      $("estopBtn").classList.toggle("stopped", state.stopped);
      if (state.stopped) setCoreState("stopped");
    } catch (_) {}
  }

  // --- Emergency Stop ---
  $("estopBtn").addEventListener("click", async () => {
    if (state.stopped) {
      await resumeSystems();
      return;
    }
    voice.stopListening();
    voice.stopSpeaking();
    const res = await api("/api/emergency-stop", { method: "POST", body: JSON.stringify({ reason: "HUD Stop button" }) });
    state.stopped = true;
    setCoreState("stopped");
    toast(`Emergency Stop triggered. Cancelled ${res.cancelled_approvals} pending approvals.`, "error");
    refreshTelemetry();
    loadApprovals();
  });

  async function resumeSystems() {
    await api("/api/emergency-resume", { method: "POST" });
    state.stopped = false;
    setCoreState("idle");
    toast("All systems resumed.", "ok");
    refreshTelemetry();
  }
  $("resumeBtn").addEventListener("click", resumeSystems);

  // --- Voice Buttons ---
  $("micToggleBtn").addEventListener("click", () => {
    if (voice.isListening) voice.stopListening();
    else voice.startListening(false);
  });
  $("contToggleBtn").addEventListener("click", () => {
    if (voice.shouldAutoRestart) voice.stopListening();
    else voice.startListening(true);
  });
  $("stopSpeakBtn").addEventListener("click", () => {
    voice.stopSpeaking();
    toast("Speech interrupted.", "info");
  });

  // --- Conversations & Chat ---
  async function loadConversations() {
    const data = await api("/api/conversations");
    const sel = $("convoSelect");
    sel.innerHTML = "";
    data.conversations.forEach((c) => {
      const opt = document.createElement("option");
      opt.value = c.id;
      opt.textContent = `${c.title} (${c.message_count})`;
      if (c.id === state.conversationId) opt.selected = true;
      sel.appendChild(opt);
    });
  }

  $("convoSelect").addEventListener("change", (e) => {
    state.conversationId = e.target.value;
    loadMessages();
  });

  $("newChatBtn").addEventListener("click", async () => {
    const title = `Session ${new Date().toLocaleTimeString()}`;
    const c = await api("/api/conversations", { method: "POST", body: JSON.stringify({ title }) });
    state.conversationId = c.id;
    await loadConversations();
    await loadMessages();
  });

  $("clearChatBtn").addEventListener("click", async () => {
    if (!confirm("Clear all messages in this channel?")) return;
    await api(`/api/conversations/${state.conversationId}/messages`, { method: "DELETE" });
    loadMessages();
    loadConversations();
  });

  function appendMessageEl(msg) {
    const wrap = document.createElement("div");
    wrap.className = `msg ${msg.role}`;
    const meta = document.createElement("div");
    meta.className = "msg-meta";
    meta.textContent = `${msg.role === "user" ? "YOU" : "JARVIS"} · ${msg.provider || ""} · ${msg.language || "en"}`;
    const body = document.createElement("div");
    body.className = "msg-body";
    body.innerHTML = renderMarkdownSafe(msg.content);
    wrap.appendChild(meta);
    wrap.appendChild(body);

    const actions = (msg.metadata && msg.metadata.actions) || msg.actions || [];
    if (actions.length) {
      const row = document.createElement("div");
      row.className = "msg-actions";
      actions.forEach((a) => {
        const pill = document.createElement("span");
        pill.className = "tool-pill";
        pill.textContent = `⚡ ${a.tool}`;
        row.appendChild(pill);
      });
      wrap.appendChild(row);
    }
    $("chatMessages").appendChild(wrap);
    $("chatMessages").scrollTop = $("chatMessages").scrollHeight;
  }

  async function loadMessages() {
    const data = await api(`/api/conversations/${state.conversationId}/messages`);
    const box = $("chatMessages");
    box.innerHTML = "";
    if (!data.messages.length) {
      appendMessageEl({
        role: "assistant",
        provider: "system",
        language: "en",
        content: "JARVIS Command Center initialized. Speak or type any command — English or Hindi. Try **\"Daily briefing\"** or **\"System info\"**.",
      });
      return;
    }
    data.messages.forEach(appendMessageEl);
  }

  async function sendChat(text, source = "text") {
    const cleaned = (text || "").trim();
    if (!cleaned) return;
    if (state.stopped) {
      toast("Emergency Stop is active. Click Resume first.", "error");
      return;
    }
    appendMessageEl({ role: "user", provider: source, language: "", content: cleaned });
    $("chatInput").value = "";
    setCoreState("thinking");
    try {
      const speak = $("autoSpeakCheck").checked;
      const res = await api("/api/chat", {
        method: "POST",
        body: JSON.stringify({
          message: cleaned,
          conversation_id: state.conversationId,
          source,
          speak,
        }),
      });
      state.lastReply = res.reply;
      appendMessageEl({
        role: "assistant",
        provider: res.provider,
        language: res.language,
        content: res.reply,
        actions: res.actions,
      });
      $("transcriptLabel").textContent = "JARVIS says";
      $("transcriptText").textContent = res.reply.replace(/[#*`]/g, "").slice(0, 180);
      if (speak && res.tts) {
        await voice.playTTSResult(res.tts);
      } else {
        setCoreState(voice.isListening ? "listening" : "idle");
      }
      loadApprovals();
      loadConversations();
    } catch (err) {
      setCoreState("idle");
      toast(`Error: ${err.message}`, "error");
      appendMessageEl({ role: "assistant", provider: "error", content: `Error: ${err.message}` });
    }
  }

  $("chatForm").addEventListener("submit", (e) => {
    e.preventDefault();
    sendChat($("chatInput").value, "text");
  });

  document.querySelectorAll(".quick-cmd").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelector('.tab-btn[data-tab="hud"]').click();
      sendChat(btn.dataset.cmd, "quick");
    });
  });

  $("quickBriefBtn").addEventListener("click", () => {
    document.querySelector('.tab-btn[data-tab="hud"]').click();
    sendChat("Daily briefing", "quick");
  });

  // --- Approvals & Security ---
  async function loadApprovals() {
    const data = await api("/api/approvals?status=pending");
    const list = data.approvals || [];
    const badge = $("approvalBadge");
    badge.textContent = String(list.length);
    badge.classList.toggle("hidden", list.length === 0);

    const renderInto = (container) => {
      container.innerHTML = "";
      if (!list.length && container.id === "approvalsList") {
        container.innerHTML = '<div class="muted">No pending permission requests.</div>';
        return;
      }
      list.forEach((a) => {
        const card = document.createElement("div");
        card.className = `approval-card ${a.risk === "high" ? "high" : ""}`;
        card.innerHTML = `
          <div style="flex:1;min-width:190px;">
            <div class="row" style="margin-bottom:3px;">
              <span class="risk-tag risk-${escapeHtml(a.risk)}">${escapeHtml(a.risk)}</span>
              <strong class="mono">${escapeHtml(a.action)}</strong>
            </div>
            <div>${escapeHtml(a.description)}</div>
          </div>
          <div class="row">
            <button class="btn ok sm" data-approve="${escapeHtml(a.id)}">Approve</button>
            <button class="btn danger sm" data-deny="${escapeHtml(a.id)}">Deny</button>
          </div>
        `;
        card.querySelector("[data-approve]").addEventListener("click", () => decideApproval(a.id, true));
        card.querySelector("[data-deny]").addEventListener("click", () => decideApproval(a.id, false));
        container.appendChild(card);
      });
    };

    renderInto($("inlineApprovals"));
    renderInto($("approvalsList"));
  }

  async function decideApproval(id, approved) {
    try {
      const res = await api(`/api/approvals/${id}/decision`, {
        method: "POST",
        body: JSON.stringify({ approved }),
      });
      toast(
        approved ? `Action ${res.status}: ${res.action}` : `Denied: ${res.action}`,
        approved && res.status === "executed" ? "ok" : "warn"
      );
      if (res.result && res.result.output) $("cmdOutput").textContent = res.result.output;
      if (res.result && res.result.text) $("deviceActionOut").textContent = `Clipboard: ${res.result.text.slice(0, 120)}`;
      loadApprovals();
      loadAudit();
      loadFiles(state.currentPath);
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function loadAudit() {
    const cat = $("auditCatFilter").value;
    const data = await api(`/api/audit-logs?limit=80${cat ? `&category=${encodeURIComponent(cat)}` : ""}`);
    const body = $("auditTableBody");
    body.innerHTML = "";
    data.logs.forEach((l) => {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td class="mono muted">${escapeHtml((l.timestamp || "").slice(11, 19))}</td>
        <td>${escapeHtml(l.category)}</td>
        <td class="mono">${escapeHtml(l.action)}</td>
        <td>${escapeHtml(l.status)}</td>
        <td><span class="risk-tag risk-${escapeHtml(l.risk)}">${escapeHtml(l.risk)}</span></td>
        <td class="mono muted">${escapeHtml(JSON.stringify(l.details).slice(0, 110))}</td>
      `;
      body.appendChild(tr);
    });
  }
  $("filterAuditBtn").addEventListener("click", loadAudit);
  $("refreshSecBtn").addEventListener("click", () => { loadApprovals(); loadAudit(); renderCapabilities(); });

  function renderCapabilities() {
    const caps = (state.systemInfo && state.systemInfo.capabilities) || {};
    const body = $("capsTableBody");
    body.innerHTML = "";
    Object.entries(caps).forEach(([k, v]) => {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td class="mono">${escapeHtml(k)}</td>
        <td><span class="risk-tag ${v.available ? "risk-low" : "risk-medium"}">${v.available ? "OK" : "LIMITED"}</span></td>
        <td class="mono">${escapeHtml(v.provider)}</td>
        <td class="muted">${escapeHtml(v.note)}${v.alternative ? `<br><em>Alt: ${escapeHtml(v.alternative)}</em>` : ""}</td>
      `;
      body.appendChild(tr);
    });
  }

  // --- Personal Assistant ---
  async function refreshPersonal() {
    loadReminders();
    loadTodos();
    loadNotes();
    loadEvents();
  }

  $("refreshBriefBtn").addEventListener("click", async () => {
    $("briefingOutput").textContent = "Generating live briefing...";
    const b = await api("/api/personal/briefing");
    $("briefingOutput").innerHTML = renderMarkdownSafe(b.summary_text);
  });

  $("weatherBtn").addEventListener("click", async () => {
    const city = $("weatherCityInput").value.trim();
    const w = await api(`/api/personal/weather?city=${encodeURIComponent(city)}`);
    if (w.error) {
      $("weatherOutput").textContent = w.error;
      return;
    }
    $("weatherOutput").innerHTML = `<strong>${escapeHtml(w.location)}</strong>: ${escapeHtml(w.temperature_c)}°C, ${escapeHtml(w.condition)} · Humidity ${escapeHtml(w.humidity)}% · Wind ${escapeHtml(w.wind_kmh)} km/h <span class="muted">(${escapeHtml(w.source)})</span>`;
  });

  $("searchBtn").addEventListener("click", async () => {
    const q = $("searchQueryInput").value.trim();
    if (!q) return;
    $("searchResults").innerHTML = '<div class="muted">Searching...</div>';
    const data = await api(`/api/personal/search?q=${encodeURIComponent(q)}`);
    const box = $("searchResults");
    box.innerHTML = "";
    if (data.error) { box.textContent = data.error; return; }
    if (!data.results.length) { box.innerHTML = '<div class="muted">No results.</div>'; return; }
    data.results.slice(0, 5).forEach((r) => {
      const div = document.createElement("div");
      div.className = "list-item";
      div.innerHTML = `<div><a href="${escapeHtml(r.url)}" target="_blank" rel="noopener noreferrer" style="color:var(--accent);font-weight:600;">${escapeHtml(r.title)}</a><div class="muted">${escapeHtml(r.snippet)}</div></div>`;
      box.appendChild(div);
    });
  });

  async function loadReminders() {
    const data = await api("/api/personal/reminders");
    const box = $("remindersList");
    box.innerHTML = "";
    if (!data.reminders.length) { box.innerHTML = '<div class="muted">No reminders scheduled.</div>'; return; }
    data.reminders.forEach((r) => {
      const el = document.createElement("div");
      el.className = `list-item ${r.status === "done" ? "done" : ""}`;
      el.innerHTML = `<div><strong>${escapeHtml(r.title)}</strong><div class="muted mono">${escapeHtml(r.due_at)} · ${escapeHtml(r.recurrence)} · ${escapeHtml(r.status)}</div></div>
        <div class="row"><button class="btn ok sm">Done</button><button class="btn danger sm">Del</button></div>`;
      el.querySelector(".ok").addEventListener("click", async () => {
        await api(`/api/personal/reminders/${r.id}/status`, { method: "POST", body: JSON.stringify({ status: "done" }) });
        loadReminders();
      });
      el.querySelector(".danger").addEventListener("click", async () => {
        if (!confirm(`Delete reminder "${r.title}"?`)) return;
        await api(`/api/personal/reminders/${r.id}`, { method: "DELETE" });
        loadReminders();
      });
      box.appendChild(el);
    });
  }
  $("addRemBtn").addEventListener("click", async () => {
    try {
      await api("/api/personal/reminders", {
        method: "POST",
        body: JSON.stringify({
          title: $("remTitle").value,
          due_at: $("remDue").value ? new Date($("remDue").value).toISOString() : "",
          recurrence: $("remRec").value,
        }),
      });
      $("remTitle").value = "";
      loadReminders();
      toast("Reminder created.", "ok");
    } catch (e) { toast(e.message, "error"); }
  });

  async function loadTodos() {
    const data = await api("/api/personal/todos");
    const box = $("todosList");
    box.innerHTML = "";
    if (!data.todos.length) { box.innerHTML = '<div class="muted">No tasks yet.</div>'; return; }
    data.todos.forEach((t) => {
      const el = document.createElement("div");
      el.className = `list-item ${t.completed ? "done" : ""}`;
      el.innerHTML = `<label class="row" style="cursor:pointer;"><input type="checkbox" ${t.completed ? "checked" : ""} style="width:auto;" /> <span><strong>${escapeHtml(t.title)}</strong> <span class="muted">(${escapeHtml(t.priority)})</span></span></label>
        <button class="btn danger sm">Del</button>`;
      el.querySelector("input").addEventListener("change", async (e) => {
        await api(`/api/personal/todos/${t.id}/toggle`, { method: "POST", body: JSON.stringify({ completed: e.target.checked }) });
        loadTodos();
      });
      el.querySelector(".danger").addEventListener("click", async () => {
        await api(`/api/personal/todos/${t.id}`, { method: "DELETE" });
        loadTodos();
      });
      box.appendChild(el);
    });
  }
  $("addTodoBtn").addEventListener("click", async () => {
    try {
      await api("/api/personal/todos", { method: "POST", body: JSON.stringify({ title: $("todoTitle").value, priority: $("todoPriority").value }) });
      $("todoTitle").value = "";
      loadTodos();
    } catch (e) { toast(e.message, "error"); }
  });

  async function loadNotes() {
    const q = $("noteSearch").value.trim();
    const data = await api(`/api/personal/notes?q=${encodeURIComponent(q)}`);
    const box = $("notesList");
    box.innerHTML = "";
    if (!data.notes.length) { box.innerHTML = '<div class="muted">No notes saved.</div>'; return; }
    data.notes.forEach((n) => {
      const el = document.createElement("div");
      el.className = "list-item";
      el.innerHTML = `<div><strong>${escapeHtml(n.title)}</strong><div class="muted">${escapeHtml(n.content)}</div></div>
        <button class="btn danger sm">Del</button>`;
      el.querySelector(".danger").addEventListener("click", async () => {
        if (!confirm(`Delete note "${n.title}"?`)) return;
        await api(`/api/personal/notes/${n.id}`, { method: "DELETE" });
        loadNotes();
      });
      box.appendChild(el);
    });
  }
  $("noteSearch").addEventListener("input", loadNotes);
  $("addNoteBtn").addEventListener("click", async () => {
    try {
      await api("/api/personal/notes", { method: "POST", body: JSON.stringify({ title: $("noteTitle").value, content: $("noteContent").value }) });
      $("noteTitle").value = ""; $("noteContent").value = "";
      loadNotes();
      toast("Note saved.", "ok");
    } catch (e) { toast(e.message, "error"); }
  });

  async function loadEvents() {
    const data = await api("/api/personal/events");
    const box = $("eventsList");
    box.innerHTML = "";
    if (!data.events.length) { box.innerHTML = '<div class="muted">No calendar events.</div>'; return; }
    data.events.forEach((ev) => {
      const el = document.createElement("div");
      el.className = "list-item";
      el.innerHTML = `<div><strong>${escapeHtml(ev.title)}</strong><div class="muted mono">${escapeHtml(ev.start_at)} ${escapeHtml(ev.location || "")}</div></div>
        <div class="row"><a class="btn sm ghost" target="_blank" rel="noopener" href="${escapeHtml(ev.google_calendar_url)}" style="text-decoration:none;">GCal</a><button class="btn danger sm">Del</button></div>`;
      el.querySelector(".danger").addEventListener("click", async () => {
        await api(`/api/personal/events/${ev.id}`, { method: "DELETE" });
        loadEvents();
      });
      box.appendChild(el);
    });
  }
  $("addEvBtn").addEventListener("click", async () => {
    try {
      await api("/api/personal/events", { method: "POST", body: JSON.stringify({ title: $("evTitle").value, start_at: $("evStart").value, location: $("evLoc").value }) });
      $("evTitle").value = "";
      loadEvents();
    } catch (e) { toast(e.message, "error"); }
  });
  $("importIcsBtn").addEventListener("click", async () => {
    const res = await api("/api/personal/calendar/import", { method: "POST", body: JSON.stringify({ ics_text: $("icsInput").value }) });
    toast(`Imported ${res.imported} events.`, "ok");
    $("icsInput").value = "";
    loadEvents();
  });

  // --- Files & Automation ---
  async function loadFiles(path = "") {
    try {
      const data = await api(`/api/files/list?path=${encodeURIComponent(path)}`);
      if (data.error) { toast(data.error, "error"); return; }
      state.currentPath = data.path;
      state.parentPath = data.parent || "";
      $("filePathInput").value = data.path;
      const box = $("filesList");
      box.innerHTML = "";
      if (!data.entries.length) { box.innerHTML = '<div class="muted">Folder is empty.</div>'; return; }
      data.entries.forEach((f) => {
        const el = document.createElement("div");
        el.className = "list-item";
        el.innerHTML = `<div style="min-width:0;word-break:break-all;"><strong>${f.is_dir ? "📁" : "📄"} ${escapeHtml(f.name)}</strong><div class="muted mono">${f.is_dir ? "DIR" : `${f.size} B`}</div></div>
          <div class="row">
            ${f.is_dir ? '<button class="btn sm open-btn">Open</button>' : '<button class="btn sm read-btn">Read</button><button class="btn sm ghost sum-btn">Summary</button>'}
            <button class="btn danger sm del-btn">Del</button>
          </div>`;
        if (f.is_dir) {
          el.querySelector(".open-btn").addEventListener("click", () => loadFiles(f.path));
        } else {
          el.querySelector(".read-btn").addEventListener("click", async () => {
            const d = await api(`/api/files/read?path=${encodeURIComponent(f.path)}`);
            $("filePreview").classList.remove("hidden");
            $("filePreview").textContent = d.error || d.content;
          });
          el.querySelector(".sum-btn").addEventListener("click", async () => {
            const d = await api("/api/files/summarize", { method: "POST", body: JSON.stringify({ path: f.path }) });
            $("filePreview").classList.remove("hidden");
            $("filePreview").textContent = d.error || d.summary.replace(/\*\*/g, "");
          });
        }
        el.querySelector(".del-btn").addEventListener("click", async () => {
          const res = await api("/api/files/delete", { method: "POST", body: JSON.stringify({ path: f.path }) });
          if (res.approval_required) { toast("Delete queued for approval in Security banner.", "warn"); loadApprovals(); }
          else { toast("Deleted.", "ok"); loadFiles(state.currentPath); }
        });
        box.appendChild(el);
      });
    } catch (e) { toast(e.message, "error"); }
  }
  $("fileGoBtn").addEventListener("click", () => loadFiles($("filePathInput").value.trim()));
  $("fileUpBtn").addEventListener("click", () => { if (state.parentPath) loadFiles(state.parentPath); });
  $("createFileBtn").addEventListener("click", async () => {
    const name = $("newFileName").value.trim();
    if (!name) return toast("Enter filename.", "warn");
    const target = state.currentPath ? `${state.currentPath}/${name}` : name;
    const res = await api("/api/files/write", { method: "POST", body: JSON.stringify({ path: target, content: "" }) });
    if (res.approval_required) { toast("Overwrite requires approval.", "warn"); loadApprovals(); }
    else { $("newFileName").value = ""; loadFiles(state.currentPath); toast("File created.", "ok"); }
  });
  $("newFolderBtn").addEventListener("click", async () => {
    const name = $("newFileName").value.trim();
    if (!name) return toast("Enter folder name.", "warn");
    const target = state.currentPath ? `${state.currentPath}/${name}` : name;
    await api("/api/files/mkdir", { method: "POST", body: JSON.stringify({ path: target }) });
    $("newFileName").value = "";
    loadFiles(state.currentPath);
  });
  $("organizeBtn").addEventListener("click", async () => {
    const res = await api("/api/files/organize", { method: "POST", body: JSON.stringify({ path: state.currentPath }) });
    if (res.approval_required) { toast(`Approve moving ${res.moves.length} files in Security tab.`, "warn"); loadApprovals(); }
    else toast(res.message || "Already organized.", "info");
  });

  async function loadApps() {
    const data = await api("/api/automation/apps");
    const grid = $("appsGrid");
    grid.innerHTML = "";
    data.apps.forEach((app) => {
      const b = document.createElement("button");
      b.className = "btn sm ghost";
      b.textContent = app.label;
      b.addEventListener("click", async () => {
        const res = await api("/api/automation/launch-app", { method: "POST", body: JSON.stringify({ app_id: app.id }) });
        if (res.error) toast(res.error, "warn");
        else {
          if (!res.launched_native && res.url) window.open(res.url, "_blank", "noopener");
          toast(`Launched ${app.label} (${res.method || "ok"})`, "ok");
        }
      });
      grid.appendChild(b);
    });
  }
  $("openUrlBtn").addEventListener("click", async () => {
    try {
      const res = await api("/api/automation/open-url", { method: "POST", body: JSON.stringify({ url: $("openUrlInput").value }) });
      if (res.approval_required) { toast("URL launch queued for approval.", "warn"); loadApprovals(); return; }
      if (!res.launched_native) window.open(res.url, "_blank", "noopener");
      $("deviceActionOut").textContent = `Opened via ${res.method}`;
    } catch (e) { toast(e.message, "error"); }
  });
  $("sendNotifBtn").addEventListener("click", async () => {
    const content = $("notifInput").value.trim() || "JARVIS system check complete.";
    const res = await api("/api/automation/notify", { method: "POST", body: JSON.stringify({ title: "JARVIS", content }) });
    if (res.provider === "browser-fallback" && "Notification" in window) {
      if (Notification.permission === "granted") new Notification("JARVIS", { body: content });
      else if (Notification.permission !== "denied") Notification.requestPermission().then((p) => { if (p === "granted") new Notification("JARVIS", { body: content }); });
    }
    $("deviceActionOut").textContent = `Notification sent (${res.provider}).`;
    toast(content, "ok");
  });
  $("setVolumeBtn").addEventListener("click", async () => {
    const res = await api("/api/automation/volume", { method: "POST", body: JSON.stringify({ stream: "music", level: parseInt($("volumeSlider").value, 10) }) });
    $("deviceActionOut").textContent = res.ok ? `Volume set (${res.level})` : `${res.error} ${res.alternative || ""}`;
  });
  $("clipReadBtn").addEventListener("click", async () => {
    const res = await api("/api/automation/clipboard/read", { method: "POST" });
    if (res.approval_required) { toast("Clipboard read requires approval.", "warn"); loadApprovals(); return; }
    if (res.ok) $("deviceActionOut").textContent = `Clipboard: ${res.text}`;
    else if (navigator.clipboard && navigator.clipboard.readText) {
      try {
        const txt = await navigator.clipboard.readText();
        $("deviceActionOut").textContent = `Clipboard (browser): ${txt.slice(0, 200)}`;
      } catch (_) { $("deviceActionOut").textContent = res.error; }
    } else $("deviceActionOut").textContent = res.error;
  });
  $("clipWriteBtn").addEventListener("click", async () => {
    const text = state.lastReply || "JARVIS Online";
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text).catch(() => {});
      toast("Copied last reply via browser Clipboard API.", "ok");
      return;
    }
    const res = await api("/api/automation/clipboard/write", { method: "POST", body: JSON.stringify({ text }) });
    if (res.approval_required) { toast("Clipboard write queued for approval.", "warn"); loadApprovals(); }
  });
  $("screenshotBtn").addEventListener("click", async () => {
    const res = await api("/api/automation/screenshot", { method: "POST" });
    $("deviceActionOut").textContent = res.approval_required ? "Screenshot approval queued." : (res.ok ? `Saved: ${res.path}` : `${res.error} ${res.alternative || ""}`);
    if (res.approval_required) loadApprovals();
  });

  async function loadWorkflows() {
    const data = await api("/api/workflows");
    const box = $("workflowsList");
    box.innerHTML = "";
    data.workflows.forEach((wf) => {
      const el = document.createElement("div");
      el.className = "list-item";
      el.innerHTML = `<div><strong>${escapeHtml(wf.name)}</strong><div class="muted">${escapeHtml(wf.description || "")} · <span class="mono">${escapeHtml(wf.schedule_type)}</span> (${wf.steps.length} steps)</div></div>
        <div class="row"><button class="btn sm ok run-wf">Run</button><button class="btn sm danger del-wf">Del</button></div>`;
      el.querySelector(".run-wf").addEventListener("click", async () => {
        const res = await api(`/api/workflows/${wf.id}/run`, { method: "POST" });
        if (res.approval_required) { toast("Workflow queued for approval.", "warn"); loadApprovals(); }
        else toast(`Workflow '${wf.name}' completed.`, "ok");
      });
      el.querySelector(".del-wf").addEventListener("click", async () => {
        await api(`/api/workflows/${wf.id}`, { method: "DELETE" });
        loadWorkflows();
      });
      box.appendChild(el);
    });
  }
  $("addWfBtn").addEventListener("click", async () => {
    const type = $("wfStepType").value;
    const val = $("wfParam").value.trim() || "JARVIS task";
    const params = type === "notify" ? { title: "JARVIS", content: val }
      : type === "create_todo" ? { title: val, priority: "normal" }
      : type === "create_note" ? { title: val.slice(0, 32), content: val }
      : type === "open_url" ? { url: val }
      : type === "command" ? { command: val }
      : { path: "" };
    try {
      await api("/api/workflows", {
        method: "POST",
        body: JSON.stringify({
          name: $("wfName").value,
          steps: [{ type, params }],
          schedule_type: $("wfSched").value,
          schedule_value: $("wfSchedVal").value,
        }),
      });
      $("wfName").value = ""; $("wfParam").value = "";
      loadWorkflows();
      toast("Workflow created.", "ok");
    } catch (e) { toast(e.message, "error"); }
  });

  async function loadAllowlist() {
    const data = await api("/api/automation/allowlist");
    $("allowlistOut").textContent = Object.entries(data.allowlist).map(([k, v]) => `${k.padEnd(10)} — ${v}`).join("\n");
  }
  $("runCmdBtn").addEventListener("click", async () => {
    const cmd = $("cmdInput").value.trim();
    if (!cmd) return;
    try {
      const res = await api("/api/automation/command", { method: "POST", body: JSON.stringify({ command: cmd, cwd: state.currentPath }) });
      if (res.approval_required) {
        $("cmdOutput").textContent = `Approval required (${res.approval_id}). Approve in Security banner to execute: ${cmd}`;
        loadApprovals();
      } else if (res.blocked) {
        $("cmdOutput").textContent = `BLOCKED: ${res.error}`;
      } else {
        $("cmdOutput").textContent = res.output || res.error;
      }
    } catch (e) { $("cmdOutput").textContent = `Error: ${e.message}`; }
  });

  // --- Developer Mode ---
  $("scaffoldBtn").addEventListener("click", async () => {
    const res = await api("/api/dev/scaffold", { method: "POST", body: JSON.stringify({ name: $("projName").value, template: $("projTemplate").value }) });
    if (res.error) $("scaffoldOut").textContent = `Error: ${res.error}`;
    else $("scaffoldOut").textContent = `Created at ${res.project_path}\nFiles: ${res.created_files.join(", ")}`;
  });

  async function loadGit(sub) {
    const res = await api(`/api/dev/git/${sub}`);
    $("gitOut").textContent = res.output || res.error || "(clean)";
  }
  $("gitStatusBtn").addEventListener("click", () => loadGit("status"));
  $("gitLogBtn").addEventListener("click", () => loadGit("log"));
  $("gitDiffBtn").addEventListener("click", () => loadGit("diff"));
  $("runTestsBtn").addEventListener("click", async () => {
    const res = await api("/api/automation/command", { method: "POST", body: JSON.stringify({ command: "python3 -m pytest" }) });
    $("gitOut").textContent = res.approval_required ? `Approval required (${res.approval_id}) to run pytest.` : (res.output || res.error);
    if (res.approval_required) loadApprovals();
  });
  $("gitCommitBtn").addEventListener("click", async () => {
    const res = await api("/api/dev/git/commit", { method: "POST", body: JSON.stringify({ message: $("gitCommitMsg").value }) });
    $("gitOut").textContent = res.approval_required ? `Approval required (${res.approval_id}) to stage & commit.` : (res.output || res.error);
    if (res.approval_required) loadApprovals();
  });

  $("devLoadFileBtn").addEventListener("click", async () => {
    try {
      const res = await api(`/api/files/read?path=${encodeURIComponent($("devFilePath").value.trim())}`);
      if (res.error) toast(res.error, "error");
      else $("devCodeEditor").value = res.content;
    } catch (e) { toast(e.message, "error"); }
  });
  $("devSyntaxBtn").addEventListener("click", async () => {
    const res = await api("/api/dev/syntax-check", { method: "POST", body: JSON.stringify({ code: $("devCodeEditor").value, filename: $("devFilePath").value || "snippet.py" }) });
    $("devOut").textContent = res.valid
      ? `VALID Python syntax.\nFunctions: ${res.functions.join(", ") || "none"}\nClasses: ${res.classes.join(", ") || "none"}`
      : `SYNTAX ERROR on line ${res.line}, col ${res.offset}: ${res.message}\n${res.text}`;
  });
  $("devProposeEditBtn").addEventListener("click", async () => {
    try {
      const res = await api("/api/dev/propose-edit", { method: "POST", body: JSON.stringify({ path: $("devFilePath").value.trim(), content: $("devCodeEditor").value }) });
      $("devOut").textContent = res.diff || "No textual diff.";
      if (res.approval_required) { toast("Code edit queued for approval.", "warn"); loadApprovals(); }
      else toast("File saved.", "ok");
    } catch (e) { toast(e.message, "error"); }
  });
  $("devExplainBtn").addEventListener("click", () => {
    const code = $("devCodeEditor").value.trim();
    if (!code) return toast("Paste code first.", "warn");
    document.querySelector('.tab-btn[data-tab="hud"]').click();
    sendChat(`Explain this code clearly:\n\`\`\`\n${code.slice(0, 1500)}\n\`\`\``, "dev");
  });

  // --- Memory ---
  async function loadMemories() {
    const data = await api("/api/memories");
    const box = $("memoriesList");
    box.innerHTML = "";
    if (!data.memories.length) { box.innerHTML = '<div class="muted">No stored memories yet.</div>'; return; }
    data.memories.forEach((m) => {
      const el = document.createElement("div");
      el.className = "list-item";
      el.innerHTML = `<div><div class="row"><span class="risk-tag risk-${m.status === "approved" ? "low" : (m.status === "pending" ? "medium" : "high")}">${escapeHtml(m.status)}</span> <strong>${escapeHtml(m.key)}</strong> <span class="muted">(${escapeHtml(m.category)})</span></div><div class="muted">${escapeHtml(m.content)}</div></div>
        <div class="row">
          ${m.status === "pending" ? '<button class="btn ok sm app-m">Approve</button><button class="btn ghost sm rej-m">Reject</button>' : ""}
          <button class="btn danger sm del-m">Del</button>
        </div>`;
      if (el.querySelector(".app-m")) {
        el.querySelector(".app-m").addEventListener("click", async () => { await api(`/api/memories/${m.id}/status`, { method: "POST", body: JSON.stringify({ status: "approved" }) }); loadMemories(); });
        el.querySelector(".rej-m").addEventListener("click", async () => { await api(`/api/memories/${m.id}/status`, { method: "POST", body: JSON.stringify({ status: "rejected" }) }); loadMemories(); });
      }
      el.querySelector(".del-m").addEventListener("click", async () => { await api(`/api/memories/${m.id}`, { method: "DELETE" }); loadMemories(); });
      box.appendChild(el);
    });
  }
  $("refreshMemBtn").addEventListener("click", loadMemories);
  $("addMemBtn").addEventListener("click", async () => {
    try {
      await api("/api/memories", { method: "POST", body: JSON.stringify({ key: $("memKey").value, content: $("memContent").value, category: $("memCat").value }) });
      $("memKey").value = ""; $("memContent").value = "";
      loadMemories();
      toast("Memory saved and approved.", "ok");
    } catch (e) { toast(e.message, "error"); }
  });

  // --- Settings ---
  async function loadSettings() {
    const snap = await api("/api/settings");
    state.settings = snap.settings;
    state.secrets = snap.secrets;
    const s = snap.settings;
    document.documentElement.setAttribute("data-theme", s.appearance.theme || "cyan");
    $("autoSpeakCheck").checked = !!s.voice.auto_speak_replies;
    $("langChip").textContent = String(s.voice.language || "EN/HI").toUpperCase();

    // AI
    $("setProvider").value = s.ai.provider;
    $("setGeminiModel").value = s.ai.gemini_model;
    $("setOpenaiModel").value = s.ai.openai_model;
    $("setCompatUrl").value = s.ai.openai_compat_base_url;
    $("setCompatModel").value = s.ai.openai_compat_model;
    $("setAnthropicModel").value = s.ai.anthropic_model;
    $("setOllamaUrl").value = s.ai.ollama_base_url;
    $("setOllamaModel").value = s.ai.ollama_model;

    // Voices
    if (!state.voices.length) {
      const vd = await api("/api/voice/voices");
      state.voices = vd.voices;
    }
    const enSel = $("setVoiceEn");
    const hiSel = $("setVoiceHi");
    enSel.innerHTML = ""; hiSel.innerHTML = "";
    state.voices.forEach((v) => {
      const opt = document.createElement("option");
      opt.value = v.id; opt.textContent = v.label;
      if (v.lang === "hi") hiSel.appendChild(opt);
      else enSel.appendChild(opt);
    });
    enSel.value = s.voice.voice_en;
    hiSel.value = s.voice.voice_hi;
    $("setLang").value = s.voice.language;
    $("setWakeWord").value = s.voice.wake_word;
    $("setTtsProvider").value = s.voice.tts_provider;
    $("setSpeechRate").value = s.voice.speech_rate;
    $("speedVal").textContent = `${Number(s.voice.speech_rate).toFixed(2)}x`;
    $("setMicAllowed").checked = !!s.voice.mic_allowed;
    $("micToggleBtn").disabled = !s.voice.mic_allowed;
    $("setWakeEnabled").checked = !!s.voice.wake_word_enabled;
    $("setInterrupt").checked = !!s.voice.interrupt_on_speech;
    $("setAutoSpeak").checked = !!s.voice.auto_speak_replies;

    // Theme & Perms
    $("setTheme").value = s.appearance.theme;
    $("setDefaultCity").value = s.automation.default_city;
    $("permDel").checked = !!s.permissions.require_approval_file_delete;
    $("permOvr").checked = !!s.permissions.require_approval_file_overwrite;
    $("permEdit").checked = !!s.permissions.require_approval_code_edit;
    $("permCmd").checked = !!s.permissions.require_approval_commands;
    $("permClip").checked = !!s.permissions.require_approval_clipboard;
    $("permWf").checked = !!s.permissions.require_approval_workflows;
    $("memReqAppr").checked = !!s.memory.require_approval;
    $("autoSched").checked = !!s.automation.scheduler_enabled;

    // Secrets (masked only!)
    const secBox = $("secretsList");
    secBox.innerHTML = "";
    Object.entries(snap.secrets).forEach(([envKey, info]) => {
      const row = document.createElement("div");
      row.className = "field";
      row.innerHTML = `<label>${escapeHtml(envKey)} — <span style="color:${info.configured ? "var(--ok)" : "var(--muted)"}">${info.configured ? `SET (${escapeHtml(info.masked)})` : "NOT SET"}</span></label>
        <div class="row"><input type="password" placeholder="Paste new value (stored in .env)" autocomplete="off" /><button class="btn sm save-k">Save</button><button class="btn sm danger clr-k">Clear</button></div>`;
      row.querySelector(".save-k").addEventListener("click", async () => {
        const val = row.querySelector("input").value.trim();
        if (!val) return toast("Enter a secret value first.", "warn");
        await api("/api/settings/secret", { method: "POST", body: JSON.stringify({ env_key: envKey, value: val }) });
        row.querySelector("input").value = "";
        toast(`${envKey} updated securely in .env.`, "ok");
        loadSettings();
      });
      row.querySelector(".clr-k").addEventListener("click", async () => {
        await api("/api/settings/secret", { method: "POST", body: JSON.stringify({ env_key: envKey, value: "" }) });
        toast(`${envKey} cleared.`, "info");
        loadSettings();
      });
      secBox.appendChild(row);
    });
  }

  $("setSpeechRate").addEventListener("input", (e) => {
    $("speedVal").textContent = `${Number(e.target.value).toFixed(2)}x`;
  });

  $("saveAiBtn").addEventListener("click", async () => {
    await api("/api/settings", {
      method: "PUT",
      body: JSON.stringify({
        ai: {
          provider: $("setProvider").value,
          gemini_model: $("setGeminiModel").value,
          openai_model: $("setOpenaiModel").value,
          openai_compat_base_url: $("setCompatUrl").value,
          openai_compat_model: $("setCompatModel").value,
          anthropic_model: $("setAnthropicModel").value,
          ollama_base_url: $("setOllamaUrl").value,
          ollama_model: $("setOllamaModel").value,
        },
      }),
    });
    toast("AI configuration saved.", "ok");
    loadSettings(); refreshTelemetry();
  });

  $("testProviderBtn").addEventListener("click", async () => {
    $("providerTestOut").textContent = "Testing connection...";
    const res = await api("/api/settings/test-provider", { method: "POST", body: JSON.stringify({ provider: $("setProvider").value }) });
    $("providerTestOut").textContent = res.ok ? `OK (${res.provider}/${res.model}): ${res.message}` : `FAILED: ${res.message}`;
  });

  $("saveVoiceBtn").addEventListener("click", async () => {
    await api("/api/settings", {
      method: "PUT",
      body: JSON.stringify({
        voice: {
          language: $("setLang").value,
          wake_word: $("setWakeWord").value,
          voice_en: $("setVoiceEn").value,
          voice_hi: $("setVoiceHi").value,
          tts_provider: $("setTtsProvider").value,
          speech_rate: parseFloat($("setSpeechRate").value),
          mic_allowed: $("setMicAllowed").checked,
          wake_word_enabled: $("setWakeEnabled").checked,
          interrupt_on_speech: $("setInterrupt").checked,
          auto_speak_replies: $("setAutoSpeak").checked,
        },
      }),
    });
    if (!$("setMicAllowed").checked) voice.stopListening();
    toast("Voice settings saved.", "ok");
    loadSettings();
  });

  $("savePermsBtn").addEventListener("click", async () => {
    await api("/api/settings", {
      method: "PUT",
      body: JSON.stringify({
        appearance: { theme: $("setTheme").value },
        automation: { default_city: $("setDefaultCity").value, scheduler_enabled: $("autoSched").checked },
        memory: { require_approval: $("memReqAppr").checked },
        permissions: {
          require_approval_file_delete: $("permDel").checked,
          require_approval_file_overwrite: $("permOvr").checked,
          require_approval_code_edit: $("permEdit").checked,
          require_approval_commands: $("permCmd").checked,
          require_approval_clipboard: $("permClip").checked,
          require_approval_workflows: $("permWf").checked,
        },
      }),
    });
    toast("Security & theme updated.", "ok");
    loadSettings();
  });

  $("autoSpeakCheck").addEventListener("change", (e) => {
    api("/api/settings", { method: "PUT", body: JSON.stringify({ voice: { auto_speak_replies: e.target.checked } }) }).catch(() => {});
  });

  // --- WebSocket Live Events ---
  function connectWS() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${location.host}/ws`);
    state.ws = ws;
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "approval_needed" || msg.type === "approval_resolved") loadApprovals();
        if (msg.type === "emergency_stop") { state.stopped = true; voice.stopListening(); voice.stopSpeaking(); refreshTelemetry(); }
        if (msg.type === "emergency_resume") { state.stopped = false; refreshTelemetry(); }
        if (msg.type === "tts_stop") voice.stopSpeaking();
        if (msg.type === "reminder_due") {
          toast(`⏰ ${msg.message}`, "warn");
          if (state.settings && state.settings.voice.auto_speak_replies) voice.speak(msg.message);
        }
        if (msg.type === "notification") toast(`${msg.title}: ${msg.content}`, "info");
        if (msg.type === "settings_updated" && msg.theme) document.documentElement.setAttribute("data-theme", msg.theme);
      } catch (_) {}
    };
    ws.onclose = () => setTimeout(connectWS, 3500);
  }

  // --- Register PWA Service Worker ---
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  // --- Initial Boot ---
  async function boot() {
    await Promise.all([loadSettings(), loadConversations(), loadMessages(), loadApprovals(), refreshTelemetry()]);
    connectWS();
    setInterval(refreshTelemetry, 15000);
  }
  boot();
})();
