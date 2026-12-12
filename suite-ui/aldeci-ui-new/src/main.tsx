import "./lib/safe-storage"; // must stay first: guards blocked localStorage
import "./lib/credential-header"; // mirror X-API-Key into Authorization (proxies strip it)
import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, HashRouter } from "react-router-dom";
import { APP_BASENAME, PORTABLE } from "./lib/app-root";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Toaster } from "sonner";
import App from "./App";
import Console from "./console/Console";
import { AuthProvider } from "@/lib/auth";
import "./styles/globals.css";

/**
 * The console is the product's face. The previous surface (~300 pages, one per
 * engine) is still mounted behind VITE_LEGACY_UI=1 — the same pattern
 * FIXOPS_CORE_MODE uses on the API side, where fixing one loose prefix match
 * took the advertised surface from 455 paths to 308 without deleting anything.
 *
 * Reversible on purpose. Twice this month something that looked dead turned out
 * to be load-bearing: evidence-chain was a fully built chain-of-custody engine
 * that nothing fed, and five "product" test failures were the tests being wrong.
 * A flag survives that kind of mistake; `git rm` under time pressure does not.
 */
const USE_LEGACY_UI = import.meta.env.VITE_LEGACY_UI === "1";
const Router = PORTABLE ? HashRouter : BrowserRouter;

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <Router basename={PORTABLE ? undefined : APP_BASENAME || undefined}>
        <AuthProvider>
          {/* Console renders its own SignIn when no credential is present. Real
              authorization stays in the API, where it is enforced on every request. */}
          {USE_LEGACY_UI ? <App /> : <Console />}
        </AuthProvider>
        <Toaster
          position="bottom-right"
          theme="dark"
          richColors
          closeButton
          toastOptions={{
            style: {
              fontFamily: "var(--font-sans)",
            },
          }}
        />
      </Router>
    </QueryClientProvider>
  </React.StrictMode>
);
