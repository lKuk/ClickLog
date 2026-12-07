(function () {
  const dialog = document.getElementById('record-create-dialog');
  if (!dialog || typeof dialog.showModal !== 'function') return;

  const opener = document.getElementById('record-create-open');
  const content = dialog.querySelector('[data-record-content]');
  const loading = dialog.querySelector('[data-record-loading]');
  const error = dialog.querySelector('[data-record-error]');
  const retry = dialog.querySelector('[data-record-retry]');
  const layoutButton = dialog.querySelector('[data-layout-action="edit"]');
  const layoutActions = dialog.querySelector('[data-layout-header-actions]');
  const gridControl = dialog.querySelector('[data-layout-grid-control]');
  const sizeInput = gridControl.querySelector('[data-grid-size]');
  const closeButton = dialog.querySelector('[data-record-close]');
  const headers = {'X-Requested-With': 'XMLHttpRequest'};
  const editorSelector = '[data-layout-field]:not([hidden]) .record-layout-editor :is(input, select, textarea)';
  let loadingRequest;
  let saving = false;
  let journalChanged = false;

  function setupResize() {
    const form = dialog.querySelector('[data-record-size-form]');
    const grip = form.querySelector('[data-record-size-grip]');
    const sizeError = form.querySelector('[data-record-size-error]');
    const arrows = {ArrowLeft: [-24, 0], ArrowRight: [24, 0], ArrowUp: [0, -24], ArrowDown: [0, 24]};
    let size;
    let drag;
    let keyboardChanged = false;
    let latestSave = 0;
    let saveQueue = Promise.resolve();

    function applySize(next) {
      size = next;
      for (const axis of ['width', 'height']) {
        const property = '--record-dialog-' + axis;
        if (size) dialog.style.setProperty(property, size[axis] + 'px');
        else dialog.style.removeProperty(property);
      }
    }

    if (dialog.dataset.width && dialog.dataset.height) {
      applySize({width: Number(dialog.dataset.width), height: Number(dialog.dataset.height)});
    }

    function measureSize() {
      const {width, height} = dialog.getBoundingClientRect();
      return {width: Math.round(width), height: Math.round(height)};
    }

    function resize(initial, previous, dx, dy) {
      const viewport = document.documentElement;
      const width = dx ? Math.min(viewport.clientWidth - 24, Math.max(320, Math.round(initial.width + dx))) : initial.width;
      const height = dy ? Math.min(viewport.clientHeight - 24, Math.max(220, Math.round(initial.height + dy))) : initial.height;
      if (width === initial.width && height === initial.height) {
        applySize(previous);
        return false;
      }
      applySize({
        width: width === initial.width ? (previous?.width ?? width) : width,
        height: height === initial.height ? (previous?.height ?? height) : height,
      });
      return true;
    }

    function saveSize() {
      const version = ++latestSave;
      const body = new URLSearchParams(new FormData(form));
      body.set('width', size.width);
      body.set('height', size.height);
      sizeError.hidden = true;
      saveQueue = saveQueue.then(async () => {
        if (version !== latestSave) return;
        try {
          const response = await fetch(form.action, {method: 'POST', body, keepalive: true});
          if (response.status !== 204) throw new Error();
        } catch (_) {
          if (version === latestSave) sizeError.hidden = false;
        }
      });
    }

    grip.addEventListener('pointerdown', event => {
      if (!event.isPrimary || event.button !== 0 || drag) return;
      event.preventDefault();
      grip.setPointerCapture(event.pointerId);
      drag = {
        pointerId: event.pointerId, x: event.clientX, y: event.clientY,
        initial: measureSize(), previous: size, changed: false,
      };
    });

    grip.addEventListener('pointermove', event => {
      if (event.pointerId !== drag?.pointerId) return;
      // Окно центрировано, поэтому правый и нижний края проходят половину изменения размера.
      drag.changed = resize(drag.initial, drag.previous, 2 * (event.clientX - drag.x), 2 * (event.clientY - drag.y));
    });

    grip.addEventListener('pointerup', event => {
      if (event.pointerId !== drag?.pointerId) return;
      if (drag.changed) saveSize();
      drag = null;
    });

    grip.addEventListener('lostpointercapture', event => {
      if (event.pointerId !== drag?.pointerId) return;
      applySize(drag.previous);
      drag = null;
    });

    function saveKeyboardSize() {
      if (!keyboardChanged) return;
      keyboardChanged = false;
      saveSize();
    }

    grip.addEventListener('keydown', event => {
      if (!Object.hasOwn(arrows, event.key) || drag) return;
      event.preventDefault();
      keyboardChanged = resize(measureSize(), size, ...arrows[event.key]) || keyboardChanged;
    });
    grip.addEventListener('keyup', event => {
      if (Object.hasOwn(arrows, event.key)) saveKeyboardSize();
    });
    grip.addEventListener('blur', saveKeyboardSize);
  }

  function setupLayout(form) {
    const layout = form?.querySelector('[data-record-layout]');
    layoutButton.hidden = !layout;
    layoutButton.onclick = null;
    layoutButton.setAttribute('aria-expanded', 'false');
    layoutActions.hidden = gridControl.hidden = true;
    layoutActions.onclick = sizeInput.onchange = null;
    if (!layout) return;

    const items = new Map(Array.from(layout.children, item => [item.dataset.layoutField, item]));
    const tools = form.querySelector('#record-layout-tools');
    const settings = tools.querySelector('fieldset');
    const positionInput = tools.querySelector('[data-grid-position]');
    const spanInput = tools.querySelector('[data-grid-span]');
    const visibilityButton = tools.querySelector('[data-field-visible]');
    const captionPosition = tools.querySelector('[data-caption-position]');
    const captionAlign = tools.querySelector('[data-caption-align]');
    const captionAlignOption = tools.querySelector('[data-caption-align-option]');
    const captionWidth = tools.querySelector('[data-caption-width]');
    const captionWidthOption = tools.querySelector('[data-caption-width-option]');
    const gridError = tools.querySelector('[data-grid-error]');
    const maxRows = Math.max(1000, items.size);
    const maxColumns = 1000;
    const maxCells = Math.max(12000, items.size * 6);
    let selectedField = items.keys().next().value;
    let draggedField;
    let resizeDrag;

    function parsePair(input) {
      const match = input.value.match(/^\s*(\d+)\s*[-–—]\s*(\d+)\s*$/);
      return match?.slice(1).map(Number);
    }

    function normalizeCaption(caption) {
      return {
        visible: caption?.visible !== false,
        position: ['left', 'right'].includes(caption?.position) ? caption.position : 'top',
        align: caption?.align === 'right' ? 'right' : 'left',
        width: Number.isInteger(caption?.width)
          ? Math.min(Number(captionWidth.max), Math.max(Number(captionWidth.min), caption.width))
          : Number(captionWidth.defaultValue),
      };
    }

    function packFields(entries, columns) {
      let row = 1;
      let column = 1;
      const fields = {};
      for (const [id, columnSpan, caption] of entries) {
        if (column + columnSpan - 1 > columns) {
          row++;
          column = 1;
        }
        fields[id] = {row, column, rowSpan: 1, columnSpan, caption: normalizeCaption(caption)};
        column += columnSpan;
      }
      return {rows: row, columns, fields};
    }

    function inspectGrid({rows, columns, fields}) {
      const positiveInteger = value => Number.isInteger(value) && value >= 1;
      if (!positiveInteger(rows) || !positiveInteger(columns)) return {error: 'bounds'};
      if (rows > maxRows || columns > maxColumns || rows * columns > maxCells) return {error: 'size'};
      const cells = new Set();
      for (const {row, column, rowSpan, columnSpan} of Object.values(fields)) {
        if (![row, column, rowSpan, columnSpan].every(positiveInteger)
            || row + rowSpan - 1 > rows || column + columnSpan - 1 > columns) {
          return {error: 'bounds'};
        }
        for (let r = row; r < row + rowSpan; r++) {
          for (let c = column; c < column + columnSpan; c++) {
            const cell = (r - 1) * columns + c - 1;
            if (cells.has(cell)) return {error: 'overlap'};
            cells.add(cell);
          }
        }
      }
      return {cells};
    }

    const defaultColumns = Math.min(2, items.size);
    const isMultiline = item => item.hasAttribute('data-layout-multiline');
    const defaults = packFields(Array.from(items, ([id, item]) => [id, isMultiline(item) ? defaultColumns : 1]), defaultColumns);

    function restoreGrid(stored) {
      if (Array.isArray(stored)) {
        const entries = new Map();
        for (const entry of stored) {
          if (!Array.isArray(entry)) continue;
          const [id, span, caption] = entry;
          if (items.has(id) && !entries.has(id) && ['2', '3', '4', '6'].includes(span)) {
            entries.set(id, [id, Number(span), caption]);
          }
        }
        for (const [id, item] of items) {
          if (!entries.has(id)) entries.set(id, [id, isMultiline(item) ? 6 : 3]);
        }
        const ordered = Array.from(entries.values());
        const unit = [6, 3, 2, 1].find(divisor => ordered.every(([, span]) => span % divisor === 0));
        return packFields(ordered.map(([id, span, caption]) => [id, span / unit, caption]), 6 / unit);
      }
      if (!stored?.fields || typeof stored.fields !== 'object') return defaults;

      const {rows, columns} = stored;
      const fields = {};
      for (const [id, position] of Object.entries(stored.fields)) {
        if (items.has(id) && position) {
          fields[id] = {...position, caption: normalizeCaption(position.caption)};
        }
      }
      const restored = {rows, columns, fields};
      const {cells} = inspectGrid(restored);
      if (!cells) return defaults;
      let cell = 0;
      for (const id of items.keys()) {
        if (fields[id]) continue;
        while (cells.has(cell)) cell++;
        const row = Math.floor(cell / columns) + 1;
        fields[id] = {
          row, column: cell % columns + 1, rowSpan: 1, columnSpan: 1, caption: normalizeCaption(),
        };
        restored.rows = Math.max(restored.rows, row);
        cell++;
      }
      return inspectGrid(restored).cells ? restored : defaults;
    }

    let stored;
    try {
      stored = JSON.parse(localStorage.getItem(dialog.dataset.layoutKey));
    } catch (_) {
      // Хранилище может быть отключено настройками браузера.
    }
    let grid = restoreGrid(stored);
    let saved = grid;

    function setPlacement(element, {row, column, rowSpan = 1, columnSpan = 1}) {
      element.style.gridRow = row + ' / span ' + rowSpan;
      element.style.gridColumn = column + ' / span ' + columnSpan;
    }

    function renderField(item, {visible, caption}, editing) {
      const editor = item.querySelector('.record-layout-editor');
      const hidden = visible === false;
      const revealError = hidden && !editing && editor.querySelector('.has-error');
      item.hidden = hidden && !editing && !revealError;
      item.querySelector('[data-layout-select]').hidden = !editing;
      item.querySelector('[data-layout-hidden-status]').hidden = !editing || !hidden;
      editor.hidden = editing && hidden;
      editor.inert = editing;
      item.dataset.captionVisible = revealError ? true : caption.visible;
      item.dataset.captionPosition = caption.position;
      item.style.setProperty('--record-caption-align', caption.align);
      item.style.setProperty('--record-caption-width', caption.width + 'px');
    }

    function renderGrid(cells = inspectGrid(grid).cells) {
      const {rows, columns, fields} = grid;
      const editing = !tools.hidden;
      layout.style.setProperty('--record-grid-rows', rows);
      layout.style.setProperty('--record-grid-columns', columns);
      layout.querySelectorAll('[data-grid-cell]').forEach(cell => cell.remove());

      const orderedIds = Object.keys(fields).sort((a, b) => fields[a].row - fields[b].row || fields[a].column - fields[b].column);
      let hiddenCount = 0;
      orderedIds.forEach((id, index) => {
        const item = items.get(id);
        setPlacement(item, fields[id]);
        renderField(item, fields[id], editing);
        if (item.hidden) hiddenCount++;
        if (layout.children[index] !== item) layout.insertBefore(item, layout.children[index] || null);
      });
      layout.hidden = hiddenCount === items.size;
      // Скрытые поля отправляют свои значения, но их ошибки проверяет сервер.
      form.noValidate = hiddenCount > 0;
      if (!editing) return;

      const empty = document.createDocumentFragment();
      for (let cell = 0; cell < rows * columns; cell++) {
        if (cells.has(cell)) continue;
        const row = Math.floor(cell / columns) + 1;
        const column = cell % columns + 1;
        const button = document.createElement('button');
        button.type = 'button';
        button.tabIndex = -1;
        button.className = 'record-layout-cell';
        button.dataset.gridCell = cell;
        button.textContent = row + '-' + column;
        setPlacement(button, {row, column});
        empty.append(button);
      }
      layout.append(empty);
    }

    function syncAppearance({visible, caption}) {
      visibilityButton.setAttribute('aria-pressed', visible !== false);
      captionPosition.value = caption.visible ? caption.position : 'none';
      captionPosition.disabled = visible === false;
      captionAlign.value = caption.align;
      captionAlignOption.hidden = captionPosition.disabled || !caption.visible;
      captionAlign.disabled = captionAlignOption.hidden;
      captionWidth.value = caption.width;
      captionWidthOption.hidden = captionAlignOption.hidden || caption.position === 'top';
      captionWidth.disabled = captionWidthOption.hidden;
    }

    function syncFieldSettings() {
      const position = grid.fields[selectedField];
      syncPlacement(position);
      syncAppearance(position);
      for (const [id, item] of items) {
        item.querySelector('[data-layout-select]').setAttribute('aria-pressed', id === selectedField);
      }
    }

    function syncPlacement({row, column, rowSpan, columnSpan}) {
      positionInput.value = row + '-' + column;
      spanInput.value = rowSpan + '-' + columnSpan;
    }

    function showGridError(reason) {
      gridError.hidden = !reason;
      gridError.textContent = reason ? gridError.dataset[reason] : '';
    }

    function syncGridSettings() {
      sizeInput.value = grid.rows + '-' + grid.columns;
      syncFieldSettings();
      showGridError();
    }

    function updateGrid() {
      const size = parsePair(sizeInput);
      const coordinates = parsePair(positionInput);
      const span = parsePair(spanInput);
      if (!size || !coordinates || !span) {
        showGridError('format');
        return false;
      }

      const id = selectedField;
      const [rows, columns] = size;
      const [row, column] = coordinates;
      const [rowSpan, columnSpan] = span;
      const position = {...grid.fields[id], row, column, rowSpan, columnSpan};
      const next = {
        rows,
        columns,
        fields: {...grid.fields, [id]: position},
      };
      const {cells, error} = inspectGrid(next);
      showGridError(error);
      if (error) return false;
      applyGrid(next, position, cells);
      return true;
    }

    function applyGrid(next, position, cells) {
      grid = next;
      sizeInput.value = grid.rows + '-' + grid.columns;
      syncPlacement(position);
      renderGrid(cells);
    }

    function toggleEditor(editing) {
      finishBorderResize(false);
      tools.hidden = !editing;
      settings.disabled = !editing;
      layoutActions.hidden = gridControl.hidden = !editing;
      layoutButton.setAttribute('aria-expanded', editing);
      layout.classList.toggle('is-editing', editing);
      form.querySelector('.record-dialog-actions').hidden = editing;
      if (editing) syncGridSettings();
      renderGrid();
      (editing ? items.get(selectedField).querySelector('[data-layout-select]') : layoutButton).focus({preventScroll: true});
    }

    function cancelLayout() {
      grid = saved;
      toggleEditor(false);
    }

    function chooseField(id) {
      selectedField = id;
      syncFieldSettings();
      showGridError();
    }

    function moveToCell(cell) {
      const index = Number(cell.dataset.gridCell);
      const row = Math.floor(index / grid.columns) + 1;
      const column = index % grid.columns + 1;
      positionInput.value = row + '-' + column;
      updateGrid();
      items.get(selectedField).querySelector('[data-layout-select]').focus({preventScroll: true});
    }

    function trackEdges(template, gap) {
      let start = 0;
      return template.split(/\s+/).map(track => {
        const end = start + Number.parseFloat(track);
        const edges = {start, end};
        start = end + Number.parseFloat(gap);
        return edges;
      });
    }

    function resizeAxis(tracks, start, span, delta, movingStart) {
      const end = start + span - 1;
      const edge = movingStart ? 'start' : 'end';
      const origin = movingStart ? start : end;
      const target = tracks[origin - 1][edge] + delta;
      const max = movingStart ? end : tracks.length;
      let snapped = movingStart ? 1 : start;
      while (snapped < max && target >= (tracks[snapped - 1][edge] + tracks[snapped][edge]) / 2) {
        snapped++;
      }
      return movingStart ? [snapped, end - snapped + 1] : [start, snapped - start + 1];
    }

    function previewBorderResize(event) {
      const drag = resizeDrag;
      if (!drag || drag.pointerId !== event.pointerId) return;
      const rect = layout.getBoundingClientRect();
      const position = {...drag.origin};
      if (/[we]/.test(drag.edge)) {
        [position.column, position.columnSpan] = resizeAxis(
          drag.columns, position.column, position.columnSpan, event.clientX - rect.left - drag.x, drag.edge.includes('w'),
        );
      }
      if (/[ns]/.test(drag.edge)) {
        [position.row, position.rowSpan] = resizeAxis(
          drag.rows, position.row, position.rowSpan, event.clientY - rect.top - drag.y, drag.edge.includes('n'),
        );
      }
      const previous = drag.candidate?.position;
      if (previous && ['row', 'column', 'rowSpan', 'columnSpan'].every(key => position[key] === previous[key])) return;

      const next = {...grid, fields: {...grid.fields, [drag.id]: position}};
      const {cells, error} = inspectGrid(next);
      drag.candidate = {next, position, cells, error};
      setPlacement(drag.preview, position);
      drag.preview.classList.toggle('is-invalid', Boolean(error));
      syncPlacement(position);
    }

    function finishBorderResize(commit) {
      if (!resizeDrag) return;
      const {handle, pointerId, preview, candidate} = resizeDrag;
      resizeDrag = null;
      if (handle.hasPointerCapture(pointerId)) handle.releasePointerCapture(pointerId);
      preview.remove();
      if (commit && candidate?.cells) {
        applyGrid(candidate.next, candidate.position, candidate.cells);
      } else {
        syncPlacement(grid.fields[selectedField]);
        if (commit && candidate?.error) showGridError(candidate.error);
      }
    }

    layoutButton.onclick = () => {
      if (tools.hidden) toggleEditor(true);
      else cancelLayout();
    };

    layoutActions.onclick = event => {
      const action = event.target.closest('[data-layout-action]')?.dataset.layoutAction;
      if (action) finishBorderResize(false);
      switch (action) {
        case 'apply':
          if (!updateGrid()) break;
          saved = grid;
          try { localStorage.setItem(dialog.dataset.layoutKey, JSON.stringify(saved)); } catch (_) {}
          toggleEditor(false);
          break;
        case 'cancel':
          cancelLayout();
          break;
        case 'reset':
          grid = defaults;
          syncGridSettings();
          renderGrid();
          break;
      }
    };

    sizeInput.onchange = updateGrid;

    function updateAppearance(updated) {
      grid = {...grid, fields: {...grid.fields, [selectedField]: updated}};
      renderField(items.get(selectedField), updated, true);
      syncAppearance(updated);
    }

    visibilityButton.addEventListener('click', () => {
      const position = grid.fields[selectedField];
      updateAppearance({...position, visible: position.visible === false});
    });

    tools.addEventListener('change', event => {
      const control = event.target;
      if (control === positionInput || control === spanInput) {
        updateGrid();
      } else if (control === captionPosition || control === captionAlign || control === captionWidth) {
        const position = grid.fields[selectedField];
        const visible = captionPosition.value !== 'none';
        const caption = normalizeCaption({
          visible,
          position: visible ? captionPosition.value : position.caption.position,
          align: captionAlign.value,
          width: Number.isFinite(captionWidth.valueAsNumber) ? Math.round(captionWidth.valueAsNumber) : position.caption.width,
        });
        updateAppearance({...position, caption});
      }
    });

    layout.addEventListener('click', event => {
      if (tools.hidden || event.target.closest('[data-layout-resize-edge]')) return;
      const field = event.target.closest('[data-layout-field]');
      const cell = event.target.closest('[data-grid-cell]');
      if (field) chooseField(field.dataset.layoutField);
      if (cell) moveToCell(cell);
    });

    layout.addEventListener('pointerdown', event => {
      const handle = event.target.closest('[data-layout-resize-edge]');
      if (!handle || tools.hidden || resizeDrag || !event.isPrimary || event.button !== 0) return;
      const style = getComputedStyle(layout);
      const columns = trackEdges(style.gridTemplateColumns, style.columnGap);
      const rows = trackEdges(style.gridTemplateRows, style.rowGap);
      if (columns.length !== grid.columns || rows.length !== grid.rows) return;

      event.preventDefault();
      const id = handle.closest('[data-layout-field]').dataset.layoutField;
      chooseField(id);
      const rect = layout.getBoundingClientRect();
      const preview = document.createElement('div');
      preview.className = 'record-layout-resize-preview';
      preview.setAttribute('aria-hidden', 'true');
      layout.append(preview);
      resizeDrag = {
        id, handle, preview, columns, rows, origin: grid.fields[id],
        pointerId: event.pointerId, edge: handle.dataset.layoutResizeEdge,
        x: event.clientX - rect.left, y: event.clientY - rect.top,
      };
      handle.setPointerCapture(event.pointerId);
      previewBorderResize(event);
    });
    layout.addEventListener('pointermove', previewBorderResize);
    layout.addEventListener('pointerup', event => {
      if (event.pointerId !== resizeDrag?.pointerId) return;
      previewBorderResize(event);
      finishBorderResize(true);
    });
    for (const type of ['pointercancel', 'lostpointercapture']) {
      layout.addEventListener(type, event => {
        if (event.pointerId === resizeDrag?.pointerId) finishBorderResize(false);
      });
    }

    layout.addEventListener('dragstart', event => {
      const button = event.target.closest('[data-layout-select]');
      if (!button) return;
      draggedField = button.dataset.layoutSelect;
      chooseField(draggedField);
      event.dataTransfer.effectAllowed = 'move';
      event.dataTransfer.setData('text/plain', draggedField);
    });
    layout.addEventListener('dragover', event => {
      if (!draggedField || !event.target.closest('[data-grid-cell]')) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = 'move';
    });
    layout.addEventListener('drop', event => {
      const cell = event.target.closest('[data-grid-cell]');
      if (!draggedField || !cell) return;
      event.preventDefault();
      moveToCell(cell);
      draggedField = null;
    });
    layout.addEventListener('dragend', () => { draggedField = null; });

    renderGrid();
  }

  function showForm(result) {
    content.innerHTML = result.html;
    setupLayout(content.querySelector('[data-record-form]'));
    dialog.querySelector('.record-dialog-body').scrollTop = 0;
    const target = content.querySelector('.record-form-error, [aria-invalid="true"]');
    (target || content.querySelector(editorSelector) || closeButton).focus();
  }

  async function loadForm() {
    loadingRequest?.abort();
    const request = new AbortController();
    loadingRequest = request;
    error.hidden = retry.hidden = true;
    loading.hidden = false;
    setupLayout();
    content.replaceChildren();
    try {
      const response = await fetch(opener.href, {headers, signal: request.signal});
      if (!response.ok || response.redirected) throw new Error();
      const result = await response.json();
      if (!request.signal.aborted && dialog.open) showForm(result);
    } catch (_) {
      if (!request.signal.aborted && dialog.open) {
        error.textContent = dialog.dataset.loadError;
        error.hidden = retry.hidden = false;
        retry.focus();
      }
    } finally {
      if (loadingRequest === request) {
        loadingRequest = null;
        loading.hidden = true;
      }
    }
  }

  setupResize();
  opener.setAttribute('aria-haspopup', 'dialog');
  opener.addEventListener('click', event => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    dialog.showModal();
    loadForm();
  });
  retry.addEventListener('click', loadForm);
  dialog.addEventListener('click', event => {
    if (!saving && event.target.closest('[data-record-close]')) dialog.close();
  });
  dialog.addEventListener('cancel', event => {
    const cancelLayout = layoutActions.hidden ? null : layoutActions.querySelector('[data-layout-action="cancel"]');
    if (saving || cancelLayout) event.preventDefault();
    cancelLayout?.click();
  });
  dialog.addEventListener('close', () => {
    if (dialog.open) return;
    loadingRequest?.abort();
    setupLayout();
    content.replaceChildren();
    if (journalChanged) window.location.reload();
  });

  content.addEventListener('submit', async event => {
    const form = event.target;
    if (!form.matches('[data-record-form]')) return;
    event.preventDefault();
    if (saving || form.querySelector('.is-editing')) return;
    if (form.noValidate && Array.from(form.querySelectorAll(editorSelector)).some(input => !input.reportValidity())) return;

    const body = new FormData(form, event.submitter);
    saving = true;
    content.inert = closeButton.disabled = layoutButton.disabled = true;
    dialog.setAttribute('aria-busy', 'true');
    error.hidden = true;
    try {
      const response = await fetch(form.action, {method: 'POST', headers, body});
      if (response.redirected || (!response.ok && response.status !== 422)) throw new Error();
      const result = await response.json();
      if (result.redirect) {
        window.location.assign(result.redirect);
        return;
      }
      journalChanged ||= result.added;
      content.inert = false;
      showForm(result);
    } catch (_) {
      error.textContent = dialog.dataset.saveError;
      error.hidden = false;
      error.scrollIntoView({block: 'nearest'});
    } finally {
      saving = false;
      content.inert = closeButton.disabled = layoutButton.disabled = false;
      dialog.removeAttribute('aria-busy');
    }
  });
}());
