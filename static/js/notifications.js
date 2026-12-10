(() => {
  'use strict';

  const container = document.getElementById('notification-toasts');
  const items = document.getElementById('notification-items');
  const dismissAllButton = document.getElementById('notification-dismiss-all');
  const interval = 6000;
  const headers = { 'X-CSRFToken': container.dataset.csrf, Accept: 'application/json' };
  const channel = typeof BroadcastChannel === 'function' ?
    new BroadcastChannel('clicklog-notifications-' + container.dataset.user) : null;
  const dismissed = new Map();
  let events = JSON.parse(document.getElementById('notification-state').textContent);
  let rendered = '';
  let sequence = 0;
  let applied = 0;
  let timer;
  let polling = false;

  function makeToast(event) {
    const toast = document.createElement('div');
    toast.className = 'msg msg-info notification-toast';

    const title = document.createElement('strong');
    title.textContent = event.rule;
    const details = document.createElement('div');
    let description;
    if (event.kind === 'updated') {
      description = event.count === 1 ? gettext('%(journal)s') :
        gettext('%(journal)s · %(count)s');
    } else {
      description = event.count === 1 ? gettext('%(journal)s') :
        gettext('%(journal)s · %(count)s');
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
    close.addEventListener('click', (click) => {
      click.stopPropagation();
      dismiss(event, close);
    });
    toast.append(title, details);
    if (event.details?.length) {
      if (event.count > 1) {
        const caption = document.createElement('div');
        caption.textContent = gettext('Последняя запись');
        toast.append(caption);
      }
      const values = document.createElement('dl');
      values.className = 'notification-values';
      for (const column of event.details) {
        const label = document.createElement('dt');
        label.textContent = column.label;
        const value = document.createElement('dd');
        if (typeof column.value === 'boolean') {
          value.textContent = column.value ? gettext('Да') : gettext('Нет');
        } else {
          value.textContent = column.value ?? '—';
        }
        values.append(label, value);
      }
      toast.append(values);
    }
    toast.append(link, close);
    return toast;
  }

  function render() {
    const active = events.map((event) => ({
      ...event,
      count: Math.min(event.count, event.total - (dismissed.get(event.id) || 0)),
    })).filter((event) => event.count > 0);
    const signature = JSON.stringify(active);
    if (signature !== rendered) {
      rendered = signature;
      items.replaceChildren(...active.map(makeToast));
      dismissAllButton.hidden = active.length === 0;
    }
  }

  function apply(active, order) {
    if (order < applied) return;
    applied = order;
    events = active;
    render();
  }

  function markDismissed(totals) {
    for (const [id, total] of totals) {
      dismissed.set(id, Math.max(dismissed.get(id) || 0, total));
    }
    render();
  }

  function syncDismissed(totals) {
    markDismissed(totals);
    channel?.postMessage({ dismissed: totals });
    refresh();
  }

  async function dismiss(event, button) {
    button.disabled = true;
    try {
      const response = await fetch(event.dismiss_url, {
        method: 'POST',
        body: new URLSearchParams({ total: event.total }),
        headers,
        credentials: 'same-origin',
        redirect: 'manual',
        keepalive: true,
      });
      if (response.ok) {
        syncDismissed([[event.id, event.total]]);
      }
    } catch (error) {
      // При сбое сети уведомление остаётся открытым, его можно закрыть повторно.
    } finally {
      button.disabled = false;
    }
  }

  dismissAllButton.addEventListener('click', async () => {
    dismissAllButton.disabled = true;
    try {
      const response = await fetch(dismissAllButton.dataset.url, {
        method: 'POST',
        headers,
        credentials: 'same-origin',
        redirect: 'manual',
        keepalive: true,
      });
      if (response.ok) syncDismissed((await response.json()).dismissed);
    } catch (error) {
      // При сбое сети можно повторить закрытие.
    } finally {
      dismissAllButton.disabled = false;
    }
  });

  async function refresh() {
    const order = ++sequence;
    try {
      const response = await fetch(container.dataset.url, { credentials: 'same-origin', redirect: 'manual' });
      if (response.ok) apply((await response.json()).active, order);
    } catch (error) {
      // Следующий опрос обновит список.
    }
  }

  async function poll() {
    if (polling || document.hidden) return;
    polling = true;
    const order = ++sequence;
    try {
      const response = await fetch(container.dataset.url, {
        method: 'POST',
        headers,
        credentials: 'same-origin',
        redirect: 'manual',
      });
      if (response.type === 'opaqueredirect' || response.status === 403) return;
      if (response.ok || response.status === 503) {
        const data = await response.json();
        if (order < applied && data.events.length) {
          refresh();
        } else {
          apply(data.active, order);
        }
        if (data.events.length) channel?.postMessage({});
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
    if (!document.hidden) {
      refresh();
      poll();
    }
  });
  window.addEventListener('pageshow', (event) => {
    if (event.persisted) refresh();
  });
  channel?.addEventListener('message', ({ data }) => {
    if (data.dismissed) markDismissed(data.dismissed);
    refresh();
  });
  render();
  poll();
})();
