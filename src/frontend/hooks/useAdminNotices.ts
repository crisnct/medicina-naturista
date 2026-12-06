import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import type { ChatMessage } from "../api/types";
import { useLanguage } from "../lib/texts";

// The application writes to the admin rarely (a finished run, a failure), so a slow poll is enough;
// a tab that regains focus asks at once.
export const ADMIN_NOTICES_REFRESH_MS = 30000;

// Asks for the application's own messages and appends each to the chat. The server hands every
// message out once, so a reload never repeats it; the read call only records that it was shown.
export function useAdminNotices(enabled: boolean, onNotices: (messages: ChatMessage[]) => void) {
  const language = useLanguage();
  return useQuery({
    queryKey: ["admin-notices", language],
    enabled,
    retry: false,
    refetchInterval: ADMIN_NOTICES_REFRESH_MS,
    refetchOnWindowFocus: "always",
    queryFn: async ({ signal }) => {
      const { notices } = await api.getAdminNotices(language, signal);
      if (notices.length > 0) {
        onNotices(notices.map((notice) => ({ kind: "app_notice", role: "assistant", content: notice.text, language })));
        await Promise.allSettled(notices.map((notice) => api.markAdminNoticeRead(notice.id)));
      }
      return notices.length;
    },
  });
}
