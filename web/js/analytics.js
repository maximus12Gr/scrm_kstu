// Досалы, FR-18/19/20: сохранённые графики, серверное сравнение режимов и CSV.
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const NS = 'http://www.w3.org/2000/svg';
  const MODES = {fixed: 'Фиксированный', adaptive: 'Адаптивный', coordinated: 'Согласованный'};
  const MODE_KEYS = ['fixed', 'adaptive', 'coordinated'];
  const STATUS = {running: 'Идёт', paused: 'Пауза', stopped: 'Остановлен', completed: 'Завершён'};
  const METRICS = [
    {key: 'queue_vehicles', title: 'Длина очередей', unit: 'авто', color: '#008579',
      help: 'Все стоящие автомобили в сети. Ожидающие въезда за границей сети не включены.'},
    {key: 'avg_wait_s', title: 'Среднее ожидание', unit: 'с', color: '#a76a1d',
      help: 'Сколько в среднем автомобиль простоял с начала запуска (ТЗ 7.1): по всем машинам, въехавшим в сеть, — доехавшим и ещё едущим.'},
    {key: 'avg_speed_kmh', title: 'Средняя скорость', unit: 'км/ч', color: '#426cb0',
      help: 'Средняя скорость всех автомобилей в сети, включая стоящие и проезжающие перекрёстки.'},
    {key: 'throughput_veh_h', title: 'Пропускная способность', unit: 'авто/ч', color: '#8759a2',
      help: 'Завершившие поездку между двумя измерениями, в пересчёте на модельный час. Для первой точки интервал ещё неизвестен.'}
  ];
  let request = null, onUnauthorized = () => {}, authenticated = false;
  let scenarios = [], runs = [], currentRun = null, selection = 'current';
  let comparisonSelection = '', comparisonDisplayed = null, comparisonGeneration = 0;
  let comparisonRunIds = {}, comparisonPending = null, comparisonLastRequested = 0;
  let comparisonRejectedKey = null;
  let displayed = null, generation = 0, pending = null, lastRequested = 0;
  const charts = new Map();
  const number = value => Number.isFinite(value)
    ? value.toLocaleString('ru-RU', {maximumFractionDigits: 3}) : '—';
  const clock = (seconds, precise = false) => {
    const rounded = precise ? Math.round(seconds * 1000) / 1000 : Math.round(seconds);
    const rest = (rounded % 60).toLocaleString('ru-RU', {minimumIntegerDigits: 2, maximumFractionDigits: 3});
    return `${String(Math.floor(rounded / 60)).padStart(2, '0')}:${rest}`;
  };
  function html(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function svgNode(tag, attrs = {}, text) {
    const node = document.createElementNS(NS, tag);
    Object.entries(attrs).forEach(([key, value]) => node.setAttribute(key, value));
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function activeId() { return selection === 'current' ? currentRun?.id : Number(selection); }
  function visible() { return authenticated && !$('analytics').hidden && !document.hidden; }
  function scenarioName(code) { return scenarios.find(item => item.code === code)?.name || code; }

  for (const metric of METRICS) {
    const article = html('article', 'metric-chart');
    article.dataset.metric = metric.key;
    const head = html('div', 'metric-chart-head');
    const title = html('h3', '', metric.title);
    title.id = `title-${metric.key}`;
    const value = html('strong', 'metric-chart-value', '—');
    value.id = `value-${metric.key}`;
    const label = html('span', 'metric-unit', metric.unit);
    const reading = html('div', 'metric-chart-reading');
    reading.append(value, label); head.append(title, reading);
    const svg = svgNode('svg', {id: `chart-${metric.key}`, class: 'analytics-chart',
      role: 'img', 'aria-labelledby': title.id, 'aria-describedby': `help-${metric.key}`});
    const help = html('p', 'metric-chart-help', metric.help);
    help.id = `help-${metric.key}`;
    article.append(head, svg, help);
    $('analytics-charts').append(article);
    charts.set(metric.key, svg);
  }

  function drawChart(metric, points) {
    const svg = charts.get(metric.key);
    const width = Math.max(240, Math.round(svg.clientWidth) || 520), height = 230;
    const left = 58, right = width - 16, top = 24, bottom = height - 47;
    const values = points.filter(p => Number.isFinite(p[metric.key]));
    const maxValue = values.reduce((max, p) => Math.max(max, p[metric.key]), 0);
    const roughStep = Math.max(maxValue, 1) / 4;
    const magnitude = 10 ** Math.floor(Math.log10(roughStep));
    const step = [1, 2, 2.5, 5, 10].map(n => n * magnitude).find(n => n >= roughStep);
    const maxY = step * 4;
    const maxTime = Math.max(points.at(-1)?.time_s || 0, 10);
    const x = time => left + time / maxTime * (right - left);
    const y = value => bottom - value / maxY * (bottom - top);
    svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
    svg.dataset.pointCount = values.length;
    svg.dataset.sampleCount = points.length;
    const nodes = [svgNode('title', {}, `${metric.title}, ${metric.unit}. ${values.length} измерений. Точные значения доступны в таблице под графиками.`)];
    for (let tick = 0; tick <= 4; tick++) {
      const yy = y(tick * step);
      nodes.push(svgNode('line', {x1: left, x2: right, y1: yy, y2: yy, class: 'chart-grid'}));
      nodes.push(svgNode('text', {x: left - 9, y: yy + 4, 'text-anchor': 'end', class: 'chart-label'}, number(tick * step)));
    }
    for (let tick = 0; tick <= 4; tick++) {
      const time = maxTime * tick / 4;
      nodes.push(svgNode('text', {x: x(time), y: bottom + 20,
        'text-anchor': tick === 0 ? 'start' : tick === 4 ? 'end' : 'middle', class: 'chart-label'}, clock(time)));
    }
    nodes.push(svgNode('text', {x: left, y: 13, class: 'chart-label'}, metric.unit));
    nodes.push(svgNode('text', {x: (left + right) / 2, y: height - 5,
      'text-anchor': 'middle', class: 'chart-label'}, 'Модельное время, мин:с'));
    let path = '', segment = [];
    const finishSegment = () => {
      if (!segment.length) return;
      path = segment.map((p, index) => `${index ? 'L' : 'M'}${x(p.time_s).toFixed(2)},${y(p[metric.key]).toFixed(2)}`).join(' ');
      nodes.push(svgNode('path', {d: path, fill: 'none', stroke: metric.color,
        'stroke-width': 2.2, 'stroke-linejoin': 'round', class: 'metric-line'}));
      segment = [];
    };
    for (const point of points) {
      if (!Number.isFinite(point[metric.key])) { finishSegment(); continue; }
      segment.push(point);
      const dot = svgNode('circle', {cx: x(point.time_s), cy: y(point[metric.key]),
        r: points.length > 100 ? 1.7 : 3, fill: metric.color, class: 'metric-point'});
      dot.append(svgNode('title', {}, `${clock(point.time_s)} · ${number(point[metric.key])} ${metric.unit}`));
      nodes.push(dot);
    }
    finishSegment();
    if (!values.length) nodes.push(svgNode('text', {x: (left + right) / 2, y: (top + bottom) / 2,
      'text-anchor': 'middle', class: 'chart-empty'}, points.length ? 'Нет измерений показателя' : 'Пока нет измерений'));
    svg.replaceChildren(...nodes);
    const latest = [...points].reverse().find(point => Number.isFinite(point[metric.key]))?.[metric.key];
    $(`value-${metric.key}`).textContent = number(latest);
    $(`value-${metric.key}`).title = Number.isFinite(latest) ? 'Последнее сохранённое измерение' : 'В последнем измерении показатель отсутствует';
  }

  function renderTable() {
    if (!$('analytics-data').open) return;
    const points = displayed?.points || [];
    $('analytics-points').replaceChildren(...points.map(point => {
      const row = html('tr');
      row.append(html('th', '', clock(point.time_s, true)));
      row.firstChild.scope = 'row';
      for (const metric of METRICS) row.append(html('td', '', number(point[metric.key])));
      return row;
    }));
    if (!points.length) {
      const row = html('tr'), cell = html('td', '', 'Сохранённых измерений пока нет.');
      cell.colSpan = 5; row.append(cell); $('analytics-points').append(row);
    }
  }

  function csvCell(value) {
    let text = value == null ? '' : Number.isFinite(value)
      ? value.toLocaleString('ru-RU', {useGrouping: false, maximumFractionDigits: 3})
      : String(value);
    if (/[;"\r\n]/.test(text)) text = `"${text.replaceAll('"', '""')}"`;
    return text;
  }

  function downloadCsv(filename, rows) {
    const contents = `\ufeff${rows.map(row => row.map(csvCell).join(';')).join('\r\n')}`;
    const url = URL.createObjectURL(new Blob([contents], {type: 'text/csv;charset=utf-8'}));
    const link = html('a');
    link.href = url; link.download = filename;
    document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function comparisonGroups() {
    const groups = new Map();
    for (const run of runs) {
      if (!['completed', 'stopped'].includes(run.status) || !MODE_KEYS.includes(run.mode)) continue;
      const key = `${run.network_id}|${run.scenario}|${run.seed}`;
      if (!groups.has(key)) groups.set(key, {key, scenario: run.scenario, seed: run.seed,
        networkId: run.network_id, runsByMode: new Map(), latestId: 0});
      const group = groups.get(key);
      if (!group.runsByMode.has(run.mode)) group.runsByMode.set(run.mode, []);
      group.runsByMode.get(run.mode).push(run);
      group.latestId = Math.max(group.latestId, run.id);
    }
    for (const group of groups.values()) {
      for (const items of group.runsByMode.values()) items.sort((a, b) => b.id - a.id);
    }
    return [...groups.values()].sort((a, b) =>
      b.runsByMode.size - a.runsByMode.size || b.latestId - a.latestId);
  }

  function comparisonKey() {
    return `${comparisonSelection}|${MODE_KEYS.map(mode => comparisonRunIds[mode] || '').join(',')}`;
  }

  function invalidateComparison() {
    comparisonGeneration++;
    if (comparisonPending) comparisonPending.controller.abort();
    comparisonPending = null;
    comparisonDisplayed = null;
    comparisonRejectedKey = null;
    comparisonLastRequested = 0;
    $('comparison-message').textContent = '';
    $('comparison-message').classList.remove('error');
    $('comparison-panel').setAttribute('aria-busy', 'false');
    renderComparison();
  }

  function rebuildComparisonOptions() {
    const groups = comparisonGroups();
    const previous = comparisonKey();
    if (!groups.some(group => group.key === comparisonSelection)) comparisonSelection = groups[0]?.key || '';
    const select = $('comparison-group');
    const options = groups.map(group => new Option(
      `${scenarioName(group.scenario)} · seed ${group.seed} · сеть ${group.networkId} · ${group.runsByMode.size}/3 режима`,
      group.key));
    if (!options.length) options.push(new Option('Для сравнения сохраните три режима с одинаковой ситуацией и seed', ''));
    select.replaceChildren(...options);
    select.value = comparisonSelection;
    select.disabled = !authenticated || !groups.length;
    $('comparison-metric').disabled = !authenticated || !groups.length;
    const group = groups.find(item => item.key === comparisonSelection);
    for (const mode of MODE_KEYS) {
      const items = group?.runsByMode.get(mode) || [];
      const runSelect = $(`comparison-run-${mode}`);
      const choices = items.map(run => new Option(`№${run.id} · ${clock(run.model_time_s)} · ${STATUS[run.status]}`, run.id));
      if (!choices.length) choices.push(new Option('Сохранённого запуска пока нет', ''));
      if (!items.some(run => run.id === comparisonRunIds[mode])) comparisonRunIds[mode] = items[0]?.id || null;
      runSelect.replaceChildren(...choices);
      runSelect.value = comparisonRunIds[mode] || '';
      runSelect.disabled = !authenticated || !items.length;
    }
    if (previous !== comparisonKey()) invalidateComparison();
  }

  function comparisonConclusion(metric) {
    const items = comparisonDisplayed?.rows || [];
    if (items.length !== 3 || items.some(item => !Number.isFinite(item.metrics[metric]))) {
      return 'Для вывода нужны измерения выбранного показателя во всех трёх режимах.';
    }
    const higher = ['avg_speed_kmh', 'throughput_veh_h'].includes(metric);
    const values = items.map(item => item.metrics[metric]);
    const best = (higher ? Math.max : Math.min)(...values);
    const winners = items.filter(item => Math.abs(item.metrics[metric] - best) < 0.0005);
    const title = METRICS.find(item => item.key === metric).title.toLowerCase();
    if (winners.length === 3) return `По показателю «${title}» все три режима дали одинаковый результат.`;
    return `По показателю «${title}» ${higher ? 'выше' : 'ниже'} — лучше. ` +
      `Лучший результат: ${winners.map(item => MODES[item.run.mode]).join(', ')}. ` +
      'Вывод относится к выбранной ситуации, seed и общему интервалу.';
  }

  function drawComparisonChart() {
    const svg = $('comparison-chart');
    const metric = $('comparison-metric').value;
    const items = comparisonDisplayed?.rows || [];
    const left = 72, right = 780, top = 40, bottom = 220;
    const values = items.map(item => item.metrics[metric]).filter(Number.isFinite);
    const maxValue = values.reduce((max, value) => Math.max(max, value), 0);
    const roughStep = Math.max(maxValue, 1) / 4;
    const magnitude = 10 ** Math.floor(Math.log10(roughStep));
    const step = [1, 2, 2.5, 5, 10].map(n => n * magnitude).find(n => n >= roughStep);
    const maxY = step * 4;
    const y = value => bottom - value / maxY * (bottom - top);
    const nodes = [svgNode('title', {}, `Сравнение: ${METRICS.find(item => item.key === metric).title}`)];
    nodes.push(svgNode('text', {x: left, y: 16, class: 'chart-label'},
      METRICS.find(item => item.key === metric).unit));
    for (let tick = 0; tick <= 4; tick++) {
      const yy = y(tick * step);
      nodes.push(svgNode('line', {x1: left, x2: right, y1: yy, y2: yy, class: 'chart-grid'}));
      nodes.push(svgNode('text', {x: left - 10, y: yy + 4, 'text-anchor': 'end', class: 'chart-label'},
        number(tick * step)));
    }
    const colors = {fixed: '#008579', adaptive: '#426cb0', coordinated: '#a76a1d'};
    items.forEach((item, index) => {
      const value = item.metrics[metric];
      const center = left + (index + 0.5) * (right - left) / MODE_KEYS.length;
      const barWidth = 100;
      if (Number.isFinite(value)) {
        nodes.push(svgNode('rect', {x: center - barWidth / 2, y: y(value), width: barWidth,
          height: Math.max(0, bottom - y(value)), rx: 5, fill: colors[item.run.mode],
          'data-mode': item.run.mode, 'data-value': value, class: 'comparison-bar'}));
        nodes.push(svgNode('text', {x: center, y: y(value) - 8, 'text-anchor': 'middle', class: 'chart-label'},
          number(value)));
      } else {
        nodes.push(svgNode('text', {x: center, y: bottom - 8, 'text-anchor': 'middle',
          class: 'chart-empty'}, 'Нет данных'));
      }
      nodes.push(svgNode('text', {x: center, y: bottom + 22, 'text-anchor': 'middle',
        class: 'chart-label comparison-mode-label'}, MODES[item.run.mode]));
    });
    if (!values.length) nodes.push(svgNode('text', {x: (left + right) / 2, y: (top + bottom) / 2,
      'text-anchor': 'middle', class: 'chart-empty'}, 'Нет данных для выбранного показателя'));
    svg.dataset.metric = metric;
    svg.replaceChildren(...nodes);
    $('comparison-conclusion').textContent = comparisonDisplayed ? comparisonConclusion(metric) : '';
  }

  function renderComparison() {
    const rows = comparisonDisplayed?.rows || [];
    $('comparison-rows').replaceChildren(...rows.map(item => {
      const row = html('tr');
      row.append(html('th', '', `${MODES[item.run.mode]} · №${item.run.id}${item.run.green_wave ? ` · ${item.run.green_wave.intersections.join(' → ')}` : ''}`));
      row.firstChild.scope = 'row';
      row.dataset.mode = item.run.mode;
      for (const metric of METRICS) row.append(html('td', '', number(item.metrics[metric.key])));
      row.append(html('td', '', number(item.completed_trips)));
      return row;
    }));
    $('comparison-export').disabled = !comparisonDisplayed || !rows.length;
    $('comparison-caption').textContent = comparisonDisplayed
      ? `Средние показатели за 00:00–${clock(comparisonDisplayed.horizon, true)} модельного времени`
      : 'Средние показатели на общем интервале модельного времени';
    drawComparisonChart();
  }

  async function refreshComparison(force = false) {
    if (!visible() || !request) return;
    const group = comparisonGroups().find(item => item.key === comparisonSelection);
    if (!group) {
      $('comparison-message').textContent = 'Сначала сохраните запуски: одну ситуацию с одинаковым seed в трёх режимах. После каждого запуска нажмите «Сброс».';
      return;
    }
    const missing = MODE_KEYS.filter(mode => !comparisonRunIds[mode]);
    if (missing.length) {
      $('comparison-message').textContent = `Для этой ситуации и seed не хватает режимов: ${missing.map(mode => MODES[mode]).join(', ')}. ` +
        'Запустите их с теми же настройками, дождитесь измерений и нажмите «Сброс».';
      return;
    }
    const key = comparisonKey();
    if (!force && comparisonRejectedKey === key) return;
    if (comparisonPending || (!force && comparisonDisplayed?.key === key) ||
        (!force && performance.now() - comparisonLastRequested < 2000)) return;
    const token = ++comparisonGeneration;
    const controller = new AbortController();
    const task = {controller}; comparisonPending = task;
    comparisonLastRequested = performance.now();
    // A new selection must never export the previously selected result.
    if (comparisonDisplayed?.key !== key) { comparisonDisplayed = null; renderComparison(); }
    $('comparison-message').textContent = 'Загружаем результаты трёх режимов…';
    $('comparison-message').classList.remove('error');
    $('comparison-panel').setAttribute('aria-busy', 'true');
    try {
      const result = await request('/api/analytics/comparison', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({run_ids: MODE_KEYS.map(mode => comparisonRunIds[mode])}),
        signal: AbortSignal.any([controller.signal, AbortSignal.timeout(10000)])
      });
      if (token !== comparisonGeneration || !authenticated || comparisonKey() !== key) return;
      comparisonDisplayed = {...result, group, key};
      renderComparison();
      $('comparison-message').textContent = `Одинаковые сеть, ситуация ${scenarioName(group.scenario)}, seed ${group.seed} и исходные настройки. ` +
        `Общий интервал 00:00–${clock(result.horizon, true)} модельного времени. ${(result.warnings || []).join(' ')}`;
    } catch (error) {
      if (token !== comparisonGeneration || controller.signal.aborted || !authenticated) return;
      if (error.status === 401) { onUnauthorized(); return; }
      if (error.status === 422) comparisonRejectedKey = key;
      comparisonDisplayed = null;
      renderComparison();
      $('comparison-message').textContent = `Не удалось загрузить сравнение: ${error.message}`;
      $('comparison-message').classList.add('error');
    } finally {
      if (comparisonPending === task) {
        comparisonPending = null;
        $('comparison-panel').setAttribute('aria-busy', 'false');
      }
    }
  }

  function exportRunCsv() {
    if (!displayed) return;
    const run = displayed.run;
    const rows = [
      ['Запуск', run.id, 'Ситуация', run.scenario, 'Seed', run.seed, 'Режим', MODES[run.mode] || run.mode,
        'Главная улица', run.green_wave?.intersections.join(' → ') || ''],
      ['Время модели, с', ...METRICS.map(metric => `${metric.title}, ${metric.unit}`)],
      ...displayed.points.map(point => [point.time_s, ...METRICS.map(metric => point[metric.key])])
    ];
    downloadCsv(`run-${run.id}-metrics.csv`, rows);
  }

  function exportComparisonCsv() {
    if (!comparisonDisplayed) return;
    const {group, horizon, signature, rows, warnings} = comparisonDisplayed;
    downloadCsv(`comparison-${group.scenario}-seed-${group.seed}.csv`, [
      ['Ситуация', group.scenario, 'Seed', group.seed, 'Общий интервал, с', horizon, 'Версия сети', group.networkId],
      ['Исходные настройки', signature],
      ['Режим', 'Запуск', ...METRICS.map(metric => `${metric.title}, ${metric.unit}`), 'Завершили путь, авто'],
      ...rows.map(item => [MODES[item.run.mode] + (item.run.green_wave ? ` · ${item.run.green_wave.intersections.join(' → ')}` : ''), item.run.id,
        ...METRICS.map(metric => item.metrics[metric.key]), item.completed_trips]),
      ...(warnings || []).map(warning => ['Примечание', warning])
    ]);
  }

  function renderSummary(run) {
    const fields = {completed_trips: 'Завершили путь, авто', throughput_veh_h: 'Пропускная способность за весь запуск, авто/ч',
      avg_travel_time_s: 'Среднее время поездки, с', avg_stops_per_vehicle: 'Среднее число остановок',
      vehicles_left_in_network: 'Осталось в сети, авто', waiting_to_enter: 'Ожидают въезда, авто',
      arrived_vehicles: 'Поступило на въезды, авто', pedestrians_completed: 'Закончили переход, чел.',
      pedestrians_waiting: 'Ожидают перехода, чел.', pedestrians_crossing: 'На переходе, чел.',
      pedestrian_avg_wait_s: 'Среднее ожидание пешехода, с'};
    const summary = run.summary ? Object.entries(fields).filter(([key]) => key in run.summary)
      .map(([key, label]) => `${label}: ${run.summary[key] ?? 'нет завершённых поездок'}`).join('\n')
      : 'Итог появится после завершения или сброса запуска.';
    $('run-details').hidden = false;
    $('run-details').textContent = `Запуск №${run.id} · ${scenarioName(run.scenario)}\nSeed: ${run.seed} · версия сети: ${run.network_id}\n` +
      `Статус: ${STATUS[run.status] || run.status} · время модели: ${clock(run.model_time_s)}\n` +
      `Режим: ${MODES[run.mode] || run.mode}${run.green_wave ? ` · главная улица ${run.green_wave.intersections.join(' → ')}` : ''}\n\n${summary}`;
  }

  function render() {
    const points = displayed?.points || [];
    $('analytics').dataset.runId = displayed ? String(displayed.run.id) : '';
    for (const metric of METRICS) drawChart(metric, points);
    renderTable();
    $('analytics-export').disabled = !displayed || !displayed.points.length;
    if (!displayed) {
      $('analytics-run-title').textContent = 'Показатели дорожного движения';
      $('analytics-run-meta').textContent = 'Выберите сохранённый запуск или запустите моделирование.';
      $('run-details').hidden = true;
      $('run-details').textContent = '';
      return;
    }
    const run = displayed.run;
    $('analytics-run-title').textContent = `Запуск №${run.id} · ${MODES[run.mode] || run.mode}${run.green_wave ? ` · ${run.green_wave.intersections.join(' → ')}` : ''}`;
    $('analytics-run-meta').textContent = `${scenarioName(run.scenario)} · seed ${run.seed} · ${STATUS[run.status] || run.status} · ` +
      `${points.length} измерений${points.length ? ` · последнее в ${clock(points.at(-1).time_s)}` : ''}`;
    renderSummary(run);
  }

  function rebuildOptions() {
    const select = $('analytics-run');
    const options = [new Option(currentRun ? `Текущий запуск №${currentRun.id}` : 'Текущий запуск — не запущен', 'current')];
    for (const run of runs) options.push(new Option(
      `№${run.id} · ${MODES[run.mode] || run.mode} · ${scenarioName(run.scenario)} · seed ${run.seed}`, String(run.id)));
    if (selection !== 'current' && !runs.some(run => String(run.id) === selection)) {
      options.push(new Option(`Запуск №${selection}`, selection));
    }
    select.replaceChildren(...options); select.value = selection;
    select.disabled = !authenticated;
    $('analytics-current').disabled = !authenticated || !currentRun;
  }

  function invalidate() {
    generation++;
    if (pending) { pending.controller.abort(); pending = null; }
    $('analytics-charts').setAttribute('aria-busy', 'false');
    $('analytics-message').classList.remove('error');
    $('analytics-points').replaceChildren();
    displayed = null;
    lastRequested = 0;
    render();
  }

  function choose(value) {
    selection = value;
    invalidate(); rebuildOptions(); refresh(true);
  }

  async function refresh(force = false) {
    if (!visible() || !request) return;
    const id = activeId();
    if (!id) {
      $('analytics-message').textContent = 'Нет текущего запуска. Нажмите «Пуск» или выберите запуск из истории.';
      return;
    }
    if (pending || (!force && performance.now() - lastRequested < 1000)) return;
    const token = generation;
    const controller = new AbortController();
    const task = {controller}; pending = task;
    lastRequested = performance.now();
    if (!displayed) $('analytics-message').textContent = 'Загружаем сохранённые измерения…';
    $('analytics-message').classList.remove('error');
    $('analytics-charts').setAttribute('aria-busy', 'true');
    try {
      const result = await request(`/api/runs/${id}/metrics`, {
        signal: AbortSignal.any([controller.signal, AbortSignal.timeout(10000)])
      });
      if (token !== generation || !authenticated || id !== activeId()) return;
      displayed = result;
      render();
      const incomplete = result.points.some(point => METRICS.some(metric =>
        !Number.isFinite(point[metric.key]) && !(metric.key === 'throughput_veh_h' && point === result.points[0])));
      $('analytics-message').textContent = result.points.length
        ? `Данные из сохранённых снимков.${incomplete ? ' Часть показателей отсутствует: на графиках оставлены разрывы, в таблице — прочерки.' : ''}`
        : 'Измерений ещё нет. Первый снимок появится после начала моделирования.';
    } catch (error) {
      if (token !== generation || controller.signal.aborted || !authenticated) return;
      if (error.status === 401) { onUnauthorized(); return; }
      $('analytics-message').classList.add('error');
      $('analytics-message').textContent = `Не удалось загрузить графики: ${error.message} ` +
        (displayed ? 'Последние полученные измерения сохранены на экране. ' : '') + 'Повторим подключение автоматически.';
    } finally {
      if (pending === task) {
        pending = null;
        $('analytics-charts').setAttribute('aria-busy', 'false');
      }
    }
  }

  $('analytics-run').addEventListener('change', event => choose(event.target.value));
  $('analytics-current').addEventListener('click', () => choose('current'));
  $('analytics-export').addEventListener('click', exportRunCsv);
  $('comparison-export').addEventListener('click', exportComparisonCsv);
  $('comparison-group').addEventListener('change', event => {
    comparisonSelection = event.target.value;
    comparisonRunIds = {};
    rebuildComparisonOptions();
    invalidateComparison(); refreshComparison(true);
  });
  for (const mode of MODE_KEYS) $(`comparison-run-${mode}`).addEventListener('change', event => {
    comparisonRunIds[mode] = Number(event.target.value) || null;
    invalidateComparison(); refreshComparison(true);
  });
  $('comparison-metric').addEventListener('change', drawComparisonChart);
  $('analytics-data').addEventListener('toggle', renderTable);
  document.querySelector('[data-page="analytics"]').addEventListener('click', () => {
    render(); refresh(true); refreshComparison();
  });
  document.addEventListener('visibilitychange', () => { if (visible()) { refresh(true); refreshComparison(true); } });
  window.addEventListener('online', () => { refresh(true); refreshComparison(true); });
  new ResizeObserver(() => {
  if (visible()) {
    for (const metric of METRICS) drawChart(metric, displayed?.points || []);
    drawComparisonChart();
  }
  })
    .observe($('analytics-charts'));
  setInterval(refresh, 1000);
  setInterval(refreshComparison, 2500);

  window.TrafficAnalytics = {
    configure(options) { request = options.request; onUnauthorized = options.onUnauthorized; },
    setUser(user) {
      authenticated = Boolean(user);
      selection = 'current'; currentRun = null; runs = []; scenarios = [];
      comparisonSelection = ''; comparisonRunIds = {}; invalidateComparison();
      invalidate(); rebuildOptions();
      rebuildComparisonOptions();
      $('analytics-message').textContent = '';
      $('analytics-message').classList.remove('error');
      $('analytics-charts').setAttribute('aria-busy', 'false');
    },
    setScenarios(items) { scenarios = items; rebuildOptions(); rebuildComparisonOptions(); },
    setRuns(items) { runs = items; rebuildOptions(); rebuildComparisonOptions(); refreshComparison(); },
    updateState(message) {
      const changed = currentRun?.id !== message.run?.id;
      currentRun = message.run ? {...message.run, status: message.status} : null;
      if (changed) {
        if (selection === 'current') invalidate();
        rebuildOptions(); refresh(true);
      }
    },
    selectRun(id) { choose(String(id)); },
    refresh() { refresh(true); }
  };
  render(); rebuildOptions();
})();
