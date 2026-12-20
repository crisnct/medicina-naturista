import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";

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

// Level null means all levels; the answer is the fresh state, shown at once.
export function useStartLearning() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ level, includeLower, confirmRemoval, sizes, caution, shutdown, ranking }: {
      level: number | null; includeLower?: boolean; confirmRemoval?: boolean; sizes?: Record<number, number>;
      caution?: boolean; shutdown?: boolean; ranking?: "kge" | "adamic_adar";
    }) => api.startLearning(level, includeLower, confirmRemoval, sizes, caution, shutdown, ranking),
    onSuccess: (state) => queryClient.setQueryData(LEARNING_KEY, state),
  });
}

export function useLearningShutdown() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (shutdown: boolean) => api.setLearningShutdown(shutdown),
    onSuccess: (state) => queryClient.setQueryData(LEARNING_KEY, state),
  });
}

export function useRetryLearning() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => api.retryLearning(),
    onSuccess: (state) => queryClient.setQueryData(LEARNING_KEY, state),
  });
}

export function useStopLearning() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (level: number | null) => api.stopLearning(level),
    onSuccess: (state) => queryClient.setQueryData(LEARNING_KEY, state),
  });
}
