// The Flask page provides the trusted WSGI mount. With Vite's development
// server (or the local Flask launcher), the missing/empty mount means root.
const prefix = document.querySelector('meta[name="waveflow-url-prefix"]')?.getAttribute('content') ?? '';
export const appUrl = (path: string): string => prefix + path;
export const classicUrl = appUrl(prefix ? '/classic/' : '/');

// All API calls include the per-session token when access control is enabled.
const meta = (name: string) => document.querySelector(`meta[name="${name}"]`)?.getAttribute('content') ?? '';
export const csrf = meta('waveflow-csrf');
export const signedInEmail = meta('waveflow-email');
export const accessRole = meta('waveflow-role');
export function apiFetch(path: string, init?: RequestInit): Promise<Response> {
  const headers = new Headers(init?.headers);
  if (csrf) headers.set('X-WaveFlow-CSRF', csrf);
  return fetch(appUrl(path), {...init, headers});
}
