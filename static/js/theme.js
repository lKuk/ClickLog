(() => {
  const storageKey = 'clicklog.theme';
  const systemTheme = window.matchMedia('(prefers-color-scheme: dark)');
  const root = document.documentElement;
  const themes = {
    light: { label: 'светлая', next: 'dark' },
    dark: { label: 'тёмная', next: 'system' },
    system: { label: 'системная', next: 'light' },
  };
  let choice = 'system';
  let picker;

  const updatePicker = () => {
    const theme = themes[choice];
    const label = `Текущая тема — ${theme.label}. Следующая — ${themes[theme.next].label}.`;
    picker.dataset.themeChoice = choice;
    picker.title = label;
    picker.setAttribute('aria-label', label);
  };

  const apply = (value) => {
    choice = value === 'light' || value === 'dark' ? value : 'system';
    root.dataset.theme = choice === 'system' ? (systemTheme.matches ? 'dark' : 'light') : choice;
    if (picker) updatePicker();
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
    picker = document.querySelector('[data-theme-picker]');
    if (!picker) return;
    updatePicker();
    picker.addEventListener('click', () => {
      apply(themes[choice].next);
      try {
        window.localStorage.setItem(storageKey, choice);
      } catch {
        // The current page can still switch themes when storage is disabled.
      }
    });
    picker.hidden = false;
  });
})();
