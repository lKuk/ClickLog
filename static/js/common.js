// Общие элементы интерфейса: выпадающие меню, панели, подтверждения, сообщения.
(function () {
  'use strict';

  function setDropdown(dropdown, open) {
    dropdown.classList.toggle('open', open);
    var toggle = dropdown.querySelector('[data-toggle="dropdown"][aria-expanded]');
    if (toggle) toggle.setAttribute('aria-expanded', open);
  }

  document.addEventListener('click', function (e) {
    var toggle = e.target.closest('[data-toggle="dropdown"]');
    document.querySelectorAll('.dropdown.open').forEach(function (d) {
      if (!toggle || d !== toggle.parentElement) setDropdown(d, false);
    });
    if (toggle) {
      var dropdown = toggle.parentElement;
      setDropdown(dropdown, !dropdown.classList.contains('open'));
      return;
    }

    var panelBtn = e.target.closest('[data-panel]');
    if (panelBtn) {
      var panel = document.getElementById(panelBtn.dataset.panel);
      if (panel) {
        panel.hidden = !panel.hidden;
        if (panelBtn.hasAttribute('aria-expanded')) panelBtn.setAttribute('aria-expanded', !panel.hidden);
        if (!panel.hidden) {
          var input = panel.querySelector('input:not([type=hidden]), select');
          if (input) input.focus();
        }
      }
      return;
    }

    if (e.target.classList.contains('msg-close')) {
      e.target.parentElement.remove();
      return;
    }

    // «Всем: …» в матрице прав доступа
    var setAll = e.target.closest('[data-set-all]');
    if (setAll) {
      setAll.closest('.card').querySelectorAll('select.access-select').forEach(function (s) {
        s.value = setAll.dataset.setAll;
      });
      return;
    }

    var row = e.target.closest('tr.clickable[data-href]');
    if (row && !e.target.closest('a, button, input, select')) {
      window.location = row.dataset.href;
    }
  });

  document.addEventListener('submit', function (e) {
    var el = e.submitter && e.submitter.dataset.confirm ? e.submitter : e.target.closest('[data-confirm]');
    if (el && !window.confirm(el.dataset.confirm)) e.preventDefault();
  }, true);

  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') {
      document.querySelectorAll('.dropdown.open').forEach(function (d) {
        var restoreFocus = d.contains(document.activeElement);
        setDropdown(d, false);
        var toggle = d.querySelector('[data-toggle="dropdown"][aria-expanded]');
        if (restoreFocus && toggle) toggle.focus();
      });
    }
  });

  // Сообщения об успехе скрываются сами
  setTimeout(function () {
    document.querySelectorAll('.msg-success').forEach(function (m) {
      m.classList.add('fade');
      setTimeout(function () { m.remove(); }, 400);
    });
  }, 4000);
})();
