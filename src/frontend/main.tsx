import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { applyDocumentLanguage } from "./lib/texts";
import { legalPageFromHash } from "./lib/legalContent";
import { App } from "./App";
import { LegalPage } from "./components/LegalPage";
import "@fontsource/merienda/800.css";
import "./styles.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: 1, refetchOnWindowFocus: false },
  },
});

applyDocumentLanguage();

// The legal pages are hash routes (#/termeni, #/confidentialitate): no server route is needed and
// they open without starting a session.
function Root() {
  const [page, setPage] = useState(() => legalPageFromHash(window.location.hash));
  useEffect(() => {
    const onChange = () => setPage(legalPageFromHash(window.location.hash));
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  if (page) return <LegalPage page={page} />;
  return (
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Root />
  </StrictMode>,
);
