(() => {
  'use strict';

  const form = document.getElementById('notification-form');
  const builder = document.getElementById('notification-filter-builder');
  const config = JSON.parse(document.getElementById('notification-filter-client').textContent);
  const { createEditor, normalize, prune } = window.JournalFilters;
  const model = normalize(config.filter);
  createEditor(builder, config).render(model);

  form.addEventListener('submit', () => {
    const filter = prune(model);
    form.elements.filter.value = filter ? JSON.stringify(filter) : '';
  });
})();
