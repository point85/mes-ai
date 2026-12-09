export type RiskValue = { display: string; fraction: number | null };

export function riskFromFraction(fraction: number): RiskValue {
  const percent = fraction * 100;
  const twoPlaces = percent.toFixed(2);
  return {
    display: Math.abs(Number(twoPlaces) - percent) <= Number.EPSILON * Math.max(1, Math.abs(percent)) * 2
      ? twoPlaces : percent.toFixed(4),
    fraction,
  };
}

export function riskFromInput(display: string): RiskValue {
  const value = display === "" ? null : Number(display);
  if (value === null || !Number.isFinite(value)) return { display, fraction: null };
  const [mantissa, exponent = "0"] = value.toString().split("e");
  return { display, fraction: Number(`${mantissa}e${Number(exponent) - 2}`) };
}

export function riskBoundaryNote(risk: RiskValue): string | null {
  if (risk.fraction !== null && risk.fraction > 0 && risk.fraction < 1 &&
      (Number(risk.display) === 0 || Number(risk.display) === 100)) {
    return `Rounded for display; actual value: ${risk.fraction * 100}%.`;
  }
  return null;
}
