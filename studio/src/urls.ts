// The Flask page provides the trusted WSGI mount. With Vite's development
// server (or the local Flask launcher), the missing/empty mount means root.
const prefix = document.querySelector('meta[name="waveflow-url-prefix"]')?.getAttribute('content') ?? '';
export const appUrl = (path: string): string => prefix + path;
export const classicUrl = appUrl(prefix ? '/classic/' : '/');
