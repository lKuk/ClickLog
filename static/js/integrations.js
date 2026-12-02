(function () {
  const page = document.querySelector('[data-integration-status]');
  const url = new URL(page.dataset.integrationStatus, window.location.href);
  url.searchParams.set('journal', page.dataset.journal);

  const badge = document.getElementById('integration-status');
  const offline = document.getElementById('integration-offline');
  const diagnostic = document.getElementById('integration-diagnostic');
  const control = document.getElementById('integration-control');
  const controlForm = document.getElementById('integration-control-form');
  const fields = document.getElementById('integration-fields');
  const noFields = document.getElementById('integration-no-fields');
  const mapping = document.getElementById('integration-mapping');
  let lastSchema = '';

  function showSchema(data) {
    const schema = JSON.stringify([data.fields, data.choices]);
    if (schema === lastSchema) return;
    lastSchema = schema;
    noFields.hidden = data.fields.length > 0;
    fields.replaceChildren(...data.fields.map(function (field) {
      const item = document.createElement('li');
      const key = document.createElement('code');
      key.textContent = field.key;
      item.append(field.label + ' ', key);
      if (field.pending) item.append(' · ожидает подтверждения');
      return item;
    }));

    for (const [name, choices] of Object.entries(data.choices)) {
      const input = mapping.elements.namedItem(name);
      if (!input) continue;
      const selected = input.value;
      input.replaceChildren(...choices.map(([value, label]) => new Option(label, value)));
      input.value = choices.some(([value]) => value === selected) ? selected : '';
    }
  }

  async function poll() {
    try {
      const response = await fetch(url, {headers: {'Accept': 'application/json'}, cache: 'no-store'});
      if (!response.ok || response.redirected) return;
      const data = await response.json();
      const running = data.worker_online && data.status_code === 'running';
      badge.textContent = !data.worker_online && data.wanted ? 'Диспетчер недоступен' : data.status;
      badge.classList.toggle('yes', running);
      badge.classList.toggle('no', !running);
      offline.hidden = data.worker_online;
      diagnostic.textContent = data.diagnostic;
      diagnostic.hidden = !data.diagnostic;
      controlForm.hidden = !data.available && !data.wanted;
      control.value = data.wanted ? 'stop' : 'start';
      control.textContent = data.wanted ? 'Остановить' : 'Запустить';
      control.classList.toggle('btn-primary', !data.wanted);
      showSchema(data);
    } catch (error) {
      // The next poll can recover from a temporary connection error.
    } finally {
      window.setTimeout(poll, 2000);
    }
  }

  window.setTimeout(poll, 1000);
}());
