/**
 * Sign-in for the console.
 *
 * The console used to have no gate at all and relied on VITE_API_KEY being
 * baked into the bundle. In a production build that variable is blank on
 * purpose (a key in a JS bundle is a key published to every visitor), so a
 * real deployment had no way to authenticate: every screen rendered 401.
 *
 * Two paths, both validated by the server before a session exists:
 *   - Email + password  -> POST /api/v1/auth/login  (JWT, short-lived)
 *   - API key           -> GET  /api/v1/auth/me     (identity + role from the server)
 *
 * The client never assigns itself a role. Whatever the API says the
 * credential is, that is what the console shows.
 */

import { KeyRound, Mail, Terminal } from "lucide-react";
import { useState, type FormEvent } from "react";

import { useAuth } from "@/lib/auth";

type Mode = "password" | "apikey";

function readableError(err: unknown): string {
  const anyErr = err as { response?: { status?: number; data?: { detail?: unknown } }; message?: string };
  const status = anyErr?.response?.status;
  const detail = anyErr?.response?.data?.detail;
  if (status === 401 || status === 403) return "Those credentials were rejected.";
  if (status === 423) return "This account is locked. Contact your administrator.";
  if (status === 429) return "Too many attempts. Wait a minute and try again.";
  if (typeof detail === "string" && detail) return detail;
  if (anyErr?.message === "Network Error") return "Could not reach the API. Is the server running?";
  return anyErr?.message || "Sign-in failed.";
}

export function SignIn() {
  const { login, loginWithApiKey, loading } = useAuth();
  const [mode, setMode] = useState<Mode>("password");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      if (mode === "password") {
        await login(email.trim(), password);
      } else {
        await loginWithApiKey(apiKey);
      }
    } catch (err) {
      setError(readableError(err));
    }
  };

  const field =
    "w-full rounded-md border border-white/10 bg-[#0d1117] px-3 py-2 text-[13px] text-slate-200 placeholder:text-slate-600 focus:border-cyan-400/50 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400/30";

  return (
    <div className="flex min-h-screen items-center justify-center bg-[#08090c] px-6 text-slate-200 antialiased">
      <div className="w-full max-w-sm">
        <div className="mb-8 flex items-center gap-2 text-[14px] font-medium tracking-tight text-slate-100">
          <Terminal className="h-4 w-4 text-cyan-300" />
          ALDECI
        </div>

        <h1 className="text-[19px] font-medium tracking-tight text-slate-100">Sign in</h1>
        <p className="mt-1 text-[13px] leading-relaxed text-slate-500">
          Your organisation's findings, decisions and evidence. Access is checked by the API on every request.
        </p>

        <div className="mt-6 grid grid-cols-2 gap-1 rounded-md border border-white/8 bg-white/[0.02] p-1 text-[12px]">
          {(
            [
              ["password", "Email & password", Mail],
              ["apikey", "API key", KeyRound],
            ] as const
          ).map(([id, label, Icon]) => (
            <button
              key={id}
              type="button"
              onClick={() => {
                setMode(id);
                setError(null);
              }}
              className={`flex items-center justify-center gap-1.5 rounded px-2 py-1.5 transition ${
                mode === id ? "bg-white/[0.06] text-slate-100" : "text-slate-500 hover:text-slate-300"
              }`}
            >
              <Icon className="h-3.5 w-3.5" />
              {label}
            </button>
          ))}
        </div>

        <form onSubmit={submit} className="mt-5 space-y-3">
          {mode === "password" ? (
            <>
              <label className="block">
                <span className="mb-1 block text-[11px] uppercase tracking-wider text-slate-500">Email</span>
                <input
                  type="email"
                  autoComplete="username"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  className={field}
                />
              </label>
              <label className="block">
                <span className="mb-1 block text-[11px] uppercase tracking-wider text-slate-500">Password</span>
                <input
                  type="password"
                  autoComplete="current-password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className={field}
                />
              </label>
            </>
          ) : (
            <label className="block">
              <span className="mb-1 block text-[11px] uppercase tracking-wider text-slate-500">API key</span>
              <input
                type="password"
                autoComplete="off"
                spellCheck={false}
                required
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                className={`${field} font-mono`}
              />
              <span className="mt-1 block text-[11px] text-slate-600">
                Issued by an administrator under Run the platform → API keys. Your role comes from the key.
              </span>
            </label>
          )}

          {error && (
            <div role="alert" className="rounded-md border border-red-400/20 bg-red-400/[0.06] px-3 py-2 text-[12px] text-red-300">
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={loading}
            className="w-full rounded-md bg-cyan-400/90 px-3 py-2 text-[13px] font-medium text-[#08090c] transition hover:bg-cyan-300 disabled:opacity-50"
          >
            {loading ? "Signing in…" : "Sign in"}
          </button>
        </form>
      </div>
    </div>
  );
}
