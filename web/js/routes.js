(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const dialog = $('corridor-dialog');
  let user, message, intersection, origin, destination, picking, selected, routeRun;
  let revision = 0, pending = false, dialogSelection, manualVersion = 0;
  let savedEvents = [], eventsLoading = false, session = 0;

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
    window.TrafficMap.highlightRoute([]);
    if (dialog.open) dialog.close();
    controls();
  }

  function controls() {
    const canDispatch = ['admin', 'dispatcher'].includes(user?.role);
    const run = activeRun();
    const corridor = message?.state?.corridor;
    const active = corridor?.status === 'active';
    $('corridor-review').hidden = !canDispatch || !selected;
    $('corridor-review').disabled = !run || run !== routeRun || active || pending;
    $('corridor-cancel').hidden = !canDispatch || !active;
    $('corridor-cancel').disabled = pending || !run;
    $('manual-form').hidden = user?.role !== 'admin' || !intersection;
    $('manual-form').querySelector('button').disabled = !run;
    $('manual-title').textContent = 'Ручное управление · ' + (intersection || '');
    if (corridor) {
      let stage = corridor.reason;
      if (active) {
        const reserved = corridor.nodes.find(node => message.state.signals?.[node]?.priority_passage);
        if (reserved) stage = `Спецтранспорту открыт проезд · ${reserved}`;
        else if (corridor.stage === 'departure') stage = 'Ожидает выезда';
        else stage = 'В пути' + (corridor.intersection ? ' · ' + corridor.intersection : '');
      }
      $('corridor-status').textContent = stage + ' · ' + corridor.nodes.join(' → ');
    } else if (!pending) {
      $('corridor-status').textContent = selected && canDispatch && run !== routeRun
        ? 'Пересчитайте маршрут для текущего запуска.' :
        selected && canDispatch && !run ? 'Для запуска коридора включите моделирование.' : '';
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
  $('route-calculate').addEventListener('click', async () => {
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
          window.TrafficMap.highlightRoute(route.roads);
          controls();
        });
        $('route-results').append(button);
      }
      $('route-results').firstElementChild?.click();
    } catch (error) {
      if (token === revision) $('route-message').textContent = 'Не удалось рассчитать маршрут. ' + error.message;
    }
  });

  $('corridor-review').addEventListener('click', () => {
    if (!selected || routeRun !== activeRun()) return;
    dialogSelection = {run_id: routeRun, nodes: [...selected.nodes], confirmed: true};
    $('corridor-details').textContent = 'Скорая помощь · ' + describe(selected);
    $('corridor-error').textContent = '';
    dialog.showModal();
  });
  $('corridor-dismiss').addEventListener('click', () => dialog.close());
  $('corridor-activate').addEventListener('click', async () => {
    if (!dialogSelection || pending) return;
    pending = true;
    $('corridor-activate').disabled = true;
    try {
      await request('/api/corridors', 'POST', dialogSelection);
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
      if (user) refreshEvents();
      else {
        message = intersection = origin = destination = picking = null;
        $('route-origin').textContent = $('route-destination').textContent = 'Не выбрано';
        clearRoutes();
      }
    },
    apply(value) {
      const previous = activeRun();
      message = value;
      if (activeRun() !== previous && routeRun && routeRun !== activeRun()) clearRoutes();
      if (selected?.roads.some(id => message.state?.roads[id]?.status === 'closed')) {
        clearRoutes();
        $('route-message').textContent = 'Дорога на выбранном маршруте закрылась. Пересчитайте маршрут.';
      }
      controls();
    },
    get events() { return savedEvents; }
  };
})();
