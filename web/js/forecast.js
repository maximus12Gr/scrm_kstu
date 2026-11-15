(() => {
  const $ = id => document.getElementById(id);
  $('forecast-refresh').addEventListener('click', async () => {
    $('forecast-results').replaceChildren();
    try {
      const statusResponse = await fetch('/api/simulation/status');
      if (!statusResponse.ok) throw Error('Сначала войдите в систему.');
      const status = await statusResponse.json();
      if (!status.run) throw Error('Нет текущего запуска. Запустите моделирование.');
      const response = await fetch(`/api/runs/${status.run.id}/forecast?minutes=${$('forecast-minutes').value}`);
      const data = await response.json();
      if (!response.ok) throw Error(data.detail || 'Ошибка прогноза.');
      $('forecast-message').textContent = data.message;
      for (const item of data.predictions.sort((a, b) => b.predicted_queue - a.predicted_queue)) {
        const li = document.createElement('li');
        li.textContent = `${item.intersection}: сейчас ${item.current_queue} авто, прогноз ${item.predicted_queue} авто`;
        $('forecast-results').append(li);
      }
    } catch (error) { $('forecast-message').textContent = error.message; }
  });
})();
