import type { LocalModelsState } from "../api/types";
import { locale, tr } from "../lib/texts";
import { GpuTemperature, temperatureText } from "./GpuTemperature";

const gigabytes = (value: number) => value.toLocaleString(locale(), { minimumFractionDigits: 1, maximumFractionDigits: 1 });

function memoryText(used: number | null | undefined, total: number | null | undefined): string | null {
  return used === null || used === undefined || !total ? null
    : tr("interface.host_memory", { used: gigabytes(used), total: gigabytes(total) });
}

// One memory's use with a thin bar; nothing when the host did not report it.
function MemoryUsage({ used, total, name, title }: {
  used: number | null | undefined;
  total: number | null | undefined;
  name: "interface.local_models_ram" | "interface.local_models_vram";
  title: "interface.ram_usage_title" | "interface.vram_usage_title";
}) {
  const text = memoryText(used, total);
  if (text === null || !used || !total) return null;
  const percent = Math.min(100, Math.round((used / total) * 100));
  return (
    <div className="host-figure host-memory" title={tr(title)}>
      <span>{tr(name)}</span>
      <strong>{text}</strong>
      <span className="host-memory-bar" role="progressbar" aria-label={tr(title)}
        aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
        <span style={{ width: `${percent}%` }} />
      </span>
    </div>
  );
}

// The host's GPU temperature, VRAM and RAM in use, at the end of the pool's band; the server sends
// them only to the admin, and each shows only when reported.
export function HostResources({ state }: { state: LocalModelsState }) {
  const none = !state.ramTotalGb && !state.vramTotalGb && state.gpuTemperatureC == null;
  return (
    <div className="host-resources" role="group" aria-label={tr("interface.admin_resources_title")}>
      {none && <p>{tr("interface.admin_resources_none")}</p>}
      <GpuTemperature celsius={state.gpuTemperatureC} />
      <MemoryUsage used={state.vramUsedGb} total={state.vramTotalGb}
        name="interface.local_models_vram" title="interface.vram_usage_title" />
      <MemoryUsage used={state.ramUsedGb} total={state.ramTotalGb}
        name="interface.local_models_ram" title="interface.ram_usage_title" />
    </div>
  );
}

// "GPU 64 °C · VRAM 9,6 / 11,2 GB · RAM 26,1 / 31,7 GB", for the bar that stays on the screen.
export function hostLine(state: LocalModelsState): string {
  const figures = [
    [tr("interface.admin_gpu"), state.gpuTemperatureC == null ? null : temperatureText(state.gpuTemperatureC)],
    [tr("interface.local_models_vram"), memoryText(state.vramUsedGb, state.vramTotalGb)],
    [tr("interface.local_models_ram"), memoryText(state.ramUsedGb, state.ramTotalGb)],
  ];
  return figures.filter(([, value]) => value !== null).map((figure) => figure.join(" ")).join(" · ");
}
