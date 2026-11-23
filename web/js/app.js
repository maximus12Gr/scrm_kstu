// Карта только отображает снимок состояния; движение и светофоры рассчитывает источник данных.
// Статичная часть карты (дороги, перекрёстки) строится один раз, а при каждом обновлении
// меняются только цвета и положения машин. Так клики и фокус клавиатуры не теряются.
(() => {
  'use strict';
  const W = 1440, H = 1200, NS = 'http://www.w3.org/2000/svg';
  const LANE_WIDTH = 12, ROAD_HALF = 3 * LANE_WIDTH;
  const CAR_LENGTH = 10, CAR_WIDTH = 5.5;
  const PRIORITY_LANE_OFFSET = 3, YIELD_SPACE = 2, ROAD_END = 60;
  const LANE_MARKS = [
    'M-8 2 H-2 Q4 2 4 -5 M0 -1 L4 -5 L8 -1',
    'M-8 0 H7 M3 -4 L7 0 L3 4',
    'M-8 -2 H-2 Q4 -2 4 5 M0 1 L4 5 L8 1',
  ];
  const $ = id => document.getElementById(id);
  const svg = $('network');
  const COLORS = {green: '#219477', yellow: '#e1ad35', red: '#dc6363', gray: '#94a3b8'};
  const DIRS = [['N', 'Север'], ['E', 'Восток'], ['S', 'Юг'], ['W', 'Запад']];
  const PHASES = {
    NS_GREEN: 'Север–Юг: зелёный', NS_YELLOW: 'Север–Юг: жёлтый',
    EW_GREEN: 'Восток–Запад: зелёный', EW_YELLOW: 'Восток–Запад: жёлтый', ALL_RED: 'Все красные'
  };
  const MODES = {fixed: 'Фиксированный', adaptive: 'Адаптивный', coordinated: 'Зелёная волна',
    manual: 'Ручной', priority: 'Приоритетный проезд', fallback: 'Локальный план'};
  const LEVEL_TEXT = {green: 'Свободно', yellow: 'Умеренно', red: 'Затор', gray: 'Нет данных'};
  const HISTORY_LEN = 60, MAX_NOTES = 50;

  let state = null, selected = null, topoKey = '', lastSample = -1000;
  const thr = {low: 0.3, high: 0.6};          // пороги цвета: доля очереди от вместимости
  const roadEls = new Map(), junctionEls = new Map(), carEls = new Map(), history = new Map();
  let carLayer = null, scene = null, signatures = {}, zoom = 1;
  let routeRoads = new Set();

  function el(tag, attrs = {}, text = '') {
    const node = document.createElementNS(NS, tag);
    Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, v));
    if (text) node.textContent = text;
    return node;
  }
  function h(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  // ---------- Загруженность ----------
  // Доля очереди от вместимости подхода; null — закрыто или нет данных.
  function ratioOf(road) {
    if (road.status === 'closed' || !Number.isFinite(road.queue) || !(road.capacity > 0)) return null;
    return road.queue / road.capacity;
  }
  // < low — зелёный, low…high включительно — жёлтый, > high — красный (ТЗ, раздел 9).
  function levelOf(ratio) {
    if (ratio === null) return 'gray';
    return ratio < thr.low ? 'green' : ratio <= thr.high ? 'yellow' : 'red';
  }
  function dirOf(from, to) {
    const dx = from.x - to.x, dy = from.y - to.y;
    return Math.abs(dx) > Math.abs(dy) ? (dx < 0 ? 'W' : 'E') : (dy < 0 ? 'N' : 'S');
  }
  const pct = r => Math.round(r * 100) + ' %';

  // ---------- Статичная часть карты ----------
  function buildStatic() {
    if (scene) scene.destroy();
    const points = new Map(state.intersections.map(n => [n.id, n]));
    const inner = state.intersections.filter(n => !n.boundary);
    const xs = [...new Set(inner.map(n => n.x))].sort((a, b) => a - b);
    const ys = [...new Set(inner.map(n => n.y))].sort((a, b) => a - b);
    const bg = el('g'), roads = el('g'), cars = el('g'), junctions = el('g');
    // Декоративные кварталы между соседними линиями перекрёстков: в расчётах не участвуют.
    for (let i = 0; i < xs.length - 1; i++) for (let j = 0; j < ys.length - 1; j++) {
      const margin = ROAD_HALF + 8;
      const x = xs[i] + margin, y = ys[j] + margin;
      const w = xs[i + 1] - x - margin, hh = ys[j + 1] - y - margin;
      if (w < 40 || hh < 40) continue;
      bg.append(el('rect', {x, y, width: w, height: hh, rx: 18, fill: '#e2ece5'}));
      bg.append(el('rect', {x: x + 16, y: y + 16, width: w * .375, height: hh * .33, rx: 7, fill: '#cad8d4', stroke: '#f8fbfa', 'stroke-width': 3}));
      bg.append(el('rect', {x: x + w * .545, y: y + 16, width: w * .358, height: hh * .53, rx: 7, fill: '#d0dce2', stroke: '#f8fbfa', 'stroke-width': 3}));
      bg.append(el('rect', {x: x + 16, y: y + hh * .545, width: w * .375, height: hh * .346, rx: 7, fill: '#d5dfd9', stroke: '#f8fbfa', 'stroke-width': 3}));
      for (const dx of [-2, 24]) {
        bg.append(el('circle', {cx: x + w * .65 + dx, cy: y + hh * .79, r: 11, fill: '#a8c5b0'}));
        bg.append(el('circle', {cx: x + w * .65 + dx - 2, cy: y + hh * .79 - 2, r: 7, fill: '#b9d3be'}));
      }
    }
    roadEls.clear(); junctionEls.clear();
    const roadHalos = el('g'), surfaces = el('g'), markings = el('g', {'pointer-events': 'none'});
    roads.append(roadHalos, surfaces, markings);
    const medians = new Set();
    for (const road of state.roads) {
      const a = points.get(road.from), b = points.get(road.to);
      const dx = b.x - a.x, dy = b.y - a.y, len = Math.hypot(dx, dy);
      const line = (offset, stroke, width, start = 0, end = 0, extra = {}) =>
        el('line', {x1: a.x - dy / len * offset + dx / len * start,
          y1: a.y + dx / len * offset + dy / len * start,
          x2: b.x - dy / len * offset - dx / len * end,
          y2: b.y + dx / len * offset - dy / len * end, stroke, 'stroke-width': width, ...extra});
      const halo = line(ROAD_HALF / 2, '#94a3b8', ROAD_HALF + 6, 0, 0, {'data-road-halo': road.id});
      const asphalt = line(ROAD_HALF / 2, '#465562', ROAD_HALF, 0, 0, {'data-road-surface': road.id});
      roadHalos.append(halo);
      surfaces.append(asphalt);
      const start = a.boundary ? 0 : ROAD_END, end = b.boundary ? 0 : ROAD_END;
      const median = [road.from, road.to].sort().join('/');
      if (!medians.has(median)) {
        medians.add(median);
        markings.append(line(0, '#e7c875', 1.5, start, end));
      }
      const slowMark = line(ROAD_HALF - 1, '#ffcf72', 2, start, end, {'stroke-dasharray': '7 9'});
      markings.append(slowMark);
      for (const lane of [1, 2]) {
        markings.append(line(lane * LANE_WIDTH, '#d6dee2', 1, start, end,
          {'stroke-dasharray': '6 8', 'data-lane-divider': road.id}));
      }
      if (!b.boundary && len - start - end > 30) {
        LANE_MARKS.forEach((path, lane) => {
          const pose = roadPose(road, 1 - 16 / (len - start - end), points, (lane + 0.5) * LANE_WIDTH);
          markings.append(el('path', {d: path, transform: `translate(${pose.x} ${pose.y}) rotate(${pose.angle})`,
            fill: 'none', stroke: '#f1f5f9', 'stroke-width': 1.2, 'stroke-linecap': 'round', 'data-lane-arrow': road.id}));
        });
      }
      roadEls.set(road.id, {halo, asphalt, slowMark});
    }
    for (const node of inner) {
      const g = el('g', {class: 'junction', tabindex: 0, role: 'button', 'aria-label': `Перекрёсток ${node.id}`});
      const ring = el('circle', {cx: node.x, cy: node.y, r: 22, fill: 'transparent', stroke: 'transparent', 'stroke-width': 2});
      const dot = el('circle', {cx: node.x + 80, cy: node.y - 108, r: 4, fill: COLORS.gray, stroke: '#ffffff', 'stroke-width': 1});
      const label = el('text', {x: node.x + 90, y: node.y - 102, fill: '#18364b', 'font-size': 18, 'font-weight': 700, class: 'jlabel'}, node.id);
      g.append(ring, dot, label);
      g.append(el('rect', {x: node.x - 28, y: node.y - 92, width: 56, height: 120,
        fill: 'transparent', 'pointer-events': 'all', class: 'junction-hit-area'}));
      g.addEventListener('click', () => select(node.id));
      g.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(node.id); } });
      junctions.append(g);
      junctionEls.set(node.id, {g, ring, dot, label});
    }
    carLayer = cars; carEls.clear();
    svg.replaceChildren(bg, roads, junctions, cars);
    if (window.TrafficScene) {
      scene = window.TrafficScene.build({svg, points, intersections: inner, roadHalf: ROAD_HALF, crossingOffset: 44});
      svg.insertBefore(scene.layers.crosswalks, junctions);
    }
  }

  function roadPose(road, progress, points, offset) {
    const a = points.get(road.from), b = points.get(road.to);
    const dx = b.x - a.x, dy = b.y - a.y, len = Math.hypot(dx, dy);
    const start = a.boundary ? 0 : ROAD_END;
    const end = b.boundary ? 0 : ROAD_END;
    const distance = start + Math.max(1, len - start - end) * progress;
    return {x: a.x + dx / len * distance - dy / len * offset,
      y: a.y + dy / len * distance + dx / len * offset,
      angle: Math.atan2(dy, dx) * 180 / Math.PI};
  }

  function vehiclePose(car, roadsById, points) {
    const offset = car.priorityLane ? PRIORITY_LANE_OFFSET :
      (0.5 + (car.lanePosition ?? 1)) * LANE_WIDTH + YIELD_SPACE * (car.yieldOffset ?? 0);
    if (!car.junction) return roadPose(roadsById.get(car.roadId), car.progress, points, offset);
    const move = car.junction;
    const incoming = roadsById.get(move.from_road), outgoing = roadsById.get(move.to_road);
    const a = roadPose(incoming, 1, points, offset);
    const b = roadPose(outgoing, 0, points, offset);
    const before = roadScale(incoming, points), after = roadScale(outgoing, points);
    const progress = move.progress;
    // Blend the two road scales so neither stop line introduces a speed jump.
    const t = progress * (2 * before + (after - before) * progress) / (before + after);
    const turn = ((b.angle - a.angle + 540) % 360) - 180;
    if (Math.abs(turn) !== 90) {
      return {x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t, angle: a.angle + turn * t};
    }
    const angle = a.angle * Math.PI / 180, exitAngle = b.angle * Math.PI / 180;
    const radius = ROAD_END - Math.sign(turn) * offset;
    const along = radius * Math.sin(Math.PI * t / 2);
    const across = radius * (1 - Math.cos(Math.PI * t / 2));
    return {x: a.x + Math.cos(angle) * along + Math.cos(exitAngle) * across,
      y: a.y + Math.sin(angle) * along + Math.sin(exitAngle) * across,
      angle: a.angle + turn * t};
  }

  function roadScale(road, points) {
    const a = points.get(road.from), b = points.get(road.to);
    const displayedLength = Math.max(1, Math.hypot(b.x - a.x, b.y - a.y)
      - (a.boundary ? 0 : ROAD_END) - (b.boundary ? 0 : ROAD_END));
    return displayedLength / (road.length_m || displayedLength);
  }

  function makeCar(id, emergencyKind) {
    const palette = ['#67d9d0', '#ffcf72', '#f6f8fc', '#8eb6ff', '#f19c9c'];
    const hash = String(id).split('').reduce((s, c) => s + c.charCodeAt(0), 0);
    const body = palette[hash % palette.length];
    const auto = el('g', {class: emergencyKind ? 'car emergency-car' : 'car'});
    auto.append(el('rect', {x: -12, y: -5, width: 24, height: 12, rx: 4, fill: '#1d2938', opacity: .25}));
    for (const wx of [-7, 6]) for (const wy of [-6, 4]) auto.append(el('rect', {x: wx, y: wy, width: 4, height: 2, rx: .7, fill: '#182533'}));
    if (emergencyKind) {
      const fire = emergencyKind === 'fire_engine';
      auto.append(el('title', {}, fire ? 'Пожарная машина' : 'Скорая помощь'));
      auto.append(el('rect', {x: -12, y: -5, width: 24, height: 10, rx: 2,
        fill: fire ? '#e44439' : '#fff', class: 'emergency-body'}));
      auto.append(el('path', {d: 'M 5 -4 L 8 -3 L 8 3 L 5 4 Z', fill: '#274b65'}));
      auto.append(el('path', {d: fire ? 'M -9 -2 H -2 M -9 2 H -2 M -8 -2 V 2 M -5 -2 V 2' : 'M -7 0 H -1 M -4 -3 V 3',
        stroke: fire ? '#fff' : '#d63343', 'stroke-width': fire ? 1 : 2}));
      auto.append(el('rect', {x: 1, y: -4, width: 2, height: 8, rx: .7, fill: '#2674ff'}));
      return auto;
    }
    auto.append(el('rect', {x: -12, y: -5, width: 24, height: 10, rx: 3.5, fill: body}));
    auto.append(el('path', {d: 'M 2 -4 L 5 -3 L 5 3 L 2 4 Z', fill: '#274b65'}));
    auto.append(el('path', {d: 'M -7 -3 L -4 -4 L -4 4 L -7 3 Z', fill: '#365c72'}));
    auto.append(el('rect', {x: -3, y: -3.5, width: 4, height: 7, rx: 1, fill: body, stroke: 'white', 'stroke-width': .35}));
    for (const ly of [-4, 2]) {
      auto.append(el('rect', {x: 10, y: ly, width: 2, height: 2, rx: .5, fill: '#fff6cc'}));
      auto.append(el('rect', {x: -12, y: ly, width: 1.5, height: 2, rx: .4, fill: '#e56161'}));
    }
    return auto;
  }

  // ---------- Обновление ----------
  function update() {
    const key = JSON.stringify([state.intersections.map(n => [n.id, n.x, n.y, !!n.boundary]), state.roads.map(r => [r.id, r.from, r.to])]);
    if (key !== topoKey) { topoKey = key; buildStatic(); }
    const points = new Map(state.intersections.map(n => [n.id, n]));
    const roadsById = new Map(state.roads.map(r => [r.id, r]));
    const carsOn = new Map();
    for (const v of state.vehicles) carsOn.set(v.roadId, (carsOn.get(v.roadId) || 0) + 1);

    for (const road of state.roads) {
      const e = roadEls.get(road.id), closed = road.status === 'closed';
      e.halo.setAttribute('stroke', routeRoads.has(road.id) ? '#2769de' : COLORS[levelOf(ratioOf(road))]);
      e.asphalt.setAttribute('stroke', closed ? '#8a96a0' : '#465562');
      e.slowMark.setAttribute('visibility', road.status === 'slow' ? 'visible' : 'hidden');
    }

    // Машины: создаём недостающие, двигаем существующие, убираем исчезнувшие.
    const seen = new Set();
    let visible = 0;
    for (const car of state.vehicles) {
      const pose = vehiclePose(car, roadsById, points);
      if (pose.x >= 0 && pose.x <= W && pose.y >= 0 && pose.y <= H) visible++;
      const emergencyKind = car.emergency ? car.emergencyKind || 'ambulance' : '';
      let node = carEls.get(car.id);
      if (!node || node.dataset.emergencyKind !== emergencyKind) {
        const updated = makeCar(car.id, emergencyKind);
        updated.dataset.emergencyKind = emergencyKind;
        if (node) node.replaceWith(updated);
        else carLayer.append(updated);
        carEls.set(car.id, updated);
        node = updated;
      }
      node.setAttribute('transform', `translate(${pose.x} ${pose.y}) rotate(${pose.angle}) scale(${CAR_LENGTH / 24} ${CAR_WIDTH / 10})`);
      node.dataset.vehicleId = car.id;
      node.dataset.road = car.roadId;
      node.dataset.location = car.junction ? 'junction' : 'road';
      node.dataset.lane = car.priorityLane ? 'priority' : car.lane || 'straight';
      node.dataset.yielding = String(car.yieldOffset > 0);
      seen.add(car.id);
    }
    for (const [id, node] of carEls) if (!seen.has(id)) { node.remove(); carEls.delete(id); }
    carLayer.style.display = $('show-cars').checked ? '' : 'none';
    if (scene) scene.update(state);

    // Перекрёстки: цвет по самому загруженному входящему подходу.
    const now = Number.isFinite(state.time_s) ? state.time_s * 1000 : performance.now();
    const sample = now - lastSample >= 1000;
    if (sample) lastSample = now;
    for (const node of state.intersections.filter(n => !n.boundary)) {
      const info = junctionInfo(node, points, carsOn);
      const e = junctionEls.get(node.id);
      e.dot.setAttribute('fill', COLORS[info.level]);
      e.g.dataset.priorityPassage = String(Boolean(node.priorityPassage));
      e.ring.setAttribute('stroke', node.priorityPassage ? '#2365d8' : selected === node.id ? '#008d85' : 'transparent');
      e.label.style.display = $('show-labels').checked ? '' : 'none';
      if (sample && info.knownCapacity > 0) {
        const series = history.get(node.id) || [];
        series.push(info.totalQueue / info.knownCapacity);
        if (series.length > HISTORY_LEN) series.shift();
        history.set(node.id, series);
      }
    }
    $('counter').textContent = `${visible} автомобилей`;
    renderNotifications();
    renderCard(points, carsOn);
  }

  function junctionInfo(node, points, carsOn) {
    const approaches = state.roads.filter(r => r.to === node.id).map(r => {
      const ratio = ratioOf(r);
      return {
        road: r, dir: dirOf(points.get(r.from), node), ratio, level: levelOf(ratio),
        cars: Number.isFinite(r.count) ? r.count : (carsOn.get(r.id) || 0)
      };
    }).sort((p, q) => DIRS.findIndex(d => d[0] === p.dir) - DIRS.findIndex(d => d[0] === q.dir));
    const known = approaches.filter(a => a.ratio !== null);
    const worst = known.length ? Math.max(...known.map(a => a.ratio)) : null;
    const speeds = approaches.map(a => a.road.speed).filter(s => Number.isFinite(s) && s >= 0);
    return {
      approaches, worst, level: levelOf(worst),
      totalQueue: known.reduce((s, a) => s + a.road.queue, 0),
      knownCapacity: known.reduce((s, a) => s + a.road.capacity, 0),
      avgSpeed: speeds.length ? speeds.reduce((s, x) => s + x, 0) / speeds.length : null
    };
  }

  // ---------- Карточка перекрёстка ----------
  function renderCard(points, carsOn) {
    const box = $('details');
    const node = selected && state.intersections.find(n => n.id === selected && !n.boundary);
    if (selected && !node) selected = null;
    if (!node) {
      if (signatures.card !== 'empty') { signatures.card = 'empty'; box.className = 'empty'; box.textContent = 'Нажмите на перекрёсток на карте.'; }
      return;
    }
    const info = junctionInfo(node, points, carsOn);
    const data = {
      id: node.id, level: info.level, worst: info.worst, speed: info.avgSpeed, phase: node.phase, mode: node.mode, rec: node.recommended,
      remaining: Math.ceil(node.remaining_s), crossings: (state.crosswalks || []).filter(c => c.intersection === node.id),
      metrics: node.metrics, decision: node.decision, directions: node.directions, prioritySignal: node.prioritySignal,
      rows: info.approaches.map(a => [a.dir, a.road.from, a.road.status, a.road.queue, a.road.capacity, a.level, a.cars]),
      hist: history.get(node.id) || []
    };
    const sig = JSON.stringify(data);
    if (sig === signatures.card) return;     // не пересоздаём DOM без изменений
    signatures.card = sig;
    box.className = '';

    let head = box.querySelector('.card-head');
    if (!head) {
      head = h('div', 'card-head');
      head.append(h('strong', '', node.id));
      const close = h('button', 'card-close', '×');
      close.type = 'button'; close.setAttribute('aria-label', 'Закрыть карточку');
      close.addEventListener('click', () => select(null));
      head.append(close);
      box.replaceChildren(head);
    }
    head.querySelector('strong').textContent = node.id;

    const pill = h('div', 'pill ' + info.level,
      info.worst === null ? LEVEL_TEXT.gray : `${LEVEL_TEXT[info.level]} · самый загруженный подход ${pct(info.worst)}`);

    const facts = h('dl', 'facts');
    const fact = (k, v) => { facts.append(h('dt', '', k), h('dd', '', v)); };
    fact('Режим', node.mode ? (MODES[node.mode] || node.mode) : 'нет данных');
    fact('Текущая фаза', node.phase ? (PHASES[node.phase] || node.phase) : 'нет данных');
    if (node.prioritySignal) {
      const {color, to_road, remaining_s} = node.prioritySignal;
      const label = {green: 'Зелёный', yellow: 'Жёлтый', red: 'Красный'}[color];
      fact('Сигнал спецтранспорта', `${label} · ${to_road.replace('-', ' → ')} · ${Math.ceil(remaining_s)} с`);
    }
    if (node.mode === 'manual' && node.remaining_s === 0) fact('Удержание', 'До следующей команды администратора');
    else if (Number.isFinite(node.remaining_s)) fact('До смены фазы', `${Math.ceil(node.remaining_s)} с`);
    const crossings = (state.crosswalks || []).filter(c => c.intersection === node.id);
    if (crossings.length) {
      fact('Пешеходы', `Ожидают: ${crossings.reduce((sum, c) => sum + c.waiting, 0)} · переходят: ${crossings.reduce((sum, c) => sum + c.crossing, 0)}`);
    }
    fact('Средняя скорость', info.avgSpeed === null ? 'нет данных' : `${Math.round(info.avgSpeed)} км/ч`);
    const rec = node.recommended;
    fact('Назначенный зелёный', rec && Number.isFinite(rec.nsGreen) && Number.isFinite(rec.ewGreen)
      ? `Север–Юг ${rec.nsGreen} с · Восток–Запад ${rec.ewGreen} с` : 'нет данных');
    for (const [axis, label] of [['NS', 'Север–Юг'], ['EW', 'Восток–Запад']]) {
      const metric = node.metrics?.[axis];
      if (metric) {
        fact(`Ожидают · ${label}`, `${metric.queue} авто · среднее ожидание ${metric.avg_wait_s} с`);
        const readings = h('dl', 'direction-readings');
        readings.append(
          h('dt', '', 'Скорость'), h('dd', '', `${metric.avg_speed_kmh}\u00a0км/ч`),
          h('dt', '', 'Заполненность дальше'), h('dd', '', `${Math.round(metric.downstream_occupancy * 100)}\u00a0%`)
        );
        const values = h('dd', '');
        values.append(readings);
        facts.append(h('dt', '', `Движение · ${label}`), values);
        const decision = node.decision?.[axis];
        if (decision && node.mode === 'adaptive') {
          fact(`Расчёт сейчас · ${label}`, `нагрузка ${decision.demand} → ${decision.green_s} с${decision.downstream_limited ? ' · сокращено: дорога дальше заполнена >80 %' : ''}`);
        }
      }
    }
    if (node.directions) {
      const colors = {red: 'красный', yellow: 'жёлтый', green: 'зелёный'};
      for (const [heading, label] of [['N', '↑ На север'], ['S', '↓ На юг'], ['E', '→ На восток'], ['W', '← На запад']]) {
        const movements = node.directions[heading]?.movements;
        if (!movements) continue;
        fact(label, [['left', 'Налево'], ['straight', 'Прямо'], ['right', 'Направо']].map(([turn, name]) => {
          const movement = movements[turn];
          return `${name}: ${colors[movement.color]}${movement.green_s ? ` (${movement.green_s} с)` : ''}${movement.blocked ? ' · дорога дальше занята' : ''}`;
        }).join(' · '));
      }
    }

    const table = h('table', 'approaches');
    table.append(h('caption', '', 'Подходы к перекрёстку'));
    const thead = h('tr'); ['Подход', 'Очередь', 'Авто'].forEach(t => thead.append(h('th', '', t)));
    table.append(thead);
    for (const a of info.approaches) {
      const tr = h('tr'), first = h('td');
      const dot = h('i', 'dot ' + a.level); first.append(dot, document.createTextNode(` ${DIRS.find(d => d[0] === a.dir)[1]} (${a.road.from})`));
      const q = a.road.status === 'closed' ? 'Закрыт'
        : Number.isFinite(a.road.queue) ? `${a.road.queue} / ${a.road.capacity}` + (a.ratio !== null ? ` (${pct(a.ratio)})` : '') : 'нет данных';
      tr.append(first, h('td', '', q + (a.road.status === 'slow' ? ' · затруднено' : '')), h('td', '', String(a.cars)));
      table.append(tr);
    }

    const chart = h('div', 'spark');
    chart.append(h('small', '', 'ОЧЕРЕДЬ, % ВМЕСТИМОСТИ'));
    const hist = data.hist;
    if (hist.length < 2) chart.append(h('p', 'spark-empty', 'График накапливается…'));
    else {
      const s = el('svg', {viewBox: '0 0 200 56', role: 'img', 'aria-label': 'График очереди за последние секунды', class: 'spark-svg'});
      const y = v => 52 - Math.min(1, v) * 48, x = i => 2 + i * 196 / (HISTORY_LEN - 1);
      const off = HISTORY_LEN - hist.length;
      for (const t of [thr.low, thr.high]) s.append(el('line', {x1: 0, x2: 200, y1: y(t), y2: y(t), stroke: '#d5dde3', 'stroke-dasharray': '3 3'}));
      const pts = hist.map((v, i) => `${x(i + off).toFixed(1)},${y(v).toFixed(1)}`).join(' ');
      s.append(el('polyline', {points: pts, fill: 'none', stroke: COLORS[info.level], 'stroke-width': 2, 'stroke-linejoin': 'round'}));
      chart.append(s, h('p', 'spark-cap', `Последние ${hist.length} с`));
    }
    while (head.nextSibling) head.nextSibling.remove();
    box.append(pill, facts, table, chart);
  }

  // ---------- Уведомления ----------
  function normalizeNote(n) {
    if (typeof n === 'string') return {level: 'info', text: n};
    return {level: ['info', 'warn', 'alert'].includes(n.level) ? n.level : 'info', text: n.text, time: n.time, intersectionId: n.intersectionId};
  }
  function renderNotifications() {
    const notes = (state.notifications || []).map(normalizeNote).slice(0, MAX_NOTES);
    const sig = JSON.stringify(notes);
    if (sig === signatures.notes) return;
    signatures.notes = sig;
    for (const id of ['notifications', 'event-list']) {
      const list = $(id);
      if (!notes.length) { list.replaceChildren(h('li', 'note-empty', 'Уведомлений нет.')); continue; }
      list.replaceChildren(...notes.map(n => {
        const li = h('li', 'note-' + n.level);
        if (n.time) li.append(h('time', '', n.time + ' '));
        li.append(document.createTextNode(n.text));
        const target = n.intersectionId;
        if (target && state.intersections.some(x => x.id === target)) {
          li.classList.add('note-link'); li.tabIndex = 0; li.setAttribute('role', 'button');
          const go = () => { select(target); showPage('map'); };
          li.addEventListener('click', go);
          li.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); } });
        }
        return li;
      }));
    }
  }

  // ---------- Действия интерфейса ----------
  function select(id) { selected = id; window.dispatchEvent(new CustomEvent('traffic-junction-select', {detail: id})); signatures.card = null; if (state) update(); if (zoom > 1) applyZoom(); }
  function showPage(name) {
    document.querySelectorAll('.page').forEach(p => { p.hidden = p.id !== name; });
    document.querySelectorAll('nav button').forEach(b => {
      if (b.dataset.page === name) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
    });
  }
  function updateLegend() {
    $('legend-green').textContent = `Очередь < ${Math.round(thr.low * 100)} %`;
    $('legend-yellow').textContent = `${Math.round(thr.low * 100)}–${Math.round(thr.high * 100)} %`;
    $('legend-red').textContent = `> ${Math.round(thr.high * 100)} %`;
  }

  function validate(s) {
    if (!s || !['intersections', 'roads', 'vehicles'].every(k => Array.isArray(s[k]))) throw Error('Нужны массивы intersections, roads, vehicles');
    const points = new Map(s.intersections.map(n => [n && n.id, n]));
    if (points.size !== s.intersections.length || s.intersections.some(n => typeof n.id !== 'string' || !Number.isFinite(n.x) || !Number.isFinite(n.y))) throw Error('Некорректные перекрёстки');
    const roads = new Map(s.roads.map(r => [r && r.id, r]));
    if (roads.size !== s.roads.length || s.roads.some(r => typeof r.id !== 'string' || !points.has(r.from) || !points.has(r.to) ||
      Math.hypot(points.get(r.from).x - points.get(r.to).x, points.get(r.from).y - points.get(r.to).y) === 0)) throw Error('Некорректные дороги');
    if (s.roads.some(r => !(r.capacity > 0) || !['open', 'slow', 'closed'].includes(r.status) ||
      (r.queue !== null && r.queue !== undefined && !(Number.isFinite(r.queue) && r.queue >= 0)))) throw Error('Некорректные очередь, вместимость или статус дороги (open / slow / closed)');
    if (new Set(s.vehicles.map(v => v && v.id)).size !== s.vehicles.length) throw Error('Повторяющиеся ID автомобилей');
    if (s.vehicles.some(v => !roads.has(v.roadId) || !Number.isFinite(v.progress) || v.progress < 0 || v.progress > 1)) throw Error('Некорректные автомобили');
    if (s.vehicles.some(v => v.junction && (!roads.has(v.junction.from_road) || !roads.has(v.junction.to_road) ||
      !Number.isFinite(v.junction.progress) || v.junction.progress < 0 || v.junction.progress > 1))) throw Error('Некорректный проезд перекрёстка');
    if (s.notifications !== undefined && (!Array.isArray(s.notifications) ||
      s.notifications.some(x => typeof x !== 'string' && !(x && typeof x.text === 'string')))) throw Error('Некорректные уведомления');
  }

  // Точка подключения сервера: вызывайте setState не реже раза в секунду.
  window.TrafficMap = {
    highlightRoute(ids) { routeRoads = new Set(ids); if (state) update(); },
    focusIntersection(id) { showPage('map'); select(id); },
    setNotifications(notes) { if (state) { state.notifications = notes; renderNotifications(); } },
    resetHistory() { history.clear(); lastSample = -1000; signatures.card = null; },
    setState(snapshot) {
      validate(snapshot);
      state = JSON.parse(JSON.stringify(snapshot));
      $('source').textContent = 'Сервер моделирования';
      update();
    }
  };

  function applyZoom() {
    const focus = state?.intersections.find(n => n.id === selected) || {x: W / 2, y: H / 2};
    const width = W / zoom, height = H / zoom;
    svg.setAttribute('viewBox', `${Math.max(0, Math.min(W - width, focus.x - width / 2))} ${Math.max(0, Math.min(H - height, focus.y - height / 2))} ${width} ${height}`);
    document.querySelectorAll('[data-map-zoom]').forEach(b => b.setAttribute('aria-pressed', String(Number(b.dataset.mapZoom) === zoom)));
  }
  document.querySelectorAll('[data-map-zoom]').forEach(b => b.addEventListener('click', () => {
    zoom = Number(b.dataset.mapZoom); applyZoom();
  }));

  document.querySelectorAll('nav button').forEach(b => b.addEventListener('click', () => showPage(b.dataset.page)));
  ['show-cars', 'show-labels'].forEach(id => $(id).addEventListener('change', () => state && update()));
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && selected) select(null); });

  function applyThresholds() {
    const low = Number($('thr-low').value), high = Number($('thr-high').value), msg = $('thr-msg');
    if (!(low > 0 && high <= 100 && low < high)) { msg.textContent = 'Нужно 0 < нижний < верхний ≤ 100.'; return; }
    msg.textContent = ''; thr.low = low / 100; thr.high = high / 100; updateLegend(); if (state) update();
  }
  ['thr-low', 'thr-high'].forEach(id => $(id).addEventListener('input', applyThresholds));
  updateLegend();

})();
