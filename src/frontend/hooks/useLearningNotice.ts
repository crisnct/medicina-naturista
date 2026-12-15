import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";

// The learning closes the chat for everyone while it runs (plan 2026-11-30, 5.1): read every few
// seconds and when the window gets the focus, so the chat reopens by itself. A failed reading
// leaves the chat as it was.
export function useLearningNotice(enabled = true) {
  const query = useQuery({
    queryKey: ["learning-notice"],
    queryFn: api.getLearningNotice,
    retry: false,
    enabled,
    refetchInterval: 5000,
    refetchOnWindowFocus: "always",
  });
  return {
    inProgress: query.data?.inProgress === true,
    etaSeconds: query.data?.etaSeconds ?? null,
    activity: query.data?.activity ?? null,
    queue: query.data?.queue ?? [],
    ingesting: query.data?.kind === "ingestion",
  };
}
