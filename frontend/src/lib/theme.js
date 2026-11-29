const STORAGE_KEY = 'workbench-theme';

export function loadTheme(storage) {
  try {
    return (storage ?? globalThis.localStorage)?.getItem(STORAGE_KEY) === 'light' ? 'light' : 'dark';
  } catch {
    return 'dark';
  }
}

export function setTheme(theme, root = document.documentElement, storage) {
  root.dataset.theme = theme;
  try {
    (storage ?? globalThis.localStorage)?.setItem(STORAGE_KEY, theme);
  } catch {
    // Changing the appearance still works when persistence is unavailable.
  }
}

export function toggleTheme(theme) {
  return theme === 'dark' ? 'light' : 'dark';
}
