import { useCallback, useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, forgetSession, onAccessRequired, onConsentRequired } from "../api/client";
import type { AccessStatus } from "../api/types";
import { clearConsent, hasValidConsent } from "../lib/consent";

const ACCESS_KEY = ["access"] as const;
const CLOSED: AccessStatus = { granted: false, expiresAt: null };

// Whether this browser may use the application (a valid access code, or the administrator) and
// whether the current terms were accepted in it. No data is asked for before `granted`. The end of
// the access, noticed here or by any refused request, closes the conversation and takes the stored
// consent with it, so the whole consent screen comes back.
export function useAccess() {
  const client = useQueryClient();
  const [consented, setConsented] = useState(hasValidConsent);
  const [lost, setLost] = useState(false);
  // Grows every time the access ends: the page starts again from nothing (see App).
  const [epoch, setEpoch] = useState(0);
  const held = useRef(false);
  const query = useQuery({
    queryKey: ACCESS_KEY,
    queryFn: api.getAccess,
    retry: false,
    // The administrator signs in and out in another tab.
    refetchOnWindowFocus: "always",
    refetchInterval: (current) => current.state.error ? 3000 : false,
  });
  const granted = query.data?.granted === true;

  useEffect(() => onAccessRequired(() => client.setQueryData(ACCESS_KEY, CLOSED)), [client]);
  // The server has no record of the consent this browser kept: the screen asks for it again.
  useEffect(() => onConsentRequired(() => setConsented(false)), []);

  useEffect(() => {
    if (!query.data) return;
    if (query.data.granted) { held.current = true; return; }
    clearConsent();
    setConsented(false);
    if (!held.current) return;
    held.current = false;
    forgetSession();
    setLost(true);
    setEpoch((value) => value + 1);
    // Nothing read with the old access stays in the page's memory.
    client.removeQueries({ predicate: ({ queryKey }) => queryKey[0] !== ACCESS_KEY[0] && queryKey[0] !== "startup" });
  }, [client, query.data]);

  const accept = useCallback((status: AccessStatus | null) => {
    if (status) client.setQueryData(ACCESS_KEY, status);
    setLost(false);
    setConsented(true);
  }, [client]);

  return { known: query.data !== undefined, granted, expiresAt: query.data?.expiresAt ?? null, consented, lost, epoch, accept };
}
