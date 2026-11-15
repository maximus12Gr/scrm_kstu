(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  let origin = '', destination = '', picking = '', routes = [];
  function clear() { routes = []; $('route-results').replaceChildren(); window.TrafficMap.highlightRoute([]); }
  $('route-pick-origin').addEventListener('click', () => { picking = 'origin'; $('route-message').textContent = 'Выберите начальный перекрёсток на карте.'; });
  $('route-pick-destination').addEventListener('click', () => { picking = 'destination'; $('route-message').textContent = 'Выберите конечный перекрёсток на карте.'; });
  window.addEventListener('traffic-junction-select', event => {
    if (!picking) return;
    if (picking === 'origin') { origin = event.detail; $('route-origin').textContent = origin; }
    else { destination = event.detail; $('route-destination').textContent = destination; }
    picking = ''; clear(); $('route-message').textContent = 'Точка выбрана. Выберите вторую точку и нажмите «Рассчитать маршрут».';
  });
  $('routes-open-map').addEventListener('click', () => document.querySelector('[data-page="map"]').click());
  $('route-calculate').addEventListener('click', async () => {
    clear();
    if (!origin || !destination || origin === destination) { $('route-message').textContent = 'Выберите два разных перекрёстка на карте.'; return; }
    try {
      const response = await fetch('/api/routes', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({origin, destination})});
      const data = await response.json();
      if (!response.ok) throw Error(data.detail || 'Ошибка сервера');
      routes = data.routes;
      $('route-message').textContent = routes.length ? `Расчётное время учитывает длину дороги и текущую очередь. ${data.live ? 'Использовано текущее состояние модели.' : 'Модель не запущена; использованы параметры сети.'}` : 'Доступный маршрут не найден.';
      for (const [index, route] of routes.entries()) {
        const button = document.createElement('button'); button.type = 'button'; button.className = 'route-option';
        button.textContent = `${index + 1}: ${route.nodes.join(' → ')} · ${route.distance_m} м · примерно ${Math.ceil(route.estimated_s)} с`;
        button.addEventListener('click', () => { document.querySelectorAll('.route-option').forEach(b => b.setAttribute('aria-pressed', String(b === button))); window.TrafficMap.highlightRoute(route.roads); });
        $('route-results').append(button);
      }
      $('route-results').firstElementChild?.click();
    } catch (error) { $('route-message').textContent = `Не удалось рассчитать маршрут: ${error.message}`; }
  });
})();
