const STORAGE_KEY = 'workbench-panels';

export const DEFAULT_PANELS = {
  settingsWidth: 310,
  activityHeight: 260,
  canvasHeight: 520,
};

export function clampSize(value, min, max) {
  return Math.round(Math.min(max, Math.max(min, value)));
}

export function loadPanels(storage) {
  try {
    const saved = JSON.parse((storage ?? globalThis.localStorage)?.getItem(STORAGE_KEY) || '{}');
    return {
      settingsWidth: Number.isFinite(saved?.settingsWidth)
        ? clampSize(saved.settingsWidth, 240, 600) : DEFAULT_PANELS.settingsWidth,
      activityHeight: Number.isFinite(saved?.activityHeight)
        ? clampSize(saved.activityHeight, 160, 1000) : DEFAULT_PANELS.activityHeight,
      canvasHeight: Number.isFinite(saved?.canvasHeight)
        ? Math.round(Math.max(180, saved.canvasHeight)) : DEFAULT_PANELS.canvasHeight,
    };
  } catch {
    return { ...DEFAULT_PANELS };
  }
}

export function savePanels(sizes, storage) {
  try {
    (storage ?? globalThis.localStorage)?.setItem(STORAGE_KEY, JSON.stringify(sizes));
  } catch {
    // Resizing remains available when browser storage is disabled.
  }
}
