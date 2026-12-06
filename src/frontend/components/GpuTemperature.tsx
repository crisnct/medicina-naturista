import { locale, tr } from "../lib/texts";

// The GPU temperature's colour band: up to 50 °C green, to 60 yellow, to 70 red, above it a
// pulsing bright red.
function temperatureBand(celsius: number): "cool" | "warm" | "hot" | "critical" {
  if (celsius <= 50) return "cool";
  if (celsius <= 60) return "warm";
  if (celsius <= 70) return "hot";
  return "critical";
}

// The host's GPU temperature as a coloured band; nothing when the host did not report it.
export function GpuTemperature({ celsius }: { celsius: number | null | undefined }) {
  if (celsius === null || celsius === undefined) return null;
  return (
    <div className={`gpu-temperature gpu-temperature-${temperatureBand(celsius)}`}
      title={tr("interface.gpu_temperature_title")}>
      <span aria-hidden="true">🌡️</span>
      {tr("interface.gpu_temperature", { temperature: celsius.toLocaleString(locale(), { maximumFractionDigits: 2 }) })}
    </div>
  );
}
