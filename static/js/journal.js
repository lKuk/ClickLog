// Таблица журнала: конструктор фильтров, сортировка, выбор столбцов, контекстное меню, выделение строк.
(function () {
  'use strict';

  var cfg = JSON.parse(document.getElementById('journal-client').textContent);
  var form = document.getElementById('view-form');
  var colmap = {};
  cfg.columns.forEach(function (c) { colmap[c.name] = c; });
  var { createEditor, el, normalize, prune } = window.JournalFilters;
  var model = normalize(cfg.filter);
  var builder = document.getElementById('filter-builder');
  var editor = createEditor(builder, cfg, function (count) {
    document.getElementById('filter-count').textContent = count ? ' · ' + count : '';
    renderChips();
  });
  var { describe, fmtValue, newCond } = editor;

  function render() { editor.render(model); }

  // ------------------------------------------------------------------ применение

  function submit(extra) {
    var f = prune(model);
    form.elements.filter.value = f ? JSON.stringify(f) : '';
    Object.keys(extra || {}).forEach(function (k) { form.elements[k].value = extra[k]; });
    // не засоряем адрес пустыми параметрами
    Array.from(form.elements).forEach(function (i) { if (i.name && !i.value) i.disabled = true; });
    form.submit();
  }

  form.addEventListener('submit', function (e) {
    e.preventDefault();
    submit();
  });

  function addCondition(cond) {
    if (model.logic === 'or' && model.items.length) {
      model = { logic: 'and', not: false, items: [model] };
    }
    model.items.push(cond);
    submit();
  }

  builder.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && e.target.tagName !== 'TEXTAREA') { e.preventDefault(); submit(); }
  });
  document.getElementById('filter-apply').addEventListener('click', function () { submit(); });
  document.getElementById('filter-clear').addEventListener('click', function () {
    model = { logic: 'and', not: false, items: [] };
    submit();
  });

  // Активные условия «фишками» над таблицей
  function renderChips() {
    var box = document.getElementById('filter-chips');
    box.innerHTML = '';
    var applied = normalize(cfg.filter);
    if (!applied.items.length) return;
    if (applied.logic === 'or' || applied.not) {
      box.appendChild(el('span', { class: 'fchip' }, [describe(applied)]));
    } else {
      applied.items.forEach(function (item, i) {
        box.appendChild(el('span', { class: 'fchip' }, [
          describe(item),
          el('button', {
            type: 'button', title: gettext('Убрать условие'), text: '×', onclick: function () {
              model = JSON.parse(JSON.stringify(applied));
              model.items.splice(i, 1);
              submit();
            },
          }),
        ]));
      });
    }
    box.appendChild(el('button', {
      type: 'button', class: 'linklike', text: gettext('очистить все'), onclick: function () {
        model = { logic: 'and', not: false, items: [] }; submit();
      },
    }));
  }

  render();

  // ------------------------------------------------------------------ сортировка

  var sort = cfg.sort.slice();

  function applySort(newSort) {
    submit({ sort: newSort.map(function (s) { return (s[1] ? '-' : '') + s[0]; }).join(',') || '-' });
  }

  function sortClick(name, multi) {
    var idx = sort.findIndex(function (s) { return s[0] === name; });
    if (multi) {
      var ns = sort.slice();
      if (idx < 0) ns.push([name, false]);
      else if (!ns[idx][1]) ns[idx] = [name, true];
      else ns.splice(idx, 1);
      applySort(ns);
    } else if (idx === 0 && sort.length === 1) {
      applySort(sort[0][1] ? [] : [[name, true]]);
    } else {
      applySort([[name, false]]);
    }
  }

  var grid = document.getElementById('data-grid');
  if (grid) {
    grid.querySelectorAll('th.sortable').forEach(function (th) {
      th.addEventListener('click', function (e) {
        if (e.target.closest('.th-menu')) return;
        sortClick(th.dataset.col, e.shiftKey || e.ctrlKey || e.metaKey);
      });
    });
  }

  // ------------------------------------------------------------------ контекстные меню

  var menu = document.getElementById('ctx-menu');

  function openMenu(x, y, items) {
    menu.innerHTML = '';
    items.forEach(function (it) {
      if (it === '-') { menu.appendChild(el('div', { class: 'divider' })); return; }
      if (it.title) { menu.appendChild(el('div', { class: 'ctx-title', text: it.title })); return; }
      menu.appendChild(el('button', { type: 'button', text: it.label, onclick: function () { closeMenu(); it.action(); } }));
    });
    menu.hidden = false;
    var r = menu.getBoundingClientRect();
    menu.style.left = Math.min(x, window.innerWidth - r.width - 8) + 'px';
    menu.style.top = Math.min(y, window.innerHeight - r.height - 8) + 'px';
  }
  function closeMenu() { menu.hidden = true; }
  document.addEventListener('click', function (e) { if (!menu.contains(e.target) && !e.target.closest('.th-menu')) closeMenu(); });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') closeMenu(); });
  window.addEventListener('scroll', closeMenu, true);

  function short(s) { s = String(s); return s.length > 40 ? s.slice(0, 40) + '…' : s; }

  if (grid) {
    // меню столбца
    grid.querySelectorAll('.th-menu').forEach(function (btn) {
      btn.addEventListener('click', function (e) {
        e.stopPropagation();
        var name = btn.closest('th').dataset.col, col = colmap[name];
        var r = btn.getBoundingClientRect();
        openMenu(r.left, r.bottom + 4, [
          { title: col.label },
          { label: gettext('↑ Сортировать по возрастанию'), action: function () { applySort([[name, false]]); } },
          { label: gettext('↓ Сортировать по убыванию'), action: function () { applySort([[name, true]]); } },
          { label: gettext('+ Добавить к сортировке ↑'), action: function () { applySort(sort.filter(function (s) { return s[0] !== name; }).concat([[name, false]])); } },
          { label: gettext('+ Добавить к сортировке ↓'), action: function () { applySort(sort.filter(function (s) { return s[0] !== name; }).concat([[name, true]])); } },
          '-',
          { label: gettext('Фильтр по столбцу…'), action: function () {
            model.items.push(newCond(name)); render();
            document.getElementById('filter-panel').hidden = false; focusLast();
          } },
          { label: gettext('Пустые значения'), action: function () { addCondition({ col: name, op: 'empty' }); } },
          { label: gettext('Непустые значения'), action: function () { addCondition({ col: name, op: 'not_empty' }); } },
          '-',
          { label: gettext('Скрыть столбец'), action: function () {
            submit({ cols: cfg.cols.filter(function (c) { return c !== name; }).join(',') });
          } },
        ]);
      });
    });

    // меню ячейки: фильтр по значению
    grid.querySelector('tbody').addEventListener('contextmenu', function (e) {
      var td = e.target.closest('td[data-col]');
      if (!td || e.target.closest('a') && e.shiftKey) return;
      e.preventDefault();
      var name = td.dataset.col, col = colmap[name], v = td.dataset.v, isNull = td.dataset.null === '1';
      var items = [{ title: col.label + (isNull ? gettext(': пусто') : ': ' + short(fmtValue(col, v))) }];
      if (isNull || v === '') {
        items.push({ label: gettext('Только пустые'), action: function () { addCondition({ col: name, op: 'empty' }); } });
        items.push({ label: gettext('Только непустые'), action: function () { addCondition({ col: name, op: 'not_empty' }); } });
      } else if (col.kind === 'bool') {
        items.push({ label: '= ' + fmtValue(col, v), action: function () { addCondition({ col: name, op: v === '1' ? 'true' : 'false' }); } });
        items.push({ label: '≠ ' + fmtValue(col, v), action: function () { addCondition({ col: name, op: v === '1' ? 'false' : 'true' }); } });
      } else {
        items.push({ label: gettext('= Равно этому значению'), action: function () { addCondition({ col: name, op: 'eq', value: v }); } });
        items.push({ label: gettext('≠ Не равно'), action: function () { addCondition({ col: name, op: 'ne', value: v }); } });
        if (col.kind === 'number' || col.kind === 'temporal') {
          var after = col.kind === 'temporal';
          items.push({ label: (after ? gettext('Не раньше') : gettext('≥ Больше или равно')), action: function () { addCondition({ col: name, op: 'gte', value: v }); } });
          items.push({ label: (after ? gettext('Не позже') : gettext('≤ Меньше или равно')), action: function () { addCondition({ col: name, op: 'lte', value: v }); } });
        }
        if (col.type === 'datetime') {
          items.push({ label: gettext('В тот же день'), action: function () { addCondition({ col: name, op: 'eq', value: v.slice(0, 10) }); } });
        }
        if (col.kind === 'string') {
          items.push({ label: gettext('Содержит «') + short(v) + '»', action: function () { addCondition({ col: name, op: 'contains', value: v }); } });
        }
      }
      items.push('-');
      items.push({ label: gettext('Копировать значение'), action: function () { navigator.clipboard && navigator.clipboard.writeText(td.innerText.trim()); } });
      openMenu(e.clientX, e.clientY, items);
    });

    // двойной щелчок по строке — открыть запись
    grid.querySelector('tbody').addEventListener('dblclick', function (e) {
      var tr = e.target.closest('tr[data-id]');
      if (!tr || e.target.closest('a, input')) return;
      var link = tr.querySelector('a.open');
      if (link) window.location = link.href;
    });
  }

  // ------------------------------------------------------------------ столбцы

  if (grid && cfg.cols.length > 1) {
    var head = grid.tHead;
    var columnDrag = null;
    var suppressSortClick = false;
    head.classList.add('columns-movable');

    function columnDropPosition(e) {
      var element = document.elementFromPoint(e.clientX, e.clientY);
      var th = element && element.closest('th[data-col]');
      if (!th || th === columnDrag.source || !head.contains(th)) return null;
      var bounds = th.getBoundingClientRect();
      return { header: th, after: e.clientX > bounds.left + bounds.width / 2 };
    }

    function clearColumnDropMarker() {
      if (columnDrag.target) columnDrag.target.classList.remove('column-drop-target', 'column-drop-after');
    }

    function clearColumnDrag() {
      columnDrag.source.classList.remove('column-dragging');
      if (columnDrag.preview) columnDrag.preview.remove();
      clearColumnDropMarker();
      columnDrag = null;
    }

    head.addEventListener('pointerdown', function (e) {
      if (!e.isPrimary || e.button !== 0 || columnDrag) return;
      suppressSortClick = false;
      var th = e.target.closest('th[data-col]');
      if (!th || e.target.closest('.th-menu, .column-resize-handle')) return;
      columnDrag = { source: th, x: e.clientX, y: e.clientY, id: e.pointerId, target: null };
      th.setPointerCapture(e.pointerId);
    });
    head.addEventListener('pointermove', function (e) {
      if (!columnDrag || e.pointerId !== columnDrag.id) return;
      if (!suppressSortClick) {
        if (Math.hypot(e.clientX - columnDrag.x, e.clientY - columnDrag.y) < 5) return;
        suppressSortClick = true;
        columnDrag.source.classList.add('column-dragging');
        columnDrag.preview = document.body.appendChild(el('div', {
          class: 'column-drag-preview',
          'aria-hidden': 'true',
          text: columnDrag.source.querySelector('.th-label').textContent,
        }));
      }
      var preview = columnDrag.preview;
      var x = Math.min(e.clientX + 12, document.documentElement.clientWidth - preview.offsetWidth - 4);
      var y = e.clientY + 16;
      if (y + preview.offsetHeight > document.documentElement.clientHeight - 4) {
        y = e.clientY - preview.offsetHeight - 8;
      }
      preview.style.transform = 'translate(' + Math.max(4, x) + 'px, ' + Math.max(4, y) + 'px)';
      var position = columnDropPosition(e);
      var target = position && position.header;
      if (target !== columnDrag.target) clearColumnDropMarker();
      columnDrag.target = target;
      if (target) {
        target.classList.add('column-drop-target');
        target.classList.toggle('column-drop-after', position.after);
      }
    });
    head.addEventListener('pointerup', function (e) {
      if (!columnDrag || e.pointerId !== columnDrag.id) return;
      var source = columnDrag.source.dataset.col;
      var position = suppressSortClick && columnDropPosition(e);
      clearColumnDrag();
      if (!position) return;
      var cols = cfg.cols.slice();
      var from = cols.indexOf(source);
      cols.splice(from, 1);
      var to = cols.indexOf(position.header.dataset.col) + (position.after ? 1 : 0);
      if (from === to) return;
      cols.splice(to, 0, source);
      var url = new URL(window.location.href);
      url.searchParams.set('cols', cols.join(','));
      window.location.assign(url.href);
    });
    head.addEventListener('lostpointercapture', function (e) {
      if (columnDrag && e.pointerId === columnDrag.id) clearColumnDrag();
    });
    document.addEventListener('keydown', function (e) {
      if (e.key !== 'Escape' || !columnDrag) return;
      columnDrag.source.releasePointerCapture(columnDrag.id);
      clearColumnDrag();
    });
    head.addEventListener('click', function (e) {
      if (suppressSortClick && e.detail) e.stopPropagation();
    }, true);
  }

  var colsList = document.getElementById('cols-list');

  function renderCols(selected) {
    colsList.innerHTML = '';
    var order = selected.concat(cfg.columns.map(function (c) { return c.name; }).filter(function (n) { return selected.indexOf(n) < 0; }));
    order.forEach(function (name) {
      var c = colmap[name];
      colsList.appendChild(el('li', { draggable: 'true', 'data-col': name }, [
        el('span', { class: 'drag', text: '⋮⋮' }),
        el('label', { class: 'check' }, [el('input', { type: 'checkbox', checked: selected.indexOf(name) >= 0 }), ' ' + c.label]),
        el('span', { class: 'muted small', text: c.system ? gettext('служебное') : '' }),
      ]));
    });
  }
  renderCols(cfg.cols);

  var draggedLi = null;
  colsList.addEventListener('dragstart', function (e) { draggedLi = e.target.closest('li'); draggedLi.classList.add('dragging'); });
  colsList.addEventListener('dragend', function () { if (draggedLi) draggedLi.classList.remove('dragging'); draggedLi = null; });
  colsList.addEventListener('dragover', function (e) {
    e.preventDefault();
    var li = e.target.closest('li');
    if (!li || !draggedLi || li === draggedLi) return;
    var r = li.getBoundingClientRect();
    colsList.insertBefore(draggedLi, e.clientY > r.top + r.height / 2 ? li.nextSibling : li);
  });

  document.getElementById('cols-apply').addEventListener('click', function () {
    var names = Array.from(colsList.querySelectorAll('li')).filter(function (li) {
      return li.querySelector('input').checked;
    }).map(function (li) { return li.dataset.col; });
    if (!names.length) { alert(gettext('Выберите хотя бы один столбец.')); return; }
    submit({ cols: names.join(',') });
  });
  document.getElementById('cols-all').addEventListener('click', function () {
    colsList.querySelectorAll('input').forEach(function (i) { i.checked = true; });
  });
  document.getElementById('cols-default').addEventListener('click', function () { submit({ cols: '' }); });

  // ------------------------------------------------------------------ размер страницы, выделение

  var per = document.getElementById('per-select');
  if (per) per.addEventListener('change', function () { submit({ per: per.value }); });

  var checkAll = document.getElementById('check-all');
  var bulkBar = document.getElementById('bulk-bar');
  function rowBoxes() { return Array.from(document.querySelectorAll('#data-grid tbody input[name=ids]')); }
  function syncBulk() {
    var n = rowBoxes().filter(function (b) { return b.checked; }).length;
    bulkBar.hidden = !n;
    document.getElementById('bulk-count').textContent = n;
    rowBoxes().forEach(function (b) { b.closest('tr').classList.toggle('selected', b.checked); });
    if (checkAll) {
      checkAll.checked = n && n === rowBoxes().length;
      checkAll.indeterminate = n > 0 && n < rowBoxes().length;
    }
  }
  if (checkAll) {
    checkAll.addEventListener('change', function () {
      rowBoxes().forEach(function (b) { b.checked = checkAll.checked; });
      syncBulk();
    });
    var lastChecked = null;
    document.querySelector('#data-grid tbody').addEventListener('click', function (e) {
      if (e.target.name !== 'ids') return;
      var boxes = rowBoxes();
      if (e.shiftKey && lastChecked) {  // Shift+щелчок — выделить диапазон
        var a = boxes.indexOf(lastChecked), b = boxes.indexOf(e.target);
        boxes.slice(Math.min(a, b), Math.max(a, b) + 1).forEach(function (x) { x.checked = e.target.checked; });
      }
      lastChecked = e.target;
      syncBulk();
    });
    document.getElementById('bulk-clear').addEventListener('click', function () {
      rowBoxes().forEach(function (b) { b.checked = false; });
      syncBulk();
    });
  }
})();
