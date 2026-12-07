(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const dialog = $('corridor-dialog');
  let user, message, intersection, origin, destination, picking, selected, routeRun;
  let revision = 0, pending = false, dialogSelection, manualVersion = 0;
  let savedEvents = [], eventsLoading = false, session = 0;
  let networkRoads = [], roadPending = false;
  const ROAD_STATUS = {closed: 'закрыта', slow: 'движение затруднено'};
  const DEMO_NODES = ['I4', 'I5', 'I6'];
  const VEHICLES = {ambulance: 'Скорая помощь', fire_engine: 'Пожарная машина'};

  async function request(path, method = 'GET', body) {
    const response = await fetch(path, {
      method, signal: AbortSignal.timeout(10000),
      ...(body === undefined ? {} : {headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)})
    });
    if (!response.ok) {
      const data = await response.json();
      throw Error(typeof data.detail === 'string' ? data.detail : 'Проверьте параметры команды.');
    }
    return response.json();
  }

  function activeRun() {
    return ['running', 'paused'].includes(message?.status) ? message.run?.id : null;
  }

  function describe(route) {
    return route.nodes.join(' → ') + ' · ' + route.distance_m + ' м · ≈ ' +
      Math.ceil(route.estimated_s) + ' с · узлов ' + route.nodes.length;
  }

  function clearRoutes() {
    revision++;
    selected = routeRun = null;
    $('route-results').replaceChildren();
    window.TrafficMap.highlightRoute(message?.state?.corridor?.roads || []);
    if (dialog.open) dialog.close();
    controls();
  }

  function roadLabel(id) {
    const road = networkRoads.find(item => item.code === id);
    return road ? `${road.from_node} → ${road.to_node}` : id;
  }

  async function loadRoads() {
    try {
      const network = await request('/api/network');
      networkRoads = network.roads.filter(road => road.kind === 'internal')
        .sort((a, b) => a.code.localeCompare(b.code, 'ru', {numeric: true}));
      $('road-status-road').replaceChildren(...networkRoads.map(road => {
        const option = document.createElement('option');
        option.value = road.code;
        option.textContent = `${road.from_node} → ${road.to_node}`;
        return option;
      }));
    } catch (_) {
      // Список дорог загрузится при следующем входе.
    }
  }

  function roadControls(canDispatch, run) {
    $('road-status-panel').hidden = !canDispatch;
    document.querySelectorAll('[data-road-status]').forEach(button => {
      button.disabled = !run || roadPending || !networkRoads.length;
    });
    const roads = message?.state?.roads || {};
    const changed = networkRoads.filter(road => ['closed', 'slow'].includes(roads[road.code]?.status));
    $('road-status-list').replaceChildren(...changed.map(road => {
      const item = document.createElement('li');
      const status = roads[road.code].status;
      item.className = status;
      item.textContent = `${roadLabel(road.code)} — ${ROAD_STATUS[status]}`;
      return item;
    }));
    if (!run && canDispatch && !roadPending) {
      $('road-status-message').textContent = 'Перекрытие регистрируется во время запуска: нажмите «Пуск».';
    } else if (run && $('road-status-message').textContent.startsWith('Перекрытие регистрируется')) {
      $('road-status-message').textContent = '';
    }
  }

  document.querySelectorAll('[data-road-status]').forEach(button => button.addEventListener('click', async () => {
    const run_id = activeRun(), road = $('road-status-road').value, status = button.dataset.roadStatus;
    if (!run_id || !road || roadPending) return;
    roadPending = true;
    controls();
    try {
      const result = await request('/api/roads/' + encodeURIComponent(road) + '/status', 'PUT', {run_id, status});
      $('road-status-message').textContent = `Дорога ${roadLabel(road)}: ` +
        (result.status === 'open' ? 'открыта.' : ROAD_STATUS[result.status] + '.');
      refreshEvents();
      await recalculate('Маршрут пересчитан с учётом изменения дороги.');
    } catch (error) {
      $('road-status-message').textContent = error.message;
    } finally {
      roadPending = false;
      controls();
    }
  }));

  function controls() {
    const canDispatch = ['admin', 'dispatcher'].includes(user?.role);
    const run = activeRun();
    roadControls(canDispatch, run);
    const corridor = message?.state?.corridor;
    const active = corridor?.status === 'active';
    const signal = corridor && Object.entries(message.state.signals || {})
      .find(([, value]) => value.mode === 'priority');
    $('corridor-demo').hidden = !canDispatch;
    $('corridor-demo').disabled = !run || active || Boolean(signal) || pending;
    $('corridor-review').hidden = !canDispatch || !selected;
    $('corridor-review').disabled = !run || run !== routeRun || active || Boolean(signal) || pending;
    $('corridor-cancel').hidden = !canDispatch || !active;
    $('corridor-cancel').disabled = pending || !run;
    $('manual-form').hidden = user?.role !== 'admin' || !intersection;
    $('manual-form').querySelector('button').disabled = !run;
    $('manual-title').textContent = 'Ручное управление · ' + (intersection || '');
    if (corridor) {
      let stage = corridor.reason;
      if (active) {
        if (signal?.[1].control_target === 'auto') stage = `${signal[0]} восстанавливает обычные фазы`;
        else if (signal?.[1].priority_passage) {
          stage = `${signal[0]} · зелёный для спецтранспорта · ${Math.ceil(signal[1].remaining_s)} с`;
        } else if (signal) {
          const phase = signal[1].control_stage === 'yellow' ? 'жёлтый' : 'все красные';
          stage = `${signal[0]} готовит проезд · ${phase}`;
        } else stage = corridor.stage === 'departure' ? 'Ожидает выезда' : 'В пути';
      }
      const access = corridor.entry_gate && corridor.exit_gate
        ? ` · Въезд ${corridor.entry_gate} · Выезд ${corridor.exit_gate}` : '';
      $('corridor-status').textContent = (VEHICLES[corridor.vehicle_kind] || VEHICLES.ambulance) +
        ' · ' + stage + ' · ' + corridor.nodes.join(' → ') + access;
    } else if (!pending) {
      if (!canDispatch) $('corridor-status').textContent = '';
      else if (!run) $('corridor-status').textContent = 'Для запуска коридора нажмите «Пуск».';
      else if (selected && run !== routeRun) $('corridor-status').textContent = 'Пересчитайте маршрут для текущего запуска.';
      else $('corridor-status').textContent = '';
    }
  }

  async function refreshEvents() {
    if (!user || eventsLoading) return;
    const token = session;
    eventsLoading = true;
    try {
      const result = await request('/api/traffic-events');
      if (token !== session || !user) return;
      savedEvents = result.map(event => ({...event, time: '№' + event.run_id + ' · ' +
        Math.floor(event.time_s / 60) + ':' + String(Math.floor(event.time_s % 60)).padStart(2, '0')}));
      window.TrafficMap.setNotifications(savedEvents);
    } catch (_) {
      // The next refresh retries when the server is reachable.
    } finally {
      eventsLoading = false;
    }
  }

  $('route-pick-origin').addEventListener('click', () => {
    picking = 'origin';
    $('route-message').textContent = 'Выберите начальный перекрёсток на карте.';
  });
  $('route-pick-destination').addEventListener('click', () => {
    picking = 'destination';
    $('route-message').textContent = 'Выберите конечный перекрёсток на карте.';
  });
  window.addEventListener('traffic-junction-select', event => {
    intersection = event.detail;
    manualVersion++;
    $('manual-message').textContent = '';
    controls();
    if (!picking || !intersection) return;
    if (picking === 'origin') {
      origin = intersection;
      $('route-origin').textContent = origin;
    } else {
      destination = intersection;
      $('route-destination').textContent = destination;
    }
    picking = '';
    clearRoutes();
    $('route-message').textContent = origin && destination ? 'Нажмите «Рассчитать маршрут».' : 'Выберите вторую точку.';
  });
  $('routes-open-map').addEventListener('click', () => document.querySelector('[data-page="map"]').click());
  $('route-calculate').addEventListener('click', () => calculate());
  async function calculate() {
    clearRoutes();
    if (!origin || !destination || origin === destination) {
      $('route-message').textContent = 'Выберите два разных перекрёстка на карте.';
      return;
    }
    const token = revision;
    $('route-message').textContent = 'Расчёт маршрутов…';
    try {
      const data = await request('/api/routes', 'POST', {origin, destination});
      if (token !== revision) return;
      routeRun = data.run_id;
      $('route-message').textContent = data.routes.length ? (data.live ? 'Расчёт по текущему состоянию модели.' :
        'Модель не запущена. Использованы параметры сети.') : 'Доступный маршрут не найден.';
      for (const route of data.routes) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'route-option';
        button.textContent = describe(route);
        button.addEventListener('click', () => {
          selected = route;
          document.querySelectorAll('.route-option').forEach(b => b.setAttribute('aria-pressed', String(b === button)));
          const corridor = message?.state?.corridor;
          window.TrafficMap.highlightRoute(corridor?.status === 'active' ? corridor.roads : route.roads);
          controls();
        });
        $('route-results').append(button);
      }
      $('route-results').firstElementChild?.click();
    } catch (error) {
      if (token === revision) $('route-message').textContent = 'Не удалось рассчитать маршрут. ' + error.message;
    }
  }

  // FR-17: после изменения дороги варианты маршрута сразу пересчитываются.
  async function recalculate(note) {
    if (!origin || !destination) return;
    await calculate();
    $('route-message').textContent = note + ' ' + $('route-message').textContent;
  }

  function reviewCorridor(nodes, description) {
    dialogSelection = {run_id: activeRun(), nodes: [...nodes], confirmed: true};
    $('corridor-details').textContent = description;
    $('corridor-error').textContent = '';
    dialog.showModal();
  }
  $('corridor-demo').addEventListener('click', () => {
    reviewCorridor(DEMO_NODES, DEMO_NODES.join(' → '));
  });
  $('corridor-review').addEventListener('click', () => {
    if (!selected || routeRun !== activeRun()) return;
    reviewCorridor(selected.nodes, describe(selected));
  });
  $('corridor-dismiss').addEventListener('click', () => dialog.close());
  $('corridor-activate').addEventListener('click', async () => {
    if (!dialogSelection || pending) return;
    pending = true;
    $('corridor-activate').disabled = true;
    try {
      const corridor = await request('/api/corridors', 'POST',
        {...dialogSelection, vehicle_kind: $('corridor-vehicle').value});
      window.TrafficMap.highlightRoute(corridor.roads);
      if (dialog.open) dialog.close();
      refreshEvents();
    } catch (error) {
      $('corridor-error').textContent = error.message;
    } finally {
      pending = false;
      $('corridor-activate').disabled = false;
      controls();
    }
  });
  $('corridor-cancel').addEventListener('click', async () => {
    if (pending || !activeRun()) return;
    pending = true;
    controls();
    try {
      await request('/api/corridors/current?run_id=' + activeRun(), 'DELETE');
      refreshEvents();
    } catch (error) {
      $('route-message').textContent = error.message;
    } finally { pending = false; controls(); }
  });

  $('manual-form').addEventListener('submit', async event => {
    event.preventDefault();
    const run_id = activeRun(), token = ++manualVersion;
    if (!run_id || !intersection) return;
    try {
      await request('/api/signals/' + encodeURIComponent(intersection) + '/manual', 'PUT',
        {run_id, target: $('manual-target').value});
      if (token === manualVersion) $('manual-message').textContent = 'Команда принята. Фаза меняется в модельном времени.';
      refreshEvents();
    } catch (error) {
      if (token === manualVersion) $('manual-message').textContent = error.message;
    }
  });

  setInterval(refreshEvents, 1200);
  document.querySelector('[data-page="events"]').addEventListener('click', refreshEvents);
  window.TrafficOperations = {
    setUser(value) {
      session++;
      user = value;
      savedEvents = [];
      if (user) { refreshEvents(); loadRoads(); }
      else {
        message = intersection = origin = destination = picking = null;
        $('route-origin').textContent = $('route-destination').textContent = 'Не выбрано';
        clearRoutes();
      }
    },
    apply(value) {
      const previous = activeRun();
      const previousCorridor = message?.state?.corridor?.id;
      message = value;
      if (activeRun() !== previous && routeRun && routeRun !== activeRun()) clearRoutes();
      if (selected?.roads.some(id => message.state?.roads[id]?.status === 'closed')) {
        clearRoutes();
        recalculate('Дорога на выбранном маршруте закрылась — маршрут пересчитан.');
      }
      const corridor = message.state?.corridor;
      if (corridor?.id !== previousCorridor) {
        window.TrafficMap.highlightRoute(corridor?.roads || selected?.roads || []);
      }
      controls();
    },
    get events() { return savedEvents; }
  };
})();
