// Дополнительные слои карты. Сигналы и движение пешеходов приходят из модели.
// build({svg, points: Map, intersections, roadHalf: 20, crossingOffset: 44})
// возвращает {layers: {crosswalks, pedestrians, signals}, update(snapshot), destroy()}.
// Слой crosswalks можно перенести перед слоем автомобилей через svg.insertBefore.
(() => {
  'use strict';

  const NS = 'http://www.w3.org/2000/svg';
  const SIDES = ['N', 'E', 'S', 'W'];
  const SIDE_NAMES = {N: 'северный', E: 'восточный', S: 'южный', W: 'западный'};
  const AXIS_NAMES = {NS: 'Север–Юг', EW: 'Восток–Запад'};
  const AXIS_LABELS = {NS: 'С–Ю', EW: 'В–З'};
  const LIGHT_NAMES = {red: 'красный', yellow: 'жёлтый', green: 'зелёный'};
  const COLORS = {red: '#ff554f', yellow: '#ffd04a', green: '#3ee49a'};
  const DARK = {red: '#672e32', yellow: '#60512b', green: '#214c42'};
  const COATS = ['#2767bc', '#d5613f', '#9162c3', '#1c827a', '#df9e2d', '#b84976'];

  function element(tag, attributes = {}, text) {
    const node = document.createElementNS(NS, tag);
    for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function pointMap(points, intersections) {
    if (points instanceof Map) return points;
    return new Map((intersections || points || []).map(node => [node.id, node]));
  }

  function signalColor(node, axis) {
    const explicit = node[axis.toLowerCase()] || node.lights?.[axis];
    if (Object.hasOwn(COLORS, explicit)) return explicit;
    if (node.phase === `${axis}_GREEN`) return 'green';
    if (node.phase === `${axis}_YELLOW`) return 'yellow';
    return 'red';
  }

  function build(options) {
    const {svg} = options;
    if (!svg || svg.namespaceURI !== NS) throw new Error('TrafficScene: требуется элемент SVG.');
    const points = pointMap(options.points, options.intersections);
    const intersections = (options.intersections || [...points.values()]).filter(node => !node.boundary && node.type !== 'gate');
    const roadHalf = Number.isFinite(options.roadHalf) ? options.roadHalf : 20;
    const crossingOffset = Number.isFinite(options.crossingOffset) ? options.crossingOffset : 44;
    const curb = roadHalf + 8;
    const layers = {
      crosswalks: element('g', {class: 'traffic-scene-crosswalks', 'pointer-events': 'none', 'aria-hidden': 'true'}),
      pedestrians: element('g', {class: 'traffic-scene-pedestrians', 'pointer-events': 'none', 'aria-label': 'Пешеходы'}),
      signals: element('g', {class: 'traffic-scene-signals', 'pointer-events': 'none', 'aria-label': 'Сигналы светофоров'})
    };
    const crosswalks = new Map(), trafficLights = new Map(), people = new Map();
    let destroyed = false;

    function crosswalkGeometry(intersection, side) {
      const node = points.get(intersection);
      if (!node || !SIDES.includes(side)) return null;
      const horizontal = side === 'N' || side === 'S';
      const sign = side === 'N' || side === 'W' ? -1 : 1;
      return {node, side, horizontal, x: node.x + (horizontal ? 0 : sign * crossingOffset),
        y: node.y + (horizontal ? sign * crossingOffset : 0)};
    }

    function ensureCrosswalk(id, intersection, side) {
      if (crosswalks.has(id)) return crosswalks.get(id);
      const geometry = crosswalkGeometry(intersection, side);
      if (!geometry) return null;
      const {x, y, horizontal} = geometry;
      const group = element('g', {class: 'crosswalk', 'data-crosswalk-id': id, 'data-signal': 'stop',
        'data-intersection': intersection, 'data-side': side, transform: `translate(${x} ${y})`});
      group.append(element('rect', {x: horizontal ? -roadHalf - 2 : -8, y: horizontal ? -8 : -roadHalf - 2,
        width: horizontal ? roadHalf * 2 + 4 : 16, height: horizontal ? 16 : roadHalf * 2 + 4,
        fill: '#314450', rx: 1}));
      for (let position = -roadHalf + 2; position < roadHalf; position += 8) {
        group.append(element('rect', {class: 'zebra-stripe', x: horizontal ? position : -7,
          y: horizontal ? -7 : position, width: horizontal ? 4 : 14, height: horizontal ? 14 : 4,
          rx: 0.7, fill: '#fff8e7'}));
      }
      layers.crosswalks.append(group);
      const entry = {...geometry, group};
      crosswalks.set(id, entry);
      return entry;
    }

    function buildTrafficLight(node, axis) {
      // По одному светофору на направление, за пределами дороги и переходов.
      const corner = roadHalf + 35, offset = crossingOffset + 36;
      const [dx, dy] = axis === 'NS' ? [corner, -offset] : [-offset, corner];
      const group = element('g', {class: 'traffic-signal', 'data-intersection': node.id,
        'data-direction': axis, transform: `translate(${node.x + dx} ${node.y + dy})`,
        role: 'img', 'aria-label': `${node.id}, ${AXIS_NAMES[axis]}: красный`});
      group.append(element('rect', {x: -9, y: -25, width: 18, height: 50, rx: 6,
        fill: '#152933', stroke: '#becbd1', 'stroke-width': 1.5}));
      const lamps = {};
      ['red', 'yellow', 'green'].forEach((color, index) => {
        const lamp = element('circle', {cx: 0, cy: -16 + index * 16, r: 5.7, fill: DARK[color],
          stroke: '#0d1c26', 'stroke-width': 1, class: `traffic-signal-lamp ${color}`,
          'data-color': color, 'data-direction': axis, 'data-intersection': node.id});
        lamps[color] = lamp; group.append(lamp);
      });
      const labelX = axis === 'NS' ? 37 : -37;
      group.append(element('rect', {x: labelX - 20, y: -9, width: 40, height: 18, rx: 4,
        fill: '#f8fbf9', stroke: '#c4d4d4', 'stroke-width': 0.8}),
      element('text', {x: labelX, y: 4, 'text-anchor': 'middle', fill: '#20434b',
        'font-size': 12, 'font-weight': 700, class: 'traffic-signal-axis'}, AXIS_LABELS[axis]));
      const title = element('title', {}, 'Красный — остановка');
      group.append(title); layers.signals.append(group);
      return {group, lamps, title, axis, intersection: node.id};
    }

    function makePerson(id) {
      const hash = [...String(id)].reduce((sum, char) => sum + char.charCodeAt(0), 0);
      const group = element('g', {class: 'pedestrian', 'data-id': id, role: 'img'});
      const shadow = element('ellipse', {cx: 1, cy: 8, rx: 5.2, ry: 2.1, fill: '#142e3a', opacity: 0.18});
      const legs = element('path', {d: 'M-1.5 3L-2.5 8M1.5 3L2.5 8', fill: 'none',
        stroke: '#253950', 'stroke-width': 2.4, 'stroke-linecap': 'round', class: 'pedestrian-legs'});
      const arms = element('path', {d: 'M-2.7 -1L-4.7 3M2.7 -1L4.7 3', fill: 'none',
        stroke: '#e3b08b', 'stroke-width': 2, 'stroke-linecap': 'round', class: 'pedestrian-arms'});
      const coat = element('rect', {x: -3.5, y: -3, width: 7, height: 7, rx: 2.6,
        fill: COATS[hash % COATS.length], stroke: '#f4f6f3', 'stroke-width': 0.6, class: 'pedestrian-body'});
      const head = element('circle', {cx: 0, cy: -6, r: 3.3, fill: '#e6b991', stroke: '#8b654e',
        'stroke-width': 0.6, class: 'pedestrian-head'});
      const title = element('title');
      group.append(shadow, legs, arms, coat, head, title);
      layers.pedestrians.append(group);
      return {group, legs, arms, title};
    }

    function update(snapshot = {}) {
      if (destroyed) return;
      const nodes = new Map((snapshot.intersections || []).map(node => [node.id, node]));
      for (const lights of trafficLights.values()) {
        const node = nodes.get(lights.intersection) || {};
        const color = signalColor(node, lights.axis);
        for (const [name, lamp] of Object.entries(lights.lamps)) {
          const active = name === color;
          lamp.setAttribute('fill', active ? COLORS[name] : DARK[name]);
          lamp.classList.toggle('light-active', active);
          lamp.setAttribute('data-active', String(active));
          lamp.style.setProperty('--lamp-color', COLORS[name]);
        }
        const label = `${lights.intersection}, ${AXIS_NAMES[lights.axis]}: ${LIGHT_NAMES[color]}`;
        lights.group.setAttribute('data-signal', color);
        lights.group.setAttribute('aria-label', label);
        lights.title.textContent = label + (Number.isFinite(node.remaining_s) ? `; до смены фазы ${Math.ceil(node.remaining_s)} с` : '');
      }

      const crossingStates = new Map();
      for (const crossing of snapshot.crosswalks || []) {
        const side = crossing.side || String(crossing.id).split('-').pop();
        const intersection = crossing.intersection || String(crossing.id).slice(0, -(side.length + 1));
        ensureCrosswalk(crossing.id, intersection, side);
        crossingStates.set(crossing.id, crossing);
      }
      for (const [id, crossing] of crosswalks) {
        const state = crossingStates.get(id), signal = state?.signal || 'stop';
        crossing.group.setAttribute('data-signal', signal);
        crossing.group.setAttribute('data-waiting', state?.waiting ?? 0);
        crossing.group.setAttribute('data-crossing', state?.crossing ?? 0);
      }

      const seen = new Set(), waitingGroups = new Map();
      for (const pedestrian of snapshot.pedestrians || []) {
        const crossing = crosswalks.get(pedestrian.crosswalk_id)
          || ensureCrosswalk(pedestrian.crosswalk_id, pedestrian.intersection, pedestrian.side);
        if (!crossing || pedestrian.id === undefined) continue;
        const id = String(pedestrian.id), direction = pedestrian.direction === -1 ? -1 : 1;
        const crossingNow = pedestrian.status === 'crossing';
        const progress = Math.min(1, Math.max(0, Number(pedestrian.progress) || 0));
        const fraction = direction === 1 ? progress : 1 - progress;
        let across, along = 0;
        if (crossingNow) {
          across = -curb + fraction * curb * 2;
          // Разные направления идут по разным половинам пешеходного перехода.
          along = direction * 3;
        } else {
          const key = `${pedestrian.crosswalk_id}:${direction}`;
          const index = waitingGroups.get(key) || 0;
          waitingGroups.set(key, index + 1);
          across = -direction * (curb + 5 + Math.floor(index / 3) * 10);
          along = (index % 3 - 1) * 9;
        }
        const x = crossing.x + (crossing.horizontal ? across : along);
        const y = crossing.y + (crossing.horizontal ? along : across);
        let person = people.get(id);
        if (!person) { person = makePerson(id); people.set(id, person); }
        person.group.setAttribute('transform', `translate(${x} ${y}) scale(.65)`);
        person.group.setAttribute('data-status', crossingNow ? 'crossing' : 'waiting');
        person.group.setAttribute('data-crosswalk-id', pedestrian.crosswalk_id);
        person.group.setAttribute('data-progress', progress);
        person.group.classList.toggle('is-crossing', crossingNow);
        person.group.classList.toggle('is-waiting', !crossingNow);
        // Поза зависит от пройденного пути модели; на паузе она также замирает.
        const stride = crossingNow ? Math.sin(progress * Math.PI * 12) * 3 : 0;
        person.legs.setAttribute('d', `M-1.5 3L${-2.5 - stride * 0.35} ${8 + stride}M1.5 3L${2.5 + stride * 0.35} ${8 - stride}`);
        person.arms.setAttribute('d', `M-2.7 -1L-4.7 ${3 - stride * 0.65}M2.7 -1L4.7 ${3 + stride * 0.65}`);
        const label = crossingNow ? `Пешеход переходит ${crossing.node.id}, ${SIDE_NAMES[crossing.side]} переход`
          : `Пешеход ждёт разрешающего сигнала, ${crossing.node.id}; ожидание ${Math.floor(pedestrian.wait_s || 0)} с`;
        person.group.setAttribute('aria-label', label); person.title.textContent = label;
        seen.add(id);
      }
      for (const [id, person] of people) if (!seen.has(id)) { person.group.remove(); people.delete(id); }
    }

    for (const node of intersections) {
      for (const side of SIDES) ensureCrosswalk(`${node.id}-${side}`, node.id, side);
      for (const axis of ['NS', 'EW']) trafficLights.set(`${node.id}-${axis}`, buildTrafficLight(node, axis));
    }
    svg.append(layers.crosswalks, layers.pedestrians, layers.signals);
    update({intersections});
    return {layers, update, destroy() {
      if (destroyed) return;
      destroyed = true;
      Object.values(layers).forEach(layer => layer.remove());
      crosswalks.clear(); trafficLights.clear(); people.clear();
    }};
  }

  window.TrafficScene = {build};
})();
