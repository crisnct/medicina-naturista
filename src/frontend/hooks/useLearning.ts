import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type { LearningState } from "../api/types";

const LEARNING_KEY = ["learning"];

// The administration page reads the state every few seconds (plan 5.4b); the short state beside
// the chat needs it less often. TanStack Query pauses the interval while the tab is hidden.
export const LEARNING_REFRESH_OPEN_MS = 3000;
export const LEARNING_REFRESH_CLOSED_MS = 15000;

// Only the admin asks: anyone else gets 403.
export function useLearning(open: boolean, enabled = true) {
  return useQuery({
    queryKey: LEARNING_KEY,
    queryFn: ({ signal }) => api.getLearning(signal),
    refetchInterval: open ? LEARNING_REFRESH_OPEN_MS : LEARNING_REFRESH_CLOSED_MS,
    retry: false,
    enabled,
  });
}

// One command of the pool; every command answers with the fresh state, shown at once.
export function useLearningCommand() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (send: () => Promise<LearningState>) => send(),
    onSuccess: (state) => queryClient.setQueryData(LEARNING_KEY, state),
  });
}
