export type RiskBand = "low" | "moderate" | "high" | "critical";

export function nodeRadius(risk: number): number {
  const clamped = Math.min(Math.max(risk, 0), 100);
  return 5 + Math.sqrt(clamped) * 1.6;
}

export function riskBand(risk: number): RiskBand {
  if (risk >= 70) {
    return "critical";
  }
  if (risk >= 45) {
    return "high";
  }
  if (risk >= 20) {
    return "moderate";
  }
  return "low";
}

export function moduleColor(file: string): string {
  let hash = 2166136261;
  for (let index = 0; index < file.length; index += 1) {
    hash ^= file.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  const hue = Math.abs(hash) % 360;
  return "hsl(" + hue + " 62% 58%)";
}

export function formatPercent(share: number): string {
  const clamped = Math.min(Math.max(share, 0), 1);
  return Math.round(clamped * 100) + "%";
}

export function formatNumber(value: number): string {
  if (value >= 1000) {
    return (value / 1000).toFixed(1).replace(/\.0$/, "") + "k";
  }
  return String(Math.round(value));
}
