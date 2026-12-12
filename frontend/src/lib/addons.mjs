/** Public add-on settings and presentation shared by editor views. */
import { TYPES, OUTLOOK_APPEARANCE, OUTLOOK_CHOICE, ATTACHMENT_APPEARANCE, ATTACHMENT_CHOICE } from './graph.mjs';

export function addonFor(addons, type) {
  return addons?.find((addon) => addon.id === type);
}

export function stepAppearance(type, addons) {
  if (type === OUTLOOK_CHOICE) return OUTLOOK_APPEARANCE;
  if (type === ATTACHMENT_CHOICE) return ATTACHMENT_APPEARANCE;
  if (Object.hasOwn(TYPES, type)) return TYPES[type];
  const addon = addonFor(addons, type);
  return {
    label: addon?.label ?? type,
    category: 'Processing',
    color: addon ? 'purple' : 'blue',
    symbol: 'code',
  };
}

export function addonDefaults(addon) {
  return Object.fromEntries(addon.settings.flatMap((field) =>
    field.default === undefined ? [] : [[field.key, field.default]]));
}

export function parseAddonField(field, value) {
  if (field.kind === 'checkbox') {
    if (typeof value !== 'boolean') throw new Error(`Choose a value for ${field.label}.`);
    return value;
  }
  if (typeof value !== 'string') throw new Error(`Enter a value for ${field.label}.`);
  if (!value.trim()) {
    if (field.required) throw new Error(`Enter a value for ${field.label}.`);
    if (field.kind === 'select') return undefined;
  }
  if (field.kind === 'select' && !field.options.includes(value)) {
    throw new Error(`Choose an allowed value for ${field.label}.`);
  }
  return value;
}

export function validateAddonSettings(addon, settings) {
  for (const field of addon.settings) {
    if (settings[field.key] === undefined && !field.required) continue;
    parseAddonField(field, settings[field.key]);
  }
}
