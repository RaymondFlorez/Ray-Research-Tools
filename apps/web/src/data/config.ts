/**
 * Base URL of the Data Service. Overridable at build time via VITE_API_URL; production
 * images build with `/api` so the web server proxies same-origin (no CORS).
 */
export const API_URL: string = import.meta.env.VITE_API_URL ?? 'http://localhost:8000';
