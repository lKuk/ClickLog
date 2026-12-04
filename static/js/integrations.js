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
  const output = document.getElementById('integration-output');
  const noFields = document.getElementById('integration-no-fields');
  const mapping = document.getElementById('integration-mapping');
  let lastFields = '';
  let lastChoices = '';

  function showFields(outputFields) {
    const snapshot = JSON.stringify(outputFields);
    if (snapshot === lastFields) return;
    lastFields = snapshot;
    noFields.hidden = outputFields.length > 0;
    output.hidden = outputFields.length === 0;
    fields.replaceChildren(...outputFields.map(function (field) {
      const row = document.createElement('tr');
      const label = row.insertCell();
      label.textContent = field.label;
      if (field.pending) {
        const status = document.createElement('span');
        status.className = 'muted small';
        status.textContent = gettext(' · ожидает подтверждения');
        label.append(status);
      }
      const value = row.insertCell();
      value.className = 'integration-output-value';
      const content = document.createElement(field.value == null ? 'span' : 'code');
      if (field.value == null) content.className = 'muted';
      content.textContent = field.value ?? '—';
      value.append(content);
      return row;
    }));
  }

  function showChoices(allChoices) {
    const snapshot = JSON.stringify(allChoices);
    if (snapshot === lastChoices) return;
    lastChoices = snapshot;
    for (const [name, choices] of Object.entries(allChoices)) {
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
      badge.textContent = !data.worker_online && data.wanted ? gettext('Диспетчер недоступен') : data.status;
      badge.classList.toggle('yes', running);
      badge.classList.toggle('no', !running);
      offline.hidden = data.worker_online;
      diagnostic.textContent = data.diagnostic;
      diagnostic.hidden = !data.diagnostic;
      controlForm.hidden = !data.available && !data.wanted;
      control.value = data.wanted ? 'stop' : 'start';
      control.textContent = data.wanted ? gettext('Остановить') : gettext('Запустить');
      control.classList.toggle('btn-primary', !data.wanted);
      showFields(data.fields);
      showChoices(data.choices);
    } catch (error) {
      // The next poll can recover from a temporary connection error.
    } finally {
      window.setTimeout(poll, 2000);
    }
  }

  window.setTimeout(poll, 1000);
}());
