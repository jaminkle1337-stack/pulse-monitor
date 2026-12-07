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
  const dateFmt = new Intl.DateTimeFormat("ru-RU", {
    weekday: "short",
    day: "numeric",
    month: "short",
  });

  const DEFAULT_HOSTS = ["google.com", "deepseek.com", "8.8.8.8"];
  const SPARK_POINTS = 60;

  let eventSource = null;
  let reconnectTimer = null;
  let lastMessageAt = 0;
  let lastTimestamp = 0;
  let lastMethods = "";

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
    if (gb >= 1024) {
      return `${numberFmt.format(gb / 1024)} ТБ`;
    }
    if (gb >= 100) {
      return `${integerFmt.format(gb)} ГБ`;
    }
    if (gb >= 1) {
      return `${numberFmt.format(gb)} ГБ`;
    }
    return `${integerFmt.format(bytes / 1024 ** 2)} МБ`;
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

  function colorForLoad(percent, base) {
    if (percent >= 85) return "#fb7185";
    if (percent >= 60) return "#fbbf24";
    return base;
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

  // -----------------------------------------------------------------------
  // Sparklines
  // -----------------------------------------------------------------------

  class Sparkline {
    constructor(canvas, color) {
      this.canvas = canvas;
      this.ctx = canvas.getContext("2d");
      this.color = color;
      this.data = [];
      this.width = 0;
      this.height = 0;
      this.visible = true;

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

      // Quiet 25/50/75 % guides.
      ctx.lineWidth = 1;
      ctx.strokeStyle = "rgba(148, 163, 184, 0.075)";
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
      gradient.addColorStop(0, `${this.color}2e`);
      gradient.addColorStop(1, `${this.color}00`);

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
      ctx.shadowColor = `${this.color}99`;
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

  function setConnection(state, label) {
    const el = $("connection");
    el.dataset.state = state;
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

  function renderCpu(cpu, record = true) {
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
    cpuSpark.setColor(colorForLoad(percent, "#5eead4"));
    if (record) cpuSpark.push(percent);
    renderCores(perCore);
  }

  function renderMemory(memory, record = true) {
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
    ramSpark.setColor(isHot ? "#fb7185" : isWarn ? "#fbbf24" : "#38bdf8");
    if (record) ramSpark.push(percent);
  }

  function renderGpu(gpu, record = true) {
    if (!gpu) return;

    const card = document.querySelector(".gpu-card");
    const available = gpu.available === true;
    const pending = gpu.available === null || gpu.available === undefined;
    const name = gpu.name || (pending ? "Определение…" : "Видеокарта не найдена");
    const vendor = gpu.vendor || (pending ? "GPU" : "—");

    $("gpuName").textContent = name;
    $("gpuName").title = name;
    $("gpuVendor").textContent = vendor;
    $("gpuNote").textContent = gpu.note || (available ? "Датчики доступны" : "Нет данных");
    card.classList.toggle("is-unavailable", !available);

    const percent = Number.isFinite(gpu.utilization)
      ? clamp(gpu.utilization, 0, 100)
      : null;
    const temperature = Number.isFinite(gpu.temperature)
      ? gpu.temperature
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
        ? "#fb7185"
        : temperature !== null && temperature >= 75
          ? "#fbbf24"
          : "#a78bfa"
    );
    if (record && available && percent !== null) gpuSpark.push(percent);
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
      const ipText = ping.ip || "—";
      ip.textContent = ping.status === "dns" ? "DNS не разрешён" : ipText;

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
        method.title = "";
      } else {
        row.dataset.status = ping.status === "dns" ? "dns" : "fail";
        ms.textContent = ping.status === "dns" ? "DNS" : "нет ответа";
        unit.textContent = "";
        method.textContent = "";
        method.title = "";
        row.setAttribute("aria-label", `${ping.host}: нет ответа`);
      }
    }

    const resolved = pings.filter((ping) => ping.status === "ok");
    const methods = resolved.map((ping) => ping.method).sort().join(",");
    if (methods !== lastMethods) {
      lastMethods = methods;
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

  // -----------------------------------------------------------------------
  // Snapshot handling
  // -----------------------------------------------------------------------

  function applySnapshot(data) {
    if (!data || !data.cpu || !data.memory || !data.system) return;
    lastMessageAt = Date.now();

    const isFresh = data.ts !== lastTimestamp;
    if (isFresh) {
      lastTimestamp = data.ts;
    }

    $("hostname").textContent = data.system.hostname || "—";
    $("osName").textContent = data.system.os || "—";
    $("uptime").textContent = formatUptime(data.system.uptime_sec);

    const cpuModel = data.system.cpu_model || "CPU";
    const cpuModelEl = $("cpuModel");
    if (cpuModelEl.textContent !== cpuModel) {
      cpuModelEl.textContent = cpuModel;
      cpuModelEl.title = cpuModel;
    }

    renderCpu(data.cpu, isFresh);
    renderMemory(data.memory, isFresh);
    renderGpu(data.gpu, isFresh);
    renderPings(Array.isArray(data.pings) ? data.pings : []);
    renderProcesses(
      Array.isArray(data.processes) ? data.processes : [],
      data.process_count
    );
    renderDisks(Array.isArray(data.disks) ? data.disks : []);

    $("lastUpdate").textContent = `обновлено ${timeFmt.format(new Date(data.ts))}`;

    // If a stale tab reconnects, avoid a gap in the sparkline being invisible.
    if (!isFresh) {
      // Still repaint in case the window was resized while hidden.
      cpuSpark.draw();
      ramSpark.draw();
      gpuSpark.draw();
    }

    if (document.body.dataset.live !== "true") {
      document.body.dataset.live = "true";
    }
  }

  // -----------------------------------------------------------------------
  // EventSource
  // -----------------------------------------------------------------------

  function connect() {
    if (reconnectTimer) {
      window.clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    if (eventSource) eventSource.close();

    setConnection("connecting", "Соединение");
    eventSource = new EventSource("/api/stream");

    eventSource.onopen = () => {
      setConnection("live", "Live");
    };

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

  // Watchdog: EventSource can stay "open" while no events arrive.
  window.setInterval(() => {
    if (
      eventSource &&
      eventSource.readyState === EventSource.OPEN &&
      lastMessageAt &&
      Date.now() - lastMessageAt > 5000
    ) {
      setConnection("connecting", "Нет данных");
    }
  }, 2000);

  // -----------------------------------------------------------------------
  // Boot
  // -----------------------------------------------------------------------

  updateClock();
  window.setInterval(updateClock, 1000);

  // Paint the three known targets immediately, before the first event.
  ensurePingRows(DEFAULT_HOSTS.map((host) => ({ host })));
  connect();
})();
