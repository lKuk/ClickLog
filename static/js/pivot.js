for (const axis of document.querySelectorAll('[data-pivot-axis]')) {
  const levels = axis.querySelector('[data-pivot-levels]');
  const add = axis.querySelector('[data-pivot-action="add"]');
  const label = axis.querySelector('legend').textContent;
  const limit = Number(axis.dataset.limit);

  function updateControls() {
    const items = Array.from(levels.children);
    add.disabled = items.length >= limit;
    for (const [index, item] of items.entries()) {
      item.querySelector('select').setAttribute('aria-label', label + gettext(' · уровень ') + (index + 1));
      item.querySelector('[data-pivot-action="up"]').disabled = index === 0;
      item.querySelector('[data-pivot-action="down"]').disabled = index === items.length - 1;
    }
  }

  for (const button of axis.querySelectorAll('[data-pivot-action]')) {
    button.hidden = false;
  }
  updateControls();

  axis.addEventListener('click', event => {
    const button = event.target.closest('[data-pivot-action]');
    if (!button) return;
    const action = button.dataset.pivotAction;
    let level = button.closest('.pivot-level');
    if (action === 'add') {
      level = levels.firstElementChild.cloneNode(true);
      level.querySelector('select').value = '';
      levels.append(level);
    } else if (action === 'remove') {
      if (levels.children.length === 1) {
        level.querySelector('select').value = '';
      } else {
        const next = level.nextElementSibling || level.previousElementSibling;
        level.remove();
        level = next;
      }
    } else if (action === 'up' && level.previousElementSibling) {
      level.previousElementSibling.before(level);
    } else if (action === 'down' && level.nextElementSibling) {
      level.nextElementSibling.after(level);
    }
    updateControls();
    if ((action === 'up' || action === 'down') && !button.disabled) {
      button.focus();
    } else {
      level.querySelector('select').focus();
    }
  });
}
