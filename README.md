<div align="center">
  <img src="static/favicon.svg" width="76" alt="PULSE logo">
  <h1>PULSE</h1>
  <p><b>Локальный монитор системы в реальном времени</b><br>
  CPU · RAM · GPU · диски · процессы · сеть · история · алерты</p>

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
| 🎮 **GPU** | модель, загрузка ядра, температура, вентиляторы, питание, VRAM и график |
| 💾 **Диски** | все доступные тома: занято, свободно, процент заполнения, суммарно свободно |
| ⚙️ **Процессы** | топ-5 процессов по нагрузке CPU, с PID и потреблением RAM |
| 🌐 **Сеть** | пинг до `google.com`, `deepseek.com` и `8.8.8.8`, трафик, LAN IP, сокеты |
| 📈 **История** | SQLite-история CPU/RAM/GPU/сети за 15 минут, 1, 6 и 24 часа |
| 🔔 **Алерты** | пороги CPU/RAM/GPU/диска/пинга, toast- и системные уведомления |
| 🎨 **Темы** | тёмная, светлая и автоматическая по системной настройке |
| ⚙️ **Управление** | настройки, очистка истории, перезапуск и остановка сервера из UI |

**Особенности:**

- 📡 живое обновление через SSE с автоматическим переподключением;
- 🎨 тёмная и светлая адаптивные темы, графики на нативном `<canvas>`;
- 🪶 ноль тяжёлых фронтенд-зависимостей — только HTML, CSS и JavaScript;
- 🧩 один Python-файл `app.py` и статический фронтенд без сборки;
- 🛡️ graceful degradation: если GPU-датчик или сеть недоступны, остальной
  дашборд продолжает работать;
- 💾 история хранится локально в SQLite (`data/pulse.db`) и не покидает машину;
- 📱 PWA-манифест и service worker — приложение можно установить на рабочий стол;
- 🖥️ запуск в один клик на Windows через `run.bat` и ярлык на Рабочем столе.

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
| История | SQLite (встроен в Python), WAL-журнал |
| Уведомления | Web Notifications API + SSE-события |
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
установит зависимости из `requirements.txt` и запустит приложение. Если сервер
уже работает, повторный запуск просто откроет вкладку. Окно консоли можно
свернуть — сервер продолжит работать; остановка — `Ctrl+C` в этом окне.
Логи запуска пишутся в `data/run.log`.

Ярлык **Pulse Monitor** на Рабочем столе запускает тот же `run.bat` в
свёрнутом окне. Если сервер уже запущен, ярлык просто открывает вкладку.

### Алерты, история и темы

- **История.** Включена по умолчанию, пишется раз в секунду в
  `data/pulse.db`. Хранится последний час (настраивается от 10 минут до 12 часов).
  График в карточке «Динамика за период» умеет показывать 15 минут, 1, 6 и 24 часа
  и подсказывает значения при наведении.
- **Пороги.** По умолчанию: CPU 90%, RAM 90%, GPU 95%, GPU 85 °C, диск 90%,
  пинг 300 мс. Меняются в панели настроек; изменения сохраняются в
  `data/settings.json`.
- **Уведомления.** При первом превышении появляется toast и запись в списке
  событий. Системные уведомления включаются отдельно и требуют разрешения браузера.
- **Темы.** Кнопка в верхней панели переключает тёмную / светлую / авто.
  Выбор хранится в `localStorage`.

> Чтобы установить PULSE как отдельное приложение, откройте страницу в Chrome
> или Edge и выберите «Установить приложение» (PWA). В обычном браузере всё
> работает без установки.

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
| `--data-dir` | `./data` | папка для `pulse.db` и `settings.json` |
| `--no-auto-restart` | выключено | не перезапускать сервер по кнопке из UI |

Остановить сервер — `Ctrl+C` в консоли или кнопка «Остановить» в настройках.

### GPU: как это работает

**NVIDIA.** Если в системе доступен `nvidia-smi`, приложение раз в 2 секунды
запрашивает:

```text
name, utilization.gpu, temperature.gpu, memory.used, memory.total,
fan.speed, power.draw, power.limit, temperature.memory
```

Если драйвер не поддерживает расширенный набор, приложение автоматически
запрашивает базовые поля. В карточке есть вентиляторы, текущее и максимальное
питание, температура памяти (если датчик доступен).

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
| `GET` | `/api/events` | SSE-поток сработавших алертов |
| `GET` | `/api/snapshot` | один JSON-снимок состояния |
| `GET` | `/api/health` | health-check: `{"ok": true, ...}` |
| `GET` | `/api/settings` | текущие настройки |
| `POST` | `/api/settings` | обновить пороги и флаги |
| `GET` | `/api/alerts` | последние события |
| `GET` | `/api/history` | история: `?minutes=60&buckets=240` |
| `POST` | `/api/history/purge` | очистить историю |
| `POST` | `/api/server/restart` | перезапустить сервер |
| `POST` | `/api/server/stop` | остановить сервер |
| `GET` | `/static/icon-512.png` | сгенерированная иконка PWA |

Пример проверки:

```bash
curl http://127.0.0.1:8787/api/health
curl http://127.0.0.1:8787/api/snapshot
curl "http://127.0.0.1:8787/api/history?minutes=60"
```

### Структура проекта

```text
pulse-monitor/
├── app.py                  # HTTP-сервер, метрики, SSE, GPU, история, алерты
├── static/
│   ├── index.html          # разметка дашборда и панели настроек
│   ├── styles.css          # тёмная/светлая темы, адаптивная сетка
│   ├── app.js              # EventSource, Canvas-графики, рендер, настройки
│   ├── theme.js            # применяет тему до первой отрисовки
│   ├── sw.js               # service worker для PWA
│   ├── manifest.webmanifest
│   ├── favicon.svg
│   └── favicon.png         # PNG-иконка
├── requirements.txt        # psutil
├── run.bat                 # запуск на Windows в один клик
├── data/                   # создаётся при запуске: pulse.db, settings.json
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
│  SystemMonitor           │  psutil: CPU, RAM, диски, процессы, сеть
│  NetworkMonitor          │  ICMP → TCP fallback
│  GpuMonitor              │  nvidia-smi / WMI
│  HistoryStore            │  SQLite + агрегация для графиков
│  SettingsStore           │  settings.json + пороги
│  Alert engine            │  SSE /api/events
└──────────────────────────┘
```

### Приватность и безопасность

- сервер привязан к `127.0.0.1` и не доступен из локальной сети по умолчанию;
- нет аккаунтов, аналитики, внешних API и телеметрии;
- страница не загружает внешние шрифты, скрипты или CDN;
- статика отдаётся только из белого списка файлов, включены CSP и
  `X-Content-Type-Options: nosniff`;
- история и настройки лежат только в `data/` и не покидают компьютер;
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
| Порт 8787 занят | Остановите старый PULSE кнопкой в настройках или закройте процесс; либо `python app.py --port 9000` |
| Ярлык не открывает страницу | Запустите `run.bat` вручную или посмотрите `data/run.log` — там логи запуска и ошибки |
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
- GPU model, core load, temperature, fans, power and VRAM (NVIDIA via
  `nvidia-smi`, AMD/Intel via Windows WMI);
- all local disks with usage and free space;
- top-5 CPU-consuming processes;
- ping latency, network throughput, LAN address and socket counts;
- SQLite history with 15 min / 1 h / 6 h / 24 h charts and hover details;
- configurable thresholds, toast and browser notifications;
- dark / light / auto themes and a settings panel;
- live updates over Server-Sent Events, automatic reconnect, graceful
  fallbacks when sensors are unavailable;
- PWA manifest and service worker for installing PULSE as a desktop app.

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
python app.py --data-dir ./data
```

The server binds to localhost by default. History and settings stay in `data/`;
no telemetry is collected. In the settings panel you can change alert thresholds,
switch themes, enable browser notifications, clear history, restart or stop the
server.

---

<div align="center">
  <sub>PULSE · built with Python, SSE and vanilla JavaScript</sub>
</div>
