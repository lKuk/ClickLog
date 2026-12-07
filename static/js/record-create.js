(function () {
  const dialog = document.getElementById('record-create-dialog');
  if (!dialog || typeof dialog.showModal !== 'function') return;

  const mode = dialog.querySelector('#record-create-mode');
  const metadata = dialog.querySelector('[data-record-metadata]');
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
  const dateInputSelector = 'input:is([type="date"], [type="datetime-local"])';
  let opener;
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
    let selectionAnchor = items.keys().next().value;
    let selectedFields = new Set([selectionAnchor]);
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

    const positiveInteger = value => Number.isInteger(value) && value >= 1;

    function fieldFits({row, column, rowSpan, columnSpan}, {rows, columns}) {
      return [row, column, rowSpan, columnSpan].every(positiveInteger)
        && row + rowSpan - 1 <= rows && column + columnSpan - 1 <= columns;
    }

    function* fieldCells({row, column, rowSpan, columnSpan}, columns) {
      for (let r = row; r < row + rowSpan; r++) {
        for (let c = column; c < column + columnSpan; c++) {
          yield (r - 1) * columns + c - 1;
        }
      }
    }

    function inspectGrid({rows, columns, fields}) {
      if (!positiveInteger(rows) || !positiveInteger(columns)) return {error: 'bounds'};
      if (rows > maxRows || columns > maxColumns || rows * columns > maxCells) return {error: 'size'};
      const cells = new Set();
      for (const position of Object.values(fields)) {
        if (!fieldFits(position, {rows, columns})) return {error: 'bounds'};
        for (const cell of fieldCells(position, columns)) {
          if (cells.has(cell)) return {error: 'overlap'};
          cells.add(cell);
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

    function orderedFieldIds() {
      const {fields} = grid;
      return Object.keys(fields).sort((a, b) => fields[a].row - fields[b].row || fields[a].column - fields[b].column);
    }

    function renderGrid(cells = inspectGrid(grid).cells) {
      const {rows, columns, fields} = grid;
      const editing = !tools.hidden;
      layout.style.setProperty('--record-grid-rows', rows);
      layout.style.setProperty('--record-grid-columns', columns);
      layout.querySelectorAll('[data-grid-cell]').forEach(cell => cell.remove());

      let hiddenCount = 0;
      orderedFieldIds().forEach((id, index) => {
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

    function commonValue(values) {
      return values.every(value => value === values[0]) ? values[0] : undefined;
    }

    function selectedPositions() {
      return Array.from(selectedFields, id => grid.fields[id]);
    }

    function syncAppearance(positions) {
      const visibility = positions.map(({visible}) => visible !== false);
      visibilityButton.setAttribute('aria-pressed', positions.length ? commonValue(visibility) ?? 'mixed' : false);
      const captions = positions.map(({caption}) => caption);
      const captionPositions = captions.map(caption => caption.visible ? caption.position : 'none');
      captionPosition.value = commonValue(captionPositions) ?? '';
      captionPosition.disabled = !visibility.some(Boolean);
      captionAlign.value = commonValue(captions.map(caption => caption.align)) ?? '';
      captionAlignOption.hidden = !positions.some(({visible, caption}) => visible !== false && caption.visible);
      captionAlign.disabled = captionAlignOption.hidden;
      captionWidth.value = commonValue(captions.map(caption => caption.width)) ?? '';
      captionWidthOption.hidden = !positions.some(({visible, caption}) =>
        visible !== false && caption.visible && caption.position !== 'top');
      captionWidth.disabled = captionWidthOption.hidden;
    }

    function syncFieldSettings() {
      const positions = selectedPositions();
      settings.disabled = positions.length === 0;
      syncPlacement(positions);
      syncAppearance(positions);
      for (const [id, item] of items) {
        item.querySelector('[data-layout-select]').setAttribute('aria-pressed', selectedFields.has(id));
      }
    }

    function selectionOrigin(positions) {
      return [
        Math.min(...positions.map(position => position.row)),
        Math.min(...positions.map(position => position.column)),
      ];
    }

    function spanValue(positions) {
      return commonValue(positions.map(({rowSpan, columnSpan}) => rowSpan + '-' + columnSpan));
    }

    function syncPlacement(positions) {
      positionInput.value = positions.length ? selectionOrigin(positions).join('-') : '';
      const span = spanValue(positions);
      spanInput.value = span ?? '';
      spanInput.placeholder = positions.length > 1 && span === undefined ? tools.dataset.mixed : '2-3';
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
      const positions = selectedPositions();
      const origin = positions.length ? selectionOrigin(positions) : [1, 1];
      const coordinates = positions.length ? parsePair(positionInput) : origin;
      const span = parsePair(spanInput);
      const keepSpans = !positions.length || (spanInput.value === '' && spanValue(positions) === undefined);
      if (!size || !coordinates || (!span && !keepSpans)) {
        showGridError('format');
        return false;
      }

      const [rows, columns] = size;
      const [row, column] = coordinates;
      const [originRow, originColumn] = origin;
      const fields = {...grid.fields};
      for (const id of selectedFields) {
        const position = fields[id];
        fields[id] = {
          ...position,
          row: position.row + (row - originRow),
          column: position.column + (column - originColumn),
          rowSpan: span?.[0] ?? position.rowSpan,
          columnSpan: span?.[1] ?? position.columnSpan,
        };
      }
      const next = {rows, columns, fields};
      const {cells, error} = inspectGrid(next);
      showGridError(error);
      if (error) return false;
      applyGrid(next, cells);
      return true;
    }

    function applyGrid(next, cells) {
      grid = next;
      sizeInput.value = grid.rows + '-' + grid.columns;
      syncPlacement(selectedPositions());
      renderGrid(cells);
    }

    function toggleEditor(editing) {
      finishBorderResize(false);
      draggedField = null;
      tools.hidden = !editing;
      settings.disabled = !editing;
      layoutActions.hidden = gridControl.hidden = !editing;
      layoutButton.setAttribute('aria-expanded', editing);
      layout.classList.toggle('is-editing', editing);
      form.querySelector('.record-dialog-actions').hidden = editing;
      if (editing) syncGridSettings();
      renderGrid();
      if (editing) focusField();
      else layoutButton.focus({preventScroll: true});
    }

    function cancelLayout() {
      grid = saved;
      toggleEditor(false);
    }

    function chooseField(id, {shiftKey, ctrlKey, metaKey} = {}) {
      const toggle = ctrlKey || metaKey;
      if (shiftKey && selectionAnchor !== undefined) {
        const ids = orderedFieldIds();
        const start = ids.indexOf(selectionAnchor);
        const end = ids.indexOf(id);
        const range = ids.slice(Math.min(start, end), Math.max(start, end) + 1);
        selectedFields = new Set(toggle ? [...selectedFields, ...range] : range);
      } else if (toggle) {
        if (selectedFields.has(id)) selectedFields.delete(id);
        else selectedFields.add(id);
        selectionAnchor = selectedFields.has(id) ? id : selectedFields.values().next().value;
      } else {
        selectedFields = new Set([id]);
        selectionAnchor = id;
      }
      syncFieldSettings();
      showGridError();
    }

    function focusField(id = selectionAnchor ?? orderedFieldIds()[0]) {
      items.get(id).querySelector('[data-layout-select]').focus({preventScroll: true});
    }

    function isGroupDrag(event, id) {
      return (event.shiftKey || event.ctrlKey) && selectedFields.size > 1 && selectedFields.has(id);
    }

    function moveToCell(index, sourceId) {
      if (!selectedFields.size) return;
      let row = Math.floor(index / grid.columns) + 1;
      let column = index % grid.columns + 1;
      if (sourceId !== undefined) {
        const [originRow, originColumn] = selectionOrigin(selectedPositions());
        const source = grid.fields[sourceId];
        row += originRow - source.row;
        column += originColumn - source.column;
      }
      if (row < 1 || column < 1) {
        showGridError('bounds');
        return;
      }
      positionInput.value = row + '-' + column;
      updateGrid();
      focusField();
    }

    function dropTarget(event) {
      const cell = event.target.closest('[data-grid-cell]');
      if (cell) return cell;
      const field = event.target.closest('[data-layout-field]');
      if (draggedField.group && selectedFields.has(field?.dataset.layoutField)) return field;
    }

    function dropCellIndex(target, event) {
      if (target.hasAttribute('data-grid-cell')) return Number(target.dataset.gridCell);

      const rect = layout.getBoundingClientRect();
      const style = getComputedStyle(layout);
      const x = event.clientX - rect.left - layout.clientLeft - parseFloat(style.paddingLeft);
      const y = event.clientY - rect.top - layout.clientTop - parseFloat(style.paddingTop);
      const column = trackEdges(style.gridTemplateColumns, style.columnGap).findIndex(({end}) => x <= end);
      const row = trackEdges(style.gridTemplateRows, style.rowGap).findIndex(({end}) => y <= end);
      if (row >= 0 && column >= 0) return row * grid.columns + column;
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

    function resizeAxis(tracks, start, span, delta, movingStart, group) {
      const end = start + span - 1;
      const edge = movingStart ? 'start' : 'end';
      const origin = movingStart ? start : end;
      const target = tracks[origin - 1][edge] + delta;
      const max = group || !movingStart ? tracks.length : end;
      let snapped = group || movingStart ? 1 : start;
      while (snapped < max && target >= (tracks[snapped - 1][edge] + tracks[snapped][edge]) / 2) {
        snapped++;
      }
      if (group && tracks.length > 1) {
        // Край исходной карточки может не сдвинуться, даже если остальные можно изменить.
        const first = tracks[0][edge];
        const last = tracks.at(-1)[edge];
        if (target < first) {
          snapped -= Math.round((first - target) / (tracks[1][edge] - first));
        } else if (target > last) {
          snapped += Math.round((target - last) / (last - tracks.at(-2)[edge]));
        }
      }
      return movingStart ? [snapped, end - snapped + 1] : [start, snapped - start + 1];
    }

    const placementKeys = ['row', 'column', 'rowSpan', 'columnSpan'];

    function resizeGroup(drag, position) {
      const {columns} = grid;
      const fields = {...grid.fields};
      const cells = new Set(drag.cells);
      for (const [id, preview] of drag.previews) {
        const current = grid.fields[id];
        const updated = {...current};
        for (const key of placementKeys) updated[key] += position[key] - drag.origin[key];

        const previousCells = Array.from(fieldCells(current, columns));
        for (const cell of previousCells) cells.delete(cell);
        const updatedCells = fieldFits(updated, grid) && Array.from(fieldCells(updated, columns));
        const fits = updatedCells && updatedCells.every(cell => !cells.has(cell));
        if (fits) fields[id] = updated;
        for (const cell of fits ? updatedCells : previousCells) cells.add(cell);
        setPlacement(preview, fields[id]);
        preview.classList.toggle('is-invalid', !fits);
      }
      syncPlacement(Array.from(drag.previews.keys(), id => fields[id]));
      return {next: {...grid, fields}, cells};
    }

    function previewBorderResize(event) {
      const drag = resizeDrag;
      if (!drag || drag.pointerId !== event.pointerId) return;
      const rect = layout.getBoundingClientRect();
      const position = {...drag.origin};
      const group = drag.previews.size > 1;
      if (/[we]/.test(drag.edge)) {
        [position.column, position.columnSpan] = resizeAxis(
          drag.columns, position.column, position.columnSpan, event.clientX - rect.left - drag.x, drag.edge.includes('w'), group,
        );
      }
      if (/[ns]/.test(drag.edge)) {
        [position.row, position.rowSpan] = resizeAxis(
          drag.rows, position.row, position.rowSpan, event.clientY - rect.top - drag.y, drag.edge.includes('n'), group,
        );
      }
      const previous = drag.candidate?.position;
      if (previous && placementKeys.every(key => position[key] === previous[key])) return;

      if (group) {
        drag.candidate = {...resizeGroup(drag, position), position};
        return;
      }

      const next = {...grid, fields: {...grid.fields, [drag.id]: position}};
      const {cells, error} = inspectGrid(next);
      drag.candidate = {next, position, cells, error};
      const preview = drag.previews.get(drag.id);
      setPlacement(preview, position);
      preview.classList.toggle('is-invalid', Boolean(error));
      syncPlacement([position]);
    }

    function finishBorderResize(commit) {
      if (!resizeDrag) return;
      const {handle, pointerId, previews, candidate} = resizeDrag;
      resizeDrag = null;
      if (handle.hasPointerCapture(pointerId)) handle.releasePointerCapture(pointerId);
      for (const preview of previews.values()) preview.remove();
      if (commit && candidate?.cells) {
        applyGrid(candidate.next, candidate.cells);
      } else {
        syncPlacement(selectedPositions());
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

    function updateAppearance(update) {
      const fields = {...grid.fields};
      for (const id of selectedFields) {
        fields[id] = update(fields[id]);
        renderField(items.get(id), fields[id], true);
      }
      grid = {...grid, fields};
      syncAppearance(selectedPositions());
    }

    visibilityButton.addEventListener('click', () => {
      const visible = visibilityButton.getAttribute('aria-pressed') !== 'true';
      updateAppearance(position => ({...position, visible}));
    });

    tools.addEventListener('change', event => {
      const control = event.target;
      if (control === positionInput || control === spanInput) {
        updateGrid();
      } else if (control === captionPosition && captionPosition.value) {
        const visible = captionPosition.value !== 'none';
        updateAppearance(position => ({
          ...position,
          caption: {...position.caption, visible, position: visible ? captionPosition.value : position.caption.position},
        }));
      } else if (control === captionAlign && captionAlign.value) {
        updateAppearance(position => ({...position, caption: {...position.caption, align: captionAlign.value}}));
      } else if (control === captionWidth) {
        const width = Math.round(captionWidth.valueAsNumber);
        if (Number.isFinite(width)) {
          updateAppearance(position => ({...position, caption: normalizeCaption({...position.caption, width})}));
        } else {
          syncAppearance(selectedPositions());
        }
      }
    });

    layout.addEventListener('click', event => {
      if (tools.hidden || event.target.closest('[data-layout-resize-edge]')) return;
      const field = event.target.closest('[data-layout-field]');
      const cell = event.target.closest('[data-grid-cell]');
      if (field) {
        const id = field.dataset.layoutField;
        chooseField(id, event);
        focusField(id);
      }
      if (cell) moveToCell(Number(cell.dataset.gridCell));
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
      const group = isGroupDrag(event, id);
      if (!group) chooseField(id);
      else showGridError();
      const rect = layout.getBoundingClientRect();
      const previews = new Map();
      const resizingIds = group ? [id, ...orderedFieldIds().filter(other => other !== id && selectedFields.has(other))] : [id];
      for (const fieldId of resizingIds) {
        const preview = document.createElement('div');
        preview.className = 'record-layout-resize-preview';
        preview.setAttribute('aria-hidden', 'true');
        previews.set(fieldId, preview);
        layout.append(preview);
      }
      resizeDrag = {
        id, handle, previews, columns, rows, origin: grid.fields[id],
        cells: group ? inspectGrid(grid).cells : undefined,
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
      if (tools.hidden || resizeDrag || !button) return;
      const id = button.dataset.layoutSelect;
      const group = isGroupDrag(event, id);
      draggedField = {id, group};
      if (!group) chooseField(id);
      else {
        syncPlacement(selectedPositions());
        showGridError();
      }
      event.dataTransfer.effectAllowed = 'move';
      event.dataTransfer.setData('text/plain', id);
    });
    layout.addEventListener('dragover', event => {
      if (!draggedField || !dropTarget(event)) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = 'move';
    });
    layout.addEventListener('drop', event => {
      if (!draggedField) return;
      const target = dropTarget(event);
      const {id, group} = draggedField;
      draggedField = null;
      if (!target) return;
      event.preventDefault();
      const index = dropCellIndex(target, event);
      if (index !== undefined) moveToCell(index, group ? id : undefined);
    });
    layout.addEventListener('dragend', () => { draggedField = null; });

    renderGrid();
  }

  function syncDateInput(input) {
    input.toggleAttribute('data-date-empty', !input.value);
  }

  function showForm(result) {
    content.innerHTML = result.html;
    metadata.replaceChildren(...content.querySelectorAll('[data-record-system]'));
    content.querySelectorAll(dateInputSelector).forEach(syncDateInput);
    setupLayout(content.querySelector('[data-record-form]'));
    dialog.querySelector('.record-dialog-body').scrollTop = 0;
    const target = content.querySelector('.record-form-error, [aria-invalid="true"]');
    const firstEditor = content.querySelector(editorSelector);
    const initialEditor = firstEditor?.hasAttribute('data-date-empty') ? null : firstEditor;
    (target || initialEditor || (closeButton.disabled ? dialog : closeButton)).focus();
  }

  async function loadForm() {
    loadingRequest?.abort();
    const request = new AbortController();
    loadingRequest = request;
    error.hidden = retry.hidden = true;
    loading.hidden = false;
    setupLayout();
    content.replaceChildren();
    metadata.replaceChildren();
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
  document.querySelectorAll('a[data-record-open]').forEach(link => link.setAttribute('aria-haspopup', 'dialog'));
  document.addEventListener('click', event => {
    const link = event.target.closest('a[data-record-open]');
    if (!link || event.defaultPrevented || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    if (dialog.open) return;
    opener = link;
    mode.textContent = link.dataset.recordOpen;
    link.focus({preventScroll: true});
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
    metadata.replaceChildren();
    if (journalChanged) window.location.reload();
  });

  for (const eventName of ['input', 'change']) {
    content.addEventListener(eventName, event => {
      if (event.target.matches(dateInputSelector)) syncDateInput(event.target);
    });
  }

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
