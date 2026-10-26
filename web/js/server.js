// Подключение карты к серверу (серверная часть Байаса, модель Баямана).
// Если страница открыта не через сервер (например, файлом), остаётся демо-режим.
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  // Перевод координат сервера (метры, сетка 0…600 м) в координаты SVG карты 720×600.
  const sx = x => 120 + x * 0.8, sy = y => 80 + y * (220 / 300);
  const GATE_EDGE = {
    north: p => ({y: -15}), south: p => ({y: 615}), west: p => ({x: -15}), east: p => ({x: 735})
  };
  const STATUS = {idle: 'Не запущено', running: 'Идёт моделирование', paused: 'Пауза', completed: 'Завершено'};

  const RUN_STATUS = {running: 'идёт', paused: 'пауза', completed: 'завершён', stopped: 'остановлен'};

  let network = null, last = null, busy = false, viewing = null, lastStatus = null;

  const LIVE_NOTE = 'Данные с сервера: машины и светофоры считает модель Баямана, запуски и снимки состояния сохраняются в базе данных.';
  const mmss = s => `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(Math.floor(s % 60)).padStart(2, '0')}`;

  async function api(path, body) {
    const res = await fetch(path, body === undefined ? {} : {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw Error(typeof data.detail === 'string' ? data.detail : `Ошибка ${res.status}`);
    return data;
  }

  // Состояние сервера → формат TrafficMap.setState (см. docs/dosaly-20.md).
  function toSnapshot(msg) {
    const st = msg.state;
    const green = network.signal_defaults.green_seconds;
    const intersections = network.nodes.map(n => {
      const node = {id: n.code, x: sx(n.x), y: sy(n.y)};
      // Въезды ставим сразу за краем карты, чтобы машины появлялись без задержки.
      if (n.type === 'gate') return {...node, ...GATE_EDGE[n.side](node), boundary: true};
      const sig = st && st.signals[n.code];
      return {...node, mode: sig ? sig.mode : null, phase: sig ? sig.phase : null,
        recommended: Number.isFinite(green) ? {nsGreen: green, ewGreen: green} : null};
    });
    const lengths = new Map(network.roads.map(r => [r.code, r.length_m]));
    const roads = network.roads.map(r => {
      const live = st && st.roads[r.code];
      return {id: r.code, from: r.from_node, to: r.to_node, capacity: r.capacity_veh,
        status: live ? live.status : r.status,
        queue: live ? live.stopped : null, count: live ? live.vehicles : undefined,
        speed: live && live.avg_speed_kmh !== null ? live.avg_speed_kmh : undefined};
    });
    const vehicles = st ? st.vehicles.map(v => ({
      id: v.id, roadId: v.road, progress: Math.min(1, Math.max(0, v.pos_m / lengths.get(v.road)))
    })) : [];
    return {intersections, roads, vehicles, notifications: notes(msg, roads)};
  }

  function notes(msg, roads) {
    const list = [];
    const st = msg.state;
    if (!st) return [{level: 'info', text: 'Моделирование не запущено. Выберите сценарий и нажмите «Старт».'}];
    const time = mmss(st.time_s);
    if (msg.status === 'completed') list.push({level: 'info', time, text: `Сценарий ${msg.run.scenario} завершён: ${st.stats.completed_trips} поездок.`});
    for (const r of roads) {
      if (r.status === 'closed') list.push({level: 'warn', time, text: `Дорога ${r.id} (${r.from} → ${r.to}) закрыта.`, intersectionId: r.to});
      else if (r.queue / r.capacity > 0.6) list.push({level: 'alert', time, text: `Затор на подходе ${r.from} → ${r.to}: ${r.queue} из ${r.capacity}.`, intersectionId: r.to});
    }
    list.push({level: 'info', time, text: `В сети ${st.stats.vehicles_in_network} авто, стоят ${st.stats.stopped}, средняя скорость ${st.stats.avg_speed_kmh} км/ч.`});
    return list;
  }

  function render(msg) {
    last = msg;
    if (msg.status !== lastStatus) { lastStatus = msg.status; loadRuns(); }
    if (viewing) return; // на карте сохранённый запуск — живые данные не перерисовываем
    window.TrafficMap.setState(toSnapshot(msg));
    $('source').textContent = 'Сервер · модель Баямана';
    const run = msg.run, st = msg.state;
    $('sim-status').textContent = STATUS[msg.status] || msg.status;
    $('sim-time').textContent = st ? `${mmss(st.time_s)} / ${mmss(run.duration_s)}` : '—';
    $('sim-run').textContent = run ? `Запуск №${run.id} · ${run.scenario} · seed ${run.seed}` : 'Нет активного запуска';
    $('sim-trips').textContent = st ? String(st.stats.completed_trips) : '—';
    const active = msg.status === 'running' || msg.status === 'paused';
    $('sim-start').disabled = busy || active;
    $('sim-start').textContent = active ? 'Запущено' : 'Старт';
    $('sim-hint').textContent = !active ? '' : msg.status === 'paused'
      ? `Запуск №${run.id} на паузе. «Продолжить» — дальше, «Сброс» — закончить и начать новый.`
      : `Идёт запуск №${run.id}. Новый запуск — после «Сброс»; результаты текущего сохранятся.`;
    $('sim-pause').disabled = busy || !active;
    $('sim-pause').textContent = msg.status === 'paused' ? 'Продолжить' : 'Пауза';
    $('sim-reset').disabled = busy || msg.status === 'idle';
    $('sim-scenario').disabled = $('sim-seed').disabled = active;
    document.querySelectorAll('#sim-speed button').forEach(b => {
      b.setAttribute('aria-pressed', String(Number(b.dataset.speed) === msg.speed));
    });
  }

  // ---------- Сохранённые запуски ----------
  async function loadRuns() {
    let runs;
    try { runs = await api('/api/runs?limit=20'); } catch (e) { return; }
    $('runs-panel').hidden = false;
    const table = $('runs-table');
    const head = document.createElement('tr');
    ['№', 'Сценарий', 'Seed', 'Статус', 'Модельное время', 'Завершено поездок', 'Начат', ''].forEach(t => {
      const th = document.createElement('th'); th.textContent = t; head.append(th);
    });
    if (!runs.length) {
      const tr = document.createElement('tr'), td = document.createElement('td');
      td.colSpan = 8; td.textContent = 'Запусков пока нет.'; tr.append(td);
      table.replaceChildren(head, tr);
      return;
    }
    table.replaceChildren(head, ...runs.map(r => {
      const tr = document.createElement('tr');
      if (viewing === r.id) tr.className = 'viewing';
      const trips = r.summary ? r.summary.completed_trips : '—';
      const started = new Date(r.created_at).toLocaleString('ru-RU', {day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit'});
      [r.id, r.scenario, r.seed, RUN_STATUS[r.status] || r.status, mmss(r.model_time_s), trips, started].forEach(v => {
        const td = document.createElement('td'); td.textContent = String(v); tr.append(td);
      });
      const td = document.createElement('td'), b = document.createElement('button');
      b.type = 'button'; b.className = 'btn'; b.textContent = 'Показать';
      b.addEventListener('click', () => showRun(r));
      td.append(b); tr.append(td);
      return tr;
    }));
  }

  async function showRun(run) {
    const states = await api(`/api/runs/${run.id}/states?from_s=${Math.max(0, run.model_time_s - 0.001)}&limit=1`);
    if (!states.length) { $('sim-msg').textContent = `У запуска №${run.id} нет сохранённых снимков.`; return; }
    viewing = run.id;
    const snap = states[0];
    window.TrafficMap.setState(toSnapshot({status: run.status, run: {...run}, state: snap.state}));
    $('source').textContent = `Сохранённый запуск №${run.id}`;
    $('runs-live').hidden = false;
    $('map-note').textContent = `На карте — состояние запуска №${run.id} (${run.scenario}, seed ${run.seed}) на ${mmss(snap.model_time_s)} из базы данных.`;
    loadRuns();
  }

  function backToLive() {
    viewing = null;
    $('runs-live').hidden = true;
    $('map-note').textContent = LIVE_NOTE;
    if (last) render(last);
    loadRuns();
  }

  async function command(fn) {
    if (viewing) backToLive();
    busy = true; $('sim-msg').textContent = '';
    if (last) render(last);
    try { await fn(); } catch (e) { $('sim-msg').textContent = e.message; }
    busy = false;
    render(await api('/api/simulation/state'));
  }

  function connect() {
    const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/state`);
    ws.onmessage = e => render(JSON.parse(e.data));
    ws.onclose = () => { $('sim-msg').textContent = 'Нет связи с сервером, переподключение…'; setTimeout(connect, 2000); };
    ws.onopen = () => { $('sim-msg').textContent = ''; };
  }

  async function init() {
    if (!location.protocol.startsWith('http')) return;
    try {
      const [net, scenarios] = await Promise.all([api('/api/network'), api('/api/scenarios')]);
      network = net;
      $('sim-scenario').replaceChildren(...scenarios.map(s => {
        const o = document.createElement('option');
        o.value = s.code; o.textContent = `${s.code} — ${s.name}`;
        return o;
      }));
    } catch (e) {
      return; // сервера нет — работает демо
    }
    $('sim-panel').hidden = false;
    $('map-note').textContent = LIVE_NOTE;
    $('runs-live').addEventListener('click', backToLive);
    $('sim-start').addEventListener('click', () => command(() => api('/api/simulation/start', {
      scenario: $('sim-scenario').value, seed: Number($('sim-seed').value) || 0,
      speed: last ? last.speed : 1
    })));
    $('sim-pause').addEventListener('click', () => command(() =>
      api(last && last.status === 'paused' ? '/api/simulation/resume' : '/api/simulation/pause', {})));
    $('sim-reset').addEventListener('click', () => command(() => api('/api/simulation/reset', {})));
    document.querySelectorAll('#sim-speed button').forEach(b => b.addEventListener('click',
      () => command(() => api('/api/simulation/speed', {speed: Number(b.dataset.speed)}))));
    render(await api('/api/simulation/state'));
    connect();
  }

  init();
})();
