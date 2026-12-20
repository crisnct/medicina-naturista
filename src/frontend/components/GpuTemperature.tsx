import { useEffect } from "react";
import { locale, tr } from "../lib/texts";

// The GPU temperature's colour band: up to 50 °C green, to 60 yellow, to 70 red, above it a
// pulsing bright red (and an intermittent beep, see useOverheatAlarm).
function temperatureBand(celsius: number): "cool" | "warm" | "hot" | "critical" {
  if (celsius <= 50) return "cool";
  if (celsius <= 60) return "warm";
  if (celsius <= 70) return "hot";
  return "critical";
}

const ALARM_ABOVE_CELSIUS = 70;
const ALARM_INTERVAL_MS = 1000;

// One short beep. The browser may hold the audio context suspended until the page has had a click
// or a key press; resume() then lets the next beep through.
function beep(context: AudioContext) {
  void context.resume();
  const oscillator = context.createOscillator();
  const gain = context.createGain();
  oscillator.type = "square";
  oscillator.frequency.value = 880;
  gain.gain.setValueAtTime(0.08, context.currentTime);
  gain.gain.exponentialRampToValueAtTime(0.0001, context.currentTime + 0.25);
  oscillator.connect(gain).connect(context.destination);
  oscillator.start();
  oscillator.stop(context.currentTime + 0.25);
}

// Above 70 °C a beep about every second, for as long as the page is open and the GPU stays that hot.
function useOverheatAlarm(hot: boolean) {
  useEffect(() => {
    if (!hot) return;
    const context = new AudioContext();
    beep(context);
    const timer = window.setInterval(() => beep(context), ALARM_INTERVAL_MS);
    return () => {
      window.clearInterval(timer);
      void context.close();
    };
  }, [hot]);
}

export const temperatureText = (celsius: number) =>
  tr("interface.gpu_temperature", { temperature: celsius.toLocaleString(locale(), { maximumFractionDigits: 2 }) });

// The host's GPU temperature in a box of its band's colour; nothing when the host did not report it.
export function GpuTemperature({ celsius }: { celsius: number | null | undefined }) {
  useOverheatAlarm(celsius !== null && celsius !== undefined && celsius > ALARM_ABOVE_CELSIUS);
  if (celsius === null || celsius === undefined) return null;
  return (
    <div className={`host-figure gpu-temperature gpu-temperature-${temperatureBand(celsius)}`}
      title={tr("interface.gpu_temperature_title")}>
      <span>{tr("interface.admin_gpu")}</span>
      <strong>{temperatureText(celsius)}</strong>
    </div>
  );
}
