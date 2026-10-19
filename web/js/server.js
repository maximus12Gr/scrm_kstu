// Подключение карты к серверу (серверная часть Байаса, модель Баямана).
// Если страница открыта не через сервер (например, файлом), остаётся демо-режим.
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  // Перевод координат сервера (метры, сетка 0…600 м) в координаты SVG карты 720×600.
  const sx = x => 120 + x * 0.8, sy = y => 80 + y * (220 / 300);
  const STATUS = {idle: 'Не запущено', running: 'Идёт моделирование', paused: 'Пауза', completed: 'Завершено'};

  let network = null, last = null, busy = false;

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
      if (n.type === 'gate') return {...node, boundary: true};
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
    window.TrafficMap.setState(toSnapshot(msg));
    $('source').textContent = 'Сервер · модель Баямана';
    const run = msg.run, st = msg.state;
    $('sim-status').textContent = STATUS[msg.status] || msg.status;
    $('sim-time').textContent = st ? `${mmss(st.time_s)} / ${mmss(run.duration_s)}` : '—';
    $('sim-run').textContent = run ? `Запуск №${run.id} · ${run.scenario} · seed ${run.seed}` : 'Нет активного запуска';
    $('sim-trips').textContent = st ? String(st.stats.completed_trips) : '—';
    const active = msg.status === 'running' || msg.status === 'paused';
    $('sim-start').disabled = busy || active;
    $('sim-pause').disabled = busy || !active;
    $('sim-pause').textContent = msg.status === 'paused' ? 'Продолжить' : 'Пауза';
    $('sim-reset').disabled = busy || msg.status === 'idle';
    $('sim-scenario').disabled = $('sim-seed').disabled = active;
    document.querySelectorAll('#sim-speed button').forEach(b => {
      b.setAttribute('aria-pressed', String(Number(b.dataset.speed) === msg.speed));
    });
  }

  async function command(fn) {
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
    $('map-note').textContent = 'Данные с сервера: машины и светофоры считает модель Баямана, запуски и снимки состояния сохраняются в базе данных.';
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
