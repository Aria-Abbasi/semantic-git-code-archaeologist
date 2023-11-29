import { describe, expect, it } from "vitest";
import {
  formatNumber,
  formatPercent,
  moduleColor,
  nodeRadius,
  riskBand,
} from "./scale";

describe("scale helpers", () => {
  it("grows node radius with risk inside a bounded range", () => {
    expect(nodeRadius(0)).toBe(5);
    expect(nodeRadius(25)).toBeGreaterThan(nodeRadius(9));
    expect(nodeRadius(250)).toBe(nodeRadius(100));
    expect(nodeRadius(100)).toBeLessThanOrEqual(21);
  });

  it("buckets risk into stable bands", () => {
    expect(riskBand(0)).toBe("low");
    expect(riskBand(19.9)).toBe("low");
    expect(riskBand(20)).toBe("moderate");
    expect(riskBand(44.9)).toBe("moderate");
    expect(riskBand(45)).toBe("high");
    expect(riskBand(70)).toBe("critical");
  });

  it("derives a deterministic colour per module", () => {
    expect(moduleColor("src/core.py")).toBe(moduleColor("src/core.py"));
    expect(moduleColor("src/core.py")).toMatch(/^hsl\(\d+ 62% 58%\)$/);
    expect(moduleColor("src/core.py")).not.toBe(moduleColor("src/report.py"));
  });

  it("formats shares and counts for the dashboard", () => {
    expect(formatPercent(0.615)).toBe("62%");
    expect(formatPercent(2)).toBe("100%");
    expect(formatNumber(999)).toBe("999");
    expect(formatNumber(1500)).toBe("1.5k");
    expect(formatNumber(2000)).toBe("2k");
  });
});
