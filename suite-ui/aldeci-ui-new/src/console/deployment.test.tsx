import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { resolveApiBase } from "../lib/app-root";
import { parsePortfolio } from "./configured-assets";
import { Verdict } from "./primitives";

describe("Console deployment boundaries", () => {
  it("keeps the mount directory for an unconfigured same-origin API", () => {
    const root = new URL("https://portal.example/teams/aldeci/");
    expect(resolveApiBase("", root)).toBe("https://portal.example/teams/aldeci");
    expect(resolveApiBase("backend", root)).toBe("https://portal.example/teams/aldeci/backend");
    expect(resolveApiBase("/", root)).toBe("https://portal.example");
    expect(resolveApiBase("https://api.example/", root)).toBe("https://api.example");
    expect(resolveApiBase("", new URL("https://portal.example/"))).toBe("https://portal.example");
  });

  it("deduplicates configured assets and never silently drops a project", () => {
    const ids = Array.from({ length: 100 }, (_, i) => "app-" + i);
    expect(parsePortfolio()).toEqual([]);
    expect(parsePortfolio(ids.join(",") + ", app-2, ")).toEqual(ids);
    expect(() => parsePortfolio(ids.join(",") + ",app-100")).toThrow("100 distinct");
  });

  it("displays unfamiliar verdict labels instead of a blank badge", () => {
    render(<Verdict verdict="toString" />);
    expect(screen.getByText("toString")).toBeInTheDocument();
  });
});
