/** Shared report defaults and the corresponding per-workbook choices. */
export const publicationOptions = [
  {
    key: 'mode', field: 'publication_mode', id: 'report-mode', label: 'When inputs are unavailable',
    choices: [
      { value: 'partial', label: 'Generate a partial workbook' },
      { value: 'strict', label: 'Strict · require all connected tables' },
    ],
  },
  {
    key: 'missing_output', field: 'missing_output', id: 'report-missing-output', label: 'Missing template values',
    choices: [
      { value: 'preserve', label: 'Preserve template text' },
      { value: 'blank', label: 'Leave blank' },
      { value: 'error', label: 'Fail report' },
    ],
  },
  {
    key: 'delivery', field: 'delivery_policy', id: 'report-delivery', label: 'Delivery to configured folders',
    choices: [
      { value: 'complete_only', label: 'Complete workbooks only' },
      { value: 'include_partial', label: 'Include partial workbooks' },
    ],
  },
];

export function inheritedLabel(option: typeof publicationOptions[number], settings: any) {
  return (option.choices.find(choice => choice.value === settings?.[option.key]) || option.choices[0]).label;
}
