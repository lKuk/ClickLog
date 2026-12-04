(() => {
  const openMenus = () => document.querySelectorAll('.board-card-menu[open]');

  document.addEventListener('click', (event) => {
    for (const menu of openMenus()) {
      if (!menu.contains(event.target)) menu.open = false;
    }
  });
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    for (const menu of openMenus()) {
      if (menu.contains(document.activeElement)) menu.querySelector('summary').focus();
      menu.open = false;
    }
  });

  for (const result of document.querySelectorAll('[data-widget-refresh]')) {
    const delay = Number(result.dataset.widgetRefresh) * 1000;
    const status = result.nextElementSibling;

    const refresh = async () => {
      try {
        const response = await fetch(result.dataset.widgetUrl);
        if (response.status === 204) {
          status.textContent = '';
          return;
        }
        if (response.redirected || [401, 403, 404].includes(response.status)) {
          status.textContent = gettext('Автообновление остановлено. Перезагрузите страницу.');
          return;
        }
        if (!response.ok) throw new Error(response.status);
        const html = await response.text();
        const details = result.querySelector('.board-chart-data');
        const wasOpen = details?.open;
        const hadFocus = details?.contains(document.activeElement);
        result.innerHTML = html;
        const updatedDetails = result.querySelector('.board-chart-data');
        if (updatedDetails) {
          updatedDetails.open = Boolean(wasOpen);
          if (hadFocus) updatedDetails.querySelector('summary').focus();
        }
        status.textContent = '';
      } catch {
        status.textContent = gettext('Не удалось обновить данные.');
      }
      setTimeout(refresh, delay);
    };

    setTimeout(refresh, delay);
  }
})();

(() => {
  const form = document.querySelector('[data-widget-form]');
  if (!form) return;

  const preview = document.querySelector('.board-preview');
  const measure = form.elements.measure;
  const otherFields = measure.querySelector('optgroup');
  const palettes = form.querySelectorAll('[data-palette-id]');
  const setFieldVisible = (name, visible) => {
    const row = form.querySelector(`[data-widget-field="${name}"]`);
    row.hidden = !visible && !row.querySelector('.has-error');
    form.elements[name].disabled = row.hidden;
  };
  const updateFields = () => {
    const kind = form.elements.kind.value;
    const grouped = kind !== 'metric' && kind !== 'gauge';
    const count = form.elements.aggregate.value === 'count';
    otherFields.hidden = otherFields.disabled = !count;
    if (!count && measure.selectedOptions[0]?.parentElement === otherFields) {
      measure.value = '';
    }
    setFieldVisible('dimension', grouped);
    setFieldVisible('limit', grouped);
    setFieldVisible('gauge_min', kind === 'gauge');
    setFieldVisible('gauge_max', kind === 'gauge');
    const colorMode = form.elements.color_mode.value;
    const colorOptions = kind !== 'table' && kind !== 'pie';
    setFieldVisible('color_mode', colorOptions);
    setFieldVisible('color_start', colorOptions && ['solid', 'gradient'].includes(colorMode));
    setFieldVisible('color_end', colorOptions && colorMode === 'gradient');
    setFieldVisible('palette', kind === 'pie' || (colorOptions && colorMode === 'palette'));
    for (const swatches of palettes) {
      swatches.hidden = swatches.dataset.paletteId !== form.elements.palette.value;
    }
  };

  form.addEventListener('change', updateFields);
  form.addEventListener('input', () => {
    if (preview) preview.hidden = true;
  });
  updateFields();

  const { createEditor, normalize, prune } = window.JournalFilters;
  const filterInput = form.elements.widget_filter;
  const cfg = JSON.parse(document.getElementById('widget-filter-client').textContent);
  cfg.defaultOperator = 'eq';
  cfg.emptyText = gettext('Условия для виджета не заданы.');
  let savedFilter;
  try {
    savedFilter = JSON.parse(filterInput.value);
  } catch {
    savedFilter = null;
  }
  const filter = normalize(savedFilter);
  let editorReady = false;
  const editor = createEditor(form.querySelector('[data-widget-filter-editor]'), cfg, () => {
    if (editorReady && preview) preview.hidden = true;
  });
  editor.render(filter);
  editorReady = true;
  form.addEventListener('submit', () => {
    const tree = prune(filter);
    filterInput.value = tree ? JSON.stringify(tree) : '';
  });
})();
