/* Original cartoon cutaway submarine, drawn in SVG and driven by simulator state. */
const Sub = (() => {
  const ROOMS = [
    ["sonar_dome", "Sonar", 130],
    ["forward_stores", "Stores", 140],
    ["control_room", "Control", 190],
    ["galley", "Galley", 160],
    ["berthing", "Berthing", 160],
    ["reactor", "Reactor", 170],
    ["engine_room", "Engine Room", 200],
  ];
  const X0 = 240, TOP = -78, H = 156;
  const FILLS = ["#ffe9a8", "#ffd8c2", "#d9f2ec", "#ffe0f0", "#e6defa", "#fff4c4", "#dcecff"];
  const layout = {};
  let x = X0;
  ROOMS.forEach(([id, label, w], i) => { layout[id] = { id, label, x, w, cx: x + w / 2, fill: FILLS[i] }; x += w; });

  let root, subGroup, compact = false, lastState = null;
  const FULL_VIEW = "0 0 1600 700", SUB_VIEW = "120 -300 1520 460";
  const $ = (id) => root.getElementById ? root.getElementById(id) : document.getElementById(id);

  function hullPath() {
    return "M 300 -112 H 1260 C 1360 -112 1440 -60 1470 -14 L 1470 14 C 1440 60 1360 112 1260 112 H 300 C 200 112 150 60 150 0 C 150 -60 200 -112 300 -112 Z";
  }

  function furniture(r) {
    const { x, w, id } = r;
    const m = x + w / 2, floor = TOP + H;
    switch (id) {
      case "sonar_dome":
        return `<g class="sonar-arcs" stroke="#17b3a3" stroke-width="5" fill="none" stroke-linecap="round">
          <path d="M ${x + 40} ${-30} a 40 40 0 0 0 0 60"/><path d="M ${x + 30} ${-45} a 60 60 0 0 0 0 90"/>
          <path d="M ${x + 20} ${-60} a 80 80 0 0 0 0 120"/></g>
          <rect x="${x + 60}" y="${floor - 50}" width="45" height="38" rx="6" fill="#5b2a86"/>
          <circle cx="${x + 82}" cy="${floor - 31}" r="11" fill="#7cf5c8"/>`;
      case "forward_stores":
        return [0, 1, 2].map((k) => {
          const bx = x + 18 + k * 40, by = floor - 38 - (k === 1 ? 36 : 0);
          return `<g><rect x="${bx}" y="${by}" width="36" height="34" fill="#c9853a" stroke="#7a4a1a" stroke-width="3"/>
            <path d="M ${bx} ${by} l 36 34 M ${bx + 36} ${by} l -36 34" stroke="#7a4a1a" stroke-width="2"/></g>`;
        }).join("") + `<rect x="${x + 100}" y="${floor - 70}" width="28" height="66" rx="4" fill="#e8318a"/>`;
      case "control_room":
        return `<rect x="${m - 6}" y="${TOP}" width="12" height="80" fill="#666"/>
          <rect x="${m - 16}" y="${TOP + 70}" width="32" height="14" rx="4" fill="#444"/>
          <rect x="${x + 12}" y="${floor - 56}" width="52" height="50" rx="6" fill="#2c2a5a"/>
          <rect x="${x + 18}" y="${floor - 50}" width="40" height="24" fill="#5dffb0" class="screen"/>
          <rect x="${x + w - 64}" y="${floor - 56}" width="52" height="50" rx="6" fill="#2c2a5a"/>
          <rect x="${x + w - 58}" y="${floor - 50}" width="40" height="24" fill="#ffd21f" class="screen s2"/>`;
      case "galley":
        return `<rect x="${x + 20}" y="${floor - 44}" width="70" height="40" rx="4" fill="#9aa"/>
          <rect x="${x + 20}" y="${floor - 48}" width="70" height="6" fill="#666"/>
          <rect x="${x + 34}" y="${floor - 70}" width="34" height="22" rx="4" fill="#e8318a"/>
          <path d="M ${x + 42} ${floor - 76} q 6 -10 0 -18 M ${x + 56} ${floor - 76} q 6 -10 0 -18" stroke="#fff" stroke-width="3" fill="none" class="steam"/>
          <rect x="${x + 104}" y="${floor - 34}" width="44" height="8" fill="#c9853a"/>
          <rect x="${x + 108}" y="${floor - 26}" width="6" height="22" fill="#7a4a1a"/><rect x="${x + 138}" y="${floor - 26}" width="6" height="22" fill="#7a4a1a"/>`;
      case "berthing":
        return [0, 1, 2].map((k) => {
          const by = TOP + 22 + k * 40;
          return `<rect x="${x + 14}" y="${by}" width="${w - 28}" height="10" fill="#5b2a86"/>
            <rect x="${x + 14}" y="${by - 12}" width="${w - 28}" height="12" rx="5" fill="#8fd3ff"/>
            <ellipse cx="${x + 34}" cy="${by - 14}" rx="14" ry="7" fill="#fff"/>`;
        }).join("");
      case "reactor":
        return `<rect x="${m - 40}" y="${TOP + 22}" width="80" height="${H - 34}" rx="16" fill="#5b2a86" stroke="#2c1446" stroke-width="4"/>
          <rect id="core" x="${m - 26}" y="${TOP + 36}" width="52" height="${H - 64}" rx="12" fill="#9dff5c" class="core"/>
          <g stroke="#2c1446" stroke-width="3">${[0, 1, 2, 3].map((k) => `<line x1="${m - 18 + k * 12}" y1="${TOP + 40}" x2="${m - 18 + k * 12}" y2="${TOP + H - 32}"/>`).join("")}</g>
          <path d="M ${x + 8} ${TOP + 30} h 30 M ${x + w - 38} ${TOP + 30} h 30" stroke="#ffd21f" stroke-width="8"/>`;
      case "engine_room":
        return `<g class="turbine" style="transform-origin:${x + 70}px ${floor - 60}px">
            <circle cx="${x + 70}" cy="${floor - 60}" r="40" fill="#ff7a1a" stroke="#7a3a00" stroke-width="5"/>
            ${[0, 60, 120].map((a) => `<rect x="${x + 66}" y="${floor - 96}" width="8" height="72" fill="#7a3a00" transform="rotate(${a} ${x + 70} ${floor - 60})"/>`).join("")}
            <circle cx="${x + 70}" cy="${floor - 60}" r="10" fill="#ffd21f"/></g>
          <rect x="${x + 120}" y="${floor - 90}" width="64" height="86" rx="10" fill="#17b3a3"/>
          <path d="M ${x + 110} ${TOP + 14} h 80 v 30" stroke="#888" stroke-width="10" fill="none"/>`;
    }
    return "";
  }

  function room(r) {
    const { id, label, x, w, cx, fill } = r;
    const floor = TOP + H;
    const flames = [-22, 0, 22].map((dx, k) =>
      `<path class="flame f${k}" d="M ${cx + dx} ${floor - 2} c -22 0 -26 -30 -8 -52 c 2 14 10 18 12 6 c 4 -16 -2 -26 -6 -38 c 26 14 34 54 24 70 c -4 10 -12 14 -22 14 z" />`).join("");
    const smoke = [0, 1, 2, 3].map((k) =>
      `<circle class="puff p${k}" cx="${x + 25 + k * (w - 50) / 3}" cy="${TOP + 30 + (k % 2) * 25}" r="${30 + (k % 2) * 10}"/>`).join("");
    const spray = [0, 1, 2, 3, 4, 5, 6, 7].map((k) =>
      `<circle class="drop d${k % 4}" cx="${cx - 35 + k * 10}" cy="${TOP + 14}" r="4"/>`).join("");
    return `
    <g class="room" id="room-${id}" data-room="${id}" clip-path="url(#clip-${id})">
      <rect x="${x}" y="${TOP}" width="${w}" height="${H}" fill="${fill}"/>
      <g class="furniture">${furniture(r)}</g>
      <g class="fire" id="fire-${id}" style="transform-origin:${cx}px ${floor}px">${flames}</g>
      <g class="smoke" id="smoke-${id}" filter="url(#blur)">${smoke}</g>
      <g class="water" id="water-${id}">
        <path d="M ${x - 20} 0 q 20 -8 40 0 t 40 0 t 40 0 t 40 0 t 40 0 t 40 0 t 40 0 V ${H + 10} H ${x - 20} Z"
          transform="translate(0 ${TOP})" class="wave"/>
      </g>
      <g class="spray" id="spray-${id}">
        <rect x="${cx - 40}" y="${TOP}" width="80" height="8" fill="#888"/>${spray}
      </g>
      <g class="fan vent-normal" id="fan-${id}" style="transform-origin:${x + 22}px ${TOP + 22}px">
        <circle cx="${x + 22}" cy="${TOP + 22}" r="15" fill="#fff" stroke="#14123a" stroke-width="3"/>
        ${[0, 120, 240].map((a) => `<ellipse cx="${x + 22}" cy="${TOP + 14}" rx="4" ry="8" fill="#14123a" transform="rotate(${a} ${x + 22} ${TOP + 22})"/>`).join("")}
      </g>
      <g class="pump" id="pump-${id}">
        <rect x="${x + w - 40}" y="${floor - 30}" width="30" height="24" rx="5" fill="#17b3a3" stroke="#0b5a52" stroke-width="3"/>
        <circle class="bubble-out" cx="${x + w - 25}" cy="${floor - 34}" r="4" fill="#8fd3ff"/>
      </g>
      <circle class="pulse" id="pulse-${id}" cx="${cx}" cy="0" r="20"/>
      <rect class="frame" id="frame-${id}" x="${x + 3}" y="${TOP + 3}" width="${w - 6}" height="${H - 6}" rx="6"/>
      <g class="label"><rect x="${cx - 52}" y="${TOP + 4}" width="104" height="20" rx="10" fill="#14123a" opacity=".82"/>
        <text x="${cx}" y="${TOP + 18}" text-anchor="middle">${label}</text></g>
      <text class="readout" id="readout-${id}" x="${cx}" y="${floor - 6}" text-anchor="middle"></text>
    </g>`;
  }

  function bulkheads() {
    const ids = ROOMS.map((r) => r[0]);
    return ids.slice(1).map((id, i) => {
      const bx = layout[id].x;
      return `<g class="bulkhead" data-a="${ids[i]}" data-b="${id}">
        <rect x="${bx - 5}" y="${TOP}" width="10" height="22" fill="#14123a"/>
        <rect x="${bx - 5}" y="${TOP + H - 14}" width="10" height="14" fill="#14123a"/>
        <rect class="door" x="${bx - 5}" y="${TOP + 22}" width="10" height="${H - 36}" rx="3" style="transform-origin:${bx}px ${TOP + 22}px"/>
      </g>`;
    }).join("");
  }

  function scenery() {
    const fish = [0, 1, 2].map((k) => `
      <g class="fish fish${k}"><g transform="translate(0 ${210 + k * 140})">
        <ellipse cx="0" cy="0" rx="30" ry="16" fill="${["#ff7a1a", "#e8318a", "#7cf5c8"][k]}"/>
        <path d="M 26 0 l 22 -14 v 28 z" fill="${["#ff7a1a", "#e8318a", "#7cf5c8"][k]}"/>
        <circle cx="-14" cy="-4" r="4" fill="#14123a"/></g></g>`).join("");
    const weeds = [90, 420, 760, 1120, 1480].map((wx, k) => `
      <path class="weed w${k % 3}" style="transform-origin:${wx}px 680px" d="M ${wx} 680 q -24 -40 0 -80 t 0 -80 t 0 -60" stroke="${k % 2 ? "#17b3a3" : "#9dff5c"}" stroke-width="12" fill="none" stroke-linecap="round"/>`).join("");
    const swirls = [[260, 300, 120, "#e8318a"], [1300, 480, 160, "#ffd21f"], [820, 560, 90, "#7cf5c8"], [1450, 200, 70, "#ff7a1a"]]
      .map(([cx, cy, r, c]) => `<g class="swirl" style="transform-origin:${cx}px ${cy}px" opacity=".14">
        <circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${c}" stroke-width="18"/>
        <circle cx="${cx}" cy="${cy}" r="${r * 0.6}" fill="none" stroke="${c}" stroke-width="12" stroke-dasharray="40 30"/></g>`).join("");
    return `
      <rect x="-800" y="-200" width="3200" height="292" fill="url(#sky)"/>
      <g class="sun"><circle cx="1380" cy="46" r="34" fill="#ffd21f"/>
        ${Array.from({ length: 12 }, (_, k) => `<rect x="1377" y="-8" width="6" height="22" fill="#ffd21f" transform="rotate(${k * 30} 1380 46)"/>`).join("")}</g>
      <rect x="-800" y="90" width="3200" height="800" fill="url(#sea)"/>
      ${swirls}
      <path class="surface" d="M -840 92 q 40 -12 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 t 80 0 v 8 H -840 z" fill="#8fd3ff" opacity=".8"/>
      <g id="contact" class="contact hidden"><g id="contactShip">
        <path d="M -70 0 h 140 l -20 26 h -100 z" fill="#5b2a86"/><rect x="-30" y="-26" width="50" height="26" fill="#e8318a"/>
        <rect x="-14" y="-48" width="12" height="22" fill="#14123a"/></g></g>
      ${fish}
      <path d="M -800 650 q 200 -30 400 0 t 400 0 t 400 0 t 400 0 t 400 0 t 400 0 t 400 0 t 400 0 V 900 H -800 z" fill="#3a1f5c"/>
      ${weeds}`;
  }

  function build(container) {
    const defs = `
      <defs>
        <linearGradient id="sky" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ff7a1a"/><stop offset="1" stop-color="#ffb3d1"/></linearGradient>
        <linearGradient id="sea" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#17b3a3"/><stop offset=".55" stop-color="#2a5fa8"/><stop offset="1" stop-color="#2c1446"/></linearGradient>
        <filter id="blur"><feGaussianBlur stdDeviation="8"/></filter>
        <clipPath id="hullClip"><path d="${hullPath()}"/></clipPath>
        ${ROOMS.map(([id]) => `<clipPath id="clip-${id}"><rect x="${layout[id].x}" y="${TOP}" width="${layout[id].w}" height="${H}"/></clipPath>`).join("")}
      </defs>`;
    const bubbles = [0, 1, 2, 3, 4, 5].map((k) => `<circle class="trail t${k}" cx="1500" cy="${-10 + (k % 3) * 10}" r="${5 + (k % 3) * 3}"/>`).join("");
    const blow = Array.from({ length: 14 }, (_, k) => `<circle class="blowb b${k % 4}" cx="${280 + k * 80}" cy="${118 + (k % 2) * 8}" r="${10 + (k % 3) * 6}"/>`).join("");
    container.innerHTML = `
    <svg id="subsvg" viewBox="0 0 1600 700" preserveAspectRatio="xMidYMid meet" role="img" aria-label="Cutaway view of the Hello Submarine">
      ${defs}
      <g id="scenery">${scenery()}</g>
      <g id="pings" class="pings hidden">${[0, 1, 2].map((k) => `<circle class="ping k${k}" cx="0" cy="0" r="30"/>`).join("")}</g>
      <g id="subPos" class="sub-pos">
        <g class="bob">
          <g id="trail" class="trail-group">${bubbles}</g>
          <g id="blow" class="blow hidden">${blow}</g>
          <path class="rudder" d="M 1400 -96 L 1452 -150 L 1468 -150 L 1458 -60 Z M 1400 96 L 1452 150 L 1468 150 L 1458 60 Z" fill="#ff7a1a" stroke="#14123a" stroke-width="5"/>
          <g class="prop" id="prop" style="transform-origin:1492px 0px">
            <ellipse cx="1492" cy="-26" rx="9" ry="26" fill="#e8318a" stroke="#14123a" stroke-width="4"/>
            <ellipse cx="1492" cy="26" rx="9" ry="26" fill="#e8318a" stroke="#14123a" stroke-width="4"/>
          </g>
          <circle cx="1480" cy="0" r="12" fill="#14123a"/>
          <rect x="642" y="-280" width="10" height="72" fill="#14123a"/>
          <rect x="642" y="-286" width="36" height="14" rx="4" fill="#14123a"/>
          <path d="M 575 -112 L 590 -200 Q 595 -212 610 -212 H 680 Q 694 -212 696 -200 L 712 -112 Z" fill="#ffd21f" stroke="#14123a" stroke-width="6"/>
          <path d="M 560 -160 h 30 M 696 -160 h 30" stroke="#14123a" stroke-width="10" stroke-linecap="round"/>
          ${[620, 660].map((cx) => `<circle cx="${cx}" cy="-170" r="12" fill="#8fd3ff" stroke="#14123a" stroke-width="4"/>`).join("")}
          <path d="${hullPath()}" fill="#ffd21f" stroke="#14123a" stroke-width="8"/>
          <g clip-path="url(#hullClip)">
            <rect x="140" y="${TOP + H}" width="1340" height="40" fill="#ff7a1a"/>
            <rect x="140" y="${TOP - 14}" width="1340" height="8" fill="#e8318a"/>
            ${ROOMS.map(([id]) => room(layout[id])).join("")}
            ${bulkheads()}
            <rect x="${X0}" y="${TOP}" width="${x - X0}" height="${H}" fill="none" stroke="#14123a" stroke-width="6"/>
          </g>
          ${Array.from({ length: 16 }, (_, k) => `<circle cx="${300 + k * 62}" cy="-96" r="3.5" fill="#c98f00"/>`).join("")}
          <text x="840" y="102" text-anchor="middle" class="hull-name">DREADLITTLE</text>
        </g>
      </g>
    </svg>`;
    root = container.querySelector("svg");
    subGroup = root.querySelector("#subPos");
  }

  function depthToY(depth) {
    return 112 + Math.max(0, Math.min(400, depth)) / 400 * 420;
  }

  function toggle(el, cls, on) { if (el) el.classList.toggle(cls, !!on); }

  function update(state) {
    if (!root || !state) return;
    lastState = state;
    const ship = state.ship, comps = state.compartments;
    subGroup.style.transform = `translate(0px, ${compact ? 0 : depthToY(ship.depth_m)}px)`;

    const prop = root.querySelector("#prop");
    const speed = Math.max(0, ship.speed_kn);
    prop.style.animationDuration = speed > 0.3 ? `${Math.max(0.12, 2.4 / speed)}s` : "0s";
    toggle(prop, "still", speed <= 0.3);
    toggle(root.querySelector("#trail"), "hidden", speed <= 0.3);
    toggle(root.querySelector("#blow"), "hidden", !ship.emergency_blow_active);
    toggle(root.querySelector(".turbine"), "still", ship.reactor_scrammed);

    const core = root.querySelector("#core");
    const t = ship.coolant_temp_c;
    core.setAttribute("fill", ship.reactor_scrammed ? "#4a6a8a" : t > 340 ? "#ff3b3b" : t > 320 ? "#ff9a1a" : "#9dff5c");
    toggle(core, "hot", t > 320 && !ship.reactor_scrammed);

    const critical = new Set(state.alerts.filter((a) => a.severity === "critical").map((a) => a.compartment));
    for (const [id, c] of Object.entries(comps)) {
      const fire = root.querySelector(`#fire-${id}`);
      fire.style.opacity = c.fire > 0 ? Math.min(1, 0.45 + c.fire / 80) : 0;
      fire.style.transform = `scale(${0.6 + Math.min(c.fire, 100) / 70})`;
      root.querySelector(`#smoke-${id}`).style.opacity = Math.min(0.95, c.smoke_percent / 55);
      const level = Math.min(100, c.bilge_level_percent) / 100;
      root.querySelector(`#water-${id}`).style.transform = `translateY(${(1 - level) * H + (level === 0 ? 12 : 0)}px)`;
      toggle(root.querySelector(`#spray-${id}`), "on", c.fire_suppression === "discharging");
      const fan = root.querySelector(`#fan-${id}`);
      fan.classList.remove("vent-normal", "vent-off", "vent-emergency_exhaust");
      fan.classList.add(`vent-${c.ventilation}`);
      toggle(root.querySelector(`#pump-${id}`), "on", c.bilge_pump === "running");
      toggle(root.querySelector(`#frame-${id}`), "alarm", c.alarm || critical.has(id));
      const readout = root.querySelector(`#readout-${id}`);
      readout.textContent = `${Math.round(c.temperature_c)}°C · O₂ ${c.o2_percent.toFixed(1)}${c.bilge_level_percent > 1 ? ` · water ${Math.round(c.bilge_level_percent)}%` : ""}`;
      toggle(readout, "warn", c.temperature_c > 60 || c.o2_percent < 19 || c.bilge_level_percent > 5);
    }
    root.querySelectorAll(".bulkhead").forEach((b) => {
      const shut = comps[b.dataset.a].watertight_doors === "shut" || comps[b.dataset.b].watertight_doors === "shut";
      toggle(b, "shut", shut);
    });

    const contacts = ship.sonar_contacts || [];
    toggle(root.querySelector("#contact"), "hidden", !contacts.length);
    toggle(root.querySelector("#pings"), "hidden", compact || !contacts.length);
    if (contacts.length) {
      const cx = 900 + Math.min(1, contacts[0].range_m / 9000) * 600;
      root.querySelector("#contactShip").setAttribute("transform", `translate(${cx} 74)`);
      root.querySelector("#pings").setAttribute("transform", `translate(170 ${depthToY(ship.depth_m)})`);
    }
    const alarm = ship.general_alarm;
    const wrap = root.closest(".scene-wrap");
    if (wrap) {
      wrap.classList.remove("alarm-fire", "alarm-flooding", "alarm-collision", "alarm-general", "alarm-radiation");
      if (alarm) wrap.classList.add(`alarm-${alarm}`);
      wrap.classList.toggle("alarming", !!alarm);
    }
  }

  function restart(el, cls) {
    if (!el) return;
    el.classList.remove(cls);
    void el.getBoundingClientRect();
    el.classList.add(cls);
  }

  function pulse(compartment) {
    if (!root) return;
    const ids = !compartment || compartment === "all" ? ROOMS.map((r) => r[0]) : [compartment];
    ids.forEach((id, k) => setTimeout(() => restart(root.querySelector(`#pulse-${id}`), "go"), k * 70));
  }

  function spotlight(compartment) {
    if (!root || !layout[compartment]) return;
    restart(root.querySelector(`#room-${compartment}`), "spot");
  }

  function setCompact(on) {
    compact = !!on;
    if (!root) return;
    root.setAttribute("viewBox", compact ? SUB_VIEW : FULL_VIEW);
    toggle(root.querySelector("#scenery"), "hidden", compact);
    toggle(root, "compact", compact);
    if (lastState) update(lastState);
  }

  return { build, update, pulse, spotlight, setCompact, rooms: ROOMS.map(([id, label]) => ({ id, label })) };
})();
