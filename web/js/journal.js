// Байас, этап 100 % (FR-23): журнал действий пользователей и решений алгоритмов.
// Сервер сам отбирает записи по роли; здесь только фильтры и таблица.
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const ROLES = {admin: 'Администратор', dispatcher: 'Диспетчер', analyst: 'Аналитик'};
  let oldest = null, loading = false;

  const clock = seconds => Number.isFinite(seconds)
    ? `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(Math.floor(seconds % 60)).padStart(2, '0')}` : '—';

  function cell(text, className) {
    const td = document.createElement('td');
    if (className) td.className = className;
    td.textContent = text;
    return td;
  }

  function params(extra = {}) {
    const query = new URLSearchParams({limit: 100, ...extra});
    if ($('journal-category').value) query.set('category', $('journal-category').value);
    if ($('journal-user').value.trim()) query.set('username', $('journal-user').value.trim());
    if ($('journal-run').value) query.set('run_id', $('journal-run').value);
    return query;
  }

  async function load(more = false) {
    if (loading || $('events').hidden) return;
    loading = true;
    try {
      const response = await fetch('/api/journal?' + params(more && oldest ? {before_id: oldest} : {}),
        {signal: AbortSignal.timeout(10000)});
      if (response.status === 401) { $('journal-panel').hidden = true; return; }
      const data = await response.json();
      if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : 'Проверьте фильтры.');
      $('journal-panel').hidden = false;
      $('journal-access').textContent = 'Вашей роли доступны: ' + data.access + '.';
      const rows = data.entries.map(entry => {
        const tr = document.createElement('tr');
        tr.className = entry.category;
        const who = entry.category === 'algorithm' ? 'Система'
          : `${entry.username || '—'}${entry.role ? ' · ' + (ROLES[entry.role] || entry.role) : ''}`;
        tr.append(cell(new Date(entry.created_at).toLocaleString('ru-RU')), cell(clock(entry.model_time_s)),
          cell(who, 'who'), cell(entry.run_id ? '№' + entry.run_id : '—'), cell(entry.text));
        return tr;
      });
      if (more) $('journal-rows').append(...rows); else $('journal-rows').replaceChildren(...rows);
      if (data.entries.length) oldest = data.entries[data.entries.length - 1].id;
      $('journal-more').hidden = data.entries.length < 100;
      $('journal-message').textContent = !more && !data.entries.length ? 'Записей по этим условиям нет.' : '';
    } catch (error) {
      $('journal-message').textContent = error.message;
    } finally {
      loading = false;
    }
  }

  $('journal-filters').addEventListener('submit', event => { event.preventDefault(); oldest = null; load(); });
  $('journal-refresh').addEventListener('click', () => { oldest = null; load(); });
  $('journal-more').addEventListener('click', () => load(true));
  document.querySelector('[data-page="events"]').addEventListener('click', () => setTimeout(() => { oldest = null; load(); }, 50));
})();
