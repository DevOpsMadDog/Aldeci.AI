/**
 * Where this SPA is mounted, captured once at load.
 *
 * Enterprises run ALDECI behind reverse proxies at a sub-path
 * (https://portal.example.mil/aldeci/), not only at "/". Build with
 * VITE_BASE=./ for such deployments; every absolute URL the app writes
 * (history entries, API base, router basename) is then derived from the
 * directory the app was first loaded from. With the default base "/" this
 * resolves to the origin root, so nothing changes for root deployments.
 */
const href = typeof window !== "undefined" ? window.location.href : "http://localhost/";

export const APP_ROOT: URL = new URL(import.meta.env.BASE_URL || "/", href);

// Static hosts and proxies often land on ".../index.html"; the router would
// treat that file name as a route and show a 404. Normalise it to the
// directory before the router reads the location.
if (typeof window !== "undefined" && /\/index\.html$/.test(window.location.pathname)) {
  try {
    window.history.replaceState(
      window.history.state,
      "",
      window.location.pathname.replace(/index\.html$/, "") + window.location.search + window.location.hash,
    );
  } catch {
    /* sandboxed frames may reject history writes */
  }
}

/** Router basename without a trailing slash ("" for root deployments). */
export const APP_BASENAME: string = APP_ROOT.pathname.replace(/\/$/, "");

/** Resolve a configured API base: absolute URLs pass through, relative ones
 * (e.g. "api" or a reverse-proxy path) are taken relative to APP_ROOT. */
export function resolveApiBase(base: string): string {
  if (!base) return APP_ROOT.origin;
  if (/^https?:\/\//i.test(base)) return base.replace(/\/$/, "");
  return new URL(base, APP_ROOT).href.replace(/\/$/, "");
}
