(() => {
  const canvas = document.getElementById("map");
  const ctx = canvas.getContext("2d");
  const log = document.getElementById("log");
  const topics = document.getElementById("topics");
  const form = document.getElementById("form");
  const input = document.getElementById("input");
  const send = document.getElementById("send");
  const stopChat = document.getElementById("stop-chat");
  const worldSelect = document.getElementById("world");
  const stopButton = document.getElementById("stop");
  const notice = document.getElementById("notice");
  const account = document.getElementById("account");
  const signin = document.getElementById("signin");
  const paywall = document.getElementById("paywall");
  const paywallText = document.getElementById("paywall-text");
  const subscribe = document.getElementById("subscribe");
  const meter = document.getElementById("meter");

  // Telemetry elements
  const el = (id) => document.getElementById(id);
  const barLin = el("bar-lin"), barAng = el("bar-ang");
  const valLin = el("val-lin"), valAng = el("val-ang");
  const statusEl = el("status"), odomEl = el("odom"), odomYaw = el("odom-yaw");
  const scanEl = el("scan"), scanCount = el("scan-count");

  // Map colours follow RViz's default look: an occupancy-style map on a grey unknown background.
  const C = {
    unknown: "#cdcdcd", // map_server's unknown grey
    free: "#ffffff",
    grid: "rgba(150, 150, 150, 0.55)",
    wall: "#000000",
    visited: "rgba(120, 200, 120, 0.45)",
    blocked: "rgba(229, 57, 53, 0.55)",
    path: "#2e9e4f",
    scan: "#e53935",
    robot: "#455a64",
    axisX: "#e53935",
    axisY: "#43a047",
  };
  const ROBOT_RADIUS = 0.105;
  const WALL_THICKNESS = 0.15; // the official house walls are 0.15 m thick
  const MEMORY_CELL = 0.25;
  const LIDAR_RANGE = 3.5;
  const CMD_LINEAR_MAX = 0.2;
  const CMD_ANGULAR_MAX = 1.0;

  let state = null;
  let view = null; // {scale, ox, oy, key}
  let me = { signed_in: false };
  let lastTopicId = 0;
  let bubble = null; // the bot text currently being streamed
  let thinkingEl = null; // <div> for the streamed thinking inside `bubble`
  let switchingWorld = false; // true while a world change is in flight

  // Top-down view like RViz: x points up the screen, y points left.
  function computeView(bounds) {
    const pad = 0.8;
    const [x1, y1, x2, y2] = bounds;
    const w = y2 - y1 + 2 * pad; // screen width spans y
    const h = x2 - x1 + 2 * pad; // screen height spans x
    const scale = Math.min(canvas.width / w, canvas.height / h);
    const cx = (x1 + x2) / 2;
    const cy = (y1 + y2) / 2;
    return {
      scale,
      ox: canvas.width / 2 + cy * scale,
      oy: canvas.height / 2 + cx * scale,
    };
  }

  const toPx = (x, y) => [view.ox - y * view.scale, view.oy - x * view.scale];

  function strokeSegment(a, b) {
    ctx.beginPath();
    ctx.moveTo(a[0], a[1]);
    ctx.lineTo(b[0], b[1]);
    ctx.stroke();
  }

  function drawArrow(from, to, color) {
    ctx.strokeStyle = color;
    strokeSegment(from, to);
    const angle = Math.atan2(to[1] - from[1], to[0] - from[0]);
    const head = 7;
    ctx.beginPath();
    ctx.moveTo(to[0], to[1]);
    ctx.lineTo(to[0] - head * Math.cos(angle - 0.4), to[1] - head * Math.sin(angle - 0.4));
    ctx.lineTo(to[0] - head * Math.cos(angle + 0.4), to[1] - head * Math.sin(angle + 0.4));
    ctx.closePath();
    ctx.fillStyle = color;
    ctx.fill();
  }

  function draw() {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = C.unknown;
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    if (!state) return;
    if (!view || view.key !== state.world) {
      view = { ...computeView(state.bounds), key: state.world };
    }

    const [bx1, by1, bx2, by2] = state.bounds;
    // Free space, the known map area.
    const [tlx, tly] = toPx(bx2, by1);
    const [brx, bry] = toPx(bx1, by2);
    ctx.fillStyle = C.free;
    ctx.fillRect(tlx, tly, brx - tlx, bry - tly);

    // 1 m grid inside the map.
    ctx.strokeStyle = C.grid;
    ctx.lineWidth = 1;
    for (let x = Math.ceil(bx1); x <= bx2; x += 1) strokeSegment(toPx(x, by1), toPx(x, by2));
    for (let y = Math.ceil(by1); y <= by2; y += 1) strokeSegment(toPx(bx2, y), toPx(bx1, y));

    // Memory from the robot's own bookkeeping (cells it visited or was blocked in).
    const cell = MEMORY_CELL * view.scale;
    const drawCells = (cells, color) => {
      ctx.fillStyle = color;
      for (const [cx, cy] of cells) {
        const [px, py] = toPx(cx, cy);
        ctx.fillRect(px - cell / 2, py - cell / 2, cell, cell);
      }
    };
    if (state.memory) {
      drawCells(state.memory.visited, C.visited);
      drawCells(state.memory.blocked, C.blocked);
    }

    // Walls as an occupancy map draws them: solid black.
    ctx.strokeStyle = C.wall;
    ctx.lineWidth = WALL_THICKNESS * view.scale;
    ctx.lineCap = "butt";
    for (const [x1, y1, x2, y2] of state.walls) strokeSegment(toPx(x1, y1), toPx(x2, y2));

    // Odometry path, like RViz's Path display.
    if (state.trail.length > 1) {
      ctx.strokeStyle = C.path;
      ctx.lineWidth = 2;
      ctx.beginPath();
      state.trail.forEach(([x, y], i) => {
        const [px, py] = toPx(x, y);
        if (i === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      });
      ctx.stroke();
    }

    // LaserScan as points at the hit positions, like RViz's flat-square scan display.
    ctx.fillStyle = C.scan;
    for (const [deg, d] of state.beams) {
      if (d === null) continue;
      const a = state.yaw + (deg * Math.PI) / 180;
      const [px, py] = toPx(state.x + d * Math.cos(a), state.y + d * Math.sin(a));
      ctx.fillRect(px - 1.5, py - 1.5, 3, 3);
    }

    // Robot model: footprint and base_link axes (x red forward, y green left).
    const [rx, ry] = toPx(state.x, state.y);
    const r = Math.max(ROBOT_RADIUS * view.scale, 6);
    ctx.fillStyle = C.robot;
    ctx.beginPath();
    ctx.arc(rx, ry, r, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = "#ffffff";
    ctx.lineWidth = 1.5;
    ctx.stroke();
    // World direction (cos a, sin a) lands at screen offset (-sin a, -cos a) * scale, since x points up.
    const along = (a, len) => [rx - Math.sin(a) * len * view.scale, ry - Math.cos(a) * len * view.scale];
    ctx.lineWidth = 2;
    drawArrow([rx, ry], along(state.yaw, 0.25), C.axisX);
    drawArrow([rx, ry], along(state.yaw + Math.PI / 2, 0.15), C.axisY);
    ctx.fillStyle = "#1d232b";
    ctx.font = "12px ui-monospace, Menlo, Consolas, monospace";
    ctx.fillText("base_link", rx + r + 4, ry - r);

    // Map frame origin.
    const [ox, oy] = toPx(0, 0);
    if (ox > 0 && oy > 0 && ox < canvas.width && oy < canvas.height) {
      ctx.lineWidth = 2;
      drawArrow([ox, oy], [ox, oy - 40], C.axisX);
      drawArrow([ox, oy], [ox - 40, oy], C.axisY);
      ctx.fillStyle = "#1d232b";
      ctx.fillText("map", ox + 6, oy + 14);
    }

    // Scale bar, bottom left.
    const barX = 16, barY = canvas.height - 24;
    ctx.strokeStyle = "#1d232b";
    ctx.lineWidth = 3;
    strokeSegment([barX, barY], [barX + view.scale, barY]);
    ctx.fillStyle = "#1d232b";
    ctx.fillText("1 m", barX, barY - 6);
  }

  function updateTelemetry() {
    if (!state) return;
    const { linear, angular } = state.cmd;
    const pct = (v, max) => `${Math.min(50, Math.abs(v) / max * 50)}%`;
    barLin.className = linear < 0 ? "neg" : "";
    barLin.style.width = pct(linear, CMD_LINEAR_MAX);
    barAng.className = angular < 0 ? "neg" : "";
    barAng.style.width = pct(angular, CMD_ANGULAR_MAX);
    valLin.textContent = linear.toFixed(3);
    valAng.textContent = angular.toFixed(3);
    const moving = state.busy || linear !== 0 || angular !== 0;
    statusEl.textContent = moving ? "moving (motion in progress)" : "idle";
    statusEl.className = `status ${moving ? "moving" : "idle"}`;

    const p = state.pose;
    odomEl.textContent = `x ${p.x.toFixed(2)} m · y ${p.y.toFixed(2)} m`;
    odomYaw.textContent = `heading ${p.heading_rad.toFixed(2)} rad`;

    const hits = state.beams.filter(([, d]) => d !== null).map(([, d]) => d);
    scanEl.textContent = hits.length ? `nearest ${Math.min(...hits).toFixed(2)} m` : `nothing within ${LIDAR_RANGE} m`;
    scanCount.textContent = `${state.beams.length} beams · ${hits.length} returns`;
  }

  // --- simulated topic console -------------------------------------------------

  const TOPIC_CLASS = { "/cmd_vel": "t-cmd", "/odom": "t-odom", "/scan": "t-scan", "/claude/tool": "t-claude" };
  const MAX_CONSOLE_LINES = 400;

  function formatClock(seconds) {
    const d = new Date(seconds * 1000);
    const pad = (n, w = 2) => String(n).padStart(w, "0");
    return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${pad(d.getMilliseconds(), 3)}`;
  }

  function appendTopicLine(t) {
    const line = document.createElement("div");
    line.className = `line ${TOPIC_CLASS[t.topic] || ""}`;
    const ts = document.createElement("span");
    ts.className = "ts";
    ts.textContent = formatClock(t.time) + " ";
    const topic = document.createElement("span");
    topic.className = "topic";
    topic.textContent = t.topic + " ";
    const type = document.createElement("span");
    type.className = "type";
    type.textContent = `[${t.type}] `;
    const pub = document.createElement("span");
    pub.className = "pub-name";
    pub.textContent = `from ${t.publisher}: `;
    const body = document.createElement("span");
    body.textContent = t.text;
    line.append(ts, topic, type, pub, body);
    topics.appendChild(line);
    while (topics.childElementCount > MAX_CONSOLE_LINES) topics.firstElementChild.remove();
  }

  function clearConsole() {
    topics.innerHTML = "";
    lastTopicId = 0;
  }

  // The robot's log restarts when the world changes or the server restarts; then start over.
  function renderTopics(list) {
    if (!list.length) {
      if (lastTopicId) clearConsole();
      return;
    }
    const newest = list[list.length - 1].id;
    if (newest < lastTopicId) clearConsole();
    for (const t of list) {
      if (t.id > lastTopicId) appendTopicLine(t);
    }
    lastTopicId = newest;
    topics.scrollTop = topics.scrollHeight;
  }

  // --- status and account ------------------------------------------------------

  function showNotice(text) {
    notice.textContent = text;
    notice.hidden = !text;
  }

  function addMessage(text, kind) {
    const node = document.createElement("div");
    node.className = `msg ${kind}`;
    node.textContent = text;
    log.appendChild(node);
    log.scrollTop = log.scrollHeight;
    return node;
  }

  function addStep(text, kind) {
    const node = document.createElement("div");
    node.className = `step ${kind}`;
    node.textContent = text;
    log.appendChild(node);
    log.scrollTop = log.scrollHeight;
    return node;
  }

  function formatTime(iso) {
    return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }

  function renderAccount() {
    if (!me.signed_in) {
      account.innerHTML = "";
      signin.hidden = false;
      form.hidden = true;
      meter.hidden = true;
      paywall.hidden = true;
      return;
    }
    account.innerHTML = "";
    const who = document.createElement("span");
    who.className = "muted";
    who.textContent = me.email;
    const out = document.createElement("button");
    out.type = "button";
    out.textContent = "Sign out";
    out.addEventListener("click", signOut);
    account.append(who, out);
    if (me.paid) {
      const badge = document.createElement("span");
      badge.className = "badge";
      badge.textContent = "Unlimited";
      account.prepend(badge);
      const manage = document.createElement("button");
      manage.type = "button";
      manage.textContent = "Manage subscription";
      manage.dataset.manage = "1";
      account.append(manage);
    }
    signin.hidden = true;
    form.hidden = false;
    if (me.paid) {
      meter.hidden = true;
    } else {
      meter.hidden = false;
      const left = Math.max(0, me.limit - me.used);
      meter.textContent = `${left} of ${me.limit} free messages left` +
        (me.resets_at ? ` · window resets at ${formatTime(me.resets_at)}` : "");
    }
    paywall.hidden = true;
  }

  async function loadMe() {
    try {
      const res = await fetch("/api/me");
      me = await res.json();
    } catch (_) {
      me = { signed_in: false };
    }
    renderAccount();
  }

  function showPaywall(resetsAt) {
    paywall.hidden = false;
    paywallText.textContent = resetsAt
      ? `Your free messages refill at ${formatTime(resetsAt)}, or subscribe now for unlimited chat.`
      : "Subscribe for unlimited chat.";
    subscribe.hidden = !me.billing_enabled;
  }

  async function signOut() {
    try {
      await fetch("/api/auth/logout", { method: "POST" });
    } catch (_) {
      showNotice("Could not reach the server to sign out.");
      return;
    }
    log.innerHTML = "";
    await loadMe();
  }

  subscribe.addEventListener("click", async () => {
    try {
      const res = await fetch("/api/billing/checkout", { method: "POST" });
      const body = await res.json().catch(() => ({}));
      if (res.ok && body.url) {
        window.location.href = body.url;
      } else {
        showNotice(body.error || "Subscriptions are not available right now.");
      }
    } catch (_) {
      showNotice("Could not reach the server. Try again.");
    }
  });

  async function manageSubscription() {
    try {
      const res = await fetch("/api/billing/portal", { method: "POST" });
      const body = await res.json().catch(() => ({}));
      if (res.ok && body.url) window.location.href = body.url;
      else showNotice(body.error || "Could not open billing.");
    } catch (_) {
      showNotice("Could not reach the server. Try again.");
    }
  }

  // --- chat stream -------------------------------------------------------------

  function currentBubble() {
    if (!bubble) {
      bubble = addMessage("", "bot");
      thinkingEl = null;
    }
    return bubble;
  }

  function currentThinking() {
    if (!thinkingEl) {
      const details = document.createElement("details");
      details.className = "think";
      details.open = true;
      const summary = document.createElement("summary");
      summary.textContent = "thinking";
      const body = document.createElement("div");
      details.append(summary, body);
      currentBubble().prepend(details);
      thinkingEl = body;
    }
    return thinkingEl;
  }

  function handleEvent(event) {
    if (event.type === "text") {
      currentBubble().append(document.createTextNode(event.text));
    } else if (event.type === "thinking") {
      currentThinking().append(document.createTextNode(event.text));
    } else if (event.type === "tool_call") {
      // The model's reply before a tool call is done; the next text starts a new bubble.
      if (bubble && !bubble.textContent && !bubble.querySelector(".think")) bubble.remove();
      bubble = null;
      thinkingEl = null;
      addStep(`→ ${event.name} ${JSON.stringify(event.input)}`, "call");
    } else if (event.type === "tool_result") {
      addStep(`← ${event.output}`, event.is_error ? "result-error" : "result");
    } else if (event.type === "error") {
      addMessage(event.message, "error");
    } else if (event.type === "cancelled") {
      addMessage("Chat stopped. The robot has stopped too.", "system");
    }
  }

  async function readStream(res) {
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let cut;
      while ((cut = buffer.indexOf("\n\n")) !== -1) {
        const block = buffer.slice(0, cut);
        buffer = buffer.slice(cut + 2);
        const line = block.split("\n").find((l) => l.startsWith("data: "));
        if (!line) continue;
        handleEvent(JSON.parse(line.slice(6)));
        log.scrollTop = log.scrollHeight;
      }
    }
  }

  stopChat.addEventListener("click", () => {
    stopChat.disabled = true;
    fetch("/api/chat/cancel", { method: "POST" }).catch(() => showNotice("Could not reach the server to stop the chat."));
  });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = input.value.trim();
    if (!text || !me.signed_in || send.disabled) return;
    input.value = "";
    showNotice("");
    addMessage(text, "user");
    bubble = null;
    thinkingEl = null;
    send.disabled = true;
    stopChat.disabled = false;
    stopChat.hidden = false;
    try {
      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        if (res.status === 402) {
          await loadMe();
          showPaywall(body.resets_at);
        } else if (res.status === 401) {
          await loadMe();
        } else {
          showNotice(body.error || "Could not send the message.");
        }
        return;
      }
      await readStream(res);
    } catch (_) {
      showNotice("Could not reach the server. Check your connection and try again.");
    } finally {
      if (bubble && !bubble.textContent && !bubble.querySelector(".think")) bubble.remove();
      bubble = null;
      thinkingEl = null;
      send.disabled = false;
      stopChat.hidden = true;
      input.focus();
      loadMe();
    }
  });

  worldSelect.addEventListener("change", async () => {
    showNotice("");
    switchingWorld = true;
    try {
      const res = await fetch("/api/world", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ world: worldSelect.value }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        showNotice(body.error || "Could not change the world.");
        worldSelect.value = state ? shownWorld(state.world) : "house";
        return;
      }
      state = await res.json();
      view = null;
      log.innerHTML = "";
      clearConsole();
      addMessage(`Switched to ${worldSelect.options[worldSelect.selectedIndex].text}.`, "system");
      updateTelemetry();
      draw();
    } catch (_) {
      showNotice("Could not reach the server. Check your connection and try again.");
    } finally {
      switchingWorld = false;
    }
  });

  // A random map has its own key (random-<seed>), but the drop-down shows one "Random map" option.
  function shownWorld(key) {
    return key.startsWith("random-") ? "random" : key;
  }

  document.getElementById("new-map").addEventListener("click", () => {
    worldSelect.value = "random";
    worldSelect.dispatchEvent(new Event("change"));
  });

  stopButton.addEventListener("click", () => {
    fetch("/api/stop", { method: "POST" }).catch(() => showNotice("Could not reach the server to stop the robot."));
  });

  account.addEventListener("click", (e) => {
    if (e.target.dataset && e.target.dataset.manage) manageSubscription();
  });

  async function poll() {
    if (switchingWorld) return;
    try {
      const res = await fetch("/api/state");
      if (res.ok) {
        state = await res.json();
        if (worldSelect.value !== shownWorld(state.world)) worldSelect.value = shownWorld(state.world);
        renderTopics(state.topics || []);
        updateTelemetry();
        draw();
      }
    } catch (_) {
      statusEl.textContent = "lost connection to the server, retrying";
    }
  }

  const params = new URLSearchParams(window.location.search);
  if (params.get("auth") === "failed") showNotice("Google sign-in did not finish. Please try again.");
  if (params.get("auth") === "unavailable") showNotice("Google sign-in is not set up on this server yet.");
  if (params.get("billing") === "success") showNotice("Thanks! Your subscription is active.");
  if (params.get("billing") === "cancel") showNotice("Checkout was cancelled. You can subscribe any time.");

  loadMe();
  poll();
  setInterval(poll, 200);
})();
