# Main flows

## Sign in and out
- Start at the console root. Switch between API key and Email & password, then submit valid credentials.
- Expect the overview at the root and Work the queue on a direct triage link. Sign out returns to Sign in.

## Navigate the workspace
- Choose each navigation item or use its digit shortcut. Open the palette with Ctrl+K, find a screen, then dismiss with Escape or select it.
- Expect the matching heading and a data, empty, unavailable or error state. Back and Forward follow history when supported.
- In a portable build, reload the sign-in page and a workflow under `index.html#/console/coverage`. Expect the exact entry file to load, without a server-side fallback. A browser with storage disabled requires sign-in again and then returns to the selected workflow.
- Select Executive and return to Everyone. Check visible items, palette, and shortcuts match the selected view. Use the compact navigation at 375px.

## Review and report
- Open Security overview. Refresh, export the summary, and drill into a severity or an application.
- Expect counts from the same open findings scope as Work the queue, not the default first page. An unavailable source is not zero. Filters can be cleared, and subsequent pages are reachable.
- Select See the verdict and verify the scope matches the reported counts. Track a framework shows controls and gaps; Prove it to an auditor shows evidence availability.

## Govern metadata quality
- Open Governance > Metadata quality with a named analyst account. Preview a field list and freshness limit against all open records. Review includes a count, not just the first page or a saved portfolio.
- Submit a proposal. A different reviewer must preview it and give a reason. Changed inputs require rejection and a fresh proposal. Approval saves aggregate counts for comparison with the next refresh.
- Download JSON as a reader. Reuse a previous decision as a draft, then verify it has not displaced the active policy. Run `npm run build && node e2e/metadata-local.mjs` with Chromium and the Python dependencies installed to check these flows in an isolated database.

## Operate
- Open Bring findings in, Connect systems, Teach it your model, Run the platform and See what we scan. Check the upload controls, integration state, model, platform and capability panels, without submitting new data into a shared tenant.
- Verify no new browser exceptions, horizontal page overflow or missing headings in desktop and mobile layouts. Repeat on the hosted preview.
- Check cloud status after the last response. A missing current score with `no_baseline` means "Needs a source". An error is not proof of an unconfigured tenant; a real score of zero is data.
