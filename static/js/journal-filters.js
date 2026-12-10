// Общие поиск и фильтры журнала.
(function () {
  'use strict';

  var cfg = JSON.parse(document.getElementById('journal-filter-client').textContent);
  var form = document.getElementById('view-form');
  var filterPanel = document.getElementById('filter-panel');
  var builder = document.getElementById('filter-builder');
  var { createEditor, el, normalize, prune } = window.JournalFilters;
  var applied = normalize(cfg.filter);
  var model = structuredClone(applied);
  var editor = createEditor(builder, cfg, function (count) {
    document.getElementById('filter-count').textContent = count || '';
  });

  function submit(extra) {
    Object.keys(extra || {}).forEach(function (name) { form.elements[name].value = extra[name]; });
    form.requestSubmit();
  }

  form.addEventListener('submit', function () {
    var filter = prune(model);
    form.elements.filter.value = filter ? JSON.stringify(filter) : '';
    Array.from(form.elements).forEach(function (input) {
      if (input.name && !input.value) input.disabled = true;
    });
  });

  function selectionParams() {
    var params = new URLSearchParams();
    var filter = prune(model);
    var q = form.elements.q.value.trim();
    if (q) params.set('q', q);
    if (filter) params.set('filter', JSON.stringify(filter));
    return params.toString();
  }

  document.getElementById('filter-save-form').addEventListener('submit', function (e) {
    e.currentTarget.elements.query.value = selectionParams();
  });

  document.getElementById('notification-create').addEventListener('click', function (e) {
    var params = selectionParams();
    window.location.assign(e.currentTarget.dataset.url + (params ? '?' + params : ''));
  });

  var search = document.getElementById('journal-search');
  var searchButton = form.querySelector('[data-panel="journal-search"]');
  search.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape') return;
    e.preventDefault();
    searchButton.click();
    searchButton.focus();
  });

  builder.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && e.target.tagName !== 'TEXTAREA') { e.preventDefault(); submit(); }
  });
  document.getElementById('filter-apply').addEventListener('click', function () { submit(); });
  document.getElementById('filter-clear').addEventListener('click', clearFilter);

  function clearFilter() {
    model = normalize(null);
    submit();
  }

  function renderChips() {
    var box = document.getElementById('filter-chips');
    if (!applied.items.length) return;
    if (applied.logic === 'or' || applied.not) {
      box.appendChild(el('span', { class: 'fchip' }, [editor.describe(applied)]));
    } else {
      applied.items.forEach(function (item, i) {
        box.appendChild(el('span', { class: 'fchip' }, [
          editor.describe(item),
          el('button', {
            type: 'button', title: gettext('Убрать условие'), text: '×', onclick: function () {
              model = structuredClone(applied);
              model.items.splice(i, 1);
              submit();
            },
          }),
        ]));
      });
    }
    box.appendChild(el('button', {
      type: 'button', class: 'linklike', text: gettext('очистить все'), onclick: clearFilter,
    }));
  }

  function editCondition(name) {
    model.items.push(editor.newCond(name));
    editor.render(model);
    if (filterPanel.hidden) form.querySelector('[data-panel="filter-panel"]').click();
    editor.focusLast();
  }

  function addCondition(condition) {
    if (model.logic === 'or' && model.items.length) {
      model = { logic: 'and', not: false, items: [model] };
    }
    model.items.push(condition);
    submit();
  }

  editor.render(model);
  renderChips();
  window.JournalQuery = { columns: cfg.columns, fmtValue: editor.fmtValue, submit, editCondition, addCondition };
})();
