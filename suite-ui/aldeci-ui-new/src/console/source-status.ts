// The baseline read returns a current score even before a baseline exists.
// Only an explicit null with no baseline means there is no posture data.
// The score endpoint itself returns 503 in that case and some gateways
// strip its JSON body. A transport failure is never evidence of setup state.
export function cloudSourceStatus(data: Record<string, unknown> | null) {
  if (data?.status === "not_configured" || data?.configured === false) return "unconfigured";
  if (data?.status === "no_baseline" && data.current_score === null) return "unconfigured";
  if (data?.status !== "ok" && data?.status !== "no_baseline") return "unreachable";
  const score = data.current_score;
  if (typeof score !== "number" || !Number.isFinite(score) || score < 0 || score > 100) return "unreachable";
  return "active";
}
