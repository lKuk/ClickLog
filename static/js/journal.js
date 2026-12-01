// Таблица журнала: конструктор фильтров, сортировка, выбор столбцов, контекстное меню, выделение строк.
(function () {
  'use strict';

  var cfg = JSON.parse(document.getElementById('journal-client').textContent);
  var form = document.getElementById('view-form');
  var colmap = {};
  cfg.columns.forEach(function (c) { colmap[c.name] = c; });
  var OPS = cfg.operators;
  var NO_VALUE = new Set(OPS.no_value);
  var LIST = new Set(OPS.list);

  var model = normalize(cfg.filter);

  // ------------------------------------------------------------------ утилиты

  function el(tag, attrs, children) {
    var e = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === 'class') e.className = attrs[k];
      else if (k === 'text') e.textContent = attrs[k];
      else if (k.slice(0, 2) === 'on') e.addEventListener(k.slice(2), attrs[k]);
      else if (attrs[k] !== undefined && attrs[k] !== null && attrs[k] !== false) e.setAttribute(k, attrs[k]);
    });
    (children || []).forEach(function (c) { if (c) e.appendChild(typeof c === 'string' ? document.createTextNode(c) : c); });
    return e;
  }

  function normalize(node) {
    if (!node || typeof node !== 'object') return { logic: 'and', not: false, items: [] };
    if (!Array.isArray(node.items)) return { logic: 'and', not: false, items: [node] };
    return node;
  }

  function opLabel(col, op) {
    if (col && col.kind === 'temporal' && OPS.temporal_labels[op]) return OPS.temporal_labels[op];
    return OPS.labels[op] || op;
  }

  function opsFor(col) { return col ? OPS.kinds[col.kind] : []; }

  function countConds(node) {
    if (!node.items) return node.col ? 1 : 0;
    return node.items.reduce(function (n, i) { return n + countConds(i); }, 0);
  }

  function prune(node) {
    if (!node.items) return node.col ? node : null;
    var items = node.items.map(prune).filter(Boolean);
    return items.length ? { logic: node.logic, not: !!node.not, items: items } : null;
  }

  function fmtValue(col, v) {
    if (Array.isArray(v)) return v.map(function (x) { return fmtValue(col, x); }).join(', ');
    if (v === undefined || v === null) return '';
    v = String(v);
    var m = v.match(/^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}:\d{2}(?::\d{2})?))?$/);
    if (m) return m[3] + '.' + m[2] + '.' + m[1] + (m[4] ? ' ' + m[4] : '');
    if (col && col.kind === 'bool') return v === '1' ? 'Да' : 'Нет';
    return v;
  }

  function describe(node) {
    if (node.items) {
      var inner = node.items.map(describe).join(node.logic === 'or' ? ' или ' : ' и ');
      return (node.not ? 'НЕ ' : '') + '(' + inner + ')';
    }
    var col = colmap[node.col];
    var s = (col ? col.label : node.col) + ' ' + opLabel(col, node.op);
    if (node.op === 'between') {
      if (node.value) s += ' с ' + fmtValue(col, node.value);
      if (node.value2) s += ' по ' + fmtValue(col, node.value2);
      return s.replace(' между', '');
    }
    if (node.op === 'last_days') return (col ? col.label : '') + ' за последние ' + node.value + ' дн.';
    if (!NO_VALUE.has(node.op)) s += ' «' + fmtValue(col, node.value) + '»';
    return s;
  }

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

  // ------------------------------------------------------------------ конструктор фильтров

  var builder = document.getElementById('filter-builder');

  function render() {
    builder.innerHTML = '';
    builder.appendChild(renderGroup(model, null, 0));
    var n = countConds(model);
    document.getElementById('filter-count').textContent = n ? ' · ' + n : '';
    renderChips();
  }

  function renderGroup(group, parent, depth) {
    var items = el('div', { class: 'fgroup-items' });
    group.items.forEach(function (item) {
      items.appendChild(item.items ? renderGroup(item, group, depth + 1) : renderCond(item, group));
    });
    if (!group.items.length) {
      items.appendChild(el('div', { class: 'muted fempty', text: depth ? 'Пустая группа' : 'Условий нет — показаны все записи.' }));
    }
    var head = el('div', { class: 'fgroup-head' }, [
      el('select', {
        class: 'logic', onchange: function (e) { group.logic = e.target.value; render(); },
      }, [
        el('option', { value: 'and', text: 'Все условия (И)', selected: group.logic !== 'or' }),
        el('option', { value: 'or', text: 'Любое из условий (ИЛИ)', selected: group.logic === 'or' }),
      ]),
      el('label', { class: 'check', title: 'Инвертировать группу' }, [
        el('input', { type: 'checkbox', checked: group.not, onchange: function (e) { group.not = e.target.checked; render(); } }),
        ' НЕ',
      ]),
      el('button', {
        type: 'button', class: 'btn btn-sm', text: '+ Условие',
        onclick: function () { group.items.push(newCond()); render(); focusLast(); },
      }),
      depth < 3 ? el('button', {
        type: 'button', class: 'btn btn-sm btn-ghost', text: '+ Группа',
        onclick: function () { group.items.push({ logic: group.logic === 'or' ? 'and' : 'or', not: false, items: [newCond()] }); render(); },
      }) : null,
      parent ? el('button', {
        type: 'button', class: 'icon-btn push-right', title: 'Удалить группу', text: '×',
        onclick: function () { parent.items.splice(parent.items.indexOf(group), 1); render(); },
      }) : null,
    ]);
    return el('div', { class: 'fgroup' + (depth ? ' nested' : '') + (group.not ? ' negated' : '') }, [head, items]);
  }

  function newCond(colName) {
    var col = colmap[colName] || cfg.columns[0];
    return { col: col.name, op: opsFor(col)[0], value: '', value2: '' };
  }

  function focusLast() {
    var inputs = builder.querySelectorAll('.fcond');
    var last = inputs[inputs.length - 1];
    if (last) { var i = last.querySelector('.fval input, .fval select, .fval textarea'); if (i) i.focus(); }
  }

  function renderCond(cond, group) {
    var col = colmap[cond.col];
    var colSel = el('select', {
      class: 'fcol', onchange: function (e) {
        var nc = colmap[e.target.value];
        var keepOp = opsFor(nc).indexOf(cond.op) >= 0 && col && col.kind === nc.kind;
        cond.col = nc.name;
        if (!keepOp) { cond.op = opsFor(nc)[0]; cond.value = ''; cond.value2 = ''; }
        render();
      },
    });
    var user = el('optgroup', { label: 'Поля' }), sys = el('optgroup', { label: 'Служебные' });
    cfg.columns.forEach(function (c) {
      (c.system ? sys : user).appendChild(el('option', { value: c.name, text: c.label, selected: c.name === cond.col }));
    });
    colSel.appendChild(user); colSel.appendChild(sys);

    var opSel = el('select', {
      class: 'fop', onchange: function (e) {
        var wasList = LIST.has(cond.op);
        cond.op = e.target.value;
        if (wasList !== LIST.has(cond.op)) cond.value = LIST.has(cond.op) ? (cond.value ? [cond.value] : []) : (Array.isArray(cond.value) ? (cond.value[0] || '') : cond.value);
        render();
      },
    }, opsFor(col).map(function (op) { return el('option', { value: op, text: opLabel(col, op), selected: op === cond.op }); }));

    return el('div', { class: 'fcond' }, [
      colSel, opSel, renderValue(cond, col),
      el('button', {
        type: 'button', class: 'icon-btn', title: 'Удалить условие', text: '×',
        onclick: function () { group.items.splice(group.items.indexOf(cond), 1); render(); },
      }),
    ]);
  }

  function renderValue(cond, col) {
    var box = el('div', { class: 'fval' });
    if (!col || NO_VALUE.has(cond.op)) return box;

    if (cond.op === 'last_days') {
      box.appendChild(el('input', {
        type: 'number', min: 1, value: cond.value || 7, class: 'short',
        oninput: function (e) { cond.value = e.target.value; },
      }));
      if (!cond.value) cond.value = '7';
      box.appendChild(el('span', { class: 'muted', text: ' дн.' }));
      return box;
    }

    if (LIST.has(cond.op)) {
      var values = Array.isArray(cond.value) ? cond.value : (cond.value ? [cond.value] : []);
      cond.value = values;
      if (col.kind === 'choice') {
        var list = el('div', { class: 'choice-list' });
        col.choices.forEach(function (ch) {
          list.appendChild(el('label', { class: 'check' }, [
            el('input', {
              type: 'checkbox', checked: values.indexOf(ch) >= 0, onchange: function (e) {
                var i = cond.value.indexOf(ch);
                if (e.target.checked && i < 0) cond.value.push(ch);
                if (!e.target.checked && i >= 0) cond.value.splice(i, 1);
              },
            }), ' ' + ch,
          ]));
        });
        box.appendChild(list);
      } else {
        box.appendChild(el('textarea', {
          rows: Math.min(Math.max(values.length, 2), 8), placeholder: 'По одному значению в строке',
          oninput: function (e) {
            cond.value = e.target.value.split('\n').map(function (s) { return s.trim(); }).filter(Boolean);
          },
        }, [values.join('\n')]));
      }
      return box;
    }

    if (cond.op === 'between') {
      box.appendChild(valueInput(cond, col, 'value', col.kind === 'temporal' ? 'с' : 'от'));
      box.appendChild(el('span', { class: 'muted', text: ' — ' }));
      box.appendChild(valueInput(cond, col, 'value2', col.kind === 'temporal' ? 'по' : 'до'));
      return box;
    }
    box.appendChild(valueInput(cond, col, 'value'));
    return box;
  }

  function valueInput(cond, col, key, placeholder) {
    var v = cond[key] === undefined || cond[key] === null ? '' : String(cond[key]);
    var set = function (e) { cond[key] = e.target.value; };

    if (col.kind === 'choice' && (cond.op === 'eq' || cond.op === 'ne')) {
      return el('select', { onchange: set }, [el('option', { value: '', text: '—' })].concat(
        col.choices.map(function (c) { return el('option', { value: c, text: c, selected: c === v }); })));
    }
    if (col.kind === 'temporal') {
      var withTime = col.type === 'datetime' && /\d:\d/.test(v);
      var wrap = el('span', { class: 'date-input' });
      var input = el('input', {
        type: withTime ? 'datetime-local' : 'date', step: withTime ? 1 : null,
        value: withTime ? v.replace(' ', 'T') : v.slice(0, 10), title: placeholder, oninput: set, onchange: set,
      });
      wrap.appendChild(input);
      if (col.type === 'datetime') {
        wrap.appendChild(el('button', {
          type: 'button', class: 'icon-btn' + (withTime ? ' on' : ''), title: withTime ? 'Сравнивать по дням' : 'Указать время',
          text: '🕓', onclick: function () {
            cond[key] = withTime ? v.slice(0, 10) : (v.slice(0, 10) || new Date().toISOString().slice(0, 10)) + 'T00:00:00';
            render();
          },
        }));
      }
      return wrap;
    }
    var attrs = {
      type: 'text', value: v, placeholder: placeholder || 'значение', oninput: set,
      inputmode: col.kind === 'number' ? 'decimal' : null,
      class: col.kind === 'number' || placeholder ? 'short' : null,
    };
    var inp = el('input', attrs);
    if (col.kind === 'string' || col.kind === 'choice' || col.kind === 'number') attachSuggest(inp, col);
    return inp;
  }

  // Подсказки значений столбца (самые частые)
  var dlCounter = 0;
  function attachSuggest(input, col) {
    var id = 'dl-' + (++dlCounter);
    var dl = el('datalist', { id: id });
    input.setAttribute('list', id);
    builder.appendChild(dl);
    var timer = null, lastQ = null;
    function load() {
      var q = col.kind === 'number' ? '' : input.value;
      if (q === lastQ) return;
      lastQ = q;
      fetch(cfg.valuesUrl + '?col=' + encodeURIComponent(col.name) + '&q=' + encodeURIComponent(q), { credentials: 'same-origin' })
        .then(function (r) { return r.json(); })
        .then(function (data) {
          dl.innerHTML = '';
          (data.values || []).forEach(function (v) {
            dl.appendChild(el('option', { value: v.value, text: v.label + ' · ' + v.count }));
          });
        }).catch(function () {});
    }
    input.addEventListener('focus', load);
    input.addEventListener('input', function () { clearTimeout(timer); timer = setTimeout(load, 250); });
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
            type: 'button', title: 'Убрать условие', text: '×', onclick: function () {
              model = JSON.parse(JSON.stringify(applied));
              model.items.splice(i, 1);
              submit();
            },
          }),
        ]));
      });
    }
    box.appendChild(el('button', {
      type: 'button', class: 'linklike', text: 'очистить все', onclick: function () {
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
          { label: '↑ Сортировать по возрастанию', action: function () { applySort([[name, false]]); } },
          { label: '↓ Сортировать по убыванию', action: function () { applySort([[name, true]]); } },
          { label: '+ Добавить к сортировке ↑', action: function () { applySort(sort.filter(function (s) { return s[0] !== name; }).concat([[name, false]])); } },
          { label: '+ Добавить к сортировке ↓', action: function () { applySort(sort.filter(function (s) { return s[0] !== name; }).concat([[name, true]])); } },
          '-',
          { label: 'Фильтр по столбцу…', action: function () {
            model.items.push(newCond(name)); render();
            document.getElementById('filter-panel').hidden = false; focusLast();
          } },
          { label: 'Пустые значения', action: function () { addCondition({ col: name, op: 'empty' }); } },
          { label: 'Непустые значения', action: function () { addCondition({ col: name, op: 'not_empty' }); } },
          '-',
          { label: 'Скрыть столбец', action: function () {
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
      var items = [{ title: col.label + (isNull ? ': пусто' : ': ' + short(fmtValue(col, v))) }];
      if (isNull || v === '') {
        items.push({ label: 'Только пустые', action: function () { addCondition({ col: name, op: 'empty' }); } });
        items.push({ label: 'Только непустые', action: function () { addCondition({ col: name, op: 'not_empty' }); } });
      } else if (col.kind === 'bool') {
        items.push({ label: '= ' + fmtValue(col, v), action: function () { addCondition({ col: name, op: v === '1' ? 'true' : 'false' }); } });
        items.push({ label: '≠ ' + fmtValue(col, v), action: function () { addCondition({ col: name, op: v === '1' ? 'false' : 'true' }); } });
      } else {
        items.push({ label: '= Равно этому значению', action: function () { addCondition({ col: name, op: 'eq', value: v }); } });
        items.push({ label: '≠ Не равно', action: function () { addCondition({ col: name, op: 'ne', value: v }); } });
        if (col.kind === 'number' || col.kind === 'temporal') {
          var after = col.kind === 'temporal';
          items.push({ label: (after ? 'Не раньше' : '≥ Больше или равно'), action: function () { addCondition({ col: name, op: 'gte', value: v }); } });
          items.push({ label: (after ? 'Не позже' : '≤ Меньше или равно'), action: function () { addCondition({ col: name, op: 'lte', value: v }); } });
        }
        if (col.type === 'datetime') {
          items.push({ label: 'В тот же день', action: function () { addCondition({ col: name, op: 'eq', value: v.slice(0, 10) }); } });
        }
        if (col.kind === 'string') {
          items.push({ label: 'Содержит «' + short(v) + '»', action: function () { addCondition({ col: name, op: 'contains', value: v }); } });
        }
      }
      items.push('-');
      items.push({ label: 'Копировать значение', action: function () { navigator.clipboard && navigator.clipboard.writeText(td.innerText.trim()); } });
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
        el('span', { class: 'muted small', text: c.system ? 'служебное' : '' }),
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
    if (!names.length) { alert('Выберите хотя бы один столбец.'); return; }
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
