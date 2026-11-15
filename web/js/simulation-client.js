// Связь карты с общим сервером моделирования. Только сервер меняет состояние машин.
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const STATUS = {idle: 'Готово к запуску', prepared: 'Ситуация загружена · ожидает пуска', running: 'Моделирование идёт', paused: 'Пауза',
    completed: 'Завершён', stopped: 'Остановлен'};
  const MODES = {fixed: 'Фиксированный', adaptive: 'Адаптивный', coordinated: 'Зелёная волна'};
  let network, scenarios = [], corridors = [], latest, connected = false, busy = false, polling = false;
  let currentUser = null, sessionRevision = 0, runsRevision = 0;
  let selectedSpeed = 1, previousRun, previousStatus, previousPrepared, revision = 0;
  let socket = null, lastStreamAt = 0, retryTimer = null;
  const events = [];
  let activeWarnings = new Set();

  function updateWarnings(message) {
    if (!message.state || !network) { activeWarnings = new Set(); return; }
    const next = new Set();
    for (const road of network.roads) {
      const data = message.state.roads?.[road.code];
      if (!data) continue;
      const warnings = [];
      if (data.status === 'closed') warnings.push(['closed', `Дорога ${road.from_node} → ${road.to_node} закрыта.`]);
      if (data.stopped >= 25) warnings.push(['queue', `Длинная очередь на дороге ${road.from_node} → ${road.to_node}: ${data.stopped} авто.`]);
      if (road.capacity_veh > 0 && data.stopped / road.capacity_veh > 0.6) warnings.push(['congestion', `Затор на дороге ${road.from_node} → ${road.to_node}.`]);
      for (const [kind, text] of warnings) {
        const key = `${road.code}:${kind}`; next.add(key);
        if (!activeWarnings.has(key)) events.unshift({level: 'warn', text, time: clock(message.run?.model_time_s),
          intersectionId: road.to_node});
      }
    }
    events.splice(30); activeWarnings = next;
  }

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
      previousPrepared = undefined;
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
    const coordinated = $('mode').value === 'coordinated';
    const noCorridor = coordinated && !$('green-wave-corridor').value;
    $('green-wave-controls').hidden = !coordinated;
    $('green-wave-corridor').disabled = commandLocked || !coordinated || ['prepared', 'running', 'paused'].includes(status);
    $('sim-start').disabled = commandLocked || status === 'running' || noCorridor;
    $('sim-start').textContent = status === 'paused' ? 'Продолжить' : 'Пуск';
    $('sim-pause').disabled = commandLocked || status !== 'running';
    $('sim-reset').disabled = commandLocked || status === 'idle';
    for (const id of ['scenario', 'seed', 'mode']) $(id).disabled = commandLocked || ['prepared', 'running', 'paused'].includes(status);
    $('sim-load').disabled = commandLocked || ['running', 'paused'].includes(status) || !$('demo-preset').value || noCorridor;
    $('demo-preset').disabled = commandLocked || ['running', 'paused'].includes(status);
    document.querySelectorAll('[data-speed]').forEach(button => {
      button.disabled = commandLocked;
      button.setAttribute('aria-pressed', String(Number(button.dataset.speed) === selectedSpeed));
    });
    $('refresh-runs').disabled = locked || !currentUser;
    $('simulation-status').textContent = connected ? STATUS[status] : 'Нет связи с сервером';
    const descriptions = {
      fixed: 'Фиксированный режим · цикл по расписанию',
      adaptive: 'Адаптивный режим · зелёный по спросу и заполненности',
      coordinated: `Согласованный режим · зелёная волна ${$('green-wave-corridor').value.replaceAll('-', ' → ')}`
    };
    $('mode-description').textContent = descriptions[$('mode').value] || descriptions.fixed;
    const loadedWave = (latest?.prepared || latest?.run)?.green_wave;
    const wave = loadedWave && loadedWave.intersections.join('-') === $('green-wave-corridor').value
      && ['prepared', 'running', 'paused'].includes(status) ? loadedWave
      : corridors.find(item => item.code === $('green-wave-corridor').value);
    $('green-wave-description').textContent = wave
      ? `Сдвиги светофоров по времени проезда: ${wave.intersections.map((node, index) => `${node} +${Number(wave.offsets_s[index].toFixed(1))} с`).join(' · ')}`
      : 'Нет доступной главной улицы для этой сети.';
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
        directions: live?.signals[n.code]?.directions,
        remaining_s: live?.signals[n.code]?.remaining_s,
        recommended: {nsGreen: live?.signals[n.code]?.ns_green_s ?? network.signal_defaults.green_s,
          ewGreen: live?.signals[n.code]?.ew_green_s ?? network.signal_defaults.green_s},
        metrics: live?.intersections?.[n.code], decision: live?.signals[n.code]?.decision})),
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
    return snapshot;
  }

  function apply(message) {
    const changedRun = message.run?.id !== previousRun;
    const preparedSignature = JSON.stringify(message.prepared);
    const changedPrepared = preparedSignature !== previousPrepared;
    if (changedRun || changedPrepared) window.TrafficMap.resetHistory();
    if (message.status !== previousStatus || changedRun) {
      events.unshift({level: 'info', text: `${STATUS[message.status]}${message.run ? ` · запуск №${message.run.id}` : ''}`,
        time: clock(message.run?.model_time_s)});
      events.splice(30);
    }
    if (changedRun) activeWarnings = new Set();
    updateWarnings(message);
    previousRun = message.run?.id; previousStatus = message.status;
    previousPrepared = preparedSignature;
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
    const parameters = message.prepared || message.run;
    if (parameters && (message.prepared || changedRun || ['running', 'paused'].includes(message.status))) {
      $('scenario').value = parameters.scenario; $('seed').value = parameters.seed;
      $('mode').value = parameters.mode;
      if (parameters.green_wave && (changedRun || changedPrepared)) {
        $('green-wave-corridor').value = parameters.green_wave.intersections.join('-');
      }
      if ((changedRun || changedPrepared) && scenarios.find(s => s.code === parameters.scenario)?.demo) $('demo-preset').value = parameters.scenario;
    }
    const description = scenarios.find(s => s.code === parameters?.scenario)?.description;
    $('demo-description').textContent = description || '';
    controls();
  }

  async function poll() {
    if (polling || busy || !currentUser) return;
    polling = true;
    const requestedRevision = revision;
    const requestedAt = performance.now();
    try {
      if (!network) {
        const [loadedNetwork, loadedScenarios, loadedCorridors] = await Promise.all([
          request('/api/network'), request('/api/scenarios'), request('/api/green-wave/corridors')]);
        if (requestedRevision !== revision || !currentUser) return;
        network = loadedNetwork;
        scenarios = loadedScenarios;
        corridors = loadedCorridors;
        const chosenCorridor = $('green-wave-corridor').value;
        $('green-wave-corridor').replaceChildren(...corridors.map(item => new Option(item.name, item.code)));
        const defaultCorridor = network.green_wave?.intersections?.join('-');
        if (corridors.some(item => item.code === chosenCorridor)) $('green-wave-corridor').value = chosenCorridor;
        else if (corridors.some(item => item.code === defaultCorridor)) $('green-wave-corridor').value = defaultCorridor;
        const chosenScenario = $('scenario').value, chosenDemo = $('demo-preset').value;
        $('scenario').replaceChildren(...scenarios.map(s => new Option(s.name, s.code)));
        $('scenario').value = scenarios.some(s => s.code === chosenScenario) ? chosenScenario : (scenarios.some(s => s.code === 'S1') ? 'S1' : scenarios[0]?.code || '');
        $('demo-preset').replaceChildren(...scenarios.filter(s => s.demo).map(s => new Option(s.name, s.code)));
        if (scenarios.some(s => s.demo && s.code === chosenDemo)) $('demo-preset').value = chosenDemo;
        window.TrafficAnalytics.setScenarios(scenarios);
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
      const runs = await request('/api/runs?limit=500');
      if (session !== sessionRevision || sequence !== runsRevision || !currentUser) return;
      window.TrafficAnalytics.setRuns(runs);
      $('runs-message').textContent = runs.length ? `Последние запуски: ${runs.length}` : 'Сохранённых запусков пока нет.';
      $('runs-list').replaceChildren(...runs.map(run => {
        const tr = document.createElement('tr');
        const scenario = scenarios.find(s => s.code === run.scenario)?.name || run.scenario;
        const modeLabel = (MODES[run.mode] || run.mode) + (run.green_wave ? ` · ${run.green_wave.intersections.join(' → ')}` : '');
        for (const text of [`№${run.id}`, `${scenario} / ${run.seed}`, modeLabel,
          STATUS[run.status] || run.status,
          clock(run.model_time_s), String(run.summary?.completed_trips ?? '—')]) {
          const td = document.createElement('td'); td.textContent = text; tr.append(td);
        }
        const td = document.createElement('td'), button = document.createElement('button');
        button.textContent = 'Посмотреть'; button.setAttribute('aria-label', `Результат запуска ${run.id}`);
        button.addEventListener('click', () => {
          window.TrafficAnalytics.selectRun(run.id);
          $('analytics-run').focus();
          $('analytics-run').scrollIntoView({block: 'nearest'});
        });
        td.append(button); tr.append(td); return tr;
      }));
      window.TrafficAnalytics.refresh();
    } catch (error) {
      if (session !== sessionRevision || sequence !== runsRevision || !currentUser) return;
      $('runs-message').textContent = `Не удалось загрузить историю: ${error.message}`;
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
  $('green-wave-corridor').addEventListener('change', controls);
  function waveParameters() {
    return $('mode').value === 'coordinated'
      ? {green_wave_corridor: $('green-wave-corridor').value.split('-')} : {};
  }
  $('sim-load').addEventListener('click', () => {
    const seed = Number($('seed').value);
    if (!$('seed').value.trim() || !Number.isInteger(seed) || seed < 0 || seed > 2147483647) {
      $('simulation-error').textContent = 'Seed должен быть целым числом от 0 до 2147483647.'; return;
    }
    command('prepare', {scenario: $('demo-preset').value, seed, mode: $('mode').value, speed: selectedSpeed, ...waveParameters()});
  });
  $('sim-start').addEventListener('click', () => {
    if (latest?.status === 'paused') return command('resume');
    const seed = Number($('seed').value);
    if (!$('seed').value.trim() || !Number.isInteger(seed) || seed < 0 || seed > 2147483647) {
      $('simulation-error').textContent = 'Seed должен быть целым числом от 0 до 2147483647.'; return;
    }
    command('start', {scenario: $('scenario').value, seed, mode: $('mode').value, speed: selectedSpeed, ...waveParameters()});
  });
  $('sim-pause').addEventListener('click', () => command('pause'));
  $('sim-reset').addEventListener('click', () => command('reset'));
  document.querySelectorAll('[data-speed]').forEach(b => b.addEventListener('click', () => command('speed', {speed: Number(b.dataset.speed)})));
  $('refresh-runs').addEventListener('click', refreshRuns);
  document.querySelector('[data-page="analytics"]').addEventListener('click', refreshRuns);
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
