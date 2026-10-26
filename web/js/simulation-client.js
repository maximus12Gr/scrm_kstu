// Связь карты с общим сервером моделирования. Только сервер меняет состояние машин.
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const STATUS = {idle: 'Готово к запуску', running: 'Моделирование идёт', paused: 'Пауза',
    completed: 'Завершён', stopped: 'Остановлен'};
  let network, scenarios = [], latest, connected = false, busy = false, polling = false;
  let selectedSpeed = 1, previousRun, previousStatus, revision = 0;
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
      throw Error(typeof detail === 'string' ? detail : `Сервер вернул ошибку ${response.status}.`);
    }
    return response.json();
  }

  function controls() {
    const status = latest?.status || 'idle', locked = !connected || busy;
    $('sim-start').disabled = locked || status === 'running';
    $('sim-start').textContent = status === 'paused' ? 'Продолжить' : 'Пуск';
    $('sim-pause').disabled = locked || status !== 'running';
    $('sim-reset').disabled = locked || status === 'idle';
    for (const id of ['scenario', 'seed']) $(id).disabled = locked || ['running', 'paused'].includes(status);
    document.querySelectorAll('[data-speed]').forEach(button => {
      button.disabled = locked;
      button.setAttribute('aria-pressed', String(Number(button.dataset.speed) === selectedSpeed));
    });
    $('refresh-runs').disabled = locked;
    $('simulation-status').textContent = connected ? STATUS[status] : 'Нет связи с сервером';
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
      intersections: nodes.map(n => ({id: n.code, x: 120 + (n.x - minX) / (maxX - minX || 1) * 480,
        y: 80 + (n.y - minY) / (maxY - minY || 1) * 440, boundary: n.type !== 'intersection',
        mode: 'fixed', phase: signalPhase(live?.signals[n.code]),
        recommended: {nsGreen: network.signal_defaults.green_s, ewGreen: network.signal_defaults.green_s}})),
      roads: network.roads.map(r => {
        const road = live?.roads[r.code], speeds = vehicleSpeeds.get(r.code) || [];
        return {id: r.code, from: r.from_node, to: r.to_node, capacity: r.capacity_veh,
          queue: road?.stopped ?? 0, count: road?.vehicles ?? 0, status: road?.status || r.status,
          speed: road?.avg_speed_kmh ?? (speeds.length ? speeds.reduce((a, b) => a + b, 0) / speeds.length : null)};
      }),
      vehicles: (live?.vehicles || []).map(v => ({id: String(v.id), roadId: v.road,
        progress: Math.min(1, Math.max(0, v.pos_m / network.roads.find(r => r.code === v.road).length_m))})),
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
    connected = true;
    window.TrafficMap.setState(mapSnapshot(message));
    $('source').textContent = 'Сервер моделирования · фиксированный режим';
    $('model-time').textContent = clock(message.run?.model_time_s);
    if (message.run && (changedRun || ['running', 'paused'].includes(message.status))) {
      $('scenario').value = message.run.scenario; $('seed').value = message.run.seed;
    }
    controls();
  }

  async function poll() {
    if (polling || busy) return;
    polling = true;
    const requestedRevision = revision;
    try {
      if (!network) {
        [network, scenarios] = await Promise.all([request('/api/network'), request('/api/scenarios')]);
        $('scenario').replaceChildren(...scenarios.map(s => new Option(s.name, s.code)));
      }
      const message = await request('/api/simulation/state');
      if (requestedRevision !== revision) return;
      apply(message);
      $('simulation-error').textContent = '';
    } catch (error) {
      if (requestedRevision !== revision) return;
      connected = false;
      network = undefined;
      $('source').textContent = 'Нет связи с сервером';
      $('simulation-error').textContent = `Не удалось обновить модель: ${error.message} Подключение повторится автоматически.`;
      controls();
    } finally { polling = false; }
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
    try {
      const runs = await request('/api/runs');
      $('runs-message').textContent = runs.length ? `Последние запуски: ${runs.length}` : 'Сохранённых запусков пока нет.';
      $('runs-list').replaceChildren(...runs.map(run => {
        const tr = document.createElement('tr');
        const scenario = scenarios.find(s => s.code === run.scenario)?.name || run.scenario;
        for (const text of [`№${run.id}`, `${scenario} / ${run.seed}`, STATUS[run.status] || run.status,
          clock(run.model_time_s), String(run.summary?.completed_trips ?? '—')]) {
          const td = document.createElement('td'); td.textContent = text; tr.append(td);
        }
        const td = document.createElement('td'), button = document.createElement('button');
        button.textContent = 'Посмотреть'; button.setAttribute('aria-label', `Результат запуска ${run.id}`);
        button.addEventListener('click', async () => {
          try {
            const saved = await request(`/api/runs/${run.id}`);
            $('run-details').hidden = false;
            const fields = {completed_trips: 'Завершили путь, авто', throughput_veh_h: 'Пропускная способность, авто/ч',
              avg_travel_time_s: 'Среднее время поездки, с', avg_stops_per_vehicle: 'Среднее число остановок',
              vehicles_left_in_network: 'Осталось в сети, авто', waiting_to_enter: 'Ожидают въезда, авто',
              arrived_vehicles: 'Поступило на въезды, авто'};
            const summary = saved.summary ? Object.entries(fields)
              .filter(([key]) => key in saved.summary)
              .map(([key, label]) => `${label}: ${saved.summary[key] ?? 'нет завершённых поездок'}`).join('\n')
              : 'Запуск ещё не завершён.';
            $('run-details').textContent = `Запуск №${saved.id} · ${scenario}\nSeed: ${saved.seed} · версия сети: ${saved.network_id}\n` +
              `Статус: ${STATUS[saved.status]} · время модели: ${clock(saved.model_time_s)}\n` +
              `Режим: фиксированный\n\n${summary}`;
          } catch (error) { $('runs-message').textContent = error.message; }
        });
        td.append(button); tr.append(td); return tr;
      }));
    } catch (error) { $('runs-message').textContent = `Не удалось загрузить историю: ${error.message}`; }
  }

  if (location.protocol === 'file:') {
    $('simulation-status').textContent = 'Просмотр демо';
    $('simulation-note').textContent = 'Открыто автономное демо интерфейса. Для полной системы запустите Start-Traffic.cmd и откройте http://127.0.0.1:8000. В демо машины не соблюдают светофоры; управление и сохранение недоступны.';
    return;
  }

  $('sim-start').addEventListener('click', () => {
    if (latest?.status === 'paused') return command('resume');
    const seed = Number($('seed').value);
    if (!$('seed').value.trim() || !Number.isInteger(seed) || seed < 0 || seed > 2147483647) {
      $('simulation-error').textContent = 'Seed должен быть целым числом от 0 до 2147483647.'; return;
    }
    command('start', {scenario: $('scenario').value, seed, mode: 'fixed', speed: selectedSpeed});
  });
  $('sim-pause').addEventListener('click', () => command('pause'));
  $('sim-reset').addEventListener('click', () => command('reset'));
  document.querySelectorAll('[data-speed]').forEach(b => b.addEventListener('click', () => command('speed', {speed: Number(b.dataset.speed)})));
  $('refresh-runs').addEventListener('click', refreshRuns);
  document.querySelector('[data-page="analytics"]').addEventListener('click', refreshRuns);
  poll(); setInterval(poll, 500);
})();
