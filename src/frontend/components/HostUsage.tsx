import type { LocalModelsState } from "../api/types";
import { locale, tr } from "../lib/texts";

const gigabytes = (value: number) => value.toLocaleString(locale(), { minimumFractionDigits: 1, maximumFractionDigits: 1 });

// One memory's use with a thin bar; nothing when the host did not report it.
function MemoryUsage({ used, total, text, title }: {
  used: number | null | undefined;
  total: number | null | undefined;
  text: "interface.ram_usage" | "interface.vram_usage";
  title: "interface.ram_usage_title" | "interface.vram_usage_title";
}) {
  if (used === null || used === undefined || !total) return null;
  const percent = Math.min(100, Math.round((used / total) * 100));
  return (
    <div className="host-memory" title={tr(title)}>
      <span className="host-memory-text">{tr(text, { used: gigabytes(used), total: gigabytes(total) })}</span>
      <span className="host-memory-bar" role="progressbar" aria-label={tr(title)}
        aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
        <span style={{ width: `${percent}%` }} />
      </span>
    </div>
  );
}

// The host's RAM and VRAM in use, for the administration page's resources card; the server sends
// them only to the admin, and each shows only when reported.
export function HostUsage({ state }: { state: LocalModelsState | undefined }) {
  if (state === undefined) return <span className="loader" aria-hidden="true" />;
  if (!state.ramTotalGb && !state.vramTotalGb) {
    return <p className="local-models-note">{tr("interface.admin_resources_none")}</p>;
  }
  return (
    <div className="host-usage">
      <MemoryUsage used={state.ramUsedGb} total={state.ramTotalGb}
        text="interface.ram_usage" title="interface.ram_usage_title" />
      <MemoryUsage used={state.vramUsedGb} total={state.vramTotalGb}
        text="interface.vram_usage" title="interface.vram_usage_title" />
    </div>
  );
}
