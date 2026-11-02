// Связь карты с общим сервером моделирования. Только сервер меняет состояние машин.
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const STATUS = {idle: 'Готово к запуску', running: 'Моделирование идёт', paused: 'Пауза',
    completed: 'Завершён', stopped: 'Остановлен'};
  const MODES = {fixed: 'Фиксированный', adaptive: 'Адаптивный', coordinated: 'Зелёная волна'};
  let network, scenarios = [], latest, connected = false, busy = false, polling = false;
  let currentUser = null, sessionRevision = 0, runsRevision = 0;
  let selectedSpeed = 1, previousRun, previousStatus, revision = 0;
  let socket = null, lastStreamAt = 0, retryTimer = null;
  const events = [];

  function clock(seconds = 0) {
    const s = Math.floor(seconds);
    return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
  }

  async function request(path, options = {}) {
    const response = await fetch(path, {signal: AbortSignal.timeout(10000), ...options});
    if (!response.ok) {
      let detail;
      try { detail = (await response.json()).detail; } catch (_) { /* Показываем код ответа. */ }
      const error = Error(typeof detail === 'string' ? detail : `Сервер вернул ошибку ${response.status}.`);
      error.status = response.status;
      throw error;
    }
    return response.json();
  }

  window.TrafficAnalytics.configure({request, onUnauthorized: () => {
    setUser(null);
    $('login-error').textContent = 'Сеанс завершён. Войдите снова.';
  }});

  function setUser(user) {
    sessionRevision++;
    revision++;
    currentUser = user;
    window.TrafficAnalytics.setUser(user);
    document.body.classList.toggle('auth-required', !user);
    $('login').hidden = Boolean(user);
    $('user-session').hidden = !user;
    if (user) {
      const names = {admin: 'Администратор', dispatcher: 'Диспетчер', analyst: 'Аналитик'};
      $('current-user').textContent = `${user.username} · ${names[user.role] || user.role}`;
      $('admin-signal-settings').hidden = user.role !== 'admin';
      connected = false;
      network = undefined;
      poll();
      if (user.role === 'admin') loadSignalSettings();
    } else {
      connected = false;
      network = undefined;
      latest = undefined;
      previousRun = undefined;
      previousStatus = undefined;
      $('runs-list').replaceChildren();
      $('runs-message').textContent = '';
      if (socket) { socket.close(); socket = null; }
      controls();
    }
  }

  function controls() {
    const status = latest?.status || 'idle', locked = !connected || busy;
    const canControl = ['admin', 'dispatcher'].includes(currentUser?.role);
    const commandLocked = locked || !canControl;
    $('sim-start').disabled = commandLocked || status === 'running';
    $('sim-start').textContent = status === 'paused' ? 'Продолжить' : 'Пуск';
    $('sim-pause').disabled = commandLocked || status !== 'running';
    $('sim-reset').disabled = commandLocked || status === 'idle';
    for (const id of ['scenario', 'seed', 'mode']) $(id).disabled = commandLocked || ['running', 'paused'].includes(status);
    document.querySelectorAll('[data-speed]').forEach(button => {
      button.disabled = commandLocked;
      button.setAttribute('aria-pressed', String(Number(button.dataset.speed) === selectedSpeed));
    });
    $('refresh-runs').disabled = locked || !currentUser;
    $('simulation-status').textContent = connected ? STATUS[status] : 'Нет связи с сервером';
    $('mode-description').textContent = $('mode').value === 'adaptive'
      ? 'Адаптивный режим · зелёный 15–60 с по спросу и заполненности'
    : $('mode').value === 'coordinated'
      ? 'Зелёная волна · последовательный зелёный на I1–I2–I3'
      : 'Фиксированный режим · цикл по расписанию';
  }

  async function loadSignalSettings() {
    try {
      const bounds = await request('/api/settings/signals');
      $('min-green').value = bounds.min_green_s;
      $('max-green').value = bounds.max_green_s;
      $('signal-settings-message').textContent = 'Настройки сохранены на сервере.';
    } catch (error) {
      $('signal-settings-message').textContent = `Не удалось загрузить настройки: ${error.message}`;
    }
  }

  function mapSnapshot(message) {
    const nodes = network.nodes, inner = nodes.filter(n => n.type === 'intersection');
    const minX = Math.min(...inner.map(n => n.x)), maxX = Math.max(...inner.map(n => n.x));
    const minY = Math.min(...inner.map(n => n.y)), maxY = Math.max(...inner.map(n => n.y));
    const live = message.state;
    const signalPhase = signal => !signal ? 'ALL_RED' : signal.ns === 'green' ? 'NS_GREEN'
      : signal.ns === 'yellow' ? 'NS_YELLOW' : signal.ew === 'green' ? 'EW_GREEN'
        : signal.ew === 'yellow' ? 'EW_YELLOW' : 'ALL_RED';
    const vehicleSpeeds = new Map();
    for (const car of live?.vehicles || []) {
      const values = vehicleSpeeds.get(car.road) || [];
      values.push(car.speed_kmh); vehicleSpeeds.set(car.road, values);
    }
    const snapshot = {
      time_s: live?.time_s ?? 0,
      intersections: nodes.map(n => ({id: n.code, x: 240 + (n.x - minX) / (maxX - minX || 1) * 960,
        y: 160 + (n.y - minY) / (maxY - minY || 1) * 880, boundary: n.type !== 'intersection',
        mode: live?.signals[n.code]?.mode || 'fixed', phase: signalPhase(live?.signals[n.code]),
        ns: live?.signals[n.code]?.ns || 'red', ew: live?.signals[n.code]?.ew || 'red',
        remaining_s: live?.signals[n.code]?.remaining_s,
        recommended: {nsGreen: live?.signals[n.code]?.ns_green_s ?? network.signal_defaults.green_s,
          ewGreen: live?.signals[n.code]?.ew_green_s ?? network.signal_defaults.green_s},
        metrics: live?.intersections?.[n.code]})),
      roads: network.roads.map(r => {
        const road = live?.roads[r.code], speeds = vehicleSpeeds.get(r.code) || [];
        return {id: r.code, from: r.from_node, to: r.to_node, capacity: r.capacity_veh, length_m: r.length_m,
          queue: road?.stopped ?? 0, count: road?.vehicles ?? 0, status: road?.status || r.status,
          speed: road?.avg_speed_kmh ?? (speeds.length ? speeds.reduce((a, b) => a + b, 0) / speeds.length : null)};
      }),
      vehicles: (live?.vehicles || []).map(v => ({id: String(v.id), roadId: v.road, junction: v.junction,
        progress: Math.min(1, Math.max(0, v.pos_m / network.roads.find(r => r.code === v.road).length_m))})),
      crosswalks: live?.crosswalks || [], pedestrians: live?.pedestrians || [],
      notifications: [...events]
    };
    for (const road of snapshot.roads.filter(r => r.status === 'closed')) {
      snapshot.notifications.unshift({level: 'warn', text: `Дорога ${road.from} → ${road.to} закрыта.`});
    }
    return snapshot;
  }

  function apply(message) {
    const changedRun = message.run?.id !== previousRun;
    if (changedRun) window.TrafficMap.resetHistory();
    if (message.status !== previousStatus || changedRun) {
      events.unshift({level: 'info', text: `${STATUS[message.status]}${message.run ? ` · запуск №${message.run.id}` : ''}`,
        time: clock(message.run?.model_time_s)});
      events.splice(30);
    }
    previousRun = message.run?.id; previousStatus = message.status;
    latest = message; selectedSpeed = message.speed;
    window.TrafficAnalytics.updateState(message);
    connected = true;
    window.TrafficMap.setState(mapSnapshot(message));
    $('source').textContent = socket?.readyState === WebSocket.OPEN ? 'Сервер подключён · прямой эфир' : 'Сервер подключён · HTTP';
    $('source').dataset.connected = 'true';
    $('model-time').textContent = clock(message.run?.model_time_s);
    const stats = message.state?.stats || {};
    $('live-cars').textContent = stats.vehicles_in_network ?? 0;
    $('live-stopped').textContent = stats.stopped ?? 0;
    $('live-ped-waiting').textContent = stats.pedestrians_waiting ?? (message.state?.pedestrians || []).filter(p => p.status === 'waiting').length;
    $('live-ped-crossing').textContent = stats.pedestrians_crossing ?? (message.state?.pedestrians || []).filter(p => p.status === 'crossing').length;
    if (message.run && (changedRun || ['running', 'paused'].includes(message.status))) {
      $('scenario').value = message.run.scenario; $('seed').value = message.run.seed;
      $('mode').value = message.run.mode;
    }
    controls();
  }

  async function poll() {
    if (polling || busy || !currentUser) return;
    polling = true;
    const requestedRevision = revision;
    const requestedAt = performance.now();
    try {
      if (!network) {
        const [loadedNetwork, loadedScenarios] = await Promise.all([request('/api/network'), request('/api/scenarios')]);
        if (requestedRevision !== revision || !currentUser) return;
        network = loadedNetwork;
        scenarios = loadedScenarios;
        $('scenario').replaceChildren(...scenarios.map(s => new Option(s.name, s.code)));
<<<<<<< HEAD
        $('compare-scenario').replaceChildren(...scenarios.map(s => new Option(s.name, s.code)));
=======
        window.TrafficAnalytics.setScenarios(scenarios);
>>>>>>> afb8abd2728188b7e1f26d9ef5d38409e37a527e
      }
      const message = await request('/api/simulation/state');
      if (requestedRevision !== revision || lastStreamAt > requestedAt) return;
      apply(message);
      if (!socket || socket.readyState === WebSocket.CLOSED) connectStream();
      $('simulation-error').textContent = '';
    } catch (error) {
      if (requestedRevision !== revision) return;
      if (error.status === 401) {
        setUser(null);
        $('login-error').textContent = 'Сеанс завершён. Войдите снова.';
        return;
      }
      connected = false;
      network = undefined;
      $('source').textContent = 'Нет связи с сервером';
      $('source').dataset.connected = 'false';
      $('simulation-error').textContent = `Не удалось обновить модель: ${error.message} Подключение повторится автоматически.`;
      controls();
    } finally { polling = false; }
  }

  function connectStream() {
    if (!network || socket?.readyState === WebSocket.OPEN || socket?.readyState === WebSocket.CONNECTING) return;
    clearTimeout(retryTimer);
    const stream = new WebSocket(`${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}/ws/state`);
    socket = stream;
    stream.addEventListener('message', event => {
      if (socket !== stream || busy || !network || !navigator.onLine) return;
      try {
        const message = JSON.parse(event.data);
        if (message.type !== 'state') return;
        if (message.run?.id === latest?.run?.id && message.run && latest?.run &&
          (message.run.model_time_s < latest.run.model_time_s ||
          (latest.status === 'paused' && message.status === 'running' && message.run.model_time_s <= latest.run.model_time_s))) return;
        lastStreamAt = performance.now();
        apply(message); $('simulation-error').textContent = '';
      } catch (error) {
        $('simulation-error').textContent = `Не удалось отобразить состояние модели: ${error.message}`;
      }
    });
    stream.addEventListener('close', () => {
      if (socket !== stream) return;
      socket = null; lastStreamAt = 0;
      network = undefined;
      retryTimer = setTimeout(poll, 500);
    });
    stream.addEventListener('error', () => stream.close());
  }

  async function command(name, body) {
    if (busy) return;
    revision++;
    busy = true; controls();
    try {
      await request(`/api/simulation/${name}`, {method: 'POST', headers: {'Content-Type': 'application/json'},
        ...(body === undefined ? {} : {body: JSON.stringify(body)})});
      apply(await request('/api/simulation/state'));
      $('simulation-error').textContent = '';
      await refreshRuns();
    } catch (error) { $('simulation-error').textContent = error.message; }
    finally { busy = false; controls(); }
  }

  async function refreshRuns() {
    if (!currentUser) return;
    const session = sessionRevision, sequence = ++runsRevision;
    try {
      const runs = await request('/api/runs');
      if (session !== sessionRevision || sequence !== runsRevision || !currentUser) return;
      window.TrafficAnalytics.setRuns(runs);
      $('runs-message').textContent = runs.length ? `Последние запуски: ${runs.length}` : 'Сохранённых запусков пока нет.';
      $('runs-list').replaceChildren(...runs.map(run => {
        const tr = document.createElement('tr');
        const scenario = scenarios.find(s => s.code === run.scenario)?.name || run.scenario;
<<<<<<< HEAD
        for (const text of [`№${run.id}`, `${scenario} / ${run.seed}`, MODES[run.mode] || run.mode,
          STATUS[run.status] || run.status,
=======
        const modes = {fixed: 'Фиксированный', adaptive: 'Адаптивный', coordinated: 'Согласованный'};
        for (const text of [`№${run.id}`, `${scenario} / ${run.seed}`, modes[run.mode] || run.mode, STATUS[run.status] || run.status,
>>>>>>> afb8abd2728188b7e1f26d9ef5d38409e37a527e
          clock(run.model_time_s), String(run.summary?.completed_trips ?? '—')]) {
          const td = document.createElement('td'); td.textContent = text; tr.append(td);
        }
        const td = document.createElement('td'), button = document.createElement('button');
        button.textContent = 'Посмотреть'; button.setAttribute('aria-label', `Результат запуска ${run.id}`);
<<<<<<< HEAD
        button.addEventListener('click', async () => {
          try {
            const saved = await request(`/api/runs/${run.id}`);
            $('run-details').hidden = false;
            const fields = {completed_trips: 'Завершили путь, авто', throughput_veh_h: 'Пропускная способность, авто/ч',
              avg_travel_time_s: 'Среднее время поездки, с', avg_stops_per_vehicle: 'Среднее число остановок',
              vehicles_left_in_network: 'Осталось в сети, авто', waiting_to_enter: 'Ожидают въезда, авто',
              arrived_vehicles: 'Поступило на въезды, авто', pedestrians_completed: 'Закончили переход, чел.',
              pedestrians_waiting: 'Ожидают перехода, чел.', pedestrians_crossing: 'На переходе, чел.',
              pedestrian_avg_wait_s: 'Среднее ожидание пешехода, с'};
            const summary = saved.summary ? Object.entries(fields)
              .filter(([key]) => key in saved.summary)
              .map(([key, label]) => `${label}: ${saved.summary[key] ?? 'нет завершённых поездок'}`).join('\n')
              : 'Запуск ещё не завершён.';
            $('run-details').textContent = `Запуск №${saved.id} · ${scenario}\nSeed: ${saved.seed} · версия сети: ${saved.network_id}\n` +
              `Статус: ${STATUS[saved.status]} · время модели: ${clock(saved.model_time_s)}\n` +
              `Режим: ${MODES[saved.mode] || saved.mode}\n\n${summary}`;
          } catch (error) { $('runs-message').textContent = error.message; }
=======
        button.addEventListener('click', () => {
          window.TrafficAnalytics.selectRun(run.id);
          $('analytics-run').focus();
          $('analytics-run').scrollIntoView({block: 'nearest'});
>>>>>>> afb8abd2728188b7e1f26d9ef5d38409e37a527e
        });
        td.append(button); tr.append(td); return tr;
      }));
      window.TrafficAnalytics.refresh();
    } catch (error) {
      if (session !== sessionRevision || sequence !== runsRevision || !currentUser) return;
      $('runs-message').textContent = `Не удалось загрузить историю: ${error.message}`;
    }
  }

  async function compareRuns() {
    const scenario = $('compare-scenario').value;
    const seed = Number($('compare-seed').value);
    if (!Number.isInteger(seed) || seed < 0) {
      $('comparison-message').textContent = 'Seed должен быть неотрицательным целым числом.';
      return;
    }
    try {
      const rows = await request(`/api/comparisons?scenario=${encodeURIComponent(scenario)}&seed=${seed}`);
      $('comparison-message').textContent = rows.length
        ? `Найдено запусков: ${rows.length}. Для полного сравнения нужны три режима с одинаковым seed.`
        : 'Запусков для этой ситуации и seed пока нет.';
      $('comparison-list').replaceChildren(...rows.map(row => {
        const tr = document.createElement('tr');
        for (const value of [row.mode_name, `№${row.run_id}`, row.completed_trips ?? '—',
          row.throughput_veh_h ?? '—', row.avg_travel_time_s ?? '—', row.avg_stops_per_vehicle ?? '—']) {
          const td = document.createElement('td'); td.textContent = String(value); tr.append(td);
        }
        return tr;
      }));
      const max = Math.max(1, ...rows.map(row => Number(row.throughput_veh_h) || 0));
      const chart = $('comparison-chart');
      chart.replaceChildren();
      rows.forEach((row, index) => {
        const value = Number(row.throughput_veh_h) || 0;
        const x = 30 + index * 200, height = value / max * 120;
        const bar = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
        bar.setAttribute('x', x); bar.setAttribute('y', 145 - height);
        bar.setAttribute('width', 110); bar.setAttribute('height', height);
        bar.setAttribute('fill', '#008d85');
        const label = document.createElementNS('http://www.w3.org/2000/svg', 'text');
        label.setAttribute('x', x); label.setAttribute('y', 165);
        label.textContent = MODES[row.mode] || row.mode;
        const number = document.createElementNS('http://www.w3.org/2000/svg', 'text');
        number.setAttribute('x', x); number.setAttribute('y', 140 - height);
        number.textContent = `${value} авто/ч`;
        chart.append(bar, label, number);
      });
      const link = $('comparison-csv');
      link.href = `/api/comparisons.csv?scenario=${encodeURIComponent(scenario)}&seed=${seed}`;
      link.hidden = !rows.length;
    } catch (error) {
      $('comparison-message').textContent = `Не удалось сравнить запуски: ${error.message}`;
    }
  }

  if (location.protocol === 'file:') {
    $('source').textContent = 'Требуется сервер моделирования';
    $('simulation-status').textContent = 'Сервер не подключён';
    $('simulation-note').textContent = 'Запустите Start-Traffic.cmd и откройте http://127.0.0.1:8000. Движение машин, пешеходы и сигналы рассчитываются сервером; для работы требуется подключение к нему.';
    return;
  }

  $('login-form').addEventListener('submit', async event => {
    event.preventDefault();
    $('login-error').textContent = '';
    try {
      const result = await request('/api/auth/login', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({username: $('login-username').value, password: $('login-password').value})
      });
      $('login-password').value = '';
      setUser(result.user);
    } catch (error) {
      $('login-error').textContent = error.message;
    }
  });
  $('logout').addEventListener('click', async () => {
    try { await request('/api/auth/logout', {method: 'POST'}); }
    catch (error) { $('login-error').textContent = `Не удалось завершить сеанс: ${error.message}`; }
    setUser(null);
  });
  $('signal-settings-form').addEventListener('submit', async event => {
    event.preventDefault();
    const min_green_s = Number($('min-green').value), max_green_s = Number($('max-green').value);
    $('signal-settings-message').textContent = 'Сохраняем…';
    try {
      const result = await request('/api/settings/signals', {
        method: 'PUT', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({min_green_s, max_green_s})
      });
      $('signal-settings-message').textContent = `Сохранено: ${result.min_green_s}–${result.max_green_s} с.`;
    } catch (error) {
      $('signal-settings-message').textContent = error.message;
    }
  });
  $('mode').addEventListener('change', controls);
  $('sim-start').addEventListener('click', () => {
    if (latest?.status === 'paused') return command('resume');
    const seed = Number($('seed').value);
    if (!$('seed').value.trim() || !Number.isInteger(seed) || seed < 0 || seed > 2147483647) {
      $('simulation-error').textContent = 'Seed должен быть целым числом от 0 до 2147483647.'; return;
    }
    command('start', {scenario: $('scenario').value, seed, mode: $('mode').value, speed: selectedSpeed});
  });
  $('sim-pause').addEventListener('click', () => command('pause'));
  $('sim-reset').addEventListener('click', () => command('reset'));
  document.querySelectorAll('[data-speed]').forEach(b => b.addEventListener('click', () => command('speed', {speed: Number(b.dataset.speed)})));
  $('refresh-runs').addEventListener('click', refreshRuns);
  document.querySelector('[data-page="analytics"]').addEventListener('click', refreshRuns);
  $('compare-runs').addEventListener('click', compareRuns);
  request('/api/auth/me').then(setUser).catch(error => {
    if (error.status !== 401) $('login-error').textContent = `Сервер авторизации недоступен: ${error.message}`;
  });
  setInterval(() => {
    if (currentUser && (performance.now() - lastStreamAt > 1500 || !connected)) poll();
  }, 1000);
  window.addEventListener('online', () => {
    lastStreamAt = 0;
    if (currentUser) poll();
  });
  window.addEventListener('offline', () => {
    connected = false;
    $('source').textContent = 'Нет связи с сервером';
    $('source').dataset.connected = 'false';
    $('simulation-error').textContent = 'Связь прервана. Состояние карты сохранено; подключение восстановится автоматически.';
    controls();
  });
})();
