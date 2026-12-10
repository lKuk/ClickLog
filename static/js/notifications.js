(() => {
  'use strict';

  const container = document.getElementById('notification-toasts');
  const interval = 6000;
  let timer;
  let polling = false;

  function show(event) {
    const toast = document.createElement('div');
    toast.className = 'msg msg-info notification-toast';

    const title = document.createElement('strong');
    title.textContent = event.rule;
    const details = document.createElement('div');
    let description;
    if (event.kind === 'updated') {
      description = event.count === 1 ? gettext('%(journal)s · изменённая запись попала под фильтр') :
        gettext('%(journal)s · изменённых записей по фильтру — %(count)s');
    } else {
      description = event.count === 1 ? gettext('%(journal)s · новое событие') :
        gettext('%(journal)s · новых событий — %(count)s');
    }
    details.textContent = interpolate(description, { journal: event.journal, count: event.count }, true);

    const link = document.createElement('a');
    link.href = event.url;
    link.textContent = gettext('Открыть журнал');
    const close = document.createElement('button');
    close.type = 'button';
    close.className = 'msg-close';
    close.setAttribute('aria-label', gettext('Закрыть'));
    close.textContent = '×';
    toast.append(title, details, link, close);
    container.prepend(toast);
  }

  async function poll() {
    if (polling || document.hidden) return;
    polling = true;
    try {
      const response = await fetch(container.dataset.url, {
        method: 'POST',
        headers: { 'X-CSRFToken': container.dataset.csrf, Accept: 'application/json' },
        credentials: 'same-origin',
        redirect: 'manual',
      });
      if (response.type === 'opaqueredirect' || response.status === 403) return;
      if (response.ok) {
        const { events } = await response.json();
        events.forEach(show);
      }
    } catch (error) {
      // Временные ошибки сети; следующий запрос повторит проверку.
    } finally {
      polling = false;
    }
    timer = setTimeout(poll, interval);
  }

  document.addEventListener('visibilitychange', () => {
    clearTimeout(timer);
    if (!document.hidden) poll();
  });
  poll();
})();
