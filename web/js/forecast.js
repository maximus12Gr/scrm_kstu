(() => {
  const $ = id => document.getElementById(id);
  let revision = 0;
  $('forecast-minutes').addEventListener('change', () => {
    revision++;
    $('forecast-results').replaceChildren();
    $('forecast-message').textContent = 'Рассчитайте прогноз на выбранный срок.';
  });
  $('forecast-refresh').addEventListener('click', async () => {
    const token = ++revision;
    const minutes = $('forecast-minutes').value;
    $('forecast-results').replaceChildren();
    try {
      const statusResponse = await fetch('/api/simulation/status', {signal: AbortSignal.timeout(10000)});
      if (!statusResponse.ok) throw Error('Сначала войдите в систему.');
      const status = await statusResponse.json();
      if (!status.run) throw Error('Нет текущего запуска. Запустите моделирование.');
      const response = await fetch(`/api/runs/${status.run.id}/forecast?minutes=${minutes}`,
        {signal: AbortSignal.timeout(10000)});
      const data = await response.json();
      if (token !== revision) return;
      if (!response.ok) throw Error(data.detail || 'Ошибка прогноза.');
      $('forecast-message').textContent = data.predictions.length
        ? `Запуск №${data.run_id} · замер на ${data.as_of_s} с · прогноз через ${data.minutes} мин.`
        : data.message;
      for (const item of data.predictions.sort((a, b) => b.risk - a.risk || b.predicted_queue - a.predicted_queue)) {
        const li = document.createElement('li');
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = item.intersection;
        button.addEventListener('click', () => window.TrafficMap.focusIntersection(item.intersection));
        li.append(button, document.createTextNode(`Сейчас ${item.current_queue} авто · прогноз ${item.predicted_queue} авто`));
        if (item.risk) {
          const alert = document.createElement('span');
          alert.className = 'forecast-risk';
          alert.textContent = ' · риск затора';
          li.append(alert);
        }
        $('forecast-results').append(li);
      }
    } catch (error) { if (token === revision) $('forecast-message').textContent = error.message; }
  });
})();
