import { applyDocumentLanguage, setLanguage, useLanguage, tr, type Language } from "./lib/texts";
import { useEffect, useState } from "react";
import { Hero } from "./components/Hero";
import { ChatHistory } from "./components/ChatHistory";
import { Composer } from "./components/Composer";
import { CategoryFilterPanel } from "./components/CategoryFilterPanel";
import { LanguageSelect } from "./components/LanguageSelect";
import { OwnerNotice } from "./components/OwnerNotice";
import { FirstVisitNotice } from "./components/FirstVisitNotice";
import { PrivacyNotice } from "./components/PrivacyNotice";
import { LocalModelsDock } from "./components/LocalModelsDock";
import { useAccess } from "./hooks/useAccess";
import { useConversation } from "./hooks/useConversation";
import { useCategories } from "./hooks/useCategories";
import { useSearchSignals } from "./hooks/useSearchSignals";
import { useStartup } from "./hooks/useStartup";
import { useLearningNotice } from "./hooks/useLearningNotice";
import { useLocalModels } from "./hooks/useLocalModels";
import { LearningNoticeBanner } from "./components/LearningNoticeBanner";
import { useQueryClient } from "@tanstack/react-query";
import { api } from "./api/client";

// The page behind the consent screen. Every data request waits for the access; when it ends, the
// conversation is mounted again from nothing, so no message of the closed one stays on the screen.
export function App() {
  const access = useAccess();
  return <Assistant key={access.epoch} access={access} />;
}

function Assistant({ access }: { access: ReturnType<typeof useAccess> }) {
  const language = useLanguage();
  const queryClient = useQueryClient();
  const [changingLanguage, setChangingLanguage] = useState(false);
  const [languageError, setLanguageError] = useState(false);
  const conversation = useConversation(access.granted);
  const startup = useStartup();
  // While the learning runs the chat is closed for everyone, the administrator included.
  const learning = useLearningNotice(access.granted);
  // The sources are shown only to a session that received the consent.
  const categories = useCategories(startup.ready && access.consented && conversation.isReady);
  const searchSignals = useSearchSignals();
  // The local models window's state says whether the viewer is the administrator (the same query
  // the dock reads, so no request is added).
  const admin = useLocalModels(access.granted).data?.canUnload === true;

  useEffect(() => { applyDocumentLanguage(); }, []);

  const changeLanguage = async (next: Language) => {
    if (next === language) return;
    setChangingLanguage(true);
    setLanguageError(false);
    try {
      // Without access there is no session on the server to tell.
      if (access.granted) await api.changeLanguage(next);
      setLanguage(next);
      conversation.clearBanner();
      await queryClient.invalidateQueries({ queryKey: ["categories"] });
    } catch {
      setLanguageError(true);
    } finally {
      setChangingLanguage(false);
    }
  };

  useEffect(() => {
    const handlePageHide = () => api.unloadSession();
    const handlePageShow = (event: PageTransitionEvent) => {
      if (event.persisted) window.location.reload();
    };
    window.addEventListener("pagehide", handlePageHide);
    window.addEventListener("pageshow", handlePageShow);
    return () => {
      window.removeEventListener("pagehide", handlePageHide);
      window.removeEventListener("pageshow", handlePageShow);
    };
  }, []);

  const languageDisabled = changingLanguage || conversation.isLoading || conversation.isSending
    || conversation.isGenerating || conversation.isReconnecting || !startup.ready;

  const handleSend = (message: string, onAccepted: () => void) => {
    if (!startup.ready || categories.isLoading || changingLanguage) return;
    conversation.clearBanner();
    conversation.sendMessage(message, Array.from(categories.selected), searchSignals.signals, onAccepted);
  };

  return (
    <div id="app-shell">
      {access.known && !(access.granted && access.consented) && (
        <FirstVisitNotice language={language} languageDisabled={languageDisabled} needsCode={!access.granted}
          accessLost={access.lost} onLanguageChange={(next) => void changeLanguage(next)} onAccepted={access.accept} />
      )}
      <Hero documentCount={categories.documentCount ?? conversation.documentCounts?.[language] ?? null}
        conditionCount={categories.conditionCount} herbCount={categories.herbCount} controls={<div className="language-selector">
        <span id="application-language-label">{language === "en" ? "Limbă" : "Language"}</span>
        <LanguageSelect value={language} labelId="application-language-label"
          disabled={languageDisabled} onChange={(next) => void changeLanguage(next)} />
      </div>} />
      {languageError && <p role="alert">{tr("interface.api_unexpected_error")}</p>}
      <div id="conversation-card">
        {startup.message && (
          <div className="startup-notice" role="status">
            {startup.initializing && <span className="loader" aria-hidden="true" />}
            <span>{startup.message}</span>
          </div>
        )}
        {conversation.isLoading ? (
          <p className="loading-notice">{tr("interface.app_loading_conversation")}</p>
        ) : conversation.isError ? (
          <div role="alert" className="loading-notice">
            <p>{conversation.sessionError ?? tr("interface.app_session_load_failed")}</p>
            <button type="button" onClick={conversation.retrySession}>{tr("interface.app_retry")}</button>
          </div>
        ) : (
          <ChatHistory
            history={conversation.history}
            pending={conversation.isSending}
            pendingLabel={conversation.isWaitingForModel ? tr("interface.app_waiting_for_model") : conversation.isLoadingClassifierModel ? tr("interface.app_loading_classifier_model") : conversation.isClassifying ? tr("interface.app_classifying") : conversation.isLoadingEmbeddingModel ? tr("interface.app_loading_embedding_model") : conversation.isSearching ? tr("interface.app_searching") : tr("interface.app_sending_message")}
            onGenerate={conversation.generateReport}
            reportModels={conversation.reportModels}
            defaultReportModel={conversation.defaultReportModel}
            allowedReportModels={conversation.allowedReportModels}
            effortReportModels={conversation.effortReportModels}
            generationLimitDefaults={conversation.generationLimitDefaults}
            reportModelDetails={conversation.reportModelDetails}
            actionsDisabled={learning.inProgress || changingLanguage || !startup.ready || conversation.needsSessionRecovery || conversation.isReconnecting || conversation.isSending || conversation.isGenerating}
            generationFeedback={conversation.generationFeedback}
          />
        )}
        <OwnerNotice message={conversation.banner} />
        {conversation.needsSessionRecovery && (
          <button type="button" className="secondary-button" disabled={conversation.isReconnecting} onClick={conversation.reconnectSession}>
            {conversation.isReconnecting ? tr("interface.app_reconnecting_session") : tr("interface.app_reconnect_session")}
          </button>
        )}
        {learning.inProgress && (
          <LearningNoticeBanner etaSeconds={learning.etaSeconds} activity={learning.activity} queue={learning.queue}
            ingesting={learning.ingesting} />
        )}
        {!conversation.isError && (
          <Composer disabled={learning.inProgress || changingLanguage || !startup.ready || categories.isLoading || conversation.isLoading || conversation.isSending || conversation.isGenerating || conversation.needsSessionRecovery || conversation.isReconnecting} processing={conversation.isSending} onSend={handleSend} admin={admin}
            options={
              <CategoryFilterPanel
                tree={categories.tree}
                selected={categories.selected}
                onChange={categories.setSelected}
                signals={searchSignals.signals}
                onSignalsChange={searchSignals.setSignals}
              />
            } />
        )}
        <PrivacyNotice />
      </div>
      {access.granted && <LocalModelsDock accessExpiresAt={access.expiresAt} />}
    </div>
  );
}
