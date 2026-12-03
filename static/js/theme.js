(() => {
  const storageKey = 'clicklog.theme';
  const systemTheme = window.matchMedia('(prefers-color-scheme: dark)');
  const root = document.documentElement;
  let choice = 'system';
  let picker;

  const apply = (value) => {
    choice = value === 'light' || value === 'dark' ? value : 'system';
    root.dataset.theme = choice === 'system' ? (systemTheme.matches ? 'dark' : 'light') : choice;
    if (picker) picker.value = choice;
  };

  try {
    apply(window.localStorage.getItem(storageKey));
  } catch {
    apply('system');
  }

  systemTheme.addEventListener('change', () => {
    if (choice === 'system') apply(choice);
  });
  window.addEventListener('storage', (event) => {
    if (event.key === storageKey || event.key === null) apply(event.newValue);
  });
  document.addEventListener('DOMContentLoaded', () => {
    const control = document.querySelector('[data-theme-picker]');
    if (!control) return;
    picker = control.querySelector('select');
    picker.value = choice;
    picker.addEventListener('change', () => {
      apply(picker.value);
      try {
        window.localStorage.setItem(storageKey, choice);
      } catch {
        // The current page can still switch themes when storage is disabled.
      }
    });
    control.hidden = false;
  });
})();
