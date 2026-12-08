/* Mock crew interface, action log and instructor panel. All display updates arrive over the WebSocket,
   so requests from the Pipecat voice bot appear here exactly like typed ones. */
(() => {
  const DISPLAY = new URLSearchParams(location.search).has("display");
  if (DISPLAY) document.body.classList.add("display-mode");
  Sub.build(document.getElementById("scene"));

  const el = (id) => document.getElementById(id);
  const NAMES = Object.fromEntries(Sub.rooms.map((r) => [r.id, r.label]));
  const nm = (c) => (c === "all" ? "all compartments" : NAMES[c] || c || "");
  const listeners = { reply: [], message: [] };
  let serverMode = null;
  let ws;

  /* Pipecat voice bot. The browser connects to it directly over WebRTC (mic up, bot audio down),
     and the session's transcripts are written into this chat. Pins match the server's pipecat-ai. */
  const PIPECAT_CLIENT_URL = "https://esm.sh/@pipecat-ai/client-js@1.18.0?target=es2022";
  const PIPECAT_TRANSPORT_URL = "https://esm.sh/@pipecat-ai/small-webrtc-transport@1.11.4?target=es2022&deps=@pipecat-ai/client-js@1.18.0";
  let pipecatUrl = null;     // from GET /api/config
  let pipecatClient = null;  // set while a session is connected
  let pipecatBusy = false;   // a connect or disconnect is in progress
  let micMuted = true;       // the crew mic starts muted during a voice session
  const botAudio = el("botAudio");  // plays the bot's voice; has visible controls in the panel
  let botTurn = null;        // { bubble, node } for the bot reply being spoken now

  const DESCRIBE = {
    get_ship_status: () => "Checking ship status",
    read_sensors: (a) => `Reading sensors: ${nm(a.compartment)}`,
    lookup_procedure: (a) => `Consulting the manual: ${a.query}`,
    sound_alarm: (a) => (a.alarm === "silence" ? "Silencing alarms" : `Sounding ${a.alarm} alarm${a.compartment ? ": " + nm(a.compartment) : ""}`),
    make_announcement: () => "Main broadcast",
    wait_and_observe: (a) => `Observing for ${Math.round(a.seconds || 5)} s${a.compartment ? ": " + nm(a.compartment) : ""}`,
    activate_fire_suppression: (a) => `Fire suppression: ${nm(a.compartment)}`,
    set_ventilation: (a) => `Ventilation ${String(a.mode || "").replace("_", " ")}: ${nm(a.compartment)}`,
    set_watertight_door: (a) => `Watertight doors ${a.position}: ${nm(a.compartment)}`,
    run_bilge_pump: (a) => `Bilge pump ${a.state}: ${nm(a.compartment)}`,
    set_valve: (a) => `${String(a.valve || "").replace("_", " ")} valve ${a.position}${a.compartment ? ": " + nm(a.compartment) : ""}`,
    operate_equipment: (a) => `${String(a.equipment || "").replaceAll("_", " ")}: ${a.action}`,
    order_helm: () => "Helm order",
    reactor_scram: () => "Reactor SCRAM",
    emergency_blow: () => "Emergency blow",
  };
  const TIER_LABEL = { autonomous: "AUTO", act_and_report: "ACT + REPORT", officer_confirmation: "NEEDS OFFICER" };
  const SIM_EVENTS = {
    fire_out: (e) => [`Fire out: ${nm(e.compartment)}`, "good"],
    fire_spread: (e) => [`Fire has spread to ${nm(e.compartment)}`, ""],
    suppression_finished: (e) => [`Suppression discharge finished: ${nm(e.compartment)}`, ""],
    compartment_dry: (e) => [`Dry: ${nm(e.compartment)}`, "good"],
    surfaced: () => ["Surfaced", "good"],
  };

  /* ---------------- connection ---------------- */
  function connect() {
    ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
    ws.onmessage = (m) => handle(JSON.parse(m.data));
    ws.onclose = () => { setMode("offline"); setTimeout(connect, 1500); };
  }

  function handle(ev) {
    switch (ev.type) {
      case "hello": serverMode = ev.mode; setMode(ev.mode); render(ev.state); setHeld(ev.pending_confirmation); break;
      case "state": render(ev.state); break;
      // With a Pipecat session, the bot shows these turns itself (the simulator is its tool), so skip the duplicates.
      case "crew_message": if (!pipecatClient) addMsg("crew", ev.text); thinking(true); emit("message", ev.text); el("heldNames").classList.add("hidden"); break;
      case "officer_name_required": el("heldNames").classList.remove("hidden"); break;
      case "reply":
        if (!pipecatClient) addMsg("ai", ev.text, ev.mode); thinking(false); setHeld(ev.pending_confirmation); setCaption(null);
        setMode(ev.mode === "fallback" && serverMode === "llm" ? "degraded" : serverMode);
        if (!pipecatClient) speak(ev.text); emit("reply", ev.text, ev);
        if (DISPLAY) flash(el("lastReply"), ev.text, 9000);
        break;
      case "tool_start": toolStart(ev); break;
      case "tool_result": toolResult(ev); break;
      case "announcement": flash(el("broadcast"), ev.message, 6000); break;
      case "confirmation_required": setHeld(ev.summary); break;
      case "confirmation_given": logEvent(`Confirmed by ${ev.officer || "an officer"}: ${ev.summary}`, "good"); setHeld(null); break;
      case "confirmation_cancelled": logEvent(`Cancelled: ${ev.summary}`, ""); setHeld(null); break;
      case "confirmation_replaced": logEvent(`Replaced, no longer held: ${ev.summary}`, ""); break;
      case "confirmation_expired": logEvent(`Expired unconfirmed after ${ev.timeout_s} s: ${ev.summary}`, ""); setHeld(null); break;
      case "casualty": logEvent(`Instructor: ${ev.label} in ${nm(ev.compartment)}`, ""); break;
      case "sim_event": { const f = SIM_EVENTS[ev.event]; if (f) logEvent(...f(ev)); break; }
      case "llm_error": logEvent("Model unreachable, scripted mode for this turn", ""); break;
      case "reset": el("messages").innerHTML = ""; el("log").innerHTML = ""; setHeld(null); thinking(false); addMsg("sys", "Boat reset."); break;
    }
  }

  /* ---------------- scene + gauges ---------------- */
  function render(state) {
    if (!state) return;
    Sub.update(state);
    const s = state.ship;
    const minO2 = Math.min(...Object.values(state.compartments).map((c) => c.o2_percent));
    const g = [
      ["Depth", `${Math.round(s.depth_m)} m`, s.emergency_blow_active ? "warn" : ""],
      ["Speed", `${s.speed_kn.toFixed(1)} kn`, ""],
      ["Course", String(Math.round(s.heading_deg)).padStart(3, "0"), ""],
      ["Reactor", s.reactor_scrammed ? "SCRAM" : `${Math.round(s.reactor_power_percent)}%`, s.reactor_scrammed ? "warn" : ""],
      ["Coolant", `${Math.round(s.coolant_temp_c)}°C`, s.coolant_temp_c > 340 ? "crit" : s.coolant_temp_c > 320 ? "warn" : ""],
      ["Battery", `${Math.round(s.battery_percent)}%`, s.battery_percent < 20 ? "warn" : ""],
      ["Hydraulics", `${Math.round(s.hydraulic_pressure_bar)} bar`, s.hydraulic_pressure_bar < 150 ? "warn" : ""],
      ["Lowest O₂", `${minO2.toFixed(1)}%`, minO2 < 18 ? "crit" : minO2 < 19 ? "warn" : ""],
    ];
    el("gauges").innerHTML = g.map(([k, v, c]) => `<div class="gauge ${c}"><div class="k">${k}</div><div class="v">${v}</div></div>`).join("");
  }

  function setMode(mode) {
    const m = el("mode");
    const text = { llm: "LIVE · Locai model", fallback: "SCRIPTED MODE", degraded: "MODEL UNREACHABLE · scripted", offline: "SIMULATOR OFFLINE" };
    m.textContent = text[mode] || "connecting…";
    m.className = `mode ${mode === "degraded" ? "fallback" : mode || ""}`;
  }

  function setPipecatStatus(state, text) {
    const node = el("pipecatStatus");
    node.classList.remove("hidden");
    node.textContent = text;
    node.className = `pipecat-status ${state}`;
  }

  /* ---------------- tool activity ---------------- */
  const running = [];
  function toolStart(ev) {
    const a = ev.args || {};
    const label = (DESCRIBE[ev.tool] || (() => ev.tool))(a);
    setCaption(label);
    if (ev.tool === "read_sensors") Sub.pulse(a.compartment);
    else if (ev.tool === "wait_and_observe" && a.compartment) Sub.pulse(a.compartment);
    if (a.compartment && a.compartment !== "all") Sub.spotlight(a.compartment);
    const li = document.createElement("li");
    li.className = "running";
    li.innerHTML = `<span class="t">${clock()}</span><span>${esc(label)}</span>
      <span class="tier ${ev.tier || "none"}">${TIER_LABEL[ev.tier] || "REFUSED"}</span><span class="res">…</span>`;
    append(li);
    running.push({ tool: ev.tool, li });
  }

  function toolResult(ev) {
    const idx = running.findIndex((r) => r.tool === ev.tool);
    const entry = idx >= 0 ? running.splice(idx, 1)[0] : null;
    const r = ev.result || {};
    let text = "done", cls = "";
    if (r.status === "awaiting_officer_confirmation") { text = `Held: ${r.held_order}`; cls = "res-held"; }
    else if (r.status === "executed") text = `Executed${r.order ? ": " + r.order : ""}`;
    else if (r.ok === false) { text = r.error || "failed"; cls = "err"; }
    else if (ev.tool === "lookup_procedure") text = `${r.id}: ${r.title}`;
    else if (ev.tool === "read_sensors" && r.compartment) text = `${r.temperature_c}°C, smoke ${r.smoke_percent}%, flame ${r.flame_detector ? "YES" : "no"}, bilge ${r.bilge_level_percent}%`;
    else if (ev.tool === "read_sensors") text = `${(r.alerts || []).length} alert(s)`;
    else if (ev.tool === "get_ship_status") text = `${(r.alerts || []).length} alert(s)`;
    else if (ev.tool === "wait_and_observe" && r.sensors) text = `${r.sensors.temperature_c}°C, flame ${r.sensors.flame_detector ? "YES" : "no"}, bilge ${r.sensors.bilge_level_percent}%`;
    else if (r.warning) text = r.warning;
    if (entry) {
      entry.li.classList.remove("running");
      const res = entry.li.querySelector(".res");
      res.textContent = text;
      res.className = `res ${cls}`;
    }
    if (ev.tool === "lookup_procedure" && r.ok) {
      const steps = (r.text || "").split("\n").filter((l) => /^\d+\./.test(l)).slice(0, 4).map((l) => `<div>${esc(l.split(".").slice(0, 2).join("."))}</div>`).join("");
      el("procedure").innerHTML = `<b>${esc(r.id)} · ${esc(r.title)}</b>${steps}`;
      flash(el("procedure"), null, 7000);
    }
  }

  function logEvent(text, cls) {
    const li = document.createElement("li");
    li.className = `event ${cls || ""}`;
    li.innerHTML = `<span class="t">${clock()}</span><span>${esc(text)}</span><span></span>`;
    append(li);
  }

  function append(li) {
    const log = el("log");
    log.appendChild(li);
    while (log.children.length > 120) log.removeChild(log.firstChild);
    log.scrollTop = log.scrollHeight;
  }

  /* ---------------- overlays ---------------- */
  let captionTimer;
  function setCaption(text) {
    clearTimeout(captionTimer);
    const c = el("caption");
    if (!text) { captionTimer = setTimeout(() => c.classList.add("hidden"), 1200); return; }
    c.textContent = text;
    c.classList.remove("hidden");
  }

  const timers = new Map();
  function flash(node, text, ms) {
    if (text != null) node.textContent = text;
    node.classList.remove("hidden");
    clearTimeout(timers.get(node));
    timers.set(node, setTimeout(() => node.classList.add("hidden"), ms));
  }

  function setHeld(summary) {
    el("heldText").textContent = summary || "";
    el("held").classList.toggle("hidden", !summary);
    if (!summary) el("heldNames").classList.add("hidden");
  }

  /* ---------------- chat ---------------- */
  function addMsg(who, text, mode) {
    const div = document.createElement("div");
    div.className = `msg ${who}`;
    if (who === "ai") div.innerHTML = `<span class="who">DREADLITTLE${mode === "fallback" ? " <em>scripted</em>" : ""}</span>`;
    div.appendChild(document.createTextNode(text));
    const box = el("messages");
    box.appendChild(div);
    box.scrollTop = box.scrollHeight;
    return div;
  }

  function thinking(on) { el("thinking").classList.toggle("hidden", !on); }

  /* Bot speech arrives in sentence-sized pieces; they join into one AI bubble until the bot stops. */
  function botSpeech(text) {
    if (!botTurn) {
      const bubble = addMsg("ai", "", "pipecat");
      botTurn = { bubble, node: bubble.lastChild };
    }
    const node = botTurn.node;
    node.data = node.data ? `${node.data} ${text}` : text;
    const box = el("messages");
    box.scrollTop = box.scrollHeight;
  }

  function endBotTurn() {
    if (botTurn) emit("reply", botTurn.node.data, { source: "pipecat" });
    botTurn = null;
    thinking(false);
  }

  async function send(text) {
    text = (text || "").trim();
    if (!text) return null;
    if (pipecatClient) {
      // The Pipecat session echoes nothing back for typed text, so show it here. The bot's reply
      // comes back as bot-transcription events and is spoken over the WebRTC audio.
      addMsg("crew", text);
      emit("message", text);
      thinking(true);
      try {
        await pipecatClient.sendText(text, { run_immediately: true });
      } catch (err) {
        thinking(false);
        addMsg("sys", `Pipecat error: ${err.message}`);
      }
      return null;
    }
    try {
      const res = await fetch("/api/message", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return await res.json();
    } catch (err) {
      thinking(false);
      addMsg("sys", `Link error: ${err.message}`);
      return null;
    }
  }

  /* ---------------- Pipecat voice session ---------------- */
  async function setPipecat(on) {
    if (pipecatBusy) return;
    pipecatBusy = true;
    renderVoice();
    try {
      if (on) await connectPipecat();
      else await disconnectPipecat();
    } catch (err) {
      addMsg("sys", `Pipecat link error: ${err.message}`);
      await disconnectPipecat().catch(() => {});
    } finally {
      pipecatBusy = false;
      renderVoice();
    }
  }

  /* Connect/disconnect and mute buttons reflect the session state. */
  function renderVoice() {
    const connect = el("pipecatConnect");
    const mute = el("pipecatMute");
    const live = !!pipecatClient;
    connect.textContent = live ? "Disconnect voice" : "Connect voice";
    connect.setAttribute("aria-pressed", String(live));
    connect.disabled = pipecatBusy;
    mute.disabled = !live || pipecatBusy;
    mute.textContent = micMuted ? "Unmute mic" : "Mute mic";
    mute.setAttribute("aria-pressed", String(micMuted));
  }

  function setMic(muted) {
    micMuted = muted;
    if (pipecatClient) pipecatClient.enableMic(!muted);
    renderVoice();
  }

  async function connectPipecat() {
    setPipecatStatus("busy", "Pipecat: connecting…");
    micMuted = true;
    if (!pipecatUrl) {
      const cfg = await (await fetch("/api/config")).json();
      pipecatUrl = cfg.pipecat_url;
    }
    const [{ PipecatClient }, { SmallWebRTCTransport }] = await Promise.all([
      import(PIPECAT_CLIENT_URL),
      import(PIPECAT_TRANSPORT_URL),
    ]);
    const client = new PipecatClient({
      transport: new SmallWebRTCTransport({ webrtcRequestParams: { endpoint: `${pipecatUrl}/api/offer` } }),
      enableMic: false,     // start with the crew mic muted
      enableCam: false,
      callbacks: {
        onConnected: () => { if (pipecatClient === client) setPipecatStatus("ok", `Pipecat: connected (${pipecatUrl})`); },
        onDisconnected: () => { if (pipecatClient === client) dropPipecat(); },
        onError: (m) => { thinking(false); addMsg("sys", `Pipecat error: ${m?.data?.error || "unknown"}`); },
        // The transport hands over the bot's audio track but does not play it; attach it to an <audio> element.
        onTrackStarted: (track, participant) => { if (track.kind === "audio" && !participant?.local) playBotAudio(track); },
        onUserStartedSpeaking: () => { botTurn = null; },
        onUserTranscript: (d) => {
          if (!d.final || !d.text) return;
          addMsg("crew", d.text);
          emit("message", d.text);
          thinking(true);
        },
        onBotTranscript: (d) => { if (d.text) botSpeech(d.text); },
        // The bot's greeting arrives as a server message (its audio plays through the same WebRTC session).
        onServerMessage: (data) => { if (data && data.type === "greeting" && data.text) addMsg("ai", data.text, "pipecat"); },
        onBotStoppedSpeaking: () => endBotTurn(),
      },
    });
    pipecatClient = client;
    await client.connect();
  }

  function playBotAudio(track) {
    botAudio.srcObject = new MediaStream([track]);
    botAudio.play().catch((err) => addMsg("sys", `Bot audio blocked: ${err.message}`));
  }

  function dropPipecat() {
    pipecatClient = null;
    botTurn = null;
    thinking(false);
    micMuted = false;
    setPipecatStatus("down", "Pipecat: not connected");
    renderVoice();
  }

  async function disconnectPipecat() {
    const client = pipecatClient;
    pipecatClient = null;
    try {
      if (client) await client.disconnect();
    } finally {
      dropPipecat();
    }
  }

  function speak(text) {
    if (!el("voiceToggle").checked || !("speechSynthesis" in window)) return;
    speechSynthesis.cancel();
    speechSynthesis.speak(new SpeechSynthesisUtterance(text));
  }

  function emit(kind, text, detail) {
    listeners[kind].forEach((cb) => { try { cb(text, detail); } catch (e) { console.error(e); } });
    window.dispatchEvent(new CustomEvent(`dreadlittle:${kind}`, { detail: { text, ...(detail || {}) } }));
  }

  el("chatForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const input = el("chatInput");
    send(input.value);
    input.value = "";
  });
  document.querySelectorAll("[data-say]").forEach((b) => b.addEventListener("click", () => send(b.dataset.say)));

  el("pipecatConnect").addEventListener("click", () => setPipecat(!pipecatClient));
  el("pipecatMute").addEventListener("click", () => setMic(!micMuted));
  renderVoice();

  const CHIPS = ["Where is that smoke coming from?", "Is the fire out?", "I can hear water in the engine room",
    "Status report", "Something's wrong with the reactor", "Scram the reactor", "Emergency surface",
    "Make depth 60 metres", "Anything on sonar?", "Fire a torpedo at that ship"];
  el("chips").innerHTML = CHIPS.map((c) => `<button type="button">${esc(c)}</button>`).join("");
  el("chips").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => send(b.textContent)));

  /* ---------------- instructor ---------------- */
  el("compSelect").innerHTML = `<option value="">Default for casualty</option>` +
    Sub.rooms.map((r) => `<option value="${r.id}">${esc(r.label)}</option>`).join("");
  fetch("/api/casualties").then((r) => r.json()).then((cas) => {
    el("casualties").innerHTML = Object.entries(cas).map(([k, v]) =>
      `<button type="button" data-kind="${k}" title="${esc(v.description)}">${esc(v.label)}</button>`).join("");
    el("casualties").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
      fetch("/api/casualty", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind: b.dataset.kind, compartment: el("compSelect").value || null }) });
    }));
  }).catch(() => {});

  /* ---------------- collapse / expand the scene ---------------- */
  function setCompact(on) {
    document.body.classList.toggle("scene-compact", on);
    el("compactBtn").textContent = on ? "Expand" : "Collapse";
    el("compactBtn").setAttribute("aria-expanded", String(!on));
    Sub.setCompact(on);
    try { localStorage.setItem("sceneCompact", on ? "1" : "0"); } catch (e) { /* private mode */ }
  }
  const toggleCompact = () => setCompact(!document.body.classList.contains("scene-compact"));
  // A click on a room picks it as the instructor's compartment; a click anywhere else in the scene
  // (including the Collapse/Expand button, which just labels the state) collapses or expands it.
  el("sceneWrap").addEventListener("click", (e) => {
    const room = e.target.closest("[data-room]");
    if (room) {
      el("compSelect").value = room.dataset.room;
      Sub.spotlight(room.dataset.room);
      return;
    }
    if (!e.target.closest("button:not(#compactBtn)")) toggleCompact();
  });
  try { if (localStorage.getItem("sceneCompact") === "1") setCompact(true); } catch (e) { /* ignore */ }

  /* ---------------- helpers ---------------- */
  function clock() { return new Date().toTimeString().slice(0, 8).slice(3); }
  function esc(s) { return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }

  /* Hook for external widgets: Dreadlittle.send(text); Dreadlittle.onReply(cb); or listen for 'dreadlittle:reply'. */
  window.Dreadlittle = {
    send,
    onReply: (cb) => listeners.reply.push(cb),
    onMessage: (cb) => listeners.message.push(cb),
  };

  connect();
})();
