import { SandboxSettings } from './SandboxSettings';
import { StorageSettings } from './StorageSettings';
import BuddySurface, {
  BuddyNeedsChat,
  BuddyStatusCard,
} from '../buddy/BuddySurface';
import { Lightbulb } from 'lucide-react';
import { usePhone } from '../../ui/on-your-computer';
import { PhoneLinkRow } from './PhoneSettingsList';
import {
  useCallback,
  useEffect,
  useEffectEvent,
  useMemo,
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
import { lastKnown } from '../../api/behind-page';
import { clientError } from '../../api/errors';
import { Button, ErrorState, Skeleton } from '../../ui/primitives';
import { ModalTask } from '../../ui/overlays';
import {
  AGENT_PROFILE_SETTINGS,
  CONNECTION_PAGES,
  connectionHref,
  legacyIntegrationHref,
  movedSettingsRow,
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
import { memoriesToCheck, memoryImportIO } from '../knowledge/memory-import-io';
import MemoryImportDialog from '../knowledge/MemoryImportDialog';
import { KNOWLEDGE_DOCUMENTS_HREF } from '../knowledge/document-words';
import ProviderConfiguration, { useNoServers } from './ProviderConfiguration';
import ProviderSettingsPanel from './ProviderSettingsPanel';
import ModelsPanel from './ModelsPanel';
import SearchModelSetting from './SearchModelSetting';
import CapabilitySettings from './CapabilitySettings';
import SubscriptionAccounts from './SubscriptionAccounts';
import TraceEngineSignIn from './TraceEngineSignIn';
import SubscriptionOptions from './SubscriptionOptions';
import ChannelSettings from './ChannelSettings';
import { SETTINGS_CHANGED } from '../shell/palette-switches';
import PluginSettings from './PluginSettings';
import SkillsSettings from './SkillsSettings';
import AppsArea from '../apps/AppsArea';
import { UnsavedSettings } from './unsaved-settings';
import SkillsWhileChatting from './SkillsWhileChatting';
import { resolveSettingsConversation } from './SettingsConversationPicker';
import Phase4RetainedSettings, {
  type Phase4RetainedSetting,
} from './Phase4RetainedSettings';
import { SettingsDangerZone, DangerAction } from './anatomy';
import { useWorkspaceActions } from '../shell/workspace-actions';
import SettingsShell from './SettingsShell';
import AccessConnect from './AccessConnect';
import AccessDevices from './AccessDevices';
import DeviceNotifications from './DeviceNotifications';
import EditorConnections from './EditorConnections';
import AccessNetwork from './AccessNetwork';
import AccessTailscale from './AccessTailscale';
import ConnectedPrivacy from './InstallCount';
import ConnectedCopyDiagnostics from './CopyDiagnostics';
import HostedByCard from './HostedByCard';
import { pickSettingsFolder } from './settings-folder';
import {
  AccountsSnapshotPanel,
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
  useSettingsDrafts,
} from './SettingsSnapshotPanels';

/** Saved defaults for one page, when the server reports them. */
function settingsDefaults(snapshot: SettingsSnapshot, page: SettingsPage) {
  // Models › Search model saves Documents' search fields (A1).
  return snapshot.defaults?.[page === 'models' ? 'documents' : page];
}

/** Which saved-settings page each leaf reads and writes. */
const snapshotPages: Partial<Record<string, SettingsPage>> = {
  voice: 'voice',
  system: 'system',
  access: 'system',
  tracker: 'tracker',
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
    wikiOwner,
    channelOwner,
    pluginOwner,
    skillsOwner,
    knowledgeOwner,
  } = useRuntime();
  const state = useClientState(
    'handshake',
    'lastHandshake',
    'conversations',
    'conversation',
    'selectedConversationId',
    'status',
  );
  const noServers = useNoServers(providerConfigurationOwner?.get());
  const learningIo = useLearning();
  const importIO = useMemo(() => memoryImportIO(controller), [controller]);
  // Data's Import memories (audit #9): the same dialog as Knowledge's.
  const [importingMemories, setImportingMemories] = useState(false);
  // A page stays as it is while the line is down.
  const known = lastKnown(state);
  const session = known?.client_session_id ?? '';
  const lineDown = known !== null && !state.handshake;
  // What it still has to check, on its row: read again once the dialog closes.
  const [memoriesWaiting, setMemoriesWaiting] = useState('');
  useEffect(() => {
    if (leaf?.id !== 'data' || importingMemories || lineDown) return;
    const abort = new AbortController();
    importIO.sources(abort.signal).then(
      (sources) => {
        if (!abort.signal.aborted)
          setMemoriesWaiting(memoriesToCheck(sources.waiting));
      },
      () => undefined,
    );
    return () => abort.abort();
  }, [leaf?.id, importingMemories, importIO, lineDown]);
  const settingsDrafts = useSettingsDrafts(state);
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
  const [traceEngine, setTraceEngine] = useState(false);
  const [serversReload, setServersReload] = useState(0);
  const loadProviders = useCallback(
    (signal?: AbortSignal, recent?: boolean) =>
      controller.liveProviderStatus(signal, recent && !providerReload),
    [controller, providerReload],
  );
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
  const requestedConversationId = search.get('conversation');
  const settingsConversationId = resolveSettingsConversation(
    state.conversations,
    requestedConversationId,
    state.selectedConversationId,
    state.conversation,
  );

  useEffect(() => {
    if (lineDown) return;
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
    lineDown,
    known?.server_epoch,
  ]);
  const visionInputOpened = useCallback(
    () =>
      setSearch(
        (current) => {
          const next = new URLSearchParams(current);
          next.delete('vision-input');
          return next;
        },
        { replace: true },
      ),
    [setSearch],
  );
  // Trace Engine is saved as one of the person's servers: list it at once.
  const traceEngineConnected = useCallback(() => {
    providerConfigurationOwner?.get()?.update({ page: null });
    setServersReload((value) => value + 1);
    setProviderReload((value) => value + 1);
  }, [providerConfigurationOwner]);
  // The link that opened "Add custom endpoint" is used up: else a reload opens
  // an empty form again. `from` stays: it leads back to a first run.
  const endpointAdded = useCallback(
    () =>
      setSearch(
        (current) => {
          const next = new URLSearchParams(current);
          next.delete('add');
          next.delete('type');
          return next;
        },
        { replace: true },
      ),
    [setSearch],
  );
  // Memory & documents' "Delete all" is reviewed against this catalog (B264).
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
        state.conversation,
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
  const movedRow = movedSettingsRow(setting, location.hash);
  if (movedRow)
    // A row that moved (the search model is in Models, the documents in Knowledge): its old link lands on it.
    return <Navigate to={movedRow} replace />;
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
          downloads: controller.settingsDownloads,
          drafts: settingsDrafts,
          onSnapshot: (snapshot) =>
            setLoadedSettingsSnapshot({ session, snapshot }),
          defaults: settingsDefaults(settingsSnapshot, page),
        } satisfies SettingsMutationIO)
      : null;
  const mutation: SettingsMutationIO | null = mutationFor(
    snapshotPages[leaf.id],
  );
  const snapshotState = !settingsSnapshot ? (
    settingsSnapshotLoading || !settingsSnapshotError || !session ? (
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
          onMade={(skillId) =>
            navigate(`/settings/skills/${encodeURIComponent(skillId)}`, {
              replace: true,
            })
          }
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
              <BuddyNeedsChat />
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
              memoriesWaiting={memoriesWaiting}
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
              searchModel={(part) => {
                const searchMutation = mutationFor('models');
                return settingsSnapshot && searchMutation ? (
                  <SearchModelSetting
                    part={part}
                    snapshot={settingsSnapshot.documents}
                    memories={
                      settingsSnapshot.knowledge.availability === 'available'
                        ? settingsSnapshot.knowledge.entities
                        : null
                    }
                    mutation={searchMutation}
                    readHealth={controller.searchHealth}
                  />
                ) : null;
              }}
              connections={(models) => (
                <>
                  <ProviderStatus
                    key={`${session}:${providerReload}`}
                    load={loadProviders}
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
                    chatgptAccounts={controller}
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
                    onTraceEngine={() => setTraceEngine(true)}
                    noServers={noServers}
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
                      onReconnectTraceEngine={() => setTraceEngine(true)}
                      autoAdd={
                        addServer > 0 || search.get('add') === 'custom-endpoint'
                      }
                      onAutoAdded={endpointAdded}
                      addProfile={serverType || search.get('type')}
                      openVisionInput={search.get('vision-input')}
                      onVisionInputOpened={visionInputOpened}
                      credentialRefreshRequest={
                        endpointCredentialRefresh?.session === session
                          ? endpointCredentialRefresh
                          : undefined
                      }
                      key={`configuration:${session}:${addServer}:${serversReload}`}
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
                      onSaved={() => {
                        setProviderReload((value) => value + 1);
                        // The open chat's model may see pictures now.
                        void controller.refreshWorkspace();
                      }}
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
            {traceEngine && (
              <TraceEngineSignIn
                onConnected={traceEngineConnected}
                onClose={() => setTraceEngine(false)}
              />
            )}
            {selectedSubscription && subscriptionAccountsOwner?.get() && (
              <ModalTask
                open
                // Named for the account it signs in to, nothing more to read (#1707 review).
                title={
                  selectedSubscription.provider === 'codex'
                    ? 'ChatGPT / Codex'
                    : selectedSubscription.provider === 'chatgpt_siwc'
                      ? 'ChatGPT (official)'
                      : 'xAI Grok'
                }
                description=""
                onOpenChange={(open) => {
                  if (!open) setSelectedSubscription(null);
                }}
              >
                <div className="settings-provider-dialog-content">
                  <SubscriptionAccounts
                    compact
                    titled
                    initialProvider={
                      selectedSubscription.provider as
                        'codex' | 'chatgpt_siwc' | 'xai_oauth'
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
          <UnsavedSettings value={settingsDrafts}>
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
              settingPending={
                leaf.id === 'skills' &&
                !settingsSnapshot &&
                !settingsSnapshotError
              }
            />
          </UnsavedSettings>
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
          // D1: switches only; memories and documents are in Knowledge.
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
            documents={settingsSnapshot?.documents}
            documentsMutation={mutationFor('documents')}
            models={known?.models ?? []}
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
          />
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
                  <EditorConnections writeClipboard={platform.writeClipboard} />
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
                diagnostics={
                  leaf.id === 'system' ? (
                    <ConnectedCopyDiagnostics
                      writeClipboard={platform.writeClipboard}
                    />
                  ) : undefined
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
        description="Remove a document from its row in Knowledge › Documents."
      >
        <Link className="button danger" to={KNOWLEDGE_DOCUMENTS_HREF}>
          Open Documents
        </Link>
      </DangerAction>
      {mutation && snapshot.tracker.items.length > 0 ? (
        <TrackerDangerAction mutation={mutation} />
      ) : null}
    </SettingsDangerZone>
  );
}
