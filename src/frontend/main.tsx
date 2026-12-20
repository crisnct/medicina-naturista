import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { applyDocumentLanguage } from "./lib/texts";
import { legalPageFromHash } from "./lib/legalContent";
import { isAdminHash } from "./lib/adminPage";
import { App } from "./App";
import { AdminPage } from "./components/AdminPage";
import { LegalPage } from "./components/LegalPage";
import "@fontsource/merienda/800.css";
import "./styles.css";
import "./admin.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: 1, refetchOnWindowFocus: false },
  },
});

applyDocumentLanguage();

// The legal pages and the administration page are hash routes (#/termeni, #/confidentialitate,
// #/admin): no server route is needed and they open without starting a session.
function Root() {
  const [hash, setHash] = useState(() => window.location.hash);
  useEffect(() => {
    const onChange = () => setHash(window.location.hash);
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  const page = legalPageFromHash(hash);
  if (page) return <LegalPage page={page} />;
  if (isAdminHash(hash)) {
    return (
      <QueryClientProvider client={queryClient}>
        <AdminPage />
      </QueryClientProvider>
    );
  }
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
