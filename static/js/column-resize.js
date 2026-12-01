// Изменение ширины отдельных колонок, в том числе под составными заголовками.
(function () {
  'use strict';

  var user = document.currentScript.dataset.user;
  var minWidth = 88;
  var maxWidth = 4096;

  function headerColumns(head) {
    var columns = [];
    var occupiedUntil = [];
    Array.from(head.rows).forEach(function (row, rowIndex) {
      var index = 0;
      Array.from(row.cells).forEach(function (cell) {
        while (occupiedUntil[index] > rowIndex) index++;
        var end = index + cell.colSpan;
        var label = (cell.querySelector('.th-label') || cell).textContent.trim();
        for (; index < end; index++) {
          var column = columns[index] || (columns[index] = { path: [], labels: [] });
          column.path.push(cell.dataset.col || label);
          column.labels.push(label);
          if (cell.colSpan === 1) column.header = cell;
          occupiedUntil[index] = rowIndex + cell.rowSpan;
        }
      });
    });
    return columns;
  }

  document.querySelectorAll('.table-wrap > table.grid').forEach(function (table, tableIndex) {
    if (!table.tHead) return;
    var columns = headerColumns(table.tHead);
    if (!columns.length || columns.some(function (column) { return !column.header; })) return;

    var scope = [user, location.pathname, table.id || tableIndex];
    if (table.classList.contains('pivot-grid')) {
      var params = new URLSearchParams(location.search);
      scope.push(params.getAll('row').filter(Boolean), params.getAll('column').filter(Boolean));
    }
    var storageKey = 'clicklog.column-widths:' + JSON.stringify(scope);
    var saved = {};
    try { saved = JSON.parse(localStorage.getItem(storageKey)) || {}; } catch (_) {}

    var widths;
    var group = document.createElement('colgroup');
    var keys = new Map();
    columns.forEach(function (column) {
      var path = JSON.stringify(column.path);
      var occurrence = keys.get(path) || 0;
      keys.set(path, occurrence + 1);
      column.key = JSON.stringify([path, occurrence]);
      column.track = group.appendChild(document.createElement('col'));
      column.resizable = column.labels.some(Boolean);
    });

    function measure() {
      if (!widths) {
        widths = columns.map(function (column) { return column.header.getBoundingClientRect().width; });
        table.insertBefore(group, table.tHead);
        table.style.tableLayout = 'fixed';
        table.classList.add('columns-sized');
      }
    }

    function applyWidths() {
      var totalWidth = 0;
      columns.forEach(function (column, index) {
        var width = widths[index];
        column.track.style.width = width + 'px';
        totalWidth += width;
        if (column.handle) updateHandle(column.handle, width);
      });
      table.style.width = totalWidth + 'px';
    }

    function saveWidth(column, width) {
      saved[column.key] = width;
      try { localStorage.setItem(storageKey, JSON.stringify(saved)); } catch (_) {}
    }

    function updateHandle(handle, width) {
      var value = Math.round(width);
      handle.setAttribute('aria-valuemin', Math.min(minWidth, value));
      handle.setAttribute('aria-valuemax', Math.max(maxWidth, value));
      handle.setAttribute('aria-valuenow', value);
    }

    columns.forEach(function (column, index) {
      if (!column.resizable) return;
      column.header.classList.add('column-resizable');
      var handle = column.header.appendChild(document.createElement('span'));
      column.handle = handle;
      handle.className = 'column-resize-handle';
      handle.tabIndex = 0;
      handle.title = 'Потяните, чтобы изменить ширину столбца';
      handle.setAttribute('role', 'separator');
      handle.setAttribute('aria-orientation', 'vertical');
      handle.setAttribute('aria-label', 'Ширина столбца «' + column.labels.join(' / ') + '»');

      function currentWidth() {
        return widths ? widths[index] : column.header.getBoundingClientRect().width;
      }

      function resize(width) {
        measure();
        widths[index] = Math.min(maxWidth, Math.max(minWidth, Math.round(width)));
        applyWidths();
      }

      var drag;
      updateHandle(handle, currentWidth());
      handle.addEventListener('focus', function () {
        updateHandle(handle, currentWidth());
      });
      handle.addEventListener('click', function (e) { e.stopPropagation(); });
      handle.addEventListener('keydown', function (e) {
        if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
        e.preventDefault();
        resize(currentWidth() + (e.key === 'ArrowLeft' ? -16 : 16));
        saveWidth(column, widths[index]);
      });
      handle.addEventListener('pointerdown', function (e) {
        if (drag || !e.isPrimary || e.button !== 0) return;
        e.preventDefault();
        handle.setPointerCapture(e.pointerId);
        drag = { startX: e.clientX, startWidth: currentWidth() };
        handle.classList.add('active');
        document.documentElement.classList.add('resizing-column');
      });
      handle.addEventListener('pointermove', function (e) {
        if (!drag || !handle.hasPointerCapture(e.pointerId)) return;
        var delta = e.clientX - drag.startX;
        if (!delta && !drag.changed) return;
        resize(drag.startWidth + delta);
        drag.changed = true;
      });
      handle.addEventListener('lostpointercapture', function () {
        if (!drag) return;
        if (drag.changed) saveWidth(column, widths[index]);
        drag = null;
        handle.classList.remove('active');
        document.documentElement.classList.remove('resizing-column');
      });
    });

    columns.forEach(function (column, index) {
      var width = saved[column.key];
      if (column.resizable && Number.isFinite(width) && width > 0 && width <= maxWidth) {
        measure();
        widths[index] = Math.max(minWidth, width);
      }
    });
    if (widths) applyWidths();
  });
})();
