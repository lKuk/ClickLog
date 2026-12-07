(function () {
  const dialog = document.getElementById('record-create-dialog');
  if (!dialog || typeof dialog.showModal !== 'function') return;

  const opener = document.getElementById('record-create-open');
  const content = dialog.querySelector('[data-record-content]');
  const loading = dialog.querySelector('[data-record-loading]');
  const error = dialog.querySelector('[data-record-error]');
  const retry = dialog.querySelector('[data-record-retry]');
  const layoutButton = dialog.querySelector('[data-layout-action="edit"]');
  const closeButton = dialog.querySelector('[data-record-close]');
  const headers = {'X-Requested-With': 'XMLHttpRequest'};
  const editorSelector = '.record-layout-editor :is(input, select, textarea)';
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
    if (!layout) return;

    const items = new Map(Array.from(layout.children, item => [item.dataset.layoutField, item]));
    const tools = form.querySelector('#record-layout-tools');
    const defaults = Array.from(items, ([id, item]) => [id, item.dataset.span]);
    const spans = ['2', '3', '4', '6'];
    let dragged;
    let dropItem;

    function updateMoveButtons() {
      Array.from(layout.children).forEach(item => {
        item.querySelector('[data-layout-action="previous"]').setAttribute('aria-disabled', !item.previousElementSibling);
        item.querySelector('[data-layout-action="next"]').setAttribute('aria-disabled', !item.nextElementSibling);
      });
    }

    function snapshot() {
      return Array.from(layout.children, item => {
        const {layoutField, span, captionVisible, captionPosition, captionWidth} = item.dataset;
        return [layoutField, span, {
          visible: captionVisible === 'true',
          position: captionPosition,
          width: Number(captionWidth),
        }];
      });
    }

    function applyCaption(item, caption) {
      const visible = caption?.visible !== false;
      const position = ['left', 'right'].includes(caption?.position) ? caption.position : 'top';
      const widthInput = item.querySelector('[data-caption-width]');
      const width = Number.isInteger(caption?.width)
        ? Math.min(Number(widthInput.max), Math.max(Number(widthInput.min), caption.width))
        : Number(widthInput.defaultValue);
      item.dataset.captionVisible = visible;
      item.dataset.captionPosition = position;
      item.dataset.captionWidth = width;
      item.style.setProperty('--record-caption-width', width + 'px');
      item.querySelector('[data-caption-visible]').checked = visible;
      const positionInput = item.querySelector('[data-caption-position]');
      positionInput.value = position;
      positionInput.disabled = !visible;
      widthInput.parentElement.hidden = !visible || position === 'top';
      widthInput.disabled = widthInput.parentElement.hidden;
      widthInput.value = width;
    }

    function restore(order) {
      const placed = new Set();
      order.concat(defaults).forEach(entry => {
        if (!Array.isArray(entry)) return;
        const [id, span, caption] = entry;
        const item = items.get(id);
        if (!item || placed.has(id) || !spans.includes(span)) return;
        placed.add(id);
        item.dataset.span = span;
        item.querySelector('[data-layout-width]').value = span;
        applyCaption(item, caption);
        layout.append(item);
      });
      updateMoveButtons();
    }

    let stored;
    try {
      stored = JSON.parse(localStorage.getItem(dialog.dataset.layoutKey));
    } catch (_) {
      // Хранилище может быть отключено настройками браузера.
    }
    restore(Array.isArray(stored) ? stored : defaults);
    let saved = snapshot();

    function toggleEditor(editing) {
      tools.hidden = !editing;
      layoutButton.setAttribute('aria-expanded', editing);
      layout.classList.toggle('is-editing', editing);
      items.forEach(item => {
        item.querySelector('.record-layout-controls').hidden = !editing;
        item.querySelector('.record-layout-editor').inert = editing;
      });
      form.querySelector('.record-dialog-actions').hidden = editing;
      (editing ? tools.querySelector('button') : layoutButton).focus();
    }

    function cancelLayout() {
      restore(saved);
      toggleEditor(false);
    }

    layoutButton.onclick = () => {
      if (tools.hidden) toggleEditor(true);
      else cancelLayout();
    };

    form.addEventListener('click', event => {
      const button = event.target.closest('[data-layout-action]');
      if (!button) return;
      const action = button.dataset.layoutAction;
      switch (action) {
        case 'apply':
          saved = snapshot();
          try { localStorage.setItem(dialog.dataset.layoutKey, JSON.stringify(saved)); } catch (_) {}
          toggleEditor(false);
          break;
        case 'cancel':
          cancelLayout();
          break;
        case 'reset':
          restore(defaults);
          break;
        case 'previous':
        case 'next': {
          const item = button.closest('[data-layout-field]');
          const previous = action === 'previous';
          const sibling = previous ? item.previousElementSibling : item.nextElementSibling;
          if (!sibling) break;
          if (previous) sibling.before(item);
          else sibling.after(item);
          updateMoveButtons();
          button.focus();
          break;
        }
      }
    });

    layout.addEventListener('change', event => {
      const control = event.target;
      const item = control.closest('[data-layout-field]');
      if (control.matches('[data-layout-width]')) {
        item.dataset.span = control.value;
      } else if (control.closest('.record-layout-caption-options')) {
        const width = item.querySelector('[data-caption-width]').valueAsNumber;
        applyCaption(item, {
          visible: item.querySelector('[data-caption-visible]').checked,
          position: item.querySelector('[data-caption-position]').value,
          width: Number.isFinite(width) ? Math.round(width) : Number(item.dataset.captionWidth),
        });
      }
    });

    function clearDrop() {
      if (dropItem) delete dropItem.dataset.drop;
      dropItem = null;
    }

    function finishDrag() {
      dragged?.classList.remove('is-dragging');
      dragged = null;
      clearDrop();
    }

    layout.addEventListener('dragstart', event => {
      const handle = event.target.closest('.record-layout-handle');
      if (!handle) return;
      dragged = handle.closest('[data-layout-field]');
      dragged.classList.add('is-dragging');
      event.dataTransfer.effectAllowed = 'move';
      event.dataTransfer.setData('text/plain', dragged.dataset.layoutField);
    });
    layout.addEventListener('dragover', event => {
      if (!dragged) return;
      clearDrop();
      const item = event.target.closest('[data-layout-field]');
      if (!item || item === dragged) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = 'move';
      const rect = item.getBoundingClientRect();
      const sideBySide = item.dataset.span !== '6' && rect.width < layout.clientWidth - 1;
      const before = sideBySide ? event.clientX < rect.left + rect.width / 2 : event.clientY < rect.top + rect.height / 2;
      dropItem = item;
      item.dataset.drop = sideBySide ? (before ? 'left' : 'right') : (before ? 'top' : 'bottom');
    });
    layout.addEventListener('dragleave', event => {
      if (dropItem && !dropItem.contains(event.relatedTarget)) clearDrop();
    });
    layout.addEventListener('drop', event => {
      if (!dragged || !dropItem) return;
      event.preventDefault();
      if (['left', 'top'].includes(dropItem.dataset.drop)) dropItem.before(dragged);
      else dropItem.after(dragged);
      finishDrag();
      updateMoveButtons();
    });
    layout.addEventListener('dragend', finishDrag);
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
    const cancelLayout = content.querySelector('#record-layout-tools:not([hidden]) [data-layout-action="cancel"]');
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
