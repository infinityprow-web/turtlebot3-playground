(() => {
  const canvas = document.getElementById("map");
  const ctx = canvas.getContext("2d");
  const pose = document.getElementById("pose");
  const log = document.getElementById("log");
  const form = document.getElementById("form");
  const input = document.getElementById("input");
  const send = document.getElementById("send");
  const worldSelect = document.getElementById("world");
  const stopButton = document.getElementById("stop");
  const notice = document.getElementById("notice");

  const ROBOT_RADIUS = 0.105;
  const LIDAR_RANGE = 3.5;
  const colors = () => {
    const s = getComputedStyle(document.documentElement);
    return {
      wall: s.getPropertyValue("--wall").trim(),
      trail: s.getPropertyValue("--trail").trim(),
      beam: s.getPropertyValue("--beam").trim(),
      robot: s.getPropertyValue("--robot").trim(),
      muted: s.getPropertyValue("--muted").trim(),
    };
  };

  let state = null;
  let view = null; // {scale, ox, oy} maps world meters to canvas pixels

  function sessionId() {
    try {
      let id = localStorage.getItem("tb3-session");
      if (!id) {
        id = crypto.randomUUID();
        localStorage.setItem("tb3-session", id);
      }
      return id;
    } catch (_) {
      // Private windows can block storage; a per-page id still works, it just resets on reload.
      return sessionId.fallback ||= crypto.randomUUID();
    }
  }
  const SESSION = sessionId();

  function computeView(bounds) {
    const pad = 0.6;
    const [x1, y1, x2, y2] = bounds;
    const w = x2 - x1 + 2 * pad;
    const h = y2 - y1 + 2 * pad;
    const scale = Math.min(canvas.width / w, canvas.height / h);
    const ox = canvas.width / 2 - ((x1 + x2) / 2) * scale;
    const oy = canvas.height / 2 + ((y1 + y2) / 2) * scale;
    return { scale, ox, oy };
  }

  const toPx = (x, y) => [view.ox + x * view.scale, view.oy - y * view.scale];

  function draw() {
    const c = colors();
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    if (!state) return;
    if (!view || view.key !== state.world) {
      view = { ...computeView(state.bounds), key: state.world };
    }

    // Trail
    if (state.trail.length > 1) {
      ctx.strokeStyle = c.trail;
      ctx.lineWidth = 2;
      ctx.beginPath();
      state.trail.forEach(([x, y], i) => {
        const [px, py] = toPx(x, y);
        if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
      });
      ctx.stroke();
    }

    // Lidar beams: a faint ray per beam, ending at the hit or at the lidar range
    const [rx, ry] = toPx(state.x, state.y);
    ctx.strokeStyle = c.beam;
    ctx.lineWidth = 1;
    for (const [deg, d] of state.beams) {
      const angle = state.yaw + (deg * Math.PI) / 180;
      const len = d === null ? LIDAR_RANGE : d;
      const [ex, ey] = toPx(state.x + len * Math.cos(angle), state.y + len * Math.sin(angle));
      ctx.beginPath();
      ctx.moveTo(rx, ry);
      ctx.lineTo(ex, ey);
      ctx.stroke();
    }

    // Walls
    ctx.strokeStyle = c.wall;
    ctx.lineWidth = 3;
    ctx.lineCap = "round";
    for (const [x1, y1, x2, y2] of state.walls) {
      const [ax, ay] = toPx(x1, y1);
      const [bx, by] = toPx(x2, y2);
      ctx.beginPath();
      ctx.moveTo(ax, ay);
      ctx.lineTo(bx, by);
      ctx.stroke();
    }

    // Robot body and heading
    const radius = ROBOT_RADIUS * view.scale;
    ctx.fillStyle = c.robot;
    ctx.beginPath();
    ctx.arc(rx, ry, Math.max(radius, 6), 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = "#ffffff";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(rx, ry);
    ctx.lineTo(rx + Math.cos(-state.yaw) * (radius + 8), ry + Math.sin(-state.yaw) * (radius + 8));
    ctx.stroke();
  }

  function updatePose() {
    if (!state) return;
    const p = state.pose;
    const noWalls = state.walls.length === 0 ? " · No walls in this world" : "";
    pose.textContent =
      `Position: x ${p.x.toFixed(2)} m, y ${p.y.toFixed(2)} m · Heading: ${p.heading_rad.toFixed(2)} rad${noWalls}`;
  }

  async function poll() {
    try {
      const res = await fetch(`/api/state?session=${SESSION}`);
      if (res.ok) {
        state = await res.json();
        if (worldSelect.value !== state.world) worldSelect.value = state.world;
        updatePose();
        draw();
      }
    } catch (_) {
      pose.textContent = "Lost connection to the server. Retrying…";
    }
  }

  function addMessage(text, kind) {
    const el = document.createElement("div");
    el.className = `msg ${kind}`;
    el.textContent = text;
    log.appendChild(el);
    log.scrollTop = log.scrollHeight;
    return el;
  }

  function showNotice(text) {
    notice.textContent = text;
    notice.hidden = !text;
  }

  async function readStream(res, bubble) {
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
        const event = JSON.parse(line.slice(6));
        if (event.type === "text") {
          bubble.textContent += event.text;
          log.scrollTop = log.scrollHeight;
        } else if (event.type === "error") {
          bubble.className = "msg error";
          bubble.textContent = event.message;
        }
      }
    }
    if (!bubble.textContent) bubble.remove();
  }

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    input.value = "";
    showNotice("");
    addMessage(text, "user");
    const bubble = addMessage("", "bot");
    send.disabled = true;
    try {
      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session: SESSION, message: text }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        bubble.remove();
        showNotice(body.error || "Could not send the message.");
        return;
      }
      await readStream(res, bubble);
    } catch (_) {
      bubble.remove();
      showNotice("Could not reach the server. Check your connection and try again.");
    } finally {
      send.disabled = false;
      input.focus();
      poll();
    }
  });

  worldSelect.addEventListener("change", async () => {
    showNotice("");
    const res = await fetch("/api/world", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session: SESSION, world: worldSelect.value }),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      showNotice(body.error || "Could not change the world.");
      worldSelect.value = state ? state.world : "house";
      return;
    }
    state = await res.json();
    view = null;
    addMessage(`Switched to ${worldSelect.options[worldSelect.selectedIndex].text}.`, "system");
    updatePose();
    draw();
  });

  stopButton.addEventListener("click", () => {
    fetch("/api/stop", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session: SESSION }),
    });
  });

  window.addEventListener("resize", draw);
  poll();
  setInterval(poll, 200);
})();
