<div align="center">
  <img src="static/favicon.svg" width="76" alt="PULSE logo">
  <h1>PULSE</h1>
  <p><b>Локальный монитор системы в реальном времени</b><br>
  CPU · RAM · GPU · диски · процессы · пинг</p>

  <p>
    <img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white">
    <img alt="Vanilla JS" src="https://img.shields.io/badge/UI-vanilla%20HTML%2FCSS%2FJS-f7df1e?style=flat-square&logo=javascript&logoColor=111">
    <img alt="SSE" src="https://img.shields.io/badge/transport-SSE-0ea5e9?style=flat-square">
    <img alt="No frontend build" src="https://img.shields.io/badge/build-none-22c55e?style=flat-square">
    <img alt="Platforms" src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-64748b?style=flat-square">
  </p>

  <p><a href="#-русский">Русский</a> · <a href="#-english">English</a></p>
</div>

---

## 🇷🇺 Русский

**PULSE** — лёгкий локальный веб-дашборд, который показывает состояние компьютера
в реальном времени. Тёмный интерфейс, графики, топ процессов и пинг — без
React, Node.js, сборки фронтенда и облачных сервисов.

Данные передаются из Python в браузер через **Server-Sent Events** и обновляются
раз в секунду. Системные метрики собирает `psutil`, видеокарта опрашивается через
`nvidia-smi` или стандартный WMI/PowerShell.

> 🔒 Всё работает на вашей машине. Сервер по умолчанию слушает только
> `127.0.0.1`, телеметрия никуда не отправляется.

### Возможности

| | Что показывает |
|---|---|
| 🟢 **CPU** | общая загрузка, график за 60 секунд, нагрузка по каждому логическому ядру |
| 🧠 **RAM** | занято / свободно / всего, процент использования, график |
| 🎮 **GPU** | модель видеокарты, загрузка ядра, температура, занятая VRAM, график |
| 💾 **Диски** | все доступные тома: занято, свободно, процент заполнения |
| ⚙️ **Процессы** | топ-5 процессов по нагрузке CPU, с PID и потреблением RAM |
| 🌐 **Сеть** | пинг до `google.com`, `deepseek.com` и `8.8.8.8` |

**Особенности:**

- 📡 живое обновление через SSE с автоматическим переподключением;
- 🎨 тёмная адаптивная тема, графики на нативном `<canvas>`;
- 🪶 ноль тяжёлых фронтенд-зависимостей — только HTML, CSS и JavaScript;
- 🧩 один Python-файл `app.py` и три статических файла;
- 🛡️ graceful degradation: если GPU-датчик или сеть недоступны, остальной
  дашборд продолжает работать;
- 🖥️ запуск в один клик на Windows через `run.bat`.

### Стек

| Слой | Технология |
|---|---|
| Сервер | Python 3.10+, стандартный `http.server` + `ThreadingHTTPServer` |
| Реальное время | Server-Sent Events (chunked stream), без WebSocket-сервера |
| Метрики | `psutil` |
| GPU (NVIDIA) | `nvidia-smi` |
| GPU (AMD / Intel) | WMI + счётчики производительности Windows через PowerShell |
| Пинг | системный `ping` (ICMP), при блокировке — TCP 443/80 |
| Фронтенд | vanilla HTML5, CSS3, JavaScript, Canvas 2D |
| Сборка | не требуется |

### Установка за 3 шага

**Шаг 1. Клонируйте репозиторий**

```bash
git clone https://github.com/jaminkle1337-stack/pulse-monitor.git
cd pulse-monitor
```

**Шаг 2. Установите зависимости**

```bash
python -m pip install -r requirements.txt
```

> Нужен Python 3.10 или новее. На Windows при установке Python включите
> **«Add python.exe to PATH»**. `psutil` — единственная сторонняя библиотека.

**Шаг 3. Запустите**

Windows:

```bat
run.bat
```

macOS / Linux:

```bash
python3 app.py
```

Браузер откроется автоматически на **<http://127.0.0.1:8787>**. Если этого
не произошло — откройте адрес вручную.

`run.bat` сам найдёт системный `python` или `py -3`, при необходимости
установит зависимости из `requirements.txt` и запустит приложение.

### Ручной запуск и параметры

```bash
python app.py
python app.py --port 9000
python app.py --no-browser
```

| Параметр | По умолчанию | Назначение |
|---|---|---|
| `--host` | `127.0.0.1` | адрес прослушивания |
| `--port` | `8787` | HTTP-порт |
| `--no-browser` | выключено | не открывать вкладку автоматически |

Остановить сервер — `Ctrl+C` в консоли.

### GPU: как это работает

**NVIDIA.** Если в системе доступен `nvidia-smi`, приложение раз в 2 секунды
запрашивает:

```text
name, utilization.gpu, temperature.gpu, memory.used, memory.total
```

**AMD / Intel.** Без установки драйверных SDK приложение обращается к WMI:
`Win32_VideoController`, счётчикам `GPU Engine` / `GPU Adapter Memory` и
реестру для объёма VRAM. Загрузка 3D-движка и занятая VRAM отображаются,
если Windows их предоставляет.

**Если датчиков нет.** Карточка GPU остаётся на месте, значения показываются
как `—`, а внизу появляется пояснение. Остальные метрики и сервер продолжают
работать. Температура AMD/Intel через стандартный WMI обычно недоступна — это
ограничение драйверов, а не приложения.

### API

| Метод | Endpoint | Описание |
|---|---|---|
| `GET` | `/` | веб-интерфейс |
| `GET` | `/api/stream` | SSE-поток со снимками метрик раз в секунду |
| `GET` | `/api/snapshot` | один JSON-снимок состояния |
| `GET` | `/api/health` | health-check: `{"ok": true, ...}` |

Пример проверки:

```bash
curl http://127.0.0.1:8787/api/health
curl http://127.0.0.1:8787/api/snapshot
```

### Структура проекта

```text
pulse-monitor/
├── app.py              # HTTP-сервер, сбор метрик, SSE, GPU и пинг
├── static/
│   ├── index.html      # разметка дашборда
│   ├── styles.css      # тёмная тема и адаптивная сетка
│   ├── app.js          # EventSource, Canvas-графики, рендер
│   └── favicon.svg     # иконка PULSE
├── requirements.txt    # psutil
├── run.bat             # запуск на Windows в один клик
├── .gitattributes
├── .gitignore
└── README.md
```

### Архитектура

```text
┌──────────────────────────┐
│  Browser                 │
│  HTML + CSS + JS/Canvas  │
└────────────▲─────────────┘
             │ EventSource / SSE, ~1 Hz
┌────────────┴─────────────┐
│  ThreadingHTTPServer     │
│  app.py                  │
├──────────────────────────┤
│  SystemMonitor           │  psutil: CPU, RAM, диски, процессы
│  NetworkMonitor          │  ICMP → TCP fallback
│  GpuMonitor              │  nvidia-smi / WMI
└──────────────────────────┘
```

### Приватность и безопасность

- сервер привязан к `127.0.0.1` и не доступен из локальной сети по умолчанию;
- нет аккаунтов, аналитики, внешних API и телеметрии;
- страница не загружает внешние шрифты, скрипты или CDN;
- статика отдаётся только из белого списка файлов, включены CSP и
  `X-Content-Type-Options: nosniff`;
- единственные сетевые запросы — пинг указанных хостов и TCP-проверка
  доступности, если ICMP заблокирован.

### Ограничения

- GPU-метрики Windows зависят от драйвера и версии WMI; температура AMD/Intel
  может быть недоступна.
- «Топ-5 процессов» показывает доступные процессы; системные процессы,
  закрытые ОС, могут не попасть в список.
- CPU процесса нормализован к общей мощности всех ядер: 100% — вся машина,
  а не одно ядро.
- При заблокированном ICMP пинг честно помечается как `TCP` в интерфейсе.

### Диагностика

| Проблема | Решение |
|---|---|
| `psutil is required` | `python -m pip install -r requirements.txt` |
| `python` не найден | Установите Python 3.10+ и включите добавление в PATH; либо запустите `run.bat` |
| Порт 8787 занят | `python app.py --port 9000` |
| Браузер не открылся | Откройте <http://127.0.0.1:8787> вручную |
| Нет данных NVIDIA | Проверьте `nvidia-smi` в терминале и обновите драйвер |
| Нет температуры AMD/Intel | Ограничение WMI; загрузка и VRAM могут отображаться |
| Нет пинга | ICMP может быть заблокирован; интерфейс покажет TCP-фолбэк или «нет ответа» |

---

## 🇬🇧 English

**PULSE** is a lightweight, self-hosted system monitor with a dark real-time
dashboard. It has no frontend framework, no build step and no cloud dependencies.

### Features

- CPU usage, 60-second history and per-core load;
- RAM used / available / total with history;
- GPU model, core utilization, temperature and VRAM (NVIDIA via `nvidia-smi`,
  AMD/Intel via Windows WMI);
- all local disks with usage and free space;
- top-5 CPU-consuming processes;
- ping latency to `google.com`, `deepseek.com` and `8.8.8.8`;
- live updates over Server-Sent Events, automatic reconnect, graceful
  fallbacks when sensors are unavailable.

### Stack

Python 3.10+ · standard-library HTTP server + SSE · `psutil` ·
vanilla HTML/CSS/JavaScript · Canvas 2D · `nvidia-smi` / PowerShell WMI.

### Quick start — 3 steps

```bash
git clone https://github.com/jaminkle1337-stack/pulse-monitor.git
cd pulse-monitor
python -m pip install -r requirements.txt
```

Then, on Windows:

```bat
run.bat
```

On macOS / Linux:

```bash
python3 app.py
```

Open **<http://127.0.0.1:8787>** if the browser does not open automatically.

### Configuration

```bash
python app.py --host 127.0.0.1 --port 8787
python app.py --no-browser
```

The server binds to localhost by default. No telemetry is collected.

---

<div align="center">
  <sub>PULSE · built with Python, SSE and vanilla JavaScript</sub>
</div>
