export async function api(path, method = 'GET', data) {
  const response = await fetch(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    ...(data === undefined ? {} : { body: JSON.stringify(data) }),
  });
  const result = await response.json();
  if (!response.ok) {
    const error = new Error(result.error || 'The request could not be completed.');
    error.status = response.status;
    error.code = result.code;
    error.launchId = result.launch_id;
    error.assetIds = result.asset_ids;
    error.issues = Array.isArray(result.issues) ? result.issues : [];
    throw error;
  }
  return result;
}

export function reportUrl(reportId, location = 'local') {
  return `/api/report?report=${encodeURIComponent(reportId)}&location=${location}`;
}

export function outputsUrl(reportId, month, location = 'local', runId, variant) {
  const params = new URLSearchParams({ report: reportId, month, location });
  if (runId) params.set('run_id', runId);
  if (variant) params.set('variant', variant);
  return `/api/outputs?${params}`;
}

export function title(value) {
  return value.replace(/_/g, ' ').replace(/^./, (letter) => letter.toUpperCase());
}
