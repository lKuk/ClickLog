(() => {
  'use strict';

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
    function valid(item, depth) {
      if (!item || typeof item !== 'object' || depth > 4) return false;
      if ('items' in item) return Array.isArray(item.items) && item.items.every(child => valid(child, depth + 1));
      return typeof item.col === 'string' && typeof item.op === 'string';
    }
    if (!valid(node, 0)) return { logic: 'and', not: false, items: [] };
    if (!Array.isArray(node.items)) return { logic: 'and', not: false, items: [node] };
    return node;
  }

  function prune(node) {
    if (!node.items) return node.col ? node : null;
    var items = node.items.map(prune).filter(Boolean);
    return items.length ? { logic: node.logic === 'or' ? 'or' : 'and', not: !!node.not, items: items } : null;
  }

  function createEditor(builder, cfg, onRender) {
    var model;
    var colmap = Object.fromEntries(cfg.columns.map(column => [column.name, column]));
    var OPS = cfg.operators;
    var NO_VALUE = new Set(OPS.no_value);
    var LIST = new Set(OPS.list);

    function opLabel(col, op) {
      if (col && col.kind === 'temporal' && OPS.temporal_labels[op]) return OPS.temporal_labels[op];
      return OPS.labels[op] || op;
    }

    function opsFor(col) { return col ? OPS.kinds[col.kind] : []; }

    function countConds(node) {
      if (!node.items) return node.col ? 1 : 0;
      return node.items.reduce(function (n, i) { return n + countConds(i); }, 0);
    }

    function fmtValue(col, v) {
      if (Array.isArray(v)) return v.map(function (x) { return fmtValue(col, x); }).join(', ');
      if (v === undefined || v === null) return '';
      v = String(v);
      var m = v.match(/^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}:\d{2}(?::\d{2})?))?$/);
      if (m) return m[3] + '.' + m[2] + '.' + m[1] + (m[4] ? ' ' + m[4] : '');
      if (col && col.kind === 'bool') return v === '1' ? gettext('Да') : gettext('Нет');
      return v;
    }

    function describe(node) {
      if (node.items) {
        var inner = node.items.map(describe).join(node.logic === 'or' ? gettext(' или ') : gettext(' и '));
        return (node.not ? gettext('НЕ ') : '') + '(' + inner + ')';
      }
      var col = colmap[node.col];
      var label = col ? col.label : node.col;
      if (node.op === 'between') {
        var start = node.value ? gettext(' с ') + fmtValue(col, node.value) : '';
        var end = node.value2 ? gettext(' по ') + fmtValue(col, node.value2) : '';
        return label + start + end;
      }
      if (node.op === 'last_days') return (col ? col.label : '') + gettext(' за последние ') + node.value + gettext(' дн.');
      var s = label + ' ' + opLabel(col, node.op);
      if (!NO_VALUE.has(node.op)) s += ' «' + fmtValue(col, node.value) + '»';
      return s;
    }

    function render(nextModel) {
      if (nextModel) model = nextModel;
      builder.replaceChildren();
      builder.appendChild(renderGroup(model, null, 0));
      if (onRender) onRender(countConds(model));
    }

    function renderGroup(group, parent, depth) {
      var items = el('div', { class: 'fgroup-items' });
      group.items.forEach(function (item) {
        items.appendChild(item.items ? renderGroup(item, group, depth + 1) : renderCond(item, group));
      });
      if (!group.items.length) {
        const emptyText = cfg.emptyText || gettext('Условий нет — показаны все записи.');
        items.appendChild(el('div', { class: 'muted fempty', text: depth ? gettext('Пустая группа') : emptyText }));
      }
      var head = el('div', { class: 'fgroup-head' }, [
        el('select', {
          class: 'logic', 'aria-label': gettext('Логика группы'), onchange: function (e) { group.logic = e.target.value; render(); },
        }, [
          el('option', { value: 'and', text: gettext('Все условия (И)'), selected: group.logic !== 'or' }),
          el('option', { value: 'or', text: gettext('Любое из условий (ИЛИ)'), selected: group.logic === 'or' }),
        ]),
        el('label', { class: 'check', title: gettext('Инвертировать группу') }, [
          el('input', { type: 'checkbox', checked: group.not, onchange: function (e) { group.not = e.target.checked; render(); } }),
          gettext(' НЕ'),
        ]),
        el('button', {
          type: 'button', class: 'btn btn-sm', text: gettext('+ Условие'),
          onclick: function () { group.items.push(newCond()); render(); focusLast(); },
        }),
        depth < 3 ? el('button', {
          type: 'button', class: 'btn btn-sm btn-ghost', text: gettext('+ Группа'),
          onclick: function () { group.items.push({ logic: group.logic === 'or' ? 'and' : 'or', not: false, items: [newCond()] }); render(); },
        }) : null,
        parent ? el('button', {
          type: 'button', class: 'icon-btn push-right', title: gettext('Удалить группу'), text: '×',
          onclick: function () { parent.items.splice(parent.items.indexOf(group), 1); render(); },
        }) : null,
      ]);
      return el('div', { class: 'fgroup' + (depth ? ' nested' : '') + (group.not ? ' negated' : '') }, [head, items]);
    }

    function newCond(colName) {
      var col = colmap[colName] || cfg.columns[0];
      return { col: col.name, op: defaultOp(col), value: '', value2: '' };
    }

    function defaultOp(col) {
      var choices = opsFor(col);
      return choices.includes(cfg.defaultOperator) ? cfg.defaultOperator : choices[0];
    }

    function focusLast() {
      var inputs = builder.querySelectorAll('.fcond');
      var last = inputs[inputs.length - 1];
      if (last) { var i = last.querySelector('.fval input, .fval select, .fval textarea'); if (i) i.focus(); }
    }

    function renderCond(cond, group) {
      var col = colmap[cond.col];
      var colSel = el('select', {
        class: 'fcol', 'aria-label': gettext('Поле условия'), onchange: function (e) {
          var nc = colmap[e.target.value];
          var keepOp = opsFor(nc).indexOf(cond.op) >= 0 && col && col.kind === nc.kind;
          cond.col = nc.name;
          if (!keepOp) { cond.op = defaultOp(nc); cond.value = ''; cond.value2 = ''; }
          render();
        },
      });
      if (!col) colSel.appendChild(el('option', { value: '', text: gettext('Выберите поле'), selected: true, disabled: true }));
      var user = el('optgroup', { label: gettext('Поля') }), sys = el('optgroup', { label: gettext('Служебные') });
      cfg.columns.forEach(function (c) {
        (c.system ? sys : user).appendChild(el('option', { value: c.name, text: c.label, selected: c.name === cond.col }));
      });
      colSel.appendChild(user); colSel.appendChild(sys);

      var opSel = el('select', {
        class: 'fop', 'aria-label': gettext('Оператор условия'), onchange: function (e) {
          var wasList = LIST.has(cond.op);
          cond.op = e.target.value;
          if (wasList !== LIST.has(cond.op)) cond.value = LIST.has(cond.op) ? (cond.value ? [cond.value] : []) : (Array.isArray(cond.value) ? (cond.value[0] || '') : cond.value);
          render();
        },
      }, opsFor(col).map(function (op) { return el('option', { value: op, text: opLabel(col, op), selected: op === cond.op }); }));
      if (col && !opsFor(col).includes(cond.op)) {
        opSel.prepend(el('option', { value: '', text: gettext('Выберите оператор'), selected: true, disabled: true }));
      }

      return el('div', { class: 'fcond' }, [
        colSel, opSel, renderValue(cond, col),
        el('button', {
          type: 'button', class: 'icon-btn', title: gettext('Удалить условие'), text: '×',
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
        box.appendChild(el('span', { class: 'muted', text: gettext(' дн.') }));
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
            rows: Math.min(Math.max(values.length, 2), 8), placeholder: gettext('По одному значению в строке'),
            oninput: function (e) {
              cond.value = e.target.value.split('\n').map(function (s) { return s.trim(); }).filter(Boolean);
            },
          }, [values.join('\n')]));
        }
        return box;
      }

      if (cond.op === 'between') {
        box.appendChild(valueInput(cond, col, 'value', col.kind === 'temporal' ? gettext('с') : gettext('от')));
        box.appendChild(el('span', { class: 'muted', text: ' — ' }));
        box.appendChild(valueInput(cond, col, 'value2', col.kind === 'temporal' ? gettext('по') : gettext('до')));
        return box;
      }
      box.appendChild(valueInput(cond, col, 'value'));
      return box;
    }

    function valueInput(cond, col, key, placeholder) {
      var v = cond[key] === undefined || cond[key] === null ? '' : String(cond[key]);
      var set = function (e) { cond[key] = e.target.value; };

      if (col.kind === 'choice' && (cond.op === 'eq' || cond.op === 'ne')) {
        var choices = v && !col.choices.includes(v) ? [v, ...col.choices] : col.choices;
        return el('select', { onchange: set }, [el('option', { value: '', text: '—' })].concat(
          choices.map(function (c) { return el('option', { value: c, text: c, selected: c === v }); })));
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
            type: 'button', class: 'icon-btn' + (withTime ? ' on' : ''), title: withTime ? gettext('Сравнивать по дням') : gettext('Указать время'),
            text: '🕓', onclick: function () {
              cond[key] = withTime ? v.slice(0, 10) : (v.slice(0, 10) || new Date().toISOString().slice(0, 10)) + 'T00:00:00';
              render();
            },
          }));
        }
        return wrap;
      }
      var attrs = {
        type: 'text', value: v, placeholder: placeholder || gettext('значение'), oninput: set,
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

    return { render, newCond, describe, fmtValue, focusLast };
  }

  window.JournalFilters = { createEditor, el, normalize, prune };
})();
