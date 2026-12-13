import { useEffect, useRef, useState, type FormEvent } from "react";
import { createPortal } from "react-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, errorMessage } from "../api/client";
import type { AccessPeriod, AccessUser, AccessUsers } from "../api/types";
import { moment, tr } from "../lib/texts";

const USERS_KEY = ["access-users"];
const MAX_NAME_CHARS = 80; // keep equal to MAX_NAME_CHARS in backend/core/access_codes.py
const PERIODS: AccessPeriod[] = ["1h", "1m", "3m", "1y"];
// What stands in the table for every code: the code itself is only copied, never shown.
const MASK = "*".repeat(17);
const PERIOD_LABELS = {
  "1h": "interface.access_period_1h",
  "1m": "interface.access_period_1m",
  "3m": "interface.access_period_3m",
  "1y": "interface.access_period_1y",
} as const;
const CONFIRM_TEXTS = {
  revoke: "interface.access_confirm_revoke",
  renew: "interface.access_confirm_renew",
  delete: "interface.access_confirm_delete",
} as const;

type Change =
  | { kind: "add"; name: string; period: AccessPeriod }
  | { kind: "renew"; user: AccessUser; period: AccessPeriod }
  | { kind: "revoke" | "delete"; user: AccessUser };

function send(change: Change): Promise<AccessUsers> {
  switch (change.kind) {
    case "add": return api.addAccessUser(change.name, change.period);
    case "renew": return api.renewAccessUser(change.user.id, change.period);
    case "revoke": return api.revokeAccessUser(change.user.id);
    case "delete": return api.deleteAccessUser(change.user.id);
  }
}

function PeriodSelect({ id, value, disabled, onChange }: {
  id: string;
  value: AccessPeriod;
  disabled: boolean;
  onChange: (value: AccessPeriod) => void;
}) {
  return (
    <select id={id} value={value} disabled={disabled}
      onChange={(event) => onChange(event.target.value as AccessPeriod)}>
      {PERIODS.map((period) => <option key={period} value={period}>{tr(PERIOD_LABELS[period])}</option>)}
    </select>
  );
}

function AccessCode({ user }: { user: AccessUser }) {
  const [result, setResult] = useState<"copied" | "failed" | null>(null);
  if (user.code === null) return <span className="learning-note">{tr("interface.access_code_hidden")}</span>;
  const code = user.code;
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setResult("copied");
    } catch {
      setResult("failed");
    }
  };
  return (
    <span className="access-code">
      <span className="access-mask" aria-hidden="true">{MASK}</span>
      <button type="button" className="secondary-button" aria-label={tr("interface.access_copy", { name: user.name })}
        title={tr("interface.access_copy", { name: user.name })} onClick={() => void copy()}>
        <span aria-hidden="true">{result === "copied" ? "✓" : "⧉"}</span>
      </button>
      {result && <span className="learning-note" role="status">
        {result === "copied" ? tr("interface.access_copied") : tr("interface.access_copy_failed")}
      </span>}
    </span>
  );
}

// The admin's popup: the named users, their access codes and until when each is valid. A change
// that stops a code asks once more first.
function AccessDialog({ onClose }: { onClose: () => void }) {
  const client = useQueryClient();
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [name, setName] = useState("");
  const [period, setPeriod] = useState<AccessPeriod>("1m");
  const [confirming, setConfirming] = useState<{ kind: "revoke" | "renew" | "delete"; user: AccessUser } | null>(null);
  const [renewPeriod, setRenewPeriod] = useState<AccessPeriod>("1m");
  // The user just added, marked in the table so that the code to copy is easy to find.
  const [addedId, setAddedId] = useState<number | null>(null);
  const query = useQuery({
    queryKey: USERS_KEY,
    queryFn: ({ signal }) => api.getAccessUsers(signal),
    gcTime: 0,
    retry: false,
  });
  const users = query.data?.users;
  const change = useMutation({
    mutationFn: send,
    onSuccess: (state, sent) => {
      const known = new Set((users ?? []).map((user) => user.id));
      client.setQueryData(USERS_KEY, state);
      setAddedId(sent.kind === "add" ? state.users.find((user) => !known.has(user.id))?.id ?? null : null);
      if (sent.kind === "add") setName("");
    },
    onSettled: () => setConfirming(null),
  });

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (typeof dialog.showModal === "function") dialog.showModal();
    return () => { if (typeof dialog.close === "function") dialog.close(); };
  }, []);

  const add = (event: FormEvent) => {
    event.preventDefault();
    if (name.trim() && !change.isPending) change.mutate({ kind: "add", name: name.trim(), period });
  };
  const ask = (kind: "revoke" | "renew" | "delete", user: AccessUser) => { change.reset(); setConfirming({ kind, user }); };
  const confirm = () => {
    if (!confirming) return;
    change.mutate(confirming.kind === "renew"
      ? { kind: "renew", user: confirming.user, period: renewPeriod }
      : { kind: confirming.kind, user: confirming.user });
  };
  const failure = change.error ?? query.error;

  return createPortal(
    <dialog ref={dialogRef} className="learning-dialog access-dialog" aria-labelledby="access-title"
      onCancel={(event) => { event.preventDefault(); onClose(); }}>
      <header className="learning-dialog-header">
        <h2 id="access-title">{tr("interface.access_title")}</h2>
        <button type="button" className="learning-dialog-close" aria-label={tr("interface.access_close")}
          title={tr("interface.access_close")} onClick={onClose}>×</button>
      </header>
      <div className="learning-scroll">
        {failure && <p className="learning-alert" role="alert">{errorMessage(failure, tr("interface.access_failed"))}</p>}
        <form className="access-add" aria-label={tr("interface.access_add_title")} onSubmit={add}>
          <h3>{tr("interface.access_add_title")}</h3>
          <label htmlFor="access-name">{tr("interface.access_name_label")}</label>
          <input id="access-name" type="text" required maxLength={MAX_NAME_CHARS} autoComplete="off"
            value={name} onChange={(event) => setName(event.target.value)} />
          <label htmlFor="access-period">{tr("interface.access_period_label")}</label>
          <PeriodSelect id="access-period" value={period} disabled={change.isPending} onChange={setPeriod} />
          <button type="submit" className="first-visit-confirm learning-primary" disabled={!name.trim() || change.isPending}>
            {tr("interface.access_add_button")}
          </button>
        </form>
        {confirming && (
          <div className="access-confirm" role="alertdialog" aria-label={tr("interface.access_title")}>
            <p>{tr(CONFIRM_TEXTS[confirming.kind], { name: confirming.user.name })}</p>
            <div className="study-cache-actions">
              {confirming.kind === "renew" && <>
                <label htmlFor="access-renew-period">{tr("interface.access_period_label")}</label>
                <PeriodSelect id="access-renew-period" value={renewPeriod} disabled={change.isPending} onChange={setRenewPeriod} />
              </>}
              <button type="button" className="secondary-button" disabled={change.isPending} onClick={() => setConfirming(null)}>
                {tr("interface.access_cancel")}
              </button>
              <button type="button" className="study-cache-delete" disabled={change.isPending} onClick={confirm}>
                {tr("interface.access_confirm_yes")}
              </button>
            </div>
          </div>
        )}
        {query.isPending && <span className="loader" aria-hidden="true" />}
        {users?.length === 0 && <p className="learning-note">{tr("interface.access_empty")}</p>}
        {users && users.length > 0 && (
          <div className="learning-table-wrap">
            <table className="learning-table access-table">
              <thead>
                <tr>
                  <th scope="col">{tr("interface.access_column_user")}</th>
                  <th scope="col">{tr("interface.access_column_code")}</th>
                  <th scope="col">{tr("interface.access_column_expires")}</th>
                  <th scope="col">{tr("interface.access_column_actions")}</th>
                </tr>
              </thead>
              <tbody>
                {users.map((user) => (
                  <tr key={user.id} className={user.id === addedId ? "access-added" : undefined}>
                    <th scope="row">{user.name}</th>
                    <td><AccessCode key={user.code} user={user} /></td>
                    <td>
                      {moment(user.expiresUtc)}
                      {user.status !== "active" && <strong className="access-ended">
                        {user.status === "expired" ? tr("interface.access_status_expired") : tr("interface.access_status_revoked")}
                      </strong>}
                    </td>
                    <td>
                      <span className="access-actions">
                        {user.status === "active" && <button type="button" className="secondary-button" disabled={change.isPending}
                          onClick={() => ask("revoke", user)}>{tr("interface.access_revoke")}</button>}
                        <button type="button" className="secondary-button" disabled={change.isPending}
                          onClick={() => ask("renew", user)}>{tr("interface.access_renew")}</button>
                        <button type="button" className="secondary-button" disabled={change.isPending}
                          onClick={() => ask("delete", user)}>{tr("interface.access_delete")}</button>
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </dialog>,
    document.body,
  );
}

// The admin's button to the users' access codes, above the multilevel learning one.
export function AccessControl() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" className="learning-button" aria-haspopup="dialog" aria-expanded={open}
        title={tr("interface.access_open")} onClick={() => setOpen(true)}>
        <span aria-hidden="true">🔑</span>
        <span className="learning-button-text">
          <span className="learning-button-title">{tr("interface.access_title")}</span>
          <span className="learning-button-state">{tr("interface.access_subtitle")}</span>
        </span>
      </button>
      {open && <AccessDialog onClose={() => setOpen(false)} />}
    </>
  );
}
