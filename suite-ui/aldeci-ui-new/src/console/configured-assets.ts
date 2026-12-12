// The open portfolio contract accepts up to 100 distinct asset parameters.
// A silently truncated list would show the wrong denominator on every screen.
export function parsePortfolio(raw = ""): string[] {
  const assets = Array.from(
    new Set(
      raw
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean),
    ),
  );
  if (assets.length > 100) {
    throw new Error(
      "VITE_PORTFOLIO_ASSETS supports up to 100 distinct IDs. Leave it empty for all tenant assets.",
    );
  }
  return assets;
}
