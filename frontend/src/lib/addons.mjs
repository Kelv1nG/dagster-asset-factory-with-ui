/** Public add-on settings and presentation shared by editor views. */
import { API_CHOICE, API_APPEARANCE, STAGE_LABELS, STAGES, TYPES, OUTLOOK_APPEARANCE, OUTLOOK_CHOICE, ATTACHMENT_APPEARANCE, ATTACHMENT_CHOICE } from './graph.mjs';

export function addonFor(addons, type) {
  return addons?.find((addon) => addon.id === type);
}

export function nodeType(node) {
  return node?.type === 'source' && node.settings.addon ? node.settings.addon.id : node?.type;
}

export function nodeAppearance(node, addons) {
  if (node.settings.api) return API_APPEARANCE;
  if (node.settings.outlook) return OUTLOOK_APPEARANCE;
  if (node.settings.attachment) return ATTACHMENT_APPEARANCE;
  const type = nodeType(node);
  if (node.type === 'source' && node.settings.addon) {
    return { ...TYPES.source, card: undefined, label: addonFor(addons, type)?.label ?? type };
  }
  return stepAppearance(type, addons);
}

export function stepAppearance(type, addons) {
  if (type === API_CHOICE) return API_APPEARANCE;
  if (type === OUTLOOK_CHOICE) return OUTLOOK_APPEARANCE;
  if (type === ATTACHMENT_CHOICE) return ATTACHMENT_APPEARANCE;
  if (Object.hasOwn(TYPES, type)) return TYPES[type];
  const addon = addonFor(addons, type);
  if (addon?.kind === 'source') return { ...TYPES.source, label: addon.label };
  return {
    label: addon?.label ?? type,
    category: STAGE_LABELS.processed,
    color: addon ? 'purple' : 'blue',
    symbol: 'code',
  };
}

export function groupedChoices(addons) {
  const ids = ['source', OUTLOOK_CHOICE, ATTACHMENT_CHOICE, API_CHOICE,
    ...Object.keys(TYPES).filter(id => id !== 'source'), ...addons.map(addon => addon.id)];
  const choices = ids.map(id => ({ id, ...stepAppearance(id, addons) }));
  return STAGES.map(stage => ({ stage, choices: choices.filter(choice => choice.category === stage) }));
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
