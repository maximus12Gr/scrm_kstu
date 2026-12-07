// Байас, этап 60 %: серия прогонов одной ситуации с разными потоками машин (ТЗ п. 7.2).
// Сервер считает серию сам; здесь только форма запуска, ход выполнения и результаты.
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const MODES = {fixed: 'Фиксированный', adaptive: 'Адаптивный', coordinated: 'Согласованный'};
  const COLUMNS = [
    ['queue_vehicles', 'Очередь, авто'],
    ['avg_wait_s', 'Ожидание, с'],
    ['avg_speed_kmh', 'Скорость, км/ч'],
    ['throughput_veh_h', 'Пропускная, авто/ч'],
    ['completed_trips', 'Завершили поездку'],
    ['avg_travel_time_s', 'Время в пути, с'],
    ['avg_stops_per_vehicle', 'Остановок на авто']
  ];
  let selected = null, loadedScenarios = false, timer = null, busy = false;

  const plural = (n, one, few, many) => {
    const m10 = n % 10, m100 = n % 100;
    return `${n} ${m10 === 1 && m100 !== 11 ? one : m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14) ? few : many}`;
  };
  const sizeText = s => `${plural(s.seeds.length, 'поток', 'потока', 'потоков')} × ${plural(s.modes.length, 'режим', 'режима', 'режимов')}`;
  const fmt = value => Number.isFinite(value)
    ? value.toLocaleString('ru-RU', {maximumFractionDigits: 1}) : '—';

  async function api(path, options = {}) {
    const response = await fetch(path, {signal: AbortSignal.timeout(15000), ...options});
    let data = null;
    try { data = await response.json(); } catch (_) { /* пустой ответ */ }
    if (!response.ok) {
      const detail = data && data.detail;
      const error = Error(typeof detail === 'string' ? detail
        : Array.isArray(detail) ? 'Проверьте значения в форме.' : `Сервер вернул ошибку ${response.status}.`);
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function cell(tag, text) {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
  }

  function header(names) {
    const tr = document.createElement('tr');
    names.forEach(name => tr.append(cell('th', name)));
    tr.querySelectorAll('th').forEach(th => th.setAttribute('scope', 'col'));
    return tr;
  }

  async function loadScenarios() {
    if (loadedScenarios) return;
    const list = await api('/api/scenarios');
    const select = $('series-scenario');
    select.replaceChildren(...list.filter(s => !s.demo).map(s => {
      const option = cell('option', `${s.name} (${s.code})`);
      option.value = s.code;
      return option;
    }));
    select.value = list.some(s => s.code === 'S2') ? 'S2' : select.value;
    loadedScenarios = true;
  }

  async function loadList() {
    const list = await api('/api/experiments');
    const select = $('series-select');
    const keep = selected;
    select.replaceChildren(...(list.length ? list.map(s => {
      const state = s.status === 'running' ? `идёт ${s.done_runs}/${s.total_runs}`
        : s.status === 'completed' ? 'готова' : 'не завершена';
      const option = cell('option', `Серия №${s.id} · ${s.scenario} · ${sizeText(s)} · ${state}`);
      option.value = s.id;
      return option;
    }) : [cell('option', 'Серий пока нет')]));
    select.disabled = !list.length;
    if (list.length) {
      selected = list.some(s => s.id === keep) ? keep : list[0].id;
      select.value = String(selected);
    }
    $('series-start').disabled = busy || list.some(s => s.status === 'running');
    return list;
  }

  function renderSeries(data) {
    const running = data.status === 'running';
    $('series-progress').hidden = !running;
    $('series-progress').max = data.total_runs;
    $('series-progress').value = data.done_runs;
    $('series-status').textContent = running
      ? `Идёт расчёт: готово ${data.done_runs} из ${data.total_runs} прогонов. Можно продолжать работу — серия считается на сервере.`
      : data.status === 'completed'
        ? `Серия №${data.id}: ${data.scenario}, ${sizeText(data)} (seed ${data.seeds.join(', ')}), по ${Math.round(data.duration_s / 60)} мин модельного времени. Запустил: ${data.created_by || '—'}.`
        : `Серия №${data.id} не завершена: ${data.error || 'неизвестная причина'}. Готовые прогоны сохранены.`;
    $('series-csv').disabled = !data.done_runs;

    const agg = $('series-aggregates');
    agg.replaceChildren(header(['Режим', 'Прогонов', ...COLUMNS.map(c => c[1])]));
    for (const row of data.aggregates) {
      const tr = document.createElement('tr');
      tr.append(cell('td', MODES[row.mode] || row.mode), cell('td', String(row.runs)));
      for (const [key] of COLUMNS) {
        const m = row.metrics[key];
        const td = cell('td', m ? `${fmt(m.mean)} ± ${fmt(m.std)}` : '—');
        if (m) td.title = `минимум ${fmt(m.min)}, максимум ${fmt(m.max)}, прогонов ${m.n}`;
        tr.append(td);
      }
      agg.append(tr);
    }

    const runs = $('series-runs-list');
    runs.replaceChildren(header(['Запуск', 'Режим', 'Seed (поток)', ...COLUMNS.map(c => c[1])]));
    for (const row of data.runs) {
      const tr = document.createElement('tr');
      tr.append(cell('td', `№${row.run_id}`), cell('td', MODES[row.mode] || row.mode), cell('td', String(row.seed)));
      COLUMNS.forEach(([key]) => tr.append(cell('td', fmt(row.metrics[key]))));
      runs.append(tr);
    }
    if (!data.runs.length) {
      const tr = document.createElement('tr'), td = cell('td', 'Прогоны появятся здесь по мере расчёта.');
      td.colSpan = COLUMNS.length + 3; tr.append(td); runs.append(tr);
    }
  }

  async function refresh() {
    if ($('analytics').hidden || document.hidden) return;
    try {
      await loadScenarios();
      const list = await loadList();
      $('series-panel').hidden = false;
      if (selected) renderSeries(await api(`/api/experiments/${selected}`));
      else $('series-status').textContent = 'Выберите ситуацию, режимы и число потоков, затем нажмите «Запустить серию».';
      schedule(list.some(s => s.status === 'running') ? 1500 : 6000);
    } catch (error) {
      if (error.status === 401) { $('series-panel').hidden = true; loadedScenarios = false; }
      else $('series-message').textContent = error.message;
      schedule(6000);
    }
  }

  function schedule(ms) {
    clearTimeout(timer);
    timer = setTimeout(refresh, ms);
  }

  $('series-form').addEventListener('submit', async event => {
    event.preventDefault();
    const modes = [...document.querySelectorAll('#series-form input[name=series-mode]:checked')].map(i => i.value);
    $('series-message').textContent = '';
    if (!modes.length) { $('series-message').textContent = 'Выберите хотя бы один режим.'; return; }
    busy = true; $('series-start').disabled = true;
    try {
      const data = await api('/api/experiments', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
          scenario: $('series-scenario').value, modes,
          runs: Number($('series-runs').value), seed_start: Number($('series-seed').value),
          duration_s: Number($('series-duration').value)
        })
      });
      selected = data.id;
      renderSeries(data);
    } catch (error) {
      $('series-message').textContent = error.message;
    }
    busy = false;
    refresh();
  });

  $('series-select').addEventListener('change', event => { selected = Number(event.target.value); refresh(); });
  $('series-csv').addEventListener('click', () => { if (selected) location.href = `/api/experiments/${selected}/csv`; });
  document.querySelectorAll('nav button').forEach(button => button.addEventListener('click', () => setTimeout(refresh, 50)));
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
  refresh();
})();
