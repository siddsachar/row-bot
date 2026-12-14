import { SandboxSettings } from './SandboxSettings';
import { StorageSettings } from './StorageSettings';
import BuddySurface, { BuddyStatusCard } from '../buddy/BuddySurface';
import { Lightbulb } from 'lucide-react';
import { usePhone } from '../../ui/on-your-computer';
import { PhoneLinkRow } from './PhoneSettingsList';
import {
  useCallback,
  useEffect,
  useEffectEvent,
  useMemo,
  useRef,
  useState,
} from 'react';
import {
  Link,
  Navigate,
  useNavigate,
  useParams,
  useSearchParams,
  useLocation,
} from 'react-router-dom';
import { useClientState, useOnThisComputer, useRuntime } from '../../runtime';
import type { SettingsSnapshot } from '../../api/types';
import { clientError } from '../../api/errors';
import { Button, EmptyState, ErrorState, Skeleton } from '../../ui/primitives';
import { ModalTask } from '../../ui/overlays';
import {
  AGENT_PROFILE_SETTINGS,
  CONNECTION_PAGES,
  connectionHref,
  legacyIntegrationHref,
  resolveSetting,
  settingsHref,
  THREAD_SETTINGS,
} from './model';
import Preferences from './Preferences';
import LearningSettings from '../learning/LearningSettings';
import ProactiveSettings from './ProactiveSettings';
import PaymentsSettings from './PaymentsSettings';
import ActivitySettings from './ActivitySettings';
import ApprovalRulesSettings from './ApprovalRulesSettings';
import { useLearning } from '../learning/learning-state';
import AppearanceSettings from './Appearance';
import ProviderStatus from './ProviderStatus';
import ToolCatalog from './ToolCatalog';
import CustomToolsSettings from './CustomToolsSettings';
import MemorySettings from './MemorySettings';
import { memoryImportIO } from '../knowledge/memory-import-io';
import MemoryImportDialog from '../knowledge/MemoryImportDialog';
import { memoryReviewIO } from '../knowledge/memory-review-io';
import DocumentsCatalog from './DocumentsCatalog';
import ProviderConfiguration from './ProviderConfiguration';
import ProviderSettingsPanel from './ProviderSettingsPanel';
import ModelsPanel from './ModelsPanel';
import CapabilitySettings from './CapabilitySettings';
import SubscriptionAccounts from './SubscriptionAccounts';
import SubscriptionOptions from './SubscriptionOptions';
import DocumentRemovalsPanel from '../knowledge/DocumentRemovals';
import { DocumentQueuePanel } from '../knowledge/DocumentQueuePanel';
import { DocumentUploadPanel } from '../knowledge/DocumentUploadPanel';
import {
  DocumentProcessingPanel,
  SETTINGS_PROCESSING_SCOPE,
} from '../knowledge/DocumentProcessingPanel';
import { batchTitle } from '../knowledge/document-words';
import ChannelSettings from './ChannelSettings';
import { SETTINGS_CHANGED } from '../shell/palette-switches';
import PluginSettings from './PluginSettings';
import SkillsSettings from './SkillsSettings';
import AppsArea from '../apps/AppsArea';
import SkillsWhileChatting from './SkillsWhileChatting';
import { resolveSettingsConversation } from './SettingsConversationPicker';
import Phase4RetainedSettings, {
  type Phase4RetainedSetting,
} from './Phase4RetainedSettings';
import { SettingsDangerZone, DangerAction, SettingsGroup } from './anatomy';
import { useWorkspaceActions } from '../shell/workspace-actions';
import SettingsShell from './SettingsShell';
import AccessConnect from './AccessConnect';
import AccessDevices from './AccessDevices';
import DeviceNotifications from './DeviceNotifications';
import AccessNetwork from './AccessNetwork';
import AccessTailscale from './AccessTailscale';
import ConnectedPrivacy from './InstallCount';
import HostedByCard from './HostedByCard';
import { pickSettingsFolder } from './settings-folder';
import {
  AccountsSnapshotPanel,
  DocumentEmbeddingSnapshot,
  DocumentModelSetting,
  DreamCycleGroup,
  StartPublicLink,
  ToolConfigurationSnapshot,
  ToolOffering,
  ToolSettingsUnreadable,
  TrackerDangerAction,
  UtilitiesSnapshotPanel,
  voiceCanSpeak,
  type SettingsMutationIO,
  type SettingsPage,
  SettingsDraftOwner,
} from './SettingsSnapshotPanels';

/** Saved defaults for one page, when the server reports them. */
function settingsDefaults(snapshot: SettingsSnapshot, page: SettingsPage) {
  return snapshot.defaults?.[page];
}

/** Which saved-settings page each leaf reads and writes. */
const snapshotPages: Partial<Record<string, SettingsPage>> = {
  voice: 'voice',
  system: 'system',
  access: 'system',
  tracker: 'tracker',
  documents: 'documents',
  tools: 'tools',
  preferences: 'preferences',
  updates: 'preferences',
  data: 'preferences',
  knowledge: 'knowledge',
};

/**
 * Settings › Agent profiles became the sidebar's Agents dialog (B260): an
 * old link opens that dialog over the workspace.
 */
function AgentProfilesMoved() {
  const open = useWorkspaceActions()?.openAgentProfiles;
  const openDialog = useEffectEvent(() => open?.(null));
  useEffect(() => openDialog(), []);
  return <Navigate to="/" replace />;
}

export default function SettingRoute() {
  const { setting = 'preferences', '*': item = '' } = useParams();
  const navigate = useNavigate();
  const onThisComputer = useOnThisComputer();
  const [search, setSearch] = useSearchParams();
  const location = useLocation();
  const phone = usePhone();
  const leaf = resolveSetting(setting);
  const {
    controller,
    platform,
    providerSettingsSessions,
    providerConfigurationOwner,
    defaultModelOwner,
    capabilitySettingsOwner,
    subscriptionAccountsOwner,
    subscriptionOptionsOwner,
    documentRemovalsOwner,
    documentQueueOwner,
    documentUploadOwner,
    documentProcessingOwner,
    wikiOwner,
    channelOwner,
    pluginOwner,
    skillsOwner,
    knowledgeOwner,
  } = useRuntime();
  const state = useClientState();
  const learningIo = useLearning();
  const importIO = useMemo(() => memoryImportIO(controller), [controller]);
  // Data's Import memories (audit #9): the same dialog as Memory's.
  const [importingMemories, setImportingMemories] = useState(false);
  const reviewIO = useMemo(() => memoryReviewIO(controller), [controller]);
  const session = state.handshake?.client_session_id ?? '';
  const settingsDrafts = useRef({
    session,
    owner: new SettingsDraftOwner(),
  });
  if (settingsDrafts.current.session !== session)
    settingsDrafts.current = {
      session,
      owner: new SettingsDraftOwner(),
    };
  const [processingSelectionError, setProcessingSelectionError] = useState('');
  // Settings processes on its own, never through whichever chat was open last.
  const processBatch = (
    batch: Parameters<typeof batchTitle>[0] & { revision: string },
  ) => {
    try {
      documentProcessingOwner
        ?.get()
        ?.select(
          SETTINGS_PROCESSING_SCOPE,
          batch.id,
          batch.revision,
          batchTitle(batch),
        );
      setProcessingSelectionError('');
    } catch {
      setProcessingSelectionError(
        'Check processing before choosing another batch.',
      );
    }
  };
  // "Add and process" (F26): once the queue lists the new batch, open its
  // processing review. The queue is already being read again for the upload,
  // so wait for that read rather than starting a second one.
  const processWhenListed = (batchId: string) => {
    const queue = documentQueueOwner?.get();
    if (!queue) return;
    const listed = () =>
      queue.session
        .getSnapshot()
        .batches?.items.find((item) => item.id === batchId);
    let done = false;
    let again: number | undefined;
    let stop = () => {};
    const finish = () => {
      done = true;
      window.clearTimeout(again);
      stop();
    };
    const open = () => {
      if (done) return true;
      const batch = listed();
      if (!batch) return false;
      // A batch still staging gets a new revision when it settles, so its
      // review would be refused as "the documents list changed" (B421). The
      // queue doesn't poll a staging batch, so read it again until it settles.
      if (batch.status === 'staging') {
        again ??= window.setTimeout(() => {
          again = undefined;
          if (!done) void queue.session.load().catch(() => undefined);
        }, 1_000);
        return false;
      }
      finish();
      processBatch(batch);
      showYourDocuments();
      return true;
    };
    if (open()) return;
    stop = queue.session.subscribe(() => void open());
    void queue.session.load().catch(() => undefined);
    window.setTimeout(finish, 30_000);
  };
  const showYourDocuments = () =>
    document
      .querySelector('[data-setting-anchor="your-documents"]')
      ?.scrollIntoView?.({ behavior: 'smooth', block: 'start' });
  const [selectedSubscription, setSelectedSubscription] = useState<{
    provider: string;
    action: 'connect' | 'manage' | 'disconnect';
    expired: boolean;
    connected: boolean;
  } | null>(null);
  const [selectedSubscriptionOption, setSelectedSubscriptionOption] =
    useState('');
  const [selectedCustomCredential, setSelectedCustomCredential] = useState('');
  const [endpointCredentialRefresh, setEndpointCredentialRefresh] = useState<
    { providerId: string; token: number; session: string } | undefined
  >();
  const [providerReload, setProviderReload] = useState(0);
  // Add a provider › Your server opens the custom endpoint dialog.
  const [addServer, setAddServer] = useState(0);
  // The server type Add a provider chose (LM Studio, vLLM, llama.cpp), if any.
  const [serverType, setServerType] = useState('');
  const [loadedSettingsSnapshot, setLoadedSettingsSnapshot] = useState<{
    session: string;
    snapshot: SettingsSnapshot;
  } | null>(null);
  const settingsSnapshot =
    loadedSettingsSnapshot?.session === session
      ? loadedSettingsSnapshot.snapshot
      : null;
  const [settingsSnapshotLoading, setSettingsSnapshotLoading] = useState(true);
  const [settingsSnapshotError, setSettingsSnapshotError] = useState('');
  const [settingsSnapshotReload, setSettingsSnapshotReload] = useState(0);
  // A switch turned from ⌘K: show it as saved.
  useEffect(() => {
    const changed = () => setSettingsSnapshotReload((value) => value + 1);
    window.addEventListener(SETTINGS_CHANGED, changed);
    return () => window.removeEventListener(SETTINGS_CHANGED, changed);
  }, []);
  const [knowledgeRefresh, setKnowledgeRefresh] = useState(0);
  const [devicesReload, setDevicesReload] = useState(0);
  // A removal in progress (retained by its owner) keeps its Danger zone open.
  const [documentDangerOpen, setDocumentDangerOpen] = useState(() =>
    Boolean(documentRemovalsOwner?.get()?.getSnapshot().selected),
  );
  const requestedConversationId = search.get('conversation');
  const settingsConversationId = resolveSettingsConversation(
    state.conversations,
    requestedConversationId,
    state.selectedConversationId,
  );

  useEffect(() => {
    const abort = new AbortController();
    setSettingsSnapshotLoading(true);
    setSettingsSnapshotError('');
    void controller.settingsSnapshot(abort.signal).then(
      (snapshot) => {
        if (!abort.signal.aborted) {
          setLoadedSettingsSnapshot({ session, snapshot });
          setSettingsSnapshotLoading(false);
        }
      },
      (cause) => {
        if (!abort.signal.aborted) {
          setSettingsSnapshotError(clientError(cause).message);
          setSettingsSnapshotLoading(false);
        }
      },
    );
    return () => abort.abort();
  }, [
    controller,
    session,
    settingsSnapshotReload,
    state.handshake?.server_epoch,
  ]);
  // Settings › Memory's "Delete all" is reviewed against this catalog (B264).
  const loadKnowledgeCatalog = useCallback(
    (signal?: AbortSignal) =>
      controller.savedEntities('', undefined, undefined, signal),
    [controller],
  );
  if (THREAD_SETTINGS.has(setting.toLowerCase())) {
    // Goals belong to one conversation: open it, where Context shows them.
    const conversation =
      resolveSettingsConversation(
        state.conversations,
        requestedConversationId,
        state.selectedConversationId,
      ) ?? '';
    return (
      <Navigate
        to={
          conversation
            ? `/conversations/${encodeURIComponent(conversation)}`
            : '/'
        }
        replace
      />
    );
  }
  if (AGENT_PROFILE_SETTINGS.has(setting.toLowerCase()))
    return <AgentProfilesMoved />;
  if (CONNECTION_PAGES.has(setting.toLowerCase()))
    // Accounts and channels are apps now: their old links open the app.
    return <Navigate to={connectionHref(setting, location.hash)} replace />;
  if (!leaf) return <Navigate to="/settings/models" replace />;
  if (leaf.id !== setting.toLowerCase()) {
    // Legacy ids and moved pages land on their new home (and row).
    if (['integrations', 'plugins', 'mcp'].includes(setting.toLowerCase()))
      return (
        <Navigate to={legacyIntegrationHref(search, location.hash)} replace />
      );
    const target = settingsHref(setting, location.hash) ?? leaf.href;
    const [pathQuery, hash] = target.split('#');
    const [path, defaults] = pathQuery.split('?');
    const merged = new URLSearchParams(defaults);
    search.forEach((value, key) => merged.set(key, value));
    return (
      <Navigate
        to={{
          pathname: path,
          search: merged.size ? `?${merged.toString()}` : '',
          hash: hash ? `#${hash}` : '',
        }}
        replace
      />
    );
  }
  const mutationFor = (page: SettingsPage | undefined) =>
    settingsSnapshot && page
      ? ({
          revision: settingsSnapshot.revision,
          page,
          sessionId: session,
          review: controller.reviewSettingsMutation,
          execute: controller.executeSettingsMutation,
          receipt: controller.settingsMutationReceipt,
          refreshSnapshot: () => controller.settingsSnapshot(),
          drafts: settingsDrafts.current.owner,
          onSnapshot: (snapshot) =>
            setLoadedSettingsSnapshot({ session, snapshot }),
          defaults: settingsDefaults(settingsSnapshot, page),
        } satisfies SettingsMutationIO)
      : null;
  const mutation: SettingsMutationIO | null = mutationFor(
    snapshotPages[leaf.id],
  );
  const snapshotState = !settingsSnapshot ? (
    settingsSnapshotLoading || loadedSettingsSnapshot?.session !== session ? (
      <Skeleton label="Loading saved Settings" />
    ) : (
      <ErrorState
        title="Saved Settings unavailable"
        action={
          <Button
            onClick={() => setSettingsSnapshotReload((value) => value + 1)}
          >
            Retry
          </Button>
        }
      >
        {settingsSnapshotError ||
          'The saved Settings snapshot could not be loaded.'}
      </ErrorState>
    )
  ) : null;
  /** The advanced editor for one app or skill: its raw settings, never a whole list. */
  const editor = (kind: 'app' | 'skill', id: string) => {
    // A built-in way (an account, a channel, a key tool) opens its own page, scoped to it.
    const builtIn = /(?:^|:)builtin:(account|channel|tool):(.+)$/.exec(id);
    if (builtIn && !settingsSnapshot) return snapshotState;
    if (builtIn?.[1] === 'account')
      return (
        <AccountsSnapshotPanel
          snapshot={settingsSnapshot!.accounts}
          mutation={mutationFor('accounts')!}
          showActions
          only={builtIn[2] as 'github' | 'google' | 'x' | 'microsoft'}
        />
      );
    if (builtIn?.[1] === 'tool')
      return (
        <ToolConfigurationSnapshot
          snapshot={settingsSnapshot!.tools}
          mutation={mutationFor('tools')!}
          only={builtIn[2]}
        />
      );
    if (builtIn?.[1] === 'channel' && channelOwner?.get())
      return (
        <ChannelSettings
          session={channelOwner.get()!}
          load={controller.channels}
          review={controller.reviewChannel}
          execute={(command, review) =>
            controller.executeChannel({
              ...command,
              payload: { ...command.payload, review_id: review.review_id },
            })
          }
          loadLink={controller.channelLink}
          only={builtIn[2]}
          voiceSpeaks={
            settingsSnapshot?.voice
              ? voiceCanSpeak(settingsSnapshot.voice)
              : undefined
          }
        />
      );
    if (kind === 'skill' && skillsOwner?.get())
      return (
        <SkillsSettings
          integrationId={id === 'new' ? 'create' : id.replace(/^skill:/, '')}
          session={skillsOwner.get()!}
          io={{
            list: controller.skills,
            detail: controller.skill,
            proposals: controller.skillProposals,
            review: controller.reviewSkill,
            execute: controller.executeSkill,
            receipt: controller.skillReceipt,
          }}
        />
      );
    if (id.startsWith('plugin:') && pluginOwner?.get())
      return (
        <PluginSettings
          integrationId={id.replace(/^plugin:/, '')}
          session={pluginOwner.get()!}
          load={({ query, source, cursor }, signal) =>
            controller.plugins(query, source, cursor, signal)
          }
          open={controller.plugin}
          review={(action, payload, signal) =>
            controller.reviewPlugin(
              String(payload.plugin_id ?? ''),
              action,
              payload,
              signal,
            )
          }
          execute={(command, review) =>
            controller.executePlugin(String(command.payload.plugin_id), {
              ...command,
              payload: { ...command.payload, review_id: review.review_id },
            })
          }
        />
      );
    if (
      (id === 'custom' || id.startsWith('mcp:')) &&
      capabilitySettingsOwner?.get()
    )
      return (
        <CapabilitySettings
          session={capabilitySettingsOwner.get()!}
          only={id === 'custom' ? undefined : id.replace(/^mcp:/, '')}
          startAdd={id === 'custom'}
          load={({ query, cursor }, signal) =>
            controller.mcpConfiguration(query, cursor, signal)
          }
          review={controller.reviewMcpConfiguration}
          execute={controller.executeMcpConfiguration}
          onConnection={(serverId) =>
            navigate(
              `/settings/apps/item?${new URLSearchParams({ id: 'mcp:' + serverId })}`,
            )
          }
          onRemoved={() => navigate('/settings/apps')}
        />
      );
    return <p>These settings are unavailable. Reconnect to continue.</p>;
  };
  const accessConnect = settingsSnapshot && mutation && (
    <AccessConnect
      tunnel={settingsSnapshot.system.tunnel}
      startPublic={
        <StartPublicLink
          mutation={mutation}
          description="Opens Row-Bot to the internet through your saved ngrok setup until you stop it."
        />
      }
      writeClipboard={platform.writeClipboard}
      onConnected={() => setDevicesReload((value) => value + 1)}
    />
  );
  return (
    <SettingsShell key={session} leaf={leaf}>
      <section
        className="route-surface stack capability-page"
        aria-label={leaf.label}
      >
        <ToolSettingsUnreadable
          unreadable={settingsSnapshot?.tool_settings_unreadable === true}
          workspace={settingsSnapshot?.tool_settings_reset_workspace}
          mutation={mutationFor('system')}
        />
        {leaf.id === 'buddy' ? (
          <>
            {phone && (
              // Buddy & Proactive on a phone (C3): Buddy's status, which a
              // computer shows in the sidebar, then the way to Proactive.
              <>
                <BuddyStatusCard conversationId={settingsConversationId} />
                <ul
                  className="phone-chat-list-rows phone-settings-proactive"
                  aria-label="Proactive"
                >
                  <PhoneLinkRow
                    to="/settings/proactive"
                    icon={<Lightbulb size={18} />}
                    title="Proactive"
                    description="When Row-Bot brings something up before you ask"
                  />
                </ul>
              </>
            )}
            {settingsConversationId ? (
              <BuddySurface
                key={settingsConversationId}
                settings
                conversationId={settingsConversationId}
                initialPrompt={settingsSnapshot?.buddy.hatch_prompt}
              />
            ) : (
              <EmptyState title="Open a conversation for Buddy">
                Buddy uses that conversation’s current profile and approvals.
              </EmptyState>
            )}
          </>
        ) : leaf.id === 'learning' ? (
          learningIo && settingsSnapshot ? (
            <LearningSettings
              io={learningIo}
              preferences={settingsSnapshot.preferences}
              learning={settingsSnapshot.learning}
              learningMutation={mutationFor('learning')!}
              onSettingsChanged={() =>
                setSettingsSnapshotReload((value) => value + 1)
              }
              onOpenLearning={() => navigate('/?tab=learning')}
            />
          ) : (
            snapshotState
          )
        ) : leaf.id === 'proactive' ? (
          <ProactiveSettings />
        ) : leaf.id === 'payments' ? (
          <PaymentsSettings />
        ) : leaf.id === 'activity' ? (
          <>
            <ApprovalRulesSettings />
            <ActivitySettings />
          </>
        ) : leaf.id === 'appearance' ? (
          <AppearanceSettings />
        ) : leaf.id === 'storage' ? (
          <StorageSettings
            pickFolder={(signal) =>
              pickSettingsFolder(platform, controller, signal)
            }
          />
        ) : leaf.id === 'preferences' ||
          leaf.id === 'updates' ||
          leaf.id === 'data' ? (
          <>
            <Preferences
              snapshot={settingsSnapshot?.preferences}
              mutation={mutation}
              snapshotState={snapshotState}
              showUpdateControls
              part={leaf.id}
              host={settingsSnapshot?.system.hosted_by}
              onImportMemories={
                leaf.id === 'data'
                  ? () => setImportingMemories(true)
                  : undefined
              }
            />
            {leaf.id === 'data' && (
              <MemoryImportDialog
                open={importingMemories}
                onOpenChange={setImportingMemories}
                io={importIO}
              />
            )}
            {leaf.id === 'data' && <SandboxSettings />}
            {leaf.id === 'data' && settingsSnapshot && (
              <DataDangerZone
                snapshot={settingsSnapshot}
                mutation={mutationFor('tracker')}
              />
            )}
          </>
        ) : leaf.id === 'models' && defaultModelOwner?.get() ? (
          <>
            {/* Providers merged into Models (5.3.3): its old page redirects here. */}
            <ModelsPanel
              controller={controller}
              session={defaultModelOwner.get()!}
              openExternal={(url) => void platform.openExternal(url)}
              connections={(models) => (
                <>
                  <ProviderStatus
                    key={`${session}:${providerReload}`}
                    load={controller.liveProviderStatus}
                    refresh={controller.refreshLiveProvider}
                    refreshState={controller.liveProviderRefresh}
                    testRuntime={controller.testLiveProviderRuntime}
                    owner={providerSettingsSessions}
                    onSubscription={(provider, action, expired, connected) =>
                      setSelectedSubscription({
                        provider,
                        action,
                        expired,
                        connected,
                      })
                    }
                    onSubscriptionOption={setSelectedSubscriptionOption}
                    hideCustom={Boolean(providerConfigurationOwner?.get())}
                    hideLocal={Boolean(settingsSnapshot?.system.hosted_by)}
                    localAbove
                    models={models}
                    openProvider={search.get('provider') ?? ''}
                    onDownload={() =>
                      navigate('/settings/models#download-with-row-bot')
                    }
                    onSheetClosed={() => {
                      if (!search.has('provider')) return;
                      const next = new URLSearchParams(search);
                      next.delete('provider');
                      setSearch(next, { replace: true });
                    }}
                    onAddServer={
                      providerConfigurationOwner?.get()
                        ? (profile) => {
                            setServerType(profile ?? '');
                            setAddServer((value) => value + 1);
                          }
                        : undefined
                    }
                  />
                  {providerConfigurationOwner?.get() && (
                    <ProviderConfiguration
                      compact
                      addFromGallery
                      hostName={settingsSnapshot?.system.hosted_by?.name}
                      autoAdd={
                        addServer > 0 || search.get('add') === 'custom-endpoint'
                      }
                      addProfile={serverType || search.get('type')}
                      credentialRefreshRequest={
                        endpointCredentialRefresh?.session === session
                          ? endpointCredentialRefresh
                          : undefined
                      }
                      key={`configuration:${session}:${addServer}`}
                      session={providerConfigurationOwner.get()}
                      load={controller.providerConfiguration}
                      review={(
                        operation,
                        configuration_revision,
                        fields,
                        signal,
                      ) =>
                        controller.reviewProviderConfiguration(
                          { operation, configuration_revision, fields },
                          signal,
                        )
                      }
                      apply={(operation, revision, fields, command, review) => {
                        if (!review.nonce)
                          return Promise.reject({ code: 'approval_expired' });
                        return controller.executeProviderConfiguration(
                          operation,
                          revision,
                          fields,
                          command,
                          review.nonce,
                        );
                      }}
                      receipt={async (command, signal) =>
                        (
                          await controller.providerConfigurationReceipt(
                            command,
                            signal,
                          )
                        ).status
                      }
                      onSaved={() => setProviderReload((value) => value + 1)}
                      onModelsReady={() => {
                        // Opened from a hosted first run (U3): back to it, where the
                        // endpoint's models are listed to pick from. One that can't
                        // be reached stays here, with the reason.
                        if (search.get('from') === 'setup')
                          navigate('/setup', { replace: true });
                      }}
                      onCredentials={(providerId) => {
                        if (providerId) setSelectedCustomCredential(providerId);
                      }}
                    />
                  )}
                </>
              )}
            />
            {selectedSubscription && subscriptionAccountsOwner?.get() && (
              <ModalTask
                open
                title="Manage subscription account"
                description="Connect, inspect or disconnect this provider account."
                ariaLabel="Manage subscription account"
                onOpenChange={(open) => {
                  if (!open) setSelectedSubscription(null);
                }}
              >
                <div className="settings-provider-dialog-content">
                  <SubscriptionAccounts
                    compact
                    initialProvider={
                      selectedSubscription.provider as 'codex' | 'xai_oauth'
                    }
                    initialAction={selectedSubscription.action}
                    signInExpired={selectedSubscription.expired}
                    connectedHere={selectedSubscription.connected}
                    remote={!onThisComputer}
                    onClose={() => setSelectedSubscription(null)}
                    session={subscriptionAccountsOwner.get()}
                    load={controller.subscriptionAccounts}
                    review={controller.reviewSubscriptionAction}
                    apply={controller.applySubscriptionAction}
                    readFlow={controller.subscriptionFlow}
                    cancel={controller.cancelSubscriptionFlow}
                    cancelStart={controller.cancelSubscriptionStart}
                    receipt={controller.subscriptionReceipt}
                    onSaved={() => setProviderReload((value) => value + 1)}
                  />
                </div>
              </ModalTask>
            )}
            {selectedSubscriptionOption && subscriptionOptionsOwner?.get() && (
              <ModalTask
                open
                title="Account options"
                description="Review the account-specific model and runtime options."
                ariaLabel="Account options"
                onOpenChange={(open) => {
                  if (!open) setSelectedSubscriptionOption('');
                }}
              >
                <div className="settings-provider-dialog-content">
                  <SubscriptionOptions
                    compact
                    onClose={() => setSelectedSubscriptionOption('')}
                    session={subscriptionOptionsOwner.get()}
                    load={controller.subscriptionOptions}
                    review={controller.reviewSubscriptionOptions}
                    apply={controller.applySubscriptionOptions}
                    receipt={controller.subscriptionOptionsReceipt}
                    onSaved={() => setProviderReload((value) => value + 1)}
                  />
                </div>
              </ModalTask>
            )}
            {selectedCustomCredential && providerSettingsSessions && (
              <ModalTask
                open
                title="Custom endpoint API key"
                description="Update the credential for this custom endpoint."
                ariaLabel="Custom endpoint API key"
                onOpenChange={(open) => {
                  if (!open) setSelectedCustomCredential('');
                }}
              >
                <div className="settings-provider-dialog-content">
                  <ProviderSettingsPanel
                    compact
                    owner={providerSettingsSessions}
                    providerId={selectedCustomCredential}
                    onSaved={(saved) => {
                      const providerId = selectedCustomCredential;
                      setSelectedCustomCredential('');
                      setProviderReload((value) => value + 1);
                      if (saved.configured)
                        setEndpointCredentialRefresh((current) => ({
                          providerId,
                          session,
                          token: (current?.token ?? 0) + 1,
                        }));
                    }}
                    onCancel={() => setSelectedCustomCredential('')}
                  />
                </div>
              </ModalTask>
            )}
          </>
        ) : leaf.id === 'apps' || leaf.id === 'skills' ? (
          <AppsArea
            kind={leaf.id === 'apps' ? 'app' : 'skill'}
            item={item}
            editor={editor}
            setting={
              leaf.id === 'skills' &&
              settingsSnapshot?.preferences.availability === 'available' &&
              mutationFor('preferences') ? (
                <SkillsWhileChatting
                  preferences={settingsSnapshot.preferences}
                  mutation={mutationFor('preferences')!}
                />
              ) : undefined
            }
          />
        ) : leaf.id === 'tools' ? (
          <>
            {settingsSnapshot && mutation ? (
              <>
                <ToolConfigurationSnapshot
                  snapshot={settingsSnapshot.tools}
                  mutation={mutation}
                />
                <UtilitiesSnapshotPanel
                  snapshot={settingsSnapshot.utilities}
                  mutation={mutationFor('utilities')!}
                />
              </>
            ) : (
              snapshotState
            )}
            {/* Siblings need distinct keys, or React keeps one of them
                on the next page (B183). */}
            <CustomToolsSettings key={`custom-tools:${session}`} />
            <ToolCatalog
              key={`tool-catalog:${session}`}
              load={controller.cachedTools}
            />
            {settingsSnapshot && mutation && (
              <ToolOffering
                snapshot={settingsSnapshot.tools}
                mutation={mutation}
              />
            )}
          </>
        ) : leaf.id === 'knowledge' ? (
          // B264: settings only; memories are browsed and edited in Knowledge.
          <MemorySettings
            key={session}
            loadCatalog={loadKnowledgeCatalog}
            maintenance={{
              review: (action, catalogRevision, targets, signal) =>
                controller.reviewKnowledgeMaintenance(
                  {
                    action,
                    catalog_revision: catalogRevision,
                    targets,
                  },
                  signal,
                ),
              execute: (review, commandId) =>
                controller.executeKnowledgeMaintenance({
                  command_id: commandId,
                  type: review.action,
                  payload: {
                    catalog_revision: review.catalog_revision,
                    targets: review.targets,
                    action_digest: review.action_digest,
                    review_id: review.review_id,
                  },
                }),
              receipt: controller.knowledgeMaintenanceReceipt,
            }}
            settingsMutation={mutation}
            overnight={
              settingsSnapshot?.preferences.availability === 'available' &&
              mutationFor('preferences') ? (
                <DreamCycleGroup
                  dream={settingsSnapshot.preferences.dream_cycle}
                  mutation={mutationFor('preferences')!}
                />
              ) : undefined
            }
            wikiSession={wikiOwner?.get()}
            wikiSnapshot={settingsSnapshot?.wiki}
            onMutation={() => {
              knowledgeOwner?.get()?.close();
              setKnowledgeRefresh((value) => value + 1);
              setSettingsSnapshotReload((value) => value + 1);
              void wikiOwner?.get()?.load();
            }}
            snapshot={settingsSnapshot?.knowledge}
            pending={snapshotState}
            refreshToken={knowledgeRefresh}
            importIO={importIO}
            reviewIO={reviewIO}
          />
        ) : leaf.id === 'documents' ? (
          <div className="stack settings-snapshot-page settings-documents-flow">
            <SettingsGroup title="Add documents" surface={false}>
              {documentUploadOwner?.get() && (
                <DocumentUploadPanel
                  owner={documentUploadOwner.get()!}
                  onStaged={() => {
                    const queue = documentQueueOwner?.get();
                    if (queue && !queue.hasRetained())
                      void queue.session.load().catch(() => undefined);
                  }}
                  // One list, one action (F26): the model that reads them sits beside "Add and process".
                  modelControl={
                    settingsSnapshot &&
                    mutation && (
                      <DocumentModelSetting
                        snapshot={settingsSnapshot.documents}
                        mutation={mutation}
                        models={state.handshake?.models ?? []}
                      />
                    )
                  }
                  onAddAndProcess={
                    documentProcessingOwner?.get() && documentQueueOwner?.get()
                      ? processWhenListed
                      : undefined
                  }
                  onView={showYourDocuments}
                />
              )}
            </SettingsGroup>
            <SettingsGroup title="Your documents" anchor="your-documents">
              {documentQueueOwner?.get() && (
                <DocumentQueuePanel
                  owner={documentQueueOwner.get()!}
                  onProcess={
                    documentProcessingOwner?.get() ? processBatch : undefined
                  }
                />
              )}
              {processingSelectionError && (
                <p
                  role="alert"
                  className="settings-divided document-queue-note"
                >
                  {processingSelectionError}
                </p>
              )}
              {documentProcessingOwner?.get() && (
                <DocumentProcessingPanel
                  owner={documentProcessingOwner.get()!}
                  conversationTitle={(id) =>
                    state.conversations
                      .find((conversation) => conversation.id === id)
                      ?.title.trim() || undefined
                  }
                  onAdmitted={() => {
                    const queue = documentQueueOwner?.get();
                    if (queue && !queue.hasRetained())
                      void queue.session.load().catch(() => undefined);
                  }}
                />
              )}
              <DocumentsCatalog
                key={session}
                load={controller.savedDocuments}
                onRemove={(id, label, options) => {
                  documentRemovalsOwner?.get()?.select(id, label, options);
                  // The removal review lives in the Danger zone: show it.
                  setDocumentDangerOpen(true);
                  requestAnimationFrame(() =>
                    document
                      .querySelector('.settings-document-danger')
                      ?.scrollIntoView?.({ block: 'nearest' }),
                  );
                }}
              />
            </SettingsGroup>
            {settingsSnapshot && mutation ? (
              <DocumentEmbeddingSnapshot
                snapshot={settingsSnapshot.documents}
                mutation={mutation}
              />
            ) : (
              snapshotState
            )}
            {documentRemovalsOwner?.get() && (
              <SettingsDangerZone
                meta="Remove documents"
                open={documentDangerOpen}
                onOpenChange={setDocumentDangerOpen}
              >
                <div className="settings-document-danger">
                  <p className="settings-help">
                    Choose a document to remove. You confirm each removal before
                    it happens.
                  </p>
                  <DocumentRemovalsPanel owner={documentRemovalsOwner.get()!} />
                </div>
              </SettingsDangerZone>
            )}
          </div>
        ) : ['voice', 'tracker', 'system', 'access'].includes(leaf.id) ? (
          settingsSnapshot && mutation ? (
            <>
              {leaf.id === 'access' ? (
                // Devices & remote access: connect, your devices, then
                // Advanced (from the retained panel below). A phone rarely
                // pairs another device: Connect is under Advanced there (C3).
                <>
                  {!phone && accessConnect}
                  <AccessDevices reloadKey={devicesReload} />
                  <DeviceNotifications />
                </>
              ) : null}
              {leaf.id === 'system' && settingsSnapshot.system.hosted_by ? (
                <HostedByCard
                  host={settingsSnapshot.system.hosted_by}
                  memory={settingsSnapshot.system.memory}
                  version={settingsSnapshot.preferences.updates.current_version}
                />
              ) : null}
              <Phase4RetainedSettings
                setting={leaf.id as Phase4RetainedSetting}
                snapshot={settingsSnapshot}
                mutation={mutation}
                selectedConversationId={state.selectedConversationId}
                pickFolder={(signal) =>
                  pickSettingsFolder(platform, controller, signal)
                }
                writeClipboard={platform.writeClipboard}
                privacy={
                  leaf.id === 'system' ? <ConnectedPrivacy /> : undefined
                }
                accessConnect={
                  leaf.id === 'access' && phone ? accessConnect : undefined
                }
                accessNetwork={
                  leaf.id === 'access' ? (
                    <>
                      <AccessNetwork />
                      <AccessTailscale
                        variant="line"
                        writeClipboard={platform.writeClipboard}
                      />
                    </>
                  ) : undefined
                }
              />
            </>
          ) : (
            snapshotState
          )
        ) : state.handshake ? (
          <Skeleton label={`Loading ${leaf.label}`} />
        ) : state.status === 'loading' || state.status === 'reconnecting' ? (
          <Skeleton label="Connecting to Row-Bot" />
        ) : (
          // B110: a lost connection is a retry state, never another app.
          <ErrorState
            title="Row-Bot isn't connected"
            action={
              <Button onClick={() => void controller.reconnect()}>
                Reconnect
              </Button>
            }
          >
            {leaf.label} loads once Row-Bot is connected again.
          </ErrorState>
        )}
      </section>
    </SettingsShell>
  );
}

/** Data › Danger zone: every irreversible clean-up in one place. */
function DataDangerZone({
  snapshot,
  mutation,
}: {
  snapshot: SettingsSnapshot;
  mutation: SettingsMutationIO | null;
}) {
  return (
    <SettingsDangerZone meta="Irreversible clean-up">
      <DangerAction
        title="Remove documents"
        description="Removing indexed documents is reviewed per document on the Documents page."
      >
        <Link className="button danger" to="/settings/documents#danger-zone">
          Open Documents
        </Link>
      </DangerAction>
      {mutation && snapshot.tracker.items.length > 0 ? (
        <TrackerDangerAction mutation={mutation} />
      ) : null}
    </SettingsDangerZone>
  );
}
