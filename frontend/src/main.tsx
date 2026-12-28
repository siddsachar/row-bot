import './platform/random-uuid';
import './feature-styles';
import { createBuddySessions } from './features/buddy/buddy-sessions';
import {
  OpenConversationRequests,
  publishBuddyTarget,
} from './features/buddy/BuddyFollow';
import { deviceDrafts } from './api/device-drafts';
import { bindDraftSync } from './draft-sync';
import { shareBuddyVoice } from './features/buddy/living/voice';
import { reloadAfterUpdate } from './api/stale-build';
import { keepNativeLease } from './native-lease';
import { keepAccessSessionRenewed } from './api/access-renewal';
import { explainSlowStart } from './slow-start';
import { watchSignIn } from './api/behind-page';
import { claimLauncherSignIn, forgetSetupCode } from './api/sign-in';
import { createKnowledgeSessions } from './features/knowledge/knowledge-sessions';
import { Component, Suspense, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { createClientController } from './api';
import { selectClientPlatform } from './platform';
import { RuntimeContext } from './runtime';
import { provideLive } from './live';
import {
  noteAppOpen,
  proactiveIO,
  provideProactive,
} from './features/proactive/proactive-state';
import { bindPageLifecycle } from './page-lifecycle';
import { PwaStatus } from './pwa';
import { ThemeProvider } from './ui/theme';
import { OverlayProvider } from './ui/overlays';
import { installInputModality } from './ui/input-modality';
import { installTextSize } from './ui/text-size';
import { keepTypedText } from './ui/keep-typed';
import { setServerTimezone, setServerUtcOffset } from './ui/format';
import { setPlace } from './api/place';
import { setMemoryLimit } from './api/server-memory';
import { EmptyState, ErrorState, Skeleton } from './ui/primitives';
import Workspace, { panelMetrics } from './features/shell/Workspace';
import { loadHomeTab } from './features/shell/Home';
import { EditMenu } from './features/shell/EditMenu';
import DesktopReconnecting from './features/shell/DesktopReconnecting';
import SignedInNotice from './features/shell/SignedInNotice';
import { resourcePanelMetrics } from './features/panels/resource-panel-metrics';
import { createWorkspaceEditSessions } from './features/panels/workspace-edit-sessions';
import { createWorkspaceProcessSessions } from './features/panels/workspace-process-sessions';
import { createWorkspaceImportSessions } from './features/panels/workspace-import-sessions';
import { createWorkspaceUndoSessions } from './features/panels/workspace-undo-sessions';
import { createTaskEditSessions } from './features/tasks/task-edit-sessions';
import {
  createProviderSettingsSessions,
  providerSettingsCallbacks,
} from './features/settings/provider-settings-sessions';
import { createControllerDesignSessions } from './features/panels/artifact-design-controller';
import { createProviderConfigurationOwner } from './features/settings/provider-configuration-owner';
import { createAuthenticatedEditorOwner } from './features/settings/authenticated-editor-owner';
import { DefaultModelSession } from './features/settings/DefaultModelSettings';
import { createCapabilitySettingsSession } from './features/settings/CapabilitySettings';
import { SubscriptionAccountsSession } from './features/settings/SubscriptionAccounts';
import { SubscriptionProbesSession } from './features/settings/SubscriptionProbes';
import { SubscriptionOptionsSession } from './features/settings/SubscriptionOptions';
import { createDocumentRemovals } from './features/knowledge/DocumentRemovals';
import { createRuntimeInstallations } from './features/mcp/RuntimeInstallations';
import { createDocumentQueueSession } from './features/knowledge/DocumentQueuePanel';
import { createDocumentUploadSession } from './features/knowledge/DocumentUploadPanel';
import { createDocumentProcessingSession } from './features/knowledge/DocumentProcessingPanel';
import { createWikiSettingsSession } from './features/knowledge/WikiSettings';
import { createChannelSettingsSession } from './features/settings/ChannelSettings';
import { createPluginSettingsSession } from './features/settings/PluginSettings';
import { createSkillsSettingsSession } from './features/settings/SkillsSettings';
import { createGoalProfileSettingsSession } from './features/settings/GoalProfileSettings';
import { createConversationActionsSession } from './features/settings/ConversationActions';
import { loadedPage } from './features/shell/loaded-page';
import {
  bindActiveConversationSession,
  browserSessionStorage,
} from './active-conversation-session';
import './ui/styles/index.css';
import './later-styles';

// The component gallery is a design-system check for development and fixture
// builds; a production build leaves it out and /primitives is an unknown view.
const Gallery =
  import.meta.env.DEV || import.meta.env.VITE_ENABLE_FIXTURES === '1'
    ? loadedPage(() => import('./features/shell/Gallery'))
    : null;
const BrowserWindow = loadedPage(
  () => import('./features/browser/BrowserWindow'),
);
const LibraryPage = loadedPage(() => import('./features/shell/LibraryPage'));
const ProjectPage = loadedPage(() => import('./features/projects/ProjectPage'));
const ProjectsIndex = loadedPage(
  () => import('./features/projects/ProjectsIndex'),
);
const Onboarding = loadedPage(() => import('./features/shell/Onboarding'));
const SettingRoute = loadedPage(
  () => import('./features/settings/SettingRoute'),
);
const SettingsIndex = loadedPage(
  () => import('./features/settings/SettingsIndex'),
);

function createConversationActionSessions() {
  const sessions = new Map<
    string,
    ReturnType<typeof createConversationActionsSession>
  >();
  let disposed = false;
  return {
    get(conversationId: string) {
      if (disposed || !conversationId) return undefined;
      const existing = sessions.get(conversationId);
      if (existing) {
        sessions.delete(conversationId);
        sessions.set(conversationId, existing);
        return existing;
      }
      if (sessions.size >= 8) {
        const disposable = [...sessions].find(
          ([, session]) => !session.hasRetained(),
        );
        if (!disposable) return undefined;
        disposable[1].dispose();
        sessions.delete(disposable[0]);
      }
      const session = createConversationActionsSession(conversationId);
      sessions.set(conversationId, session);
      return session;
    },
    hasRetained() {
      return (
        !disposed &&
        [...sessions.values()].some((session) => session.hasRetained())
      );
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      sessions.forEach((session) => session.dispose());
      sessions.clear();
    },
  };
}
class RenderBoundary extends Component<
  { children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    return this.state.failed ? (
      <main className="startup-error">
        <ErrorState
          title="The workspace could not open"
          action={
            <a className="button" href="/app-v2/">
              Reload workspace
            </a>
          }
        >
          Try reloading. If this keeps happening, restart Row-Bot.
        </ErrorState>
      </main>
    ) : (
      this.props.children
    );
  }
}
async function start() {
  installInputModality();
  installTextSize();
  keepTypedText();
  // A setup page's sign-in link opened in a browser already signed in: its code leaves the address (A1).
  forgetSetupCode();
  const opened = explainSlowStart(
    document.querySelector('#root [role=status]'),
  );
  // The window or browser the launcher opened signs in before the first handshake (A0).
  await claimLauncherSignIn();
  const query = new URLSearchParams(location.search).get('fixture');
  const fixture = [
    'normal',
    'incompatible',
    'unauthorized',
    'disconnected',
  ].includes(query ?? '')
    ? (query as 'normal' | 'incompatible' | 'unauthorized' | 'disconnected')
    : undefined;
  let fixtureTransport: unknown;
  const controller = await createClientController({
    fixture,
    onFixture: (transport) => {
      fixtureTransport = transport;
    },
  });
  // What is written and not sent survives a reload and a phone closing the app.
  controller.keepDraftsOnDevice(deviceDrafts);
  const disposeActiveConversationSession = bindActiveConversationSession(
    controller,
    location.pathname.replace(/^\/app-v2(?:\/|$)/, '/') || '/',
    browserSessionStorage(),
  );
  const homeTab = loadHomeTab(new URLSearchParams(location.search).get('tab'));
  await controller.start();
  await homeTab;
  opened();
  // Background state reaches the sidebar, Home and Monitor at once (B407).
  provideLive(controller.live);
  // Proactive: opening the window is a break (the day's first brings the brief).
  provideProactive(proactiveIO(controller));
  noteAppOpen(controller);
  let platform = await selectClientPlatform(
    controller,
    controller.getSnapshot().handshake,
    window,
    () => controller.nativeAttestation(),
  );
  // The desktop Buddy follows this window's conversation and shares drafts.
  const unpublishBuddyTarget = publishBuddyTarget(controller, platform);
  const unbindDraftSync = bindDraftSync(controller);
  // The desktop pet listens and lip-syncs to voice in this window.
  const unshareBuddyVoice = shareBuddyVoice();
  // Times saved without an offset are the server's clock; read them with its offset (B341).
  const followServerClock = () => {
    const handshake = controller.getSnapshot().handshake;
    setServerUtcOffset(handshake?.server_utc_offset_minutes);
    setServerTimezone(handshake?.server_timezone);
  };
  followServerClock();
  const unfollowServerClock = controller.subscribe(followServerClock);
  // Where Row-Bot runs, from this browser's side: "this computer" only when it is (U7).
  // A server with a memory limit says so (H12): Voice and Documents say what fits (U8).
  const followPlace = () => {
    const handshake = controller.getSnapshot().handshake;
    setPlace(handshake?.place);
    setMemoryLimit(handshake?.memory_limit_bytes);
  };
  followPlace();
  const unfollowPlace = controller.subscribe(followPlace);
  const unwatchSignIn = watchSignIn(controller);
  const releaseNativeLease = keepNativeLease(controller, platform);
  // A phone or computer signed in by invitation stays signed in (B137).
  const stopAccessRenewal = keepAccessSessionRenewed();
  const workspaceEditSessions = createWorkspaceEditSessions(controller, {
    capacity: 8,
  });
  const workspaceProcessSessions = createWorkspaceProcessSessions(controller);
  const workspaceImportSessions = createWorkspaceImportSessions(controller);
  const workspaceUndoSessions = createWorkspaceUndoSessions(controller);
  const taskEditSessions = createTaskEditSessions(controller, { capacity: 8 });
  const providerSettingsSessions = createProviderSettingsSessions(
    controller,
    () => providerSettingsCallbacks(controller),
    {
      capacity: 4,
      allowProviderId: (id) =>
        /^[a-z0-9_-]{1,64}$/.test(id) ||
        /^custom_openai_[a-z0-9][a-z0-9_-]{0,63}$/.test(id),
    },
  );
  const artifactDesignSessions = createControllerDesignSessions(controller);
  const providerConfigurationOwner =
    createProviderConfigurationOwner(controller);
  const defaultModelOwner = createAuthenticatedEditorOwner(
    controller,
    () => new DefaultModelSession(),
  );
  const capabilitySettingsOwner = createAuthenticatedEditorOwner(
    controller,
    createCapabilitySettingsSession,
  );
  const buddyOwner = createAuthenticatedEditorOwner(controller, () =>
    createBuddySessions(controller),
  );
  const knowledgeOwner = createAuthenticatedEditorOwner(controller, () =>
    createKnowledgeSessions(controller),
  );
  const subscriptionAccountsOwner = createAuthenticatedEditorOwner(
    controller,
    () => new SubscriptionAccountsSession(),
  );
  const subscriptionProbesOwner = createAuthenticatedEditorOwner(
    controller,
    () => new SubscriptionProbesSession(),
  );
  const subscriptionOptionsOwner = createAuthenticatedEditorOwner(
    controller,
    () => new SubscriptionOptionsSession(),
  );
  const runtimeInstallationsOwner = createAuthenticatedEditorOwner(
    controller,
    createRuntimeInstallations,
  );
  const documentRemovalsOwner = createAuthenticatedEditorOwner(controller, () =>
    createDocumentRemovals({
      review: controller.reviewDocumentRemoval,
      reviewRetry: controller.reviewDocumentRemovalRetry,
      execute: controller.executeDocumentRemoval,
      receipt: controller.documentRemovalReceipt,
    }),
  );
  const documentQueueOwner = createAuthenticatedEditorOwner(controller, () =>
    createDocumentQueueSession(controller),
  );
  const documentUploadOwner = createAuthenticatedEditorOwner(controller, () =>
    createDocumentUploadSession(controller),
  );
  const documentProcessingOwner = createAuthenticatedEditorOwner(
    controller,
    () => createDocumentProcessingSession(controller),
  );
  const wikiOwner = createAuthenticatedEditorOwner(controller, () =>
    createWikiSettingsSession(controller, () => platform),
  );
  const channelOwner = createAuthenticatedEditorOwner(
    controller,
    createChannelSettingsSession,
  );
  const pluginOwner = createAuthenticatedEditorOwner(
    controller,
    createPluginSettingsSession,
  );
  const skillsOwner = createAuthenticatedEditorOwner(
    controller,
    createSkillsSettingsSession,
  );
  const goalProfileOwner = createAuthenticatedEditorOwner(
    controller,
    createGoalProfileSettingsSession,
  );
  const conversationActionsOwner = createAuthenticatedEditorOwner(
    controller,
    createConversationActionSessions,
  );
  if (import.meta.env.VITE_ENABLE_FIXTURES === '1') {
    Object.defineProperty(window, '__ROW_BOT_WORKSPACE_METRICS__', {
      value: () => ({ ...resourcePanelMetrics }),
      configurable: true,
    });
  }
  if (import.meta.env.VITE_ENABLE_FIXTURES === '1' && fixtureTransport) {
    if (
      new URLSearchParams(location.search).get('fixturePlatform') === 'fake'
    ) {
      const { createFakePlatform } = await import('./platform/fake');
      platform = createFakePlatform();
    }
    Object.defineProperty(window, '__ROW_BOT_FIXTURE__', {
      value: {
        controller,
        transport: fixtureTransport,
        platform,
        panelMetrics,
      },
      configurable: true,
    });
  }
  createRoot(document.getElementById('root')!).render(
    <ThemeProvider
      saved={controller.getSnapshot().handshake?.appearance}
      save={(choice) => controller.saveAppearance(choice)}
      follow={(show) =>
        controller.live.subscribe('appearance', () => {
          void controller
            .appearance()
            .then(show)
            .catch(() => undefined);
        })
      }
    >
      <PwaStatus />
      <RenderBoundary>
        <RuntimeContext.Provider
          value={{
            controller,
            platform,
            workspaceEditSessions,
            workspaceProcessSessions,
            workspaceImportSessions,
            workspaceUndoSessions,
            taskEditSessions,
            providerSettingsSessions,
            defaultModelOwner,
            capabilitySettingsOwner,
            buddyOwner,
            subscriptionAccountsOwner,
            subscriptionOptionsOwner,
            subscriptionProbesOwner,
            runtimeInstallationsOwner,
            documentRemovalsOwner,
            documentQueueOwner,
            documentUploadOwner,
            documentProcessingOwner,
            wikiOwner,
            channelOwner,
            pluginOwner,
            skillsOwner,
            goalProfileOwner,
            conversationActionsOwner,
            knowledgeOwner,
            providerConfigurationOwner,
            artifactDesignSessions,
          }}
        >
          <BrowserRouter basename="/app-v2">
            <OverlayProvider>
              <OpenConversationRequests />
              <EditMenu />
              <DesktopReconnecting platform={platform} />
              <SignedInNotice />
              <Suspense fallback={<Skeleton label="Opening workspace" />}>
                <Routes>
                  <Route
                    path="browser/:conversationId"
                    element={<BrowserWindow />}
                  />
                  <Route path="/" element={<Workspace />}>
                    <Route
                      path="conversations/:conversationId"
                      element={null}
                    />
                    {Gallery && (
                      <Route path="primitives" element={<Gallery />} />
                    )}
                    <Route path="library" element={<LibraryPage />} />
                    <Route path="projects" element={<ProjectsIndex />} />
                    <Route
                      path="projects/:projectId"
                      element={<ProjectPage />}
                    />
                    <Route path="setup" element={<Onboarding />} />
                    <Route path="settings" element={<SettingsIndex />} />
                    <Route
                      path="tasks"
                      element={<Navigate to="/?tab=workflows" replace />}
                    />
                    <Route
                      path="settings/:setting/*"
                      element={<SettingRoute />}
                    />
                    <Route
                      path="*"
                      element={
                        <EmptyState
                          title="View not found"
                          action={
                            <a className="button" href="/app-v2/">
                              Return to conversation
                            </a>
                          }
                        >
                          This view is not available.
                        </EmptyState>
                      }
                    />
                  </Route>
                </Routes>
              </Suspense>
            </OverlayProvider>
          </BrowserRouter>
        </RuntimeContext.Provider>
      </RenderBoundary>
    </ThemeProvider>,
  );
  const hasUnsavedDraft = () =>
    controller.hasUnsavedDraft() ||
    workspaceEditSessions.hasRetained() ||
    workspaceProcessSessions.hasRetained() ||
    workspaceImportSessions.hasRetained() ||
    workspaceUndoSessions.hasRetained() ||
    taskEditSessions.hasRetained() ||
    providerSettingsSessions.hasRetained() ||
    defaultModelOwner.hasRetained() ||
    capabilitySettingsOwner.hasRetained() ||
    buddyOwner.hasRetained() ||
    subscriptionAccountsOwner.hasRetained() ||
    subscriptionOptionsOwner.hasRetained() ||
    subscriptionProbesOwner.hasRetained() ||
    runtimeInstallationsOwner.hasRetained() ||
    documentRemovalsOwner.hasRetained() ||
    documentQueueOwner.hasRetained() ||
    documentUploadOwner.hasRetained() ||
    documentProcessingOwner.hasRetained() ||
    wikiOwner.hasRetained() ||
    channelOwner.hasRetained() ||
    pluginOwner.hasRetained() ||
    skillsOwner.hasRetained() ||
    goalProfileOwner.hasRetained() ||
    conversationActionsOwner.hasRetained() ||
    knowledgeOwner.hasRetained() ||
    providerConfigurationOwner.hasRetained() ||
    artifactDesignSessions.hasRetained();
  const reload = reloadAfterUpdate();
  // Never over something the person typed: the page then says what failed.
  controller.onRefusedAnswer = () => {
    if (!hasUnsavedDraft()) void reload();
  };
  bindPageLifecycle({
    setOnline: (value) => controller.setOnline(value),
    hasUnsavedDraft,
    dispose: () => {
      workspaceEditSessions.dispose();
      workspaceProcessSessions.dispose();
      workspaceImportSessions.dispose();
      workspaceUndoSessions.dispose();
      taskEditSessions.dispose();
      providerSettingsSessions.dispose();
      defaultModelOwner.dispose();
      capabilitySettingsOwner.dispose();
      buddyOwner.dispose();
      subscriptionAccountsOwner.dispose();
      subscriptionOptionsOwner.dispose();
      subscriptionProbesOwner.dispose();
      runtimeInstallationsOwner.dispose();
      documentRemovalsOwner.dispose();
      documentQueueOwner.dispose();
      documentUploadOwner.dispose();
      documentProcessingOwner.dispose();
      wikiOwner.dispose();
      channelOwner.dispose();
      pluginOwner.dispose();
      skillsOwner.dispose();
      goalProfileOwner.dispose();
      conversationActionsOwner.dispose();
      knowledgeOwner.dispose();
      providerConfigurationOwner.dispose();
      artifactDesignSessions.dispose();
      disposeActiveConversationSession();
      unpublishBuddyTarget();
      unbindDraftSync();
      unshareBuddyVoice();
      unfollowServerClock();
      unfollowPlace();
      unwatchSignIn();
      releaseNativeLease();
      stopAccessRenewal();
      controller.dispose();
    },
  });
}
void start().catch(() => {
  const root = document.getElementById('root')!;
  root.replaceChildren();
  const message = document.createElement('p');
  message.textContent =
    'The workspace could not start. Reload the page to try again.';
  // A start that fails is usually a connection problem: reload, never
  // another app (B110).
  const reload = document.createElement('button');
  reload.type = 'button';
  reload.className = 'button';
  reload.textContent = 'Reload';
  reload.addEventListener('click', () => window.location.reload());
  root.append(message, reload);
});
