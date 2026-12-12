/**
 * Storage guard: must be the first import in main.tsx.
 *
 * Hardened browsers (STIG-locked Edge/Chrome profiles, sandboxed iframes,
 * some privacy modes) throw a SecurityError on *read* of window.localStorage.
 * The SPA reads it at module load (auth token, preferences), so one blocked
 * property blanked the whole app. When storage is unavailable we install an
 * in-memory Storage for this tab: the app works, and credentials simply do
 * not persist past a reload -- which is the stricter, correct behaviour for
 * an environment that forbids storage in the first place.
 */
class MemoryStorage implements Storage {
  private m = new Map<string, string>();
  get length(): number {
    return this.m.size;
  }
  clear(): void {
    this.m.clear();
  }
  getItem(k: string): string | null {
    return this.m.has(k) ? (this.m.get(k) as string) : null;
  }
  key(i: number): string | null {
    return Array.from(this.m.keys())[i] ?? null;
  }
  removeItem(k: string): void {
    this.m.delete(k);
  }
  setItem(k: string, v: string): void {
    this.m.set(k, String(v));
  }
}

function usable(name: "localStorage" | "sessionStorage"): boolean {
  try {
    const s = window[name];
    const probe = "__aldeci_probe__";
    s.setItem(probe, "1");
    s.removeItem(probe);
    return true;
  } catch {
    return false;
  }
}

export const STORAGE_PERSISTENT: boolean = typeof window === "undefined" ? true : usable("localStorage");

if (typeof window !== "undefined") {
  for (const name of ["localStorage", "sessionStorage"] as const) {
    if (!usable(name)) {
      try {
        Object.defineProperty(window, name, { value: new MemoryStorage(), configurable: true });
      } catch {
        /* nothing more we can do; callers already guard writes */
      }
    }
  }
}

// Same guard for document.cookie: HTTP clients probe it for XSRF tokens on
// every request. ALDECI authenticates with API keys / bearer tokens, so a
// blocked cookie jar should read as empty, not abort the request.
if (typeof document !== "undefined") {
  let cookieOk = true;
  try {
    void document.cookie;
  } catch {
    cookieOk = false;
  }
  if (!cookieOk) {
    try {
      Object.defineProperty(document, "cookie", {
        get: () => "",
        set: () => undefined,
        configurable: true,
      });
    } catch {
      /* ignore */
    }
  }
}
