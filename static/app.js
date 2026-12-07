(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const numberFmt = new Intl.NumberFormat("ru-RU", {
    maximumFractionDigits: 1,
  });
  const integerFmt = new Intl.NumberFormat("ru-RU", {
    maximumFractionDigits: 0,
  });
  const timeFmt = new Intl.DateTimeFormat("ru-RU", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
  const shortTimeFmt = new Intl.DateTimeFormat("ru-RU", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
  const dateFmt = new Intl.DateTimeFormat("ru-RU", {
    weekday: "short",
    day: "numeric",
    month: "short",
  });

  const DEFAULT_HOSTS = ["google.com", "deepseek.com", "8.8.8.8"];
  const SPARK_POINTS = 60;
  const RANGE_POINTS = 240;
  const MAX_EVENTS = 12;
  const THEMES = ["dark", "light", "auto"];

  const state = {
    theme: "dark",
    rangeMinutes: 60,
    settings: null,
    lastSnapshot: null,
    lastMethods: "",
    lastTimestamp: 0,
    lastMessageAt: 0,
    historyTimer: null,
    historyData: null,
    historyHover: null,
    events: [],
  };

  const pingRows = new Map();

  // -----------------------------------------------------------------------
  // Utilities
  // -----------------------------------------------------------------------

  const clamp = (value, min, max) => Math.min(max, Math.max(min, value));

  function plural(n, one, few, many) {
    const abs = Math.abs(n) % 100;
    const last = abs % 10;
    if (abs > 10 && abs < 20) return many;
    if (last > 1 && last < 5) return few;
    if (last === 1) return one;
    return many;
  }

  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, (char) => {
      switch (char) {
        case "&": return "&amp;";
        case "<": return "&lt;";
        case ">": return "&gt;";
        case '"': return "&quot;";
        default: return "&#39;";
      }
    });
  }

  function formatSize(bytes) {
    if (!Number.isFinite(bytes) || bytes < 0) return "—";
    const gb = bytes / 1024 ** 3;
    if (gb >= 1024) return `${numberFmt.format(gb / 1024)} ТБ`;
    if (gb >= 100) return `${integerFmt.format(gb)} ГБ`;
    if (gb >= 1) return `${numberFmt.format(gb)} ГБ`;
    return `${integerFmt.format(bytes / 1024 ** 2)} МБ`;
  }

  function formatBytesShort(bytes) {
    if (!Number.isFinite(bytes) || bytes < 0) return "—";
    if (bytes >= 1024 ** 4) return `${numberFmt.format(bytes / 1024 ** 4)} ТБ`;
    if (bytes >= 1024 ** 3) return `${numberFmt.format(bytes / 1024 ** 3)} ГБ`;
    if (bytes >= 1024 ** 2) return `${numberFmt.format(bytes / 1024 ** 2)} МБ`;
    if (bytes >= 1024) return `${integerFmt.format(bytes / 1024)} КБ`;
    return `${integerFmt.format(bytes)} Б`;
  }

  function formatRate(bytesPerSecond) {
    if (!Number.isFinite(bytesPerSecond)) return "—";
    return `${formatBytesShort(bytesPerSecond)}/с`;
  }

  function formatProcessMemory(mb) {
    if (!Number.isFinite(mb)) return "—";
    if (mb >= 1024) return `${numberFmt.format(mb / 1024)} ГБ`;
    if (mb >= 100) return `${integerFmt.format(mb)} МБ`;
    return `${numberFmt.format(mb)} МБ`;
  }

  function formatUptime(seconds) {
    if (!Number.isFinite(seconds) || seconds < 0) return "—";
    const total = Math.floor(seconds);
    const days = Math.floor(total / 86400);
    const hours = Math.floor((total % 86400) / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    const secs = total % 60;
    if (days > 0) return `${days}д ${hours}ч`;
    if (hours > 0) return `${hours}ч ${minutes}м`;
    if (minutes > 0) return `${minutes}м ${secs}с`;
    return `${secs}с`;
  }

  function formatLatency(ms) {
    if (!Number.isFinite(ms)) return "—";
    if (ms < 10) return numberFmt.format(ms);
    return integerFmt.format(Math.round(ms));
  }

  function average(values) {
    const valid = values.filter((value) => Number.isFinite(value));
    if (!valid.length) return null;
    return valid.reduce((sum, value) => sum + value, 0) / valid.length;
  }

  function cssVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function withAlpha(hex, alpha) {
    const value = hex.replace("#", "");
    if (value.length !== 6) return hex;
    const r = parseInt(value.slice(0, 2), 16);
    const g = parseInt(value.slice(2, 4), 16);
    const b = parseInt(value.slice(4, 6), 16);
    return `rgba(${r}, ${g}, ${b}, ${alpha})`;
  }

  function cpuMode(percent) {
    if (percent >= 85) return { label: "Пик", className: "is-hot" };
    if (percent >= 60) return { label: "Высокая", className: "is-warn" };
    if (percent >= 25) return { label: "Средняя", className: "" };
    return { label: "Покой", className: "" };
  }

  function processHue(name) {
    let hash = 0;
    for (let i = 0; i < name.length; i += 1) {
      hash = (hash * 31 + name.charCodeAt(i)) % 360;
    }
    return hash;
  }

  async function api(path, options = {}) {
    const response = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    let payload = null;
    try {
      payload = await response.json();
    } catch (error) {
      payload = null;
    }
    if (!response.ok) {
      const message =
        (payload && payload.error) || `HTTP ${response.status}`;
      throw new Error(message);
    }
    return payload;
  }

  // -----------------------------------------------------------------------
  // Theme
  // -----------------------------------------------------------------------

  const systemLight = window.matchMedia("(prefers-color-scheme: light)");

  function applyTheme(choice) {
    state.theme = THEMES.includes(choice) ? choice : "dark";
    const resolved =
      state.theme === "auto"
        ? systemLight.matches ? "light" : "dark"
        : state.theme;
    document.documentElement.setAttribute("data-theme", resolved);
    document.documentElement.setAttribute("data-theme-choice", state.theme);
    try {
      window.localStorage.setItem("pulse-theme", state.theme);
    } catch (error) {
      /* storage may be disabled */
    }
    const button = $("themeButton");
    button.title = `Тема: ${state.theme === "auto" ? "авто" : state.theme === "light" ? "светлая" : "тёмная"}`;
    document
      .querySelectorAll("[data-theme-choice]")
      .forEach((node) => {
        if (node.closest("#themeSegmented")) {
          node.setAttribute(
            "aria-pressed",
            String(node.dataset.themeChoice === state.theme)
          );
        }
      });
    redrawEverything();
  }

  function redrawEverything() {
    cpuSpark.draw();
    ramSpark.draw();
    gpuSpark.draw();
    if (state.historyData) drawHistory();
  }

  $("themeButton").addEventListener("click", () => {
    const order = ["dark", "light", "auto"];
    const next = order[(order.indexOf(state.theme) + 1) % order.length];
    applyTheme(next);
    toast("ok", "Тема", `Переключено: ${next === "auto" ? "авто" : next === "light" ? "светлая" : "тёмная"}`, 1800);
  });

  systemLight.addEventListener("change", () => {
    if (state.theme === "auto") applyTheme("auto");
  });

  // -----------------------------------------------------------------------
  // Toasts
  // -----------------------------------------------------------------------

  function toast(kind, title, message, duration = 5200) {
    const stack = $("toastStack");
    const node = document.createElement("div");
    node.className = "toast";
    node.dataset.kind = kind;
    node.setAttribute("role", kind === "error" ? "alert" : "status");
    node.innerHTML = `
      <span class="toast-icon" aria-hidden="true"></span>
      <div class="toast-copy"><b></b><span></span></div>`;
    node.querySelector("b").textContent = title;
    node.querySelector(".toast-copy span").textContent = message;
    stack.append(node);
    while (stack.children.length > 4) stack.firstElementChild.remove();
    window.setTimeout(() => {
      node.classList.add("is-leaving");
      window.setTimeout(() => node.remove(), 260);
    }, duration);
  }

  function notifyDesktop(title, body) {
    if (!state.settings || !state.settings.desktop_notifications) return;
    if (!("Notification" in window) || Notification.permission !== "granted") return;
    try {
      new Notification(title, { body, icon: "/static/icon-512.png", tag: "pulse" });
    } catch (error) {
      /* ignore */
    }
  }

  // -----------------------------------------------------------------------
  // Sparklines
  // -----------------------------------------------------------------------

  class Sparkline {
    constructor(canvas, color) {
      this.canvas = canvas;
      this.ctx = canvas.getContext("2d");
      this.color = color;
      this.data = [];
      if ("ResizeObserver" in window) {
        this.resizeObserver = new ResizeObserver(() => this.draw());
        this.resizeObserver.observe(canvas.parentElement);
      } else {
        window.addEventListener("resize", () => this.draw());
      }
    }

    setColor(color) {
      if (color !== this.color) {
        this.color = color;
        this.draw();
      }
    }

    setData(values) {
      this.data = values.slice(-SPARK_POINTS);
      this.draw();
    }

    push(value) {
      if (!Number.isFinite(value)) return;
      this.data.push(clamp(value, 0, 100));
      if (this.data.length > SPARK_POINTS) this.data.shift();
      this.draw();
    }

    draw() {
      const rect = this.canvas.getBoundingClientRect();
      if (!rect.width || !rect.height) return;

      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const pixelWidth = Math.round(rect.width * dpr);
      const pixelHeight = Math.round(rect.height * dpr);
      if (this.canvas.width !== pixelWidth || this.canvas.height !== pixelHeight) {
        this.canvas.width = pixelWidth;
        this.canvas.height = pixelHeight;
      }

      const ctx = this.ctx;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, rect.width, rect.height);

      ctx.lineWidth = 1;
      ctx.strokeStyle = cssVar("--line") || "rgba(148,163,184,0.1)";
      for (let i = 1; i < 4; i += 1) {
        const y = (rect.height / 4) * i + 0.5;
        ctx.beginPath();
        ctx.moveTo(0, y);
        ctx.lineTo(rect.width, y);
        ctx.stroke();
      }

      if (!this.data.length) return;

      const top = 4;
      const bottom = rect.height - 3;
      const usable = Math.max(1, bottom - top);
      const pointGap =
        this.data.length > 1 ? rect.width / (this.data.length - 1) : rect.width;
      const points = this.data.map((value, index) => ({
        x: this.data.length === 1 ? rect.width : index * pointGap,
        y: bottom - (value / 100) * usable,
      }));

      const gradient = ctx.createLinearGradient(0, top, 0, bottom);
      gradient.addColorStop(0, withAlpha(this.color, 0.18));
      gradient.addColorStop(1, withAlpha(this.color, 0));

      ctx.beginPath();
      ctx.moveTo(points[0].x, bottom);
      for (const point of points) ctx.lineTo(point.x, point.y);
      ctx.lineTo(points[points.length - 1].x, bottom);
      ctx.closePath();
      ctx.fillStyle = gradient;
      ctx.fill();

      ctx.beginPath();
      points.forEach((point, index) => {
        if (index === 0) ctx.moveTo(point.x, point.y);
        else ctx.lineTo(point.x, point.y);
      });
      ctx.strokeStyle = this.color;
      ctx.lineWidth = 1.6;
      ctx.lineJoin = "round";
      ctx.lineCap = "round";
      ctx.shadowColor = withAlpha(this.color, 0.6);
      ctx.shadowBlur = 6;
      ctx.stroke();
      ctx.shadowBlur = 0;

      const last = points[points.length - 1];
      ctx.beginPath();
      ctx.arc(last.x, last.y, 2, 0, Math.PI * 2);
      ctx.fillStyle = this.color;
      ctx.fill();
    }
  }

  const cpuSpark = new Sparkline($("cpuSpark"), "#5eead4");
  const ramSpark = new Sparkline($("ramSpark"), "#38bdf8");
  const gpuSpark = new Sparkline($("gpuSpark"), "#a78bfa");

  // -----------------------------------------------------------------------
  // Renderers
  // -----------------------------------------------------------------------

  function setConnection(stateName, label) {
    const el = $("connection");
    el.dataset.state = stateName;
    $("connectionLabel").textContent = label;
  }

  function updateClock() {
    const now = new Date();
    $("clockTime").textContent = timeFmt.format(now);
    $("clockDate").textContent = dateFmt.format(now).replace(/\.$/, "");
  }

  function renderCores(values) {
    const grid = $("coreGrid");
    if (grid.children.length !== values.length) {
      grid.replaceChildren();
      for (let index = 0; index < values.length; index += 1) {
        const bar = document.createElement("span");
        bar.className = "core";
        const fill = document.createElement("i");
        fill.className = "core-fill";
        bar.append(fill);
        grid.append(bar);
      }
    }

    values.forEach((value, index) => {
      const bar = grid.children[index];
      const fill = bar.firstElementChild;
      const normalized = clamp(Number(value) || 0, 0, 100);
      fill.style.height = `${Math.max(4, normalized)}%`;
      bar.classList.toggle("is-warn", normalized >= 60 && normalized < 85);
      bar.classList.toggle("is-hot", normalized >= 85);
      bar.title = `Ядро ${index + 1}: ${numberFmt.format(normalized)}%`;
    });

    $("coreCaption").textContent =
      `${values.length} ${plural(values.length, "поток", "потока", "потоков")}`;
  }

  function renderCpu(cpu) {
    const percent = clamp(Number(cpu.percent) || 0, 0, 100);
    const mode = cpuMode(percent);
    const card = document.querySelector(".cpu-card");

    $("cpuPercent").textContent = integerFmt.format(percent);
    $("cpuRing").style.strokeDashoffset = String(100 - percent);

    const physical = cpu.physical_cores || cpu.cores;
    $("cpuCores").textContent =
      physical === cpu.cores ? String(cpu.cores) : `${physical} / ${cpu.cores}`;

    const perCore = Array.isArray(cpu.per_core) ? cpu.per_core : [];
    const peak = perCore.length ? Math.max(...perCore) : 0;
    $("cpuPeak").textContent = `${integerFmt.format(peak)}%`;
    $("cpuState").textContent = mode.label;
    $("cpuState").className = `state ${mode.className}`.trim();

    card.classList.toggle("is-warn", mode.className === "is-warn");
    card.classList.toggle("is-hot", mode.className === "is-hot");
    cpuSpark.setColor(colorForLoad(percent, cssVar("--teal") || "#5eead4"));
    renderCores(perCore);
  }

  function colorForLoad(percent, base) {
    if (percent >= 85) return cssVar("--red") || "#fb7185";
    if (percent >= 60) return cssVar("--amber") || "#fbbf24";
    return base;
  }

  function renderMemory(memory) {
    const percent = clamp(Number(memory.percent) || 0, 0, 100);
    const card = document.querySelector(".ram-card");

    $("ramPercent").textContent = integerFmt.format(percent);
    $("ramUsed").textContent = formatSize(memory.used);
    $("ramFree").textContent = formatSize(memory.available);
    $("ramTotal").textContent = formatSize(memory.total);
    $("ramChip").textContent = formatSize(memory.total);
    $("ramBar").style.width = `${percent}%`;

    const isHot = percent >= 90;
    const isWarn = percent >= 75;
    card.classList.toggle("is-warn", isWarn && !isHot);
    card.classList.toggle("is-hot", isHot);
    ramSpark.setColor(
      isHot
        ? cssVar("--red") || "#fb7185"
        : isWarn
          ? cssVar("--amber") || "#fbbf24"
          : cssVar("--cyan") || "#38bdf8"
    );
  }

  function renderGpu(gpu) {
    if (!gpu) return;

    const card = document.querySelector(".gpu-card");
    const available = gpu.available === true;
    const pending = gpu.available === null || gpu.available === undefined;
    const name = gpu.name || (pending ? "Определение…" : "Видеокарта не найдена");
    const vendor = gpu.vendor || (pending ? "GPU" : "—");

    $("gpuName").textContent = name;
    $("gpuName").title = name;
    $("gpuVendor").textContent = vendor;
    $("gpuNote").textContent =
      gpu.note || (available ? "Датчики доступны" : "Нет данных");
    card.classList.toggle("is-unavailable", !available);

    const percent = Number.isFinite(gpu.utilization)
      ? clamp(gpu.utilization, 0, 100)
      : null;
    const temperature = Number.isFinite(gpu.temperature) ? gpu.temperature : null;
    const memoryTemp = Number.isFinite(gpu.temperature_memory)
      ? gpu.temperature_memory
      : null;
    const fan = Number.isFinite(gpu.fan_percent) ? gpu.fan_percent : null;
    const power = Number.isFinite(gpu.power_w) ? gpu.power_w : null;
    const powerLimit = Number.isFinite(gpu.power_limit_w)
      ? gpu.power_limit_w
      : null;
    const vramUsed = Number.isFinite(gpu.vram_used) ? gpu.vram_used : null;
    const vramTotal =
      Number.isFinite(gpu.vram_total) && gpu.vram_total > 0
        ? gpu.vram_total
        : null;

    $("gpuPercent").textContent =
      percent === null ? "—" : integerFmt.format(percent);
    $("gpuTemp").textContent =
      temperature === null ? "—" : integerFmt.format(Math.round(temperature));

    const temperatureBox = $("gpuTemp").parentElement;
    temperatureBox.classList.toggle(
      "is-warn",
      temperature !== null && temperature >= 75 && temperature < 85
    );
    temperatureBox.classList.toggle(
      "is-hot",
      temperature !== null && temperature >= 85
    );

    $("gpuFan").textContent = fan === null ? "—" : `${integerFmt.format(fan)}%`;
    $("gpuPower").textContent =
      power === null
        ? "—"
        : powerLimit === null
          ? `${integerFmt.format(power)} Вт`
          : `${integerFmt.format(power)} / ${integerFmt.format(powerLimit)} Вт`;
    $("gpuPower").title = $("gpuPower").textContent;
    $("gpuMemTemp").textContent =
      memoryTemp === null ? "—" : `${integerFmt.format(Math.round(memoryTemp))}°`;

    let vramText = "н/д";
    let vramPercent = 0;
    if (vramUsed !== null && vramTotal !== null) {
      vramText = `${formatSize(vramUsed)} / ${formatSize(vramTotal)}`;
      vramPercent = clamp((vramUsed / vramTotal) * 100, 0, 100);
    } else if (vramTotal !== null) {
      vramText = `н/д / ${formatSize(vramTotal)}`;
    } else if (vramUsed !== null) {
      vramText = `${formatSize(vramUsed)} / н/д`;
    }
    $("gpuVram").textContent = vramText;
    $("gpuVramBar").style.width = `${vramPercent}%`;

    gpuSpark.setColor(
      temperature !== null && temperature >= 85
        ? cssVar("--red") || "#fb7185"
        : temperature !== null && temperature >= 75
          ? cssVar("--amber") || "#fbbf24"
          : cssVar("--violet") || "#a78bfa"
    );
  }

  function ensurePingRows(pings) {
    const hosts = pings.map((ping) => ping.host).join("|");
    const currentHosts = [...pingRows.keys()].join("|");
    if (hosts === currentHosts) return;

    const list = $("pingList");
    list.replaceChildren();
    pingRows.clear();

    for (const ping of pings) {
      const row = document.createElement("div");
      row.className = "ping-row";
      row.dataset.status = "pending";
      row.innerHTML = `
        <div class="ping-id">
          <span class="ping-dot" aria-hidden="true"></span>
          <div class="ping-meta">
            <span class="ping-host"></span>
            <span class="ping-ip">определение…</span>
          </div>
        </div>
        <div class="ping-latency">
          <span class="ping-ms">···</span>
          <span class="ping-unit"></span>
          <span class="ping-method"></span>
        </div>`;

      row.querySelector(".ping-host").textContent = ping.host;
      list.append(row);
      pingRows.set(ping.host, {
        row,
        ip: row.querySelector(".ping-ip"),
        ms: row.querySelector(".ping-ms"),
        unit: row.querySelector(".ping-unit"),
        method: row.querySelector(".ping-method"),
      });
    }
  }

  function renderPings(pings) {
    ensurePingRows(pings);

    for (const ping of pings) {
      const nodes = pingRows.get(ping.host);
      if (!nodes) continue;
      const { row, ip, ms, unit, method } = nodes;

      ip.textContent =
        ping.status === "dns" ? "DNS не разрешён" : ping.ip || "—";

      if (ping.status === "ok") {
        row.dataset.status = "ok";
        ms.textContent = formatLatency(ping.latency_ms);
        unit.textContent = "ms";
        method.textContent = ping.method === "tcp" ? "TCP" : "ICMP";
        method.title =
          ping.method === "tcp"
            ? "ICMP недоступен — измерено TCP-подключение"
            : "Измерено ICMP echo-запросом";
        row.setAttribute(
          "aria-label",
          `${ping.host}: ${formatLatency(ping.latency_ms)} миллисекунд, метод ${method.textContent}`
        );
      } else if (ping.status === "pending") {
        row.dataset.status = "pending";
        ms.textContent = "···";
        unit.textContent = "";
        method.textContent = "";
      } else {
        row.dataset.status = ping.status === "dns" ? "dns" : "fail";
        ms.textContent = ping.status === "dns" ? "DNS" : "нет ответа";
        unit.textContent = "";
        method.textContent = "";
        row.setAttribute("aria-label", `${ping.host}: нет ответа`);
      }
    }

    const resolved = pings.filter((ping) => ping.status === "ok");
    const methods = resolved.map((ping) => ping.method).sort().join(",");
    if (methods !== state.lastMethods) {
      state.lastMethods = methods;
      const note = $("pingFoot").lastElementChild;
      if (resolved.length && resolved.every((ping) => ping.method === "tcp")) {
        note.textContent = "ICMP заблокирован → TCP 443";
      } else if (resolved.some((ping) => ping.method === "icmp")) {
        note.textContent = "ICMP · TCP-фолбэк";
      } else {
        note.textContent = "при блокировке — TCP 443";
      }
    }
  }

  function renderNetwork(network, sockets) {
    if (!network) return;
    $("netChip").textContent = network.interface
      ? `↓ ${formatRate(network.down_bps)}`
      : "нет данных";
    $("netDown").textContent = formatBytesShort(network.total_down);
    $("netUp").textContent = formatBytesShort(network.total_up);
    $("netDown").title = `${integerFmt.format(network.total_down)} байт`;
    $("netUp").title = `${integerFmt.format(network.total_up)} байт`;
    $("netSockets").textContent = sockets && Number.isFinite(sockets.established)
      ? `${integerFmt.format(sockets.established)} / ${integerFmt.format(sockets.listening)}`
      : "—";
    $("netIp").textContent = network.lan_ip || "—";
    $("netChip").title = network.interface
      ? `${network.interface}: ↓ ${formatRate(network.down_bps)}, ↑ ${formatRate(network.up_bps)}`
      : "";
  }

  function renderProcesses(processes, processCount) {
    const body = $("processBody");
    const count = Number(processCount) || 0;
    $("procCount").textContent =
      `${integerFmt.format(count)} ${plural(count, "процесс", "процесса", "процессов")}`;

    if (!processes.length) {
      body.innerHTML =
        '<tr class="empty-row"><td colspan="4">Нет доступных процессов</td></tr>';
      return;
    }

    const peakCpu = Math.max(0.1, ...processes.map((proc) => Number(proc.cpu) || 0));
    body.innerHTML = processes
      .map((proc, index) => {
        const name = String(proc.name || "unknown");
        const cpu = Number(proc.cpu) || 0;
        const hue = processHue(name);
        const barWidth = clamp((cpu / peakCpu) * 100, 0, 100);
        const initial = escapeHtml(name.charAt(0).toUpperCase() || "?");
        return `
          <tr>
            <td class="rank-col"><span class="proc-rank">${String(index + 1).padStart(2, "0")}</span></td>
            <td>
              <div class="proc-ident">
                <span class="proc-icon" style="--proc-hue:${hue}" aria-hidden="true">${initial}</span>
                <div class="proc-copy">
                  <span class="proc-name" title="${escapeHtml(name)}">${escapeHtml(name)}</span>
                  <span class="proc-pid">PID ${integerFmt.format(proc.pid)}</span>
                </div>
              </div>
            </td>
            <td class="num-col">
              <div class="cpu-cell">
                <span class="cpu-value">${numberFmt.format(cpu)}%</span>
                <span class="cpu-bar" aria-hidden="true"><i style="width:${barWidth}%"></i></span>
              </div>
            </td>
            <td class="num-col ram-col">
              <span class="mem-value">${formatProcessMemory(proc.mem_mb)}</span>
            </td>
          </tr>`;
      })
      .join("");
  }

  function renderDisks(disks) {
    const list = $("diskList");
    const count = disks.length;
    const totalFree = disks.reduce(
      (sum, disk) => sum + (Number(disk.free) || 0),
      0
    );
    $("diskCount").textContent = count
      ? `${count} ${plural(count, "диск", "диска", "дисков")}`
      : "—";
    $("diskFreeTotal").textContent = count ? formatSize(totalFree) : "—";

    if (!count) {
      list.innerHTML = '<div class="empty-state">Диски не найдены</div>';
      return;
    }

    list.innerHTML = disks
      .map((disk) => {
        const percent = clamp(Number(disk.percent) || 0, 0, 100);
        const level = percent >= 90 ? "hot" : percent >= 75 ? "warn" : "normal";
        const name = String(disk.name || disk.mount || "?");
        return `
          <div class="disk-item" data-level="${level}">
            <div class="disk-top">
              <div class="disk-id">
                <span class="disk-letter">${escapeHtml(name)}</span>
                <div>
                  <span class="disk-name">${escapeHtml(name)}</span>
                  <span class="disk-meta">${escapeHtml(disk.fstype || "—")}</span>
                </div>
              </div>
              <div class="disk-free">
                <span>свободно</span>
                <b>${formatSize(disk.free)}</b>
              </div>
            </div>
            <div class="disk-meter" aria-hidden="true"><i style="width:${percent}%"></i></div>
            <div class="disk-bottom">
              <span>${formatSize(disk.used)} из ${formatSize(disk.total)}</span>
              <b>${numberFmt.format(percent)}%</b>
            </div>
          </div>`;
      })
      .join("");
  }

  function renderServerMeta(system) {
    if (!system) return;
    const parts = [];
    if (system.app_version) parts.push(`PULSE ${system.app_version}`);
    if (system.python) parts.push(`Python ${system.python}`);
    if (system.port) parts.push(`порт ${system.port}`);
    if (system.pid) parts.push(`PID ${system.pid}`);
    $("serverMeta").textContent = parts.join(" · ");
  }

  // -----------------------------------------------------------------------
  // Snapshot handling
  // -----------------------------------------------------------------------

  function applySnapshot(data) {
    if (!data || !data.cpu || !data.memory || !data.system) return;
    state.lastMessageAt = Date.now();

    const isFresh = data.ts !== state.lastTimestamp;
    if (isFresh) state.lastTimestamp = data.ts;
    state.lastSnapshot = data;

    $("hostname").textContent = data.system.hostname || "—";
    $("osName").textContent = data.system.os || "—";
    $("uptime").textContent = formatUptime(data.system.uptime_sec);
    renderServerMeta(data.system);

    const cpuModel = data.system.cpu_model || "CPU";
    const cpuModelEl = $("cpuModel");
    if (cpuModelEl.textContent !== cpuModel) {
      cpuModelEl.textContent = cpuModel;
      cpuModelEl.title = cpuModel;
    }

    renderCpu(data.cpu);
    renderMemory(data.memory);
    renderGpu(data.gpu);
    renderPings(Array.isArray(data.pings) ? data.pings : []);
    renderNetwork(data.network, data.sockets);
    renderProcesses(
      Array.isArray(data.processes) ? data.processes : [],
      data.process_count
    );
    renderDisks(Array.isArray(data.disks) ? data.disks : []);

    if (Array.isArray(data.sparklines) && isFresh) {
      cpuSpark.setData(data.sparklines.cpu || []);
      ramSpark.setData(data.sparklines.ram || []);
      gpuSpark.setData(data.sparklines.gpu || []);
    }

    if (data.settings && !state.settings) {
      state.settings = data.settings;
      syncSettingsForm();
    }

    $("lastUpdate").textContent = `обновлено ${timeFmt.format(new Date(data.ts))}`;

    if (isFresh && state.historyData) scheduleHistoryRefresh();
  }

  // -----------------------------------------------------------------------
  // History chart
  // -----------------------------------------------------------------------

  function historyCanvas() {
    return $("historyChart");
  }

  function drawHistory() {
    const canvas = historyCanvas();
    const wrap = $("historyChartWrap");
    const rect = wrap.getBoundingClientRect();
    if (!rect.width || !rect.height) return;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const width = rect.width;
    const height = rect.height;
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);

    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);

    const data = state.historyData;
    const padTop = 8;
    const padBottom = 10;
    const plotHeight = height - padTop - padBottom;
    const plotBottom = padTop + plotHeight;

    // Grid
    ctx.lineWidth = 1;
    ctx.strokeStyle = cssVar("--line") || "rgba(148,163,184,0.1)";
    for (let i = 0; i <= 4; i += 1) {
      const y = padTop + (plotHeight / 4) * i + 0.5;
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(width, y);
      ctx.stroke();
    }

    if (!data || !data.points || !data.points.ts || data.points.ts.length < 2) {
      ctx.fillStyle = cssVar("--dim") || "#5e6c80";
      ctx.font = "10px 'Cascadia Mono', Consolas, monospace";
      ctx.textAlign = "center";
      ctx.fillText("История пока собирается…", width / 2, height / 2);
      return;
    }

    const points = data.points;
    const count = points.ts.length;
    const xAt = (index) => (index / Math.max(1, count - 1)) * width;
    const yAt = (percent) => plotBottom - (percent / 100) * plotHeight;

    // Network (right axis, scaled to the maximum in range).
    const netMax = Math.max(
      1,
      ...(points.down || []).concat(points.up || []).map((value) => value || 0)
    );
    const netY = (value) => plotBottom - (value / netMax) * plotHeight * 0.85;

    const netColor = cssVar("--amber") || "#fbbf24";
    ctx.strokeStyle = withAlpha(netColor, 0.55);
    ctx.lineWidth = 1;
    ctx.setLineDash([3, 3]);
    ctx.beginPath();
    (points.down || []).forEach((value, index) => {
      const y = netY(value || 0);
      if (index === 0) ctx.moveTo(xAt(index), y);
      else ctx.lineTo(xAt(index), y);
    });
    ctx.stroke();
    ctx.setLineDash([]);

    const series = [
      { key: "cpu", color: cssVar("--teal") || "#5eead4", width: 1.8 },
      { key: "ram", color: cssVar("--cyan") || "#38bdf8", width: 1.6 },
      { key: "gpu", color: cssVar("--violet") || "#a78bfa", width: 1.5 },
    ];

    for (const item of series) {
      const values = points[item.key] || [];
      if (!values.length) continue;
      const gradient = ctx.createLinearGradient(0, padTop, 0, plotBottom);
      gradient.addColorStop(0, withAlpha(item.color, 0.16));
      gradient.addColorStop(1, withAlpha(item.color, 0));
      ctx.beginPath();
      let started = false;
      values.forEach((value, index) => {
        if (value === null || !Number.isFinite(value)) return;
        const x = xAt(index);
        const y = yAt(clamp(value, 0, 100));
        if (!started) {
          ctx.moveTo(x, y);
          started = true;
        } else {
          ctx.lineTo(x, y);
        }
      });
      if (!started) continue;
      const lastValue = [...values].reverse().find((value) => Number.isFinite(value));
      const lastIndex = values.lastIndexOf(lastValue);
      ctx.lineTo(xAt(lastIndex), plotBottom);
      ctx.lineTo(xAt(values.findIndex((value) => Number.isFinite(value))), plotBottom);
      ctx.closePath();
      ctx.fillStyle = gradient;
      ctx.fill();

      ctx.beginPath();
      started = false;
      values.forEach((value, index) => {
        if (value === null || !Number.isFinite(value)) {
          started = false;
          return;
        }
        const x = xAt(index);
        const y = yAt(clamp(value, 0, 100));
        if (!started) {
          ctx.moveTo(x, y);
          started = true;
        } else {
          ctx.lineTo(x, y);
        }
      });
      ctx.strokeStyle = item.color;
      ctx.lineWidth = item.width;
      ctx.lineJoin = "round";
      ctx.stroke();
    }

    // Hover crosshair
    if (state.historyHover !== null) {
      const index = state.historyHover;
      const x = xAt(index);
      ctx.strokeStyle = cssVar("--line-strong") || "rgba(148,163,184,0.17)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x, padTop);
      ctx.lineTo(x, plotBottom);
      ctx.stroke();
      for (const item of series) {
        const value = (points[item.key] || [])[index];
        if (!Number.isFinite(value)) continue;
        ctx.beginPath();
        ctx.arc(x, yAt(clamp(value, 0, 100)), 3, 0, Math.PI * 2);
        ctx.fillStyle = item.color;
        ctx.fill();
        ctx.strokeStyle = cssVar("--panel") || "#0b1119";
        ctx.lineWidth = 1.5;
        ctx.stroke();
      }
    }

    renderHistoryAxis(points.ts);
  }

  function renderHistoryAxis(timestamps) {
    const axis = $("historyAxis");
    if (!timestamps || timestamps.length < 2) {
      axis.textContent = "";
      return;
    }
    const first = new Date(timestamps[0]);
    const last = new Date(timestamps[timestamps.length - 1]);
    const longRange = state.rangeMinutes > 360;
    const label = (date) =>
      longRange
        ? `${date.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit" })} ${shortTimeFmt.format(date)}`
        : shortTimeFmt.format(date);
    axis.innerHTML = `<span>${label(first)}</span><span>${label(last)}</span>`;
  }

  function updateHistoryTooltip(index) {
    const tooltip = $("historyTooltip");
    const wrap = $("historyChartWrap");
    const data = state.historyData;
    if (!data || !data.points || index === null || index < 0 || index >= data.points.ts.length) {
      tooltip.hidden = true;
      tooltip.setAttribute("hidden", "");
      state.historyHover = null;
      drawHistory();
      return;
    }

    state.historyHover = index;
    const points = data.points;
    const time = new Date(points.ts[index]);
    const value = (key) => {
      const item = (points[key] || [])[index];
      return Number.isFinite(item) ? `${integerFmt.format(item)}%` : "—";
    };
    const down = (points.bytes_down || [])[index];
    const up = (points.bytes_up || [])[index];

    tooltip.innerHTML = `
      <span class="tt-time">${shortTimeFmt.format(time)}${state.rangeMinutes > 360 ? " · " + time.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit" }) : ""}</span>
      <span class="tt-row" style="color:${cssVar("--teal")}"><span><i></i>CPU</span><b>${value("cpu")}</b></span>
      <span class="tt-row" style="color:${cssVar("--cyan")}"><span><i></i>RAM</span><b>${value("ram")}</b></span>
      <span class="tt-row" style="color:${cssVar("--violet")}"><span><i></i>GPU</span><b>${value("gpu")}</b></span>
      <span class="tt-row" style="color:${cssVar("--amber")}"><span><i></i>Сеть</span><b>↓${formatBytesShort(down || 0)} ↑${formatBytesShort(up || 0)}</b></span>`;
    tooltip.hidden = false;
    tooltip.removeAttribute("hidden");

    const width = wrap.clientWidth;
    const ratio = index / Math.max(1, points.ts.length - 1);
    const x = ratio * width;
    const tooltipWidth = tooltip.offsetWidth;
    const left = clamp(x + 12 > width - tooltipWidth ? x - tooltipWidth - 12 : x + 12, 0, width - tooltipWidth);
    const rect = wrap.getBoundingClientRect();
    const cursorY = state.cursorY ?? rect.height / 2;
    tooltip.style.left = `${left}px`;
    tooltip.style.top = `${clamp(cursorY - 40, 0, rect.height - tooltip.offsetHeight)}px`;

    drawHistory();
  }

  function renderHistorySummary(data) {
    const points = data.points || {};
    const cpuAvg = average(points.cpu || []);
    const ramAvg = average(points.ram || []);
    const gpuAvg = average(points.gpu || []);
    const cpuMax = Math.max(0, ...(points.cpu || []).filter(Number.isFinite));
    const ramMax = Math.max(0, ...(points.ram || []).filter(Number.isFinite));
    const gpuMax = Math.max(0, ...(points.gpu || []).filter(Number.isFinite));

    $("historyCpu").textContent =
      cpuAvg === null ? "—" : `${integerFmt.format(cpuAvg)}%`;
    $("historyCpuSub").textContent =
      cpuAvg === null ? "нет данных" : `макс ${integerFmt.format(cpuMax)}%`;
    $("historyRam").textContent =
      ramAvg === null ? "—" : `${integerFmt.format(ramAvg)}%`;
    $("historyRamSub").textContent =
      ramAvg === null ? "нет данных" : `макс ${integerFmt.format(ramMax)}%`;
    $("historyGpu").textContent =
      gpuAvg === null ? "—" : `${integerFmt.format(gpuAvg)}%`;
    $("historyGpuSub").textContent =
      gpuAvg === null ? "нет данных" : `макс ${integerFmt.format(gpuMax)}%`;

    const down = (points.bytes_down || []).reduce((sum, value) => sum + (value || 0), 0);
    const up = (points.bytes_up || []).reduce((sum, value) => sum + (value || 0), 0);
    $("historyNet").textContent = formatBytesShort(down + up);
    $("historyNet").title = `↓ ${formatBytesShort(down)} / ↑ ${formatBytesShort(up)}`;
  }

  async function loadHistory() {
    try {
      const data = await api(`/api/history?minutes=${state.rangeMinutes}&buckets=${RANGE_POINTS}`);
      state.historyData = data;
      renderHistorySummary(data);
      drawHistory();

      const stats = data.stats || {};
      if (!data.available) {
        $("historyStatus").textContent = `История недоступна: ${data.error || "ошибка SQLite"}`;
      } else if (stats.enabled === false) {
        $("historyStatus").textContent = "Запись истории выключена в настройках";
      } else {
        const rows = stats.rows || 0;
        $("historyStatus").textContent = `История: ${integerFmt.format(rows)} ${plural(rows, "точка", "точки", "точек")} в SQLite`;
      }
    } catch (error) {
      $("historyStatus").textContent = `История недоступна: ${error.message}`;
    }
  }

  function scheduleHistoryRefresh() {
    if (state.historyTimer) return;
    state.historyTimer = window.setTimeout(() => {
      state.historyTimer = null;
      loadHistory();
    }, 4000);
  }

  $("rangeTabs").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-minutes]");
    if (!button) return;
    state.rangeMinutes = Number(button.dataset.minutes) || 60;
    $("rangeTabs").querySelectorAll("button").forEach((node) => {
      node.setAttribute("aria-selected", String(node === button));
    });
    state.historyData = null;
    state.historyHover = null;
    loadHistory();
  });

  $("historyChartWrap").addEventListener("mousemove", (event) => {
    const data = state.historyData;
    if (!data || !data.points || !data.points.ts || data.points.ts.length < 2) return;
    const rect = event.currentTarget.getBoundingClientRect();
    const ratio = clamp((event.clientX - rect.left) / rect.width, 0, 1);
    const index = Math.round(ratio * (data.points.ts.length - 1));
    state.cursorY = event.clientY - rect.top;
    updateHistoryTooltip(index);
  });

  $("historyChartWrap").addEventListener("mouseleave", () => {
    state.cursorY = null;
    updateHistoryTooltip(null);
  });

  // -----------------------------------------------------------------------
  // Events
  // -----------------------------------------------------------------------

  function timeLabel(ts) {
    return timeFmt.format(new Date(ts));
  }

  function renderEvents() {
    const list = $("eventsList");
    $("eventsChip").textContent = String(state.events.length);
    if (!state.events.length) {
      list.innerHTML = '<li class="events-empty">Пока тихо — пороги не превышались</li>';
      return;
    }
    list.innerHTML = state.events
      .map(
        (event) => `
        <li class="${event.resolved ? "is-resolved" : ""}">
          <i aria-hidden="true"></i>
          <div>
            ${escapeHtml(event.resolved ? `В норме: ${event.key}` : event.message)}
            <time>${timeLabel(event.ts)}${event.resolved ? " · восстановлено" : ""}</time>
          </div>
        </li>`
      )
      .join("");
  }

  function pushEvent(event) {
    state.events.unshift(event);
    state.events = state.events.slice(0, MAX_EVENTS);
    renderEvents();
  }

  function updateAlertBadge() {
    const active = state.events.filter((event) => !event.resolved);
    const chip = $("alertsChip");
    $("alertsCount").textContent = String(Math.min(99, active.length));
    chip.hidden = active.length === 0;
  }

  function handleAlert(event) {
    if (event.resolved) {
      pushEvent(event);
      toast("resolved", "Восстановлено", event.message.replace(/^.*?:\s*/, ""), 4000);
      notifyDesktop("PULSE · в норме", event.message);
    } else {
      pushEvent(event);
      toast("warn", "Оповещение", event.message, 7000);
      notifyDesktop("PULSE · превышен порог", event.message);
    }
    updateAlertBadge();
  }

  let alertSource = null;

  function connectAlerts() {
    if (alertSource) alertSource.close();
    alertSource = new EventSource("/api/events");
    alertSource.onmessage = (message) => {
      updateAlertBadge();
      let payload;
      try {
        payload = JSON.parse(message.data);
      } catch (error) {
        return;
      }
      handleAlert(payload);
    };
    alertSource.onerror = () => {
      // The event stream reconnects on its own; slow it down a little.
      if (alertSource.readyState === EventSource.CLOSED) {
        window.setTimeout(connectAlerts, 5000);
      }
    };
  }

  $("eventsClear").addEventListener("click", () => {
    state.events = [];
    renderEvents();
    updateAlertBadge();
  });

  $("alertsChipButton").addEventListener("click", () => {
    $("eventsTitle").scrollIntoView({ behavior: "smooth", block: "center" });
  });

  // -----------------------------------------------------------------------
  // Settings panel
  // -----------------------------------------------------------------------

  function syncSettingsForm() {
    const settings = state.settings;
    if (!settings) return;
    const values = settings.thresholds || {};
    $("thrCpu").value = values.cpu;
    $("thrRam").value = values.ram;
    $("thrGpu").value = values.gpu;
    $("thrGpuTemp").value = values.gpu_temp;
    $("thrDisk").value = values.disk;
    $("thrPing").value = values.ping_ms;
    $("setAlertsEnabled").checked = settings.alerts_enabled !== false;
    $("setDesktopNotifications").checked = settings.desktop_notifications === true;
    $("setHistoryEnabled").checked = settings.history_enabled !== false;
    const minutes = String(settings.history_minutes || 60);
    const select = $("setHistoryMinutes");
    if (![...select.options].some((option) => option.value === minutes)) {
      const option = document.createElement("option");
      option.value = minutes;
      option.textContent = minutes;
      select.append(option);
    }
    select.value = minutes;
    updateNotifyState();
    $("themeSegmented").querySelectorAll("button").forEach((node) => {
      node.setAttribute("aria-pressed", String(node.dataset.themeChoice === state.theme));
    });
  }

  function updateNotifyState() {
    const supported = "Notification" in window;
    const permission = supported ? Notification.permission : "denied";
    const text = !supported
      ? "Браузер не поддерживает системные уведомления"
      : permission === "granted"
        ? "Разрешены: браузер покажет уведомление при срабатывании порога"
        : permission === "denied"
          ? "Заблокированы в настройках браузера"
          : "Разрешение браузера ещё не запрошено";
    $("notifyState").textContent = text;
    const button = $("notifyButton");
    button.textContent =
      permission === "granted" ? "Уведомления включены" : "Включить уведомления";
    button.classList.toggle("is-on", permission === "granted");
    $("setDesktopNotifications").disabled = permission !== "granted";
  }

  let saveTimer = null;

  function queueSave(patch) {
    if (state.settings) {
      state.settings = {
        ...state.settings,
        ...patch,
        thresholds: { ...state.settings.thresholds, ...(patch.thresholds || {}) },
      };
    }
    $("settingsStatus").textContent = "Сохранение…";
    window.clearTimeout(saveTimer);
    saveTimer = window.setTimeout(async () => {
      try {
        const response = await api("/api/settings", {
          method: "POST",
          body: JSON.stringify(patch),
        });
        state.settings = response.settings;
        $("settingsStatus").textContent = "Сохранено";
        syncSettingsForm();
        scheduleHistoryRefresh();
      } catch (error) {
        $("settingsStatus").textContent = `Ошибка: ${error.message}`;
        toast("error", "Настройки", error.message, 5000);
      }
    }, 250);
  }

  function bindThresholds() {
    const fields = [
      ["thrCpu", "cpu"],
      ["thrRam", "ram"],
      ["thrGpu", "gpu"],
      ["thrGpuTemp", "gpu_temp"],
      ["thrDisk", "disk"],
      ["thrPing", "ping_ms"],
    ];
    for (const [id, key] of fields) {
      $(id).addEventListener("change", () => {
        const value = Number($(id).value);
        if (!Number.isFinite(value)) return;
        queueSave({ thresholds: { [key]: value } });
      });
    }
    $("setAlertsEnabled").addEventListener("change", (event) => {
      queueSave({ alerts_enabled: event.target.checked });
    });
    $("setHistoryEnabled").addEventListener("change", (event) => {
      queueSave({ history_enabled: event.target.checked });
    });
    $("setHistoryMinutes").addEventListener("change", (event) => {
      queueSave({ history_minutes: Number(event.target.value) || 60 });
    });
    $("setDesktopNotifications").addEventListener("change", async (event) => {
      if (event.target.checked) {
        const permission = await requestNotifications();
        if (permission !== "granted") {
          event.target.checked = false;
          queueSave({ desktop_notifications: false });
          toast("error", "Уведомления", "Разрешение не выдано браузером", 4500);
          return;
        }
        queueSave({ desktop_notifications: true });
        toast("ok", "Уведомления", "Системные уведомления включены", 3000);
      } else {
        queueSave({ desktop_notifications: false });
      }
    });
  }

  async function requestNotifications() {
    if (!("Notification" in window)) return "denied";
    if (Notification.permission === "granted") return "granted";
    if (Notification.permission === "denied") return "denied";
    try {
      return await Notification.requestPermission();
    } catch (error) {
      return "denied";
    }
  }

  $("notifyButton").addEventListener("click", async () => {
    const permission = await requestNotifications();
    updateNotifyState();
    if (permission === "granted") {
      queueSave({ desktop_notifications: true });
      toast("ok", "Уведомления", "Системные уведомления включены", 3000);
    } else {
      toast("error", "Уведомления", "Браузер не выдал разрешение", 4500);
    }
  });

  $("purgeHistory").addEventListener("click", async () => {
    try {
      await api("/api/history/purge", { method: "POST", body: "{}" });
      toast("ok", "История", "Записи удалены", 3000);
      await loadHistory();
    } catch (error) {
      toast("error", "История", error.message, 4000);
    }
  });

  $("restartServer").addEventListener("click", async () => {
    try {
      await api("/api/server/restart", { method: "POST", body: "{}" });
      toast("ok", "Сервер", "Перезапуск… страница переподключится", 4000);
      setConnection("connecting", "Перезапуск");
      window.setTimeout(() => connect(), 1800);
    } catch (error) {
      toast("error", "Сервер", error.message, 4500);
    }
  });

  $("stopServer").addEventListener("click", async () => {
    try {
      await api("/api/server/stop", { method: "POST", body: "{}" });
      toast("warn", "Сервер", "PULSE остановлен. Запустите его снова ярлыком или run.bat.", 8000);
      setConnection("error", "Остановлен");
      window.setTimeout(() => {
        if (eventSource) eventSource.close();
      }, 500);
    } catch (error) {
      toast("error", "Сервер", error.message, 4500);
    }
  });

  $("themeSegmented").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-theme-choice]");
    if (!button) return;
    applyTheme(button.dataset.themeChoice);
  });

  function openSettings() {
    $("settingsModal").hidden = false;
    $("settingsModal").removeAttribute("hidden");
    document.body.classList.add("is-locked");
    const first = $("thrCpu");
    if (first) first.focus({ preventScroll: true });
  }

  function closeSettings() {
    $("settingsModal").hidden = true;
    $("settingsModal").setAttribute("hidden", "");
    document.body.classList.remove("is-locked");
  }

  $("settingsButton").addEventListener("click", openSettings);
  $("settingsClose").addEventListener("click", closeSettings);
  $("settingsDone").addEventListener("click", closeSettings);
  $("settingsModal").addEventListener("click", (event) => {
    if (event.target.dataset.close === "modal") closeSettings();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !$("settingsModal").hidden) closeSettings();
  });

  // -----------------------------------------------------------------------
  // EventSource for metrics
  // -----------------------------------------------------------------------

  let eventSource = null;
  let reconnectTimer = null;

  function connect() {
    if (reconnectTimer) {
      window.clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    if (eventSource) eventSource.close();

    setConnection("connecting", "Соединение");
    eventSource = new EventSource("/api/stream");

    eventSource.onopen = () => setConnection("live", "Live");

    eventSource.onmessage = (event) => {
      setConnection("live", "Live");
      let data;
      try {
        data = JSON.parse(event.data);
      } catch (error) {
        return;
      }
      applySnapshot(data);
    };

    eventSource.onerror = () => {
      if (eventSource.readyState === EventSource.CLOSED) {
        setConnection("error", "Нет связи");
        reconnectTimer = window.setTimeout(connect, 3000);
      } else {
        setConnection("connecting", "Переподключение");
      }
    };
  }

  window.setInterval(() => {
    if (
      eventSource &&
      eventSource.readyState === EventSource.OPEN &&
      state.lastMessageAt &&
      Date.now() - state.lastMessageAt > 5000
    ) {
      setConnection("connecting", "Нет данных");
    }
  }, 2000);

  // -----------------------------------------------------------------------
  // Boot
  // -----------------------------------------------------------------------

  updateClock();
  window.setInterval(updateClock, 1000);

  ensurePingRows(DEFAULT_HOSTS.map((host) => ({ host })));
  bindThresholds();
  updateNotifyState();
  applyTheme(window.__PULSE_THEME__ || "dark");

  (async () => {
    try {
      const response = await api("/api/settings");
      state.settings = response.settings;
      syncSettingsForm();
    } catch (error) {
      $("settingsStatus").textContent = `Настройки недоступны: ${error.message}`;
    }
    try {
      const response = await api("/api/alerts");
      state.events = (response.alerts || []).slice(0, MAX_EVENTS);
      renderEvents();
      updateAlertBadge();
    } catch (error) {
      /* events are optional */
    }
  })();

  connect();
  connectAlerts();
  loadHistory();

  window.setInterval(loadHistory, 30000);
  window.addEventListener("resize", () => {
    if (state.historyData) drawHistory();
  });

  if ("serviceWorker" in navigator && window.isSecureContext) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    });
  }
})();
