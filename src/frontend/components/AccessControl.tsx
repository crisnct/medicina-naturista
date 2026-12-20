import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, errorMessage } from "../api/client";
import type { AccessPeriod, AccessUser, AccessUsers } from "../api/types";
import { moment, tr } from "../lib/texts";

const USERS_KEY = ["access-users"];
const MAX_NAME_CHARS = 80; // keep equal to MAX_NAME_CHARS in backend/core/access_codes.py
const PERIODS: AccessPeriod[] = ["1h", "1m", "3m", "1y"];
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
const CONFIRM_BUTTONS = {
  revoke: "interface.access_confirm_revoke_yes",
  renew: "interface.access_confirm_renew_yes",
  delete: "interface.access_confirm_delete_yes",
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

// The code itself is only copied, never shown.
function AccessCode({ user, code }: { user: AccessUser; code: string }) {
  const [result, setResult] = useState<"copied" | "failed" | null>(null);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setResult("copied");
    } catch {
      setResult("failed");
    }
  };
  return (
    <>
      <button type="button" className="admin-button admin-button-quiet" aria-label={tr("interface.access_copy", { name: user.name })}
        onClick={() => void copy()}>
        <span role="status">{tr(result === "copied" ? "interface.access_copied" : "interface.access_copy_button")}</span>
      </button>
      {result === "failed" && <span className="access-failed" role="alert">{tr("interface.access_copy_failed")}</span>}
    </>
  );
}

// The named users, read when the administration page opens; the tab shows how many are active.
export function useAccessUsers(enabled = true) {
  return useQuery({
    queryKey: USERS_KEY,
    queryFn: ({ signal }) => api.getAccessUsers(signal),
    gcTime: 0,
    retry: false,
    enabled,
  });
}

// The administration page's tab of the users' access: the named users, their access codes and until
// when each is valid. A change that stops a code asks once more first.
export function AccessPanel() {
  const client = useQueryClient();
  const [name, setName] = useState("");
  const [period, setPeriod] = useState<AccessPeriod>("1m");
  const [confirming, setConfirming] = useState<{ kind: "revoke" | "renew" | "delete"; user: AccessUser } | null>(null);
  const [renewPeriod, setRenewPeriod] = useState<AccessPeriod>("1m");
  // The user just added, marked in the table so that the code to copy is easy to find.
  const [addedId, setAddedId] = useState<number | null>(null);
  const query = useAccessUsers();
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

  return (
      <div className="access-panel">
        {failure && <p className="learning-alert" role="alert">{errorMessage(failure, tr("interface.access_failed"))}</p>}
        <form className="access-add" aria-label={tr("interface.access_add_title")} onSubmit={add}>
          <label className="access-name">
            {tr("interface.access_name_label")}
            <input type="text" required maxLength={MAX_NAME_CHARS} autoComplete="off"
              value={name} onChange={(event) => setName(event.target.value)} />
          </label>
          <label>
            {tr("interface.access_period_label")}
            <PeriodSelect id="access-period" value={period} disabled={change.isPending} onChange={setPeriod} />
          </label>
          <button type="submit" className="admin-button admin-button-solid" disabled={!name.trim() || change.isPending}>
            {tr("interface.access_add_button")}
          </button>
        </form>
        {query.isPending && <span className="loader" aria-hidden="true" />}
        {users?.length === 0 && <p className="learning-note">{tr("interface.access_empty")}</p>}
        {users && users.length > 0 && (
          <ul className="access-users">
            {users.map((user) => (
              <li key={user.id} className={user.id === addedId ? "access-added" : undefined}>
                <div className="access-user">
                  <strong>{user.name}</strong>
                  <span className="access-until">
                    {tr("interface.access_until", { moment: moment(user.expiresUtc) })}
                    {user.status !== "active" && <strong className="access-ended">
                      {user.status === "expired" ? tr("interface.access_status_expired") : tr("interface.access_status_revoked")}
                    </strong>}
                    {user.code === null && <span className="access-hidden">{tr("interface.access_code_hidden")}</span>}
                  </span>
                  <div className="access-actions">
                    {user.code !== null && <AccessCode key={user.code} user={user} code={user.code} />}
                    <button type="button" className="admin-button admin-button-quiet" disabled={change.isPending}
                      aria-label={`${tr("interface.access_renew")}: ${user.name}`}
                      onClick={() => ask("renew", user)}>{tr("interface.access_renew")}</button>
                    {user.status === "active" && (
                      <button type="button" className="admin-button admin-button-quiet" disabled={change.isPending}
                        aria-label={`${tr("interface.access_revoke")}: ${user.name}`}
                        onClick={() => ask("revoke", user)}>{tr("interface.access_revoke")}</button>
                    )}
                    <button type="button" className="admin-button admin-button-quiet admin-button-danger" disabled={change.isPending}
                      aria-label={`${tr("interface.access_delete")}: ${user.name}`}
                      onClick={() => ask("delete", user)}>{tr("interface.access_delete")}</button>
                  </div>
                </div>
                {confirming?.user.id === user.id && (
                  <div className="admin-confirm" role="alertdialog" aria-label={tr(CONFIRM_TEXTS[confirming.kind], { name: user.name })}>
                    <p>{tr(CONFIRM_TEXTS[confirming.kind], { name: user.name })}</p>
                    <div className="admin-actions">
                      {confirming.kind === "renew" && (
                        <label className="access-renew">
                          {tr("interface.access_period_label")}
                          <PeriodSelect id="access-renew-period" value={renewPeriod} disabled={change.isPending} onChange={setRenewPeriod} />
                        </label>
                      )}
                      <button type="button" className="admin-button admin-button-delete" disabled={change.isPending} onClick={confirm}>
                        {tr(CONFIRM_BUTTONS[confirming.kind])}
                      </button>
                      <button type="button" className="admin-button" disabled={change.isPending} onClick={() => setConfirming(null)}>
                        {tr("interface.access_cancel")}
                      </button>
                    </div>
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
  );
}
