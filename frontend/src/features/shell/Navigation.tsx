import BuddySurface from '../buddy/BuddySurface';
import {
  useEffect,
  useEffectEvent,
  useId,
  useRef,
  useState,
  useSyncExternalStore,
  type MouseEvent,
  type ReactNode,
} from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import {
  Bot,
  ChevronDown,
  ChevronRight,
  CircleAlert,
  Code2,
  FileText,
  FlaskConical,
  FolderInput,
  SlidersHorizontal,
  HatGlasses,
  Home,
  Hourglass,
  Layers,
  Library,
  LoaderCircle,
  MessageSquare,
  MoreHorizontal,
  Palette,
  PencilLine,
  Pin,
  Settings,
  SquarePen,
  Trash2,
  Upload,
  Workflow,
} from 'lucide-react';
import { useClientSelector, useClientState, useRuntime } from '../../runtime';
import { useLive } from '../../live';
import { fallbackDue } from '../../api/live-updates';
import AttentionIndicator from './AttentionIndicator';
import { WakeWordIndicator } from '../voice/WakeWord';
import SandboxNotice, { SANDBOX_TITLE } from './SandboxNotice';
import ViewOnlyNotice from './ViewOnlyNotice';
import { useWaits } from './Waits';
import { useBackgroundReady } from '../../shell-settled';
import { useOverlay } from '../../ui/overlays';
import {
  Brand,
  Button,
  Hint,
  IconButton,
  Kbd,
  Menu,
  Segmented,
  Skeleton,
} from '../../ui/primitives';
import { AgentAvatar, agentSeed } from '../../ui/AgentAvatar';
import type {
  ConversationView,
  PanelDescriptor,
  RowBotSandboxView,
} from '../../api/types';
import ConversationActions, {
  conversationActionsDialog,
  runConversationAction,
} from '../settings/ConversationActions';
import {
  DELETE_WORDS,
  deleteWithUndo,
  useDeletingConversations,
} from './delete-with-undo';
import { neverUsed } from './new-chat';
import ResourceSetup from './ResourceSetup';
import type {
  GoalProfileSettingsSession,
  ProfileSummary,
} from '../settings/GoalProfileSettings';
import { DEFAULT_PROFILE_ID, openAgentProfiles } from './agent-profiles';
import { useAgentFavourites } from './agent-favourites';
import { agentWorkLabel } from './agent-activity';
import { ConversationGlyph } from './ConversationGlyph';
import { useHeldPress } from './fresh-press';
import { incognitoAction, useIncognitoSwitch } from './incognito';
import {
  CONVERSATION_TYPES,
  TYPE_GROUPS,
  matchesType,
  withRetainedRow,
  recencyGroup,
  shortTime,
  type ConversationType,
} from './conversation-groups';
import { absoluteTime, ariaKeyShortcut } from '../../ui/format';
import { useLearningChatMenu } from '../learning/chat-learning';
import { useForgetChatMenu } from '../knowledge/forget-by-source';
import { sandboxesOpenHere } from '../settings/TryInSandbox';
import NavProjects, { chatDragProps } from '../projects/NavProjects';
import { ProjectDot } from '../projects/ProjectMark';
import { useProjectActions } from '../projects/project-actions';
import { useProjects } from '../projects/projects-store';

const PREVIEW_COUNT = 10;
const PINNED_PREVIEW_COUNT = 5;
const TYPE_KEY = 'row-bot.sidebar-type.v1';
const AGENTS_KEY = 'row-bot.sidebar-agents.v1';
const FAVOURITE_COUNT = 5;
const NEW_CHAT_SHORTCUT = 'Mod+Shift+O';
const RECENCY_LABELS = {
  today: 'Today',
  yesterday: 'Yesterday',
  week: 'This week',
  older: 'Older',
} as const;

/** The footer dot's tooltip; the status itself is announced in the chat. */
const CONNECTION_LABELS: Record<string, string> = {
  ready: 'Connected',
  loading: 'Connecting…',
  reconnecting: 'Reconnecting…',
  disconnected: 'Disconnected',
  unauthorized: 'Sign-in needed',
  incompatible: 'Update needed',
};

const TYPE_ICONS: Record<ConversationType, ReactNode> = {
  all: <Layers size={14} aria-hidden />,
  chat: <MessageSquare size={14} aria-hidden />,
  designer: <Palette size={14} aria-hidden />,
  code: <Code2 size={14} aria-hidden />,
  workflow: <Workflow size={14} aria-hidden />,
};

const EMPTY_LABELS: Record<ConversationType, string> = {
  all: 'Your conversations will appear here.',
  chat: 'No chats yet.',
  designer: 'No designs yet.',
  code: 'No code conversations yet.',
  workflow: 'No workflow conversations yet.',
};

/** Reads the next page when the end of the list scrolls into view (B239). */
function ListEnd({
  loading,
  onReach,
}: {
  loading: boolean;
  onReach: () => void;
}) {
  const target = useRef<HTMLDivElement>(null);
  const reach = useEffectEvent(onReach);
  useEffect(() => {
    const element = target.current;
    // jsdom has no IntersectionObserver; every supported browser does. A new
    // observer after each page reports at once whether the end still shows.
    if (loading || !element || typeof IntersectionObserver === 'undefined')
      return;
    const observer = new IntersectionObserver(([entry]) => {
      if (entry?.isIntersecting) reach();
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [loading]);
  return <div ref={target} className="nav-list-end" aria-hidden />;
}

function readType(): ConversationType {
  try {
    const value = localStorage.getItem(TYPE_KEY);
    return CONVERSATION_TYPES.some((type) => type.value === value)
      ? (value as ConversationType)
      : 'all';
  } catch {
    return 'all';
  }
}

function readAgentsOpen(): boolean {
  try {
    return localStorage.getItem(AGENTS_KEY) !== 'collapsed';
  } catch {
    return true;
  }
}

const noSession = () => () => {};

/**
 * The agent library's profiles are a sidebar nicety: they are read once per
 * server instance, after the first screen is up, never on a reconnect to the
 * same instance (B29).
 */
function useProfiles(
  session: GoalProfileSettingsSession | undefined,
): ProfileSummary[] | null {
  const { controller } = useRuntime();
  const state = useClientState('handshake');
  const refresh = useSyncExternalStore(
    session?.subscribe ?? noSession,
    () => session?.getSnapshot().profilesRefresh,
  );
  const [profiles, setProfiles] = useState<ProfileSummary[] | null>(null);
  const loaded = useRef('');
  const instance = state.handshake?.instance_id ?? '';
  const settled = useBackgroundReady();
  useEffect(() => {
    const key = `${instance}\u0000${String(refresh)}`;
    if (!session || !settled || !instance || loaded.current === key) return;
    const abort = new AbortController();
    const load = async () => {
      try {
        let cursor: string | undefined;
        const items: ProfileSummary[] = [];
        do {
          const page = await controller.profiles(
            '',
            undefined,
            cursor,
            abort.signal,
          );
          if (page.schema_version !== 1 || page.scope !== 'global')
            throw Error('invalid profile page');
          items.push(...page.items);
          cursor = page.next_cursor ?? undefined;
        } while (cursor && !abort.signal.aborted);
        if (!abort.signal.aborted) {
          loaded.current = key;
          setProfiles(items);
        }
      } catch {
        if (!abort.signal.aborted) setProfiles(null);
      }
    };
    void load();
    return () => abort.abort();
  }, [controller, instance, refresh, session, settled]);
  return profiles;
}

/**
 * Favourite agents (B268): the pinned profiles, in pin order. Until one is
 * pinned, the library's everyday agents stand in, else its first five (the
 * Default profile is plain New chat, so it never stands in).
 */
function favouriteProfiles(
  profiles: readonly ProfileSummary[],
  pinned: readonly string[],
): ProfileSummary[] {
  const enabled = profiles.filter((profile) => profile.enabled);
  const chosen = pinned.flatMap(
    (id) => enabled.find((profile) => profile.id === id) ?? [],
  );
  if (chosen.length) return chosen;
  const others = enabled.filter((profile) => profile.id !== DEFAULT_PROFILE_ID);
  const everyday = others.filter(
    (profile) => profile.source === 'builtin' && profile.group === 'Everyday',
  );
  return (everyday.length ? everyday : others).slice(0, FAVOURITE_COUNT);
}

function allAgentsLabel(profiles: readonly ProfileSummary[] | null): string {
  if (!profiles) return 'All agents';
  const builtins = profiles.filter(
    (profile) => profile.source === 'builtin',
  ).length;
  return `All agents (${profiles.length}): ${builtins} built-in · ${profiles.length - builtins} custom`;
}

function openProfiles(
  opener: HTMLElement | null,
  options: Omit<Parameters<typeof openAgentProfiles>[0], 'returnFocusTo'>,
) {
  const returnFocusTo = opener?.closest('[role="dialog"]')
    ? document.querySelector<HTMLElement>(
        '.compact-controls [aria-label="Toggle navigation"]',
      )
    : opener;
  openAgentProfiles({ ...options, returnFocusTo });
}

function activityLabel(
  states: NonNullable<ConversationView['generation_state']>,
  activityState: ConversationView['activity_state'],
  activityPhase: ConversationView['activity_phase'],
): { label: string; spin: boolean; attention?: boolean } | null {
  if (states.some((item) => item.status === 'running' && !item.quiesced))
    return { label: 'Generating response', spin: true };
  if (states.some((item) => item.status === 'stopping' && !item.quiesced))
    return { label: 'Stopping response', spin: true };
  if (
    states.some((item) => item.status === 'waiting_approval' && !item.quiesced)
  )
    return { label: 'Waiting for approval', spin: false };
  if (activityState === 'active')
    return {
      label: agentWorkLabel(activityPhase),
      spin: activityPhase !== 'approval_wait',
    };
  if (activityState === 'attention')
    return {
      label:
        activityPhase === 'waiting_approval'
          ? 'Waiting for approval'
          : 'Agent work needs attention',
      spin: false,
      attention: true,
    };
  return null;
}

/** Live store subscription also updates the compact modal's mounted content. */
export default function Navigation({
  onOpenConversation,
  onNewChat,
  onNewIncognitoChat,
  onNewProjectChat,
  onStartProfileChat,
  onPanel,
  creatingChat = false,
  showBuddy = true,
  headerActions,
}: {
  onOpenConversation?: () => void;
  onNewChat?: () => void;
  /** New chat ▾ › New incognito chat (N11). */
  onNewIncognitoChat?: () => void;
  /** New chat in a project (5.6 P10): New chat ▾ and each project's row. */
  onNewProjectChat?: (projectId: string) => void;
  onStartProfileChat?: (profile: ProfileSummary) => void;
  /** Show a resource's panel: the Designs filter's New design opens there. */
  onPanel?: (panel: PanelDescriptor, options?: { wide?: boolean }) => void;
  creatingChat?: boolean;
  showBuddy?: boolean;
  /** Desktop header icon actions after Home (commands, collapse). */
  headerActions?: ReactNode;
}) {
  const state = useClientState(
    'status',
    'handshake',
    'conversations',
    'typedConversations',
    'hasMoreConversations',
    'loadingConversations',
    'conversationListError',
    'conversation',
    'selectedConversationId',
  );
  const { controller, platform, conversationActionsOwner, goalProfileOwner } =
    useRuntime();
  // What needs the person is read once the first screen is up.
  const backgroundReady = useBackgroundReady();
  const overlay = useOverlay();
  // Learning (preview): "Don't learn from this chat" while Learning is on.
  const learningMenuItem = useLearningChatMenu();
  // What Row-Bot learned from a chat, forgotten after a count, as in the chat's own menu (U79).
  const forgetMenuItem = useForgetChatMenu(null);
  const navigate = useNavigate();
  const location = useLocation();
  // Navigate before closing: closing the compact drawer pops its same-URL
  // history entry, and a pop that lands after the push undoes it.
  const openRoute = (to: string) => (event: MouseEvent<HTMLAnchorElement>) => {
    if (
      event.button !== 0 ||
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey
    )
      return;
    event.preventDefault();
    navigate(to);
    overlay.close();
  };
  const [sectionOpen, setSectionOpen] = useState(true);
  const [expanded, setExpanded] = useState(false);
  const [type, setTypeState] = useState<ConversationType>(readType);
  const setType = (value: ConversationType) => {
    setTypeState(value);
    try {
      localStorage.setItem(TYPE_KEY, value);
    } catch {
      /* The filter still applies for this session. */
    }
  };
  const [agentsOpen, setAgentsOpenState] = useState(readAgentsOpen);
  // The sandboxes running now, read as the New chat menu opens (X1's switcher).
  const [runningSandboxes, setRunningSandboxes] = useState<RowBotSandboxView[]>(
    [],
  );
  // Sandboxes open on Row-Bot's own computer only: never offered over remote access or on a phone.
  const sandboxesHere = sandboxesOpenHere(state.handshake);
  const readRunningSandboxes = (open: boolean) => {
    if (!open || !sandboxesHere || !controller.rowBotSandboxes) return;
    void controller.rowBotSandboxes().then(
      (page) =>
        setRunningSandboxes(
          page?.available
            ? page.items.filter((item) => item.status === 'running')
            : [],
        ),
      // Unread, the menu shows no sandboxes; Settings › Data lists them.
      () => setRunningSandboxes([]),
    );
  };
  const openSandbox = async (sandbox: RowBotSandboxView) => {
    const link = await controller.rowBotSandboxLink(sandbox.sandbox_id);
    if (link) await platform.openExternal(link.url);
  };
  const toggleAgents = () => {
    setAgentsOpenState(!agentsOpen);
    try {
      localStorage.setItem(AGENTS_KEY, agentsOpen ? 'collapsed' : 'open');
    } catch {
      /* The section still folds for this session. */
    }
  };
  const agentsId = useId();
  const profileSession = goalProfileOwner?.get();
  const profiles = useProfiles(profileSession);
  const favourites = favouriteProfiles(profiles ?? [], useAgentFavourites());
  const newChatDisabled =
    !onNewChat || creatingChat || state.status !== 'ready';
  const profileChatDisabled =
    !onStartProfileChat || creatingChat || state.status !== 'ready';
  const startProfileChat = (profile: ProfileSummary) => {
    overlay.close();
    onStartProfileChat?.(profile);
  };
  const turnIncognito = useIncognitoSwitch();
  const openLibrary = (opener: HTMLElement | null) => {
    if (profileSession)
      openProfiles(opener, {
        overlay,
        controller,
        session: profileSession,
        onStartProfileChat,
      });
  };
  const [staleActivityIds, setStaleActivityIds] = useState<Set<string>>(
    () => new Set(),
  );
  const sectionId = useId();
  const sectionHeadingId = `${sectionId}-heading`;
  const projects = useProjects(backgroundReady);
  const projectActions = useProjectActions();
  // A type filter lists that type from the server, older matches included.
  const group = type === 'all' ? null : TYPE_GROUPS[type];
  useEffect(() => {
    void controller.setTypedConversations(group);
  }, [controller, group]);
  const typed =
    state.typedConversations?.group === group ? state.typedConversations : null;
  const listing = group
    ? {
        rows: typed?.rows ?? [],
        hasMore: typed?.hasMore ?? true,
        loading: typed?.loading ?? true,
        error: typed?.error ?? null,
        loadMore: () => void controller.loadMoreTypedConversations(),
      }
    : {
        rows: state.conversations,
        hasMore: state.hasMoreConversations,
        loading: state.loadingConversations,
        error: state.conversationListError,
        loadMore: () => void controller.loadMoreConversations(),
      };
  const selected =
    state.conversations.find(({ id }) => id === state.selectedConversationId) ??
    (state.conversation?.id === state.selectedConversationId
      ? state.conversation
      : null);
  const deleting = useDeletingConversations();
  // A chat started and never used has nothing to go back to, as on Home;
  // the open one stays, so a fresh New chat shows as selected. One deleted
  // with Undo on offer is gone already.
  const topLevel = listing.rows.filter(
    (row) =>
      !row.parent_conversation_id &&
      !deleting.has(row.id) &&
      (row.id === state.selectedConversationId || !neverUsed(row)),
  );
  const allPinned = topLevel.filter((row) => row.pinned);
  const allRecent = topLevel.filter((row) => !row.pinned);
  const previewPinned = allPinned.slice(
    0,
    topLevel.length <= PREVIEW_COUNT ? PREVIEW_COUNT : PINNED_PREVIEW_COUNT,
  );
  const previewRecent = allRecent.slice(
    0,
    PREVIEW_COUNT - previewPinned.length,
  );
  const visible = expanded ? topLevel : [...previewPinned, ...previewRecent];
  const selectedParent = selected?.parent_conversation_id
    ? state.conversations.find(
        (row) => row.id === selected.parent_conversation_id,
      )
    : null;
  const activeTopLevel = selected?.parent_conversation_id
    ? selectedParent
    : selected;
  // The open conversation stays listed (in order) when the preview hides it
  // or its page has not loaded, but a type filter is an explicit choice.
  const rows =
    activeTopLevel &&
    matchesType(activeTopLevel, type) &&
    !deleting.has(activeTopLevel.id) &&
    !visible.some(({ id }) => id === activeTopLevel.id)
      ? withRetainedRow(visible, activeTopLevel)
      : visible;
  // What each conversation waits for (5.3.1): an hourglass on its row.
  const { waits } = useWaits();
  const waitingFor = new Map(
    waits.map((wait) => [wait.conversation_id, wait.label] as const),
  );
  const pinnedRows = rows.filter((row) => row.pinned);
  const recentRows = rows.filter((row) => !row.pinned);
  // The open conversation's row shows its own live generation; every other
  // row shows what the list last read.
  const openGeneration = useClientSelector(({ projection }) =>
    projection ? projection.generation : undefined,
  );
  const observedActivity = (conversation: ConversationView) =>
    activityLabel(
      conversation.id === state.selectedConversationId &&
        openGeneration !== undefined
        ? openGeneration
          ? [openGeneration]
          : []
        : (conversation.generation_state ?? []),
      conversation.activity_state,
      conversation.activity_phase,
    );
  // Rows are rechecked while they show activity, the open one included: a
  // reply whose end never reached it settles from the recheck (B396).
  const live = useLive();
  const activeRowKey = rows
    .filter((row) => observedActivity(row))
    .map((row) => row.id)
    .join('|');
  useEffect(() => {
    if (!activeRowKey || state.status !== 'ready') return;
    const ids = activeRowKey.split('|');
    let alive = true;
    let inFlight = false;
    let request: AbortController | null = null;
    const poll = async () => {
      if (inFlight) return;
      inFlight = true;
      request = new AbortController();
      const timeout = window.setTimeout(() => request?.abort(), 8000);
      try {
        await Promise.all(
          ids.map(async (id) => {
            try {
              await controller.refreshListedConversation(id, request!.signal);
              if (alive)
                setStaleActivityIds((previous) => {
                  if (!previous.has(id)) return previous;
                  const next = new Set(previous);
                  next.delete(id);
                  return next;
                });
            } catch {
              if (alive)
                setStaleActivityIds((previous) => new Set(previous).add(id));
            }
          }),
        );
      } finally {
        window.clearTimeout(timeout);
        inFlight = false;
      }
    };
    // The list itself follows live updates (B407): this recheck is the
    // fallback for when the live stream is down.
    let readAt = Date.now();
    const timer = window.setInterval(() => {
      if (!fallbackDue(live, readAt)) return;
      readAt = Date.now();
      void poll();
    }, 15000);
    return () => {
      alive = false;
      request?.abort();
      window.clearInterval(timer);
    };
  }, [activeRowKey, controller, live, state.status]);
  function openActions(
    conversation: ConversationView,
    initialExport: false | 'markdown' | 'pdf' = false,
  ) {
    const session = conversationActionsOwner?.get()?.get(conversation.id);
    if (!session) {
      overlay.notify(
        'Conversation actions are unavailable while reviewed actions need attention.',
      );
      return;
    }
    overlay.open(
      conversationActionsDialog(
        conversation,
        session,
        <ConversationActions
          conversationId={conversation.id}
          session={session}
          load={controller.conversationActions}
          review={controller.reviewConversationAction}
          execute={controller.executeConversationAction}
          save={platform.save}
          initialExport={initialExport}
          onChanged={() => {
            void controller.loadMoreConversations(true);
            // The chat open now: the person may have opened another since.
            if (
              controller.getSnapshot().selectedConversationId ===
              conversation.id
            )
              void controller.selectConversation(conversation.id);
          }}
          onDelete={(closeActions) => {
            // A rename or pin in the dialog moved the revision on.
            const saved = session.getSnapshot().snapshot;
            openDelete(
              saved
                ? {
                    ...conversation,
                    revision: saved.revision,
                    title: saved.title,
                  }
                : conversation,
              undefined,
              closeActions,
            );
          }}
        />,
      ),
    );
  }
  /** Home's New design: a deck, document or page, set up in a new chat. */
  function openNewDesign() {
    if (!onPanel) return;
    // Focus returns to this button, or from the compact drawer (which this
    // replaces) to the drawer's opener.
    overlay.open({
      title: 'New design',
      description: 'Row-Bot opens it in a new chat.',
      content: (
        <ResourceSetup
          conversationId={null}
          onPanel={onPanel}
          initialEntry={{ kind: 'artifact', mode: 'create' }}
        />
      ),
    });
  }
  /** Pin and Unpin are one tap: the reviewed command without the dialog, and the open chat stays as it is. */
  async function togglePin(conversation: ConversationView) {
    const pinned = !conversation.pinned;
    const outcome = await runConversationAction(
      {
        load: controller.conversationActions,
        review: controller.reviewConversationAction,
        execute: controller.executeConversationAction,
      },
      conversation.id,
      'conversation.pin',
      { pinned },
      new AbortController().signal,
    );
    if (outcome.status === 'completed')
      void controller.loadMoreConversations(true);
    else
      overlay.notify(
        outcome.status === 'uncertain'
          ? "Row-Bot couldn't confirm that. Check the list before trying again."
          : `Couldn't ${pinned ? 'pin' : 'unpin'} it. Try again.`,
      );
  }
  const now = new Date();
  function conversationRow(conversation: ConversationView, heading?: string) {
    const title = conversation.title || 'Untitled conversation';
    const observed = observedActivity(conversation);
    const activity =
      observed && staleActivityIds.has(conversation.id)
        ? { label: 'Activity status unavailable', spin: false, attention: true }
        : observed;
    const timestamp = shortTime(conversation.updated_at, now);
    const project = projects.byId(conversation.project_id);
    return (
      <li
        key={conversation.id}
        className="nav-conversation-item"
        data-activity={
          activity ? (activity.attention ? 'attention' : 'live') : undefined
        }
      >
        {heading && <h4 className="nav-date-heading">{heading}</h4>}
        <Hint label={project ? `${title} · ${project.name}` : title}>
          <Button
            {...chatDragProps(conversation)}
            variant="ghost"
            className="nav-conversation-link"
            aria-label={
              conversation.incognito
                ? `${title} (incognito)`
                : conversation.started_from
                  ? `${title} (started by another conversation)`
                  : title
            }
            aria-current={
              location.pathname === `/conversations/${conversation.id}`
                ? 'page'
                : undefined
            }
            onClick={() => {
              if (location.pathname === `/conversations/${conversation.id}`)
                void controller.showConversation(conversation.id);
              else {
                void controller.askForConversation(conversation.id);
                navigate(`/conversations/${conversation.id}`);
              }
              onOpenConversation?.();
              overlay.close();
            }}
          >
            {activity?.attention ? (
              <CircleAlert size={16} role="img" aria-label={activity.label} />
            ) : activity ? (
              <LoaderCircle
                className={`nav-activity ${activity.spin ? 'nav-activity-spin' : ''}`}
                size={16}
                role="img"
                aria-label={activity.label}
              />
            ) : waitingFor.has(conversation.id) ? (
              <Hourglass
                className="nav-waiting"
                size={16}
                role="img"
                aria-label={`Waiting for ${waitingFor.get(conversation.id)}`}
              />
            ) : (
              <ConversationGlyph row={conversation} />
            )}
            <span className="nav-conversation-text">
              <span className="conversation-title">{title}</span>
              {project && <ProjectDot colour={project.colour} />}
              {timestamp && (
                <time
                  className="nav-conversation-date"
                  dateTime={conversation.updated_at}
                  title={absoluteTime(conversation.updated_at)}
                >
                  {timestamp}
                </time>
              )}
            </span>
          </Button>
        </Hint>
        <div className="nav-conversation-actions">
          <Hint
            label={
              conversation.pinned ? 'Unpin conversation' : 'Pin conversation'
            }
          >
            <Button
              variant="ghost"
              iconOnly
              className={`nav-pin ${conversation.pinned ? 'is-pinned' : ''}`}
              aria-label={`${conversation.pinned ? 'Unpin' : 'Pin'} ${title}`}
              aria-pressed={conversation.pinned}
              onClick={() => void togglePin(conversation)}
            >
              <Pin
                size={14}
                fill={conversation.pinned ? 'currentColor' : 'none'}
                aria-hidden
              />
            </Button>
          </Hint>
          <Menu
            label={`Actions for ${title}`}
            iconOnly
            variant="ghost"
            className="nav-row-menu"
            actions={[
              {
                label: conversation.pinned ? 'Unpin' : 'Pin',
                icon: <Pin size={16} />,
                onSelect: () => void togglePin(conversation),
              },
              {
                label: 'Rename',
                icon: <PencilLine size={16} />,
                onSelect: () => openActions(conversation),
              },
              ...(conversation.incognito
                ? []
                : [
                    {
                      label: 'Move to project…',
                      icon: <FolderInput size={16} />,
                      onSelect: (opener: HTMLButtonElement | null) =>
                        projectActions.moveChats(
                          [
                            {
                              id: conversation.id,
                              title,
                              project_id: conversation.project_id,
                            },
                          ],
                          opener,
                        ),
                    },
                  ]),
              // In a project: this chat's settings become what its new chats start with (5.6 P3).
              ...(project && !project.archived && !conversation.incognito
                ? [
                    {
                      label: "Use this chat's settings for new chats",
                      description: `Model, agent, approval and code folder, for new chats in ${project.name}`,
                      icon: <SlidersHorizontal size={16} />,
                      onSelect: () =>
                        void projectActions.adoptChatSettings(
                          project,
                          conversation.id,
                        ),
                    },
                  ]
                : []),
              incognitoAction(conversation, turnIncognito),
              {
                label: 'Export as Markdown',
                icon: <Upload size={16} />,
                onSelect: () => openActions(conversation, 'markdown'),
              },
              {
                label: 'Export as PDF',
                icon: <FileText size={16} />,
                onSelect: () => openActions(conversation, 'pdf'),
              },
              ...[
                learningMenuItem({
                  id: conversation.id,
                  title,
                  incognito: conversation.incognito,
                }),
              ].filter((item) => item !== null),
              ...forgetMenuItem(conversation),
              {
                label: 'Delete…',
                icon: <Trash2 size={16} />,
                danger: true,
                onSelect: (opener) => openDelete(conversation, opener),
              },
            ]}
          >
            <MoreHorizontal size={16} aria-hidden />
          </Menu>
        </div>
        {selected?.parent_conversation_id === conversation.id && (
          <Button
            variant="ghost"
            className="nav-child-link"
            aria-current={
              location.pathname === `/conversations/${selected.id}`
                ? 'page'
                : undefined
            }
            onClick={() => {
              void controller.selectConversation(selected.id);
              navigate(`/conversations/${selected.id}`);
              onOpenConversation?.();
              overlay.close();
            }}
          >
            <MessageSquare size={14} aria-hidden />
            {selected.title || 'Child conversation'}
          </Button>
        )}
      </li>
    );
  }
  // Recent rows keep the server's order; a date label starts each run.
  function recentList(list: ConversationView[]) {
    let previous = '';
    return list.map((row) => {
      const group = RECENCY_LABELS[recencyGroup(row.updated_at, now)];
      const heading = group !== previous ? group : undefined;
      previous = group;
      return conversationRow(row, heading);
    });
  }
  // One conversation is one confirmation; bulk deletion lives in the Library.
  // From the actions dialog, confirming closes the dialog too (B237). The
  // confirmed conversation goes at once, with Undo while its notice shows.
  function openDelete(
    conversation: ConversationView,
    opener?: HTMLElement | null,
    closeActions?: () => void,
  ) {
    const title = conversation.title || 'this conversation';
    overlay.open({
      kind: 'alert',
      title: `Delete '${title}'?`,
      description: DELETE_WORDS,
      confirmLabel: 'Delete conversation',
      returnFocusTo: opener,
      onConfirm: () => {
        closeActions?.();
        if (controller.getSnapshot().selectedConversationId === conversation.id)
          navigate('/');
        deleteWithUndo(controller, overlay.notify, conversation);
      },
    });
  }
  // What needs the person, projects and favourite agents arrive after the
  // first screen, above rows a hand may already be pressing.
  const heldPress = useHeldPress();
  return (
    <nav
      className="navigation"
      aria-label="Workspace navigation"
      {...heldPress}
    >
      <header className="nav-header">
        {/* The logo is a pointer shortcut to Home; keyboard and assistive
            technology reach Home through its button beside it. */}
        <Link
          className="nav-brand"
          to="/"
          tabIndex={-1}
          aria-hidden
          onClick={openRoute('/')}
        >
          <Brand />
        </Link>
        <div className="nav-header-actions">
          <Hint label="Home">
            <Link
              className="button ghost icon-button icon-action icon-action-sm"
              to="/"
              aria-label="Home"
              aria-current={location.pathname === '/' ? 'page' : undefined}
              onClick={openRoute('/')}
            >
              <Home size={16} aria-hidden />
            </Link>
          </Hint>
          {headerActions}
        </div>
      </header>
      {/* The sidebar's one primary action; ▾ starts an incognito chat (N11)
          or a chat with an agent (B268). Its shortcut shows on hover and focus. */}
      <div className="nav-new-chat">
        <Button
          variant="ghost"
          className="nav-new-chat-main"
          aria-keyshortcuts={ariaKeyShortcut(NEW_CHAT_SHORTCUT)}
          disabled={newChatDisabled}
          aria-busy={creatingChat || undefined}
          onClick={() => {
            overlay.close();
            onNewChat?.();
          }}
        >
          <span className="nav-new-chat-icon" aria-hidden>
            <SquarePen size={15} />
          </span>
          <span className="nav-new-chat-label">New chat</span>
          <span className="nav-new-chat-kbd" aria-hidden>
            <Kbd keys={NEW_CHAT_SHORTCUT} />
          </span>
        </Button>
        {(profileSession ||
          onNewIncognitoChat ||
          (onNewProjectChat && projects.projects.length > 0)) && (
          <Menu
            label="New chat options"
            hint="New chat options"
            iconOnly
            variant="ghost"
            className="nav-new-chat-more"
            onOpenChange={readRunningSandboxes}
            actions={[
              ...(onNewIncognitoChat
                ? [
                    {
                      label: 'New incognito chat',
                      description: 'Nothing in it is saved to memory',
                      icon: <HatGlasses size={16} />,
                      disabled: newChatDisabled,
                      onSelect: () => {
                        overlay.close();
                        onNewIncognitoChat();
                      },
                    },
                  ]
                : []),
              ...(onNewProjectChat && projects.projects.length
                ? [
                    {
                      label: 'New chat in a project…',
                      description: 'With its instructions and settings',
                      icon: <FolderInput size={16} />,
                      disabled: newChatDisabled,
                      onSelect: (opener: HTMLButtonElement | null) => {
                        overlay.close();
                        projectActions.newChatIn(onNewProjectChat, opener);
                      },
                    },
                  ]
                : []),
              ...(profileSession
                ? [
                    // Each agent says what it is for in one short line, so the
                    // Design agent (visual ideas) is not taken for New design.
                    ...favourites.map((profile, index) => ({
                      label: profile.display_name,
                      description: profile.description || undefined,
                      icon: (
                        <AgentAvatar
                          seed={agentSeed(profile.id, profile.id)}
                          size={18}
                        />
                      ),
                      disabled: profileChatDisabled,
                      separatorBefore:
                        index === 0 && Boolean(onNewIncognitoChat),
                      onSelect: () => startProfileChat(profile),
                    })),
                    {
                      label: 'All agents…',
                      icon: <Bot size={16} />,
                      separatorBefore: true,
                      onSelect: openLibrary,
                    },
                  ]
                : []),
              // A sandbox switcher (X1): each running one opens; Sandboxes… lists them all.
              ...(sandboxesHere ? runningSandboxes : []).map(
                (sandbox, index) => ({
                  label: `Open ${sandbox.name}`,
                  description: SANDBOX_TITLE,
                  icon: <FlaskConical size={16} />,
                  separatorBefore: index === 0,
                  onSelect: () => void openSandbox(sandbox),
                }),
              ),
              ...(sandboxesHere
                ? [
                    {
                      label: 'Sandboxes…',
                      icon: <FlaskConical size={16} />,
                      separatorBefore: runningSandboxes.length === 0,
                      onSelect: () => {
                        overlay.close();
                        navigate('/settings/data#sandboxes');
                      },
                    },
                  ]
                : []),
            ]}
          >
            <ChevronDown size={15} aria-hidden />
          </Menu>
        )}
      </div>
      {/* What needs the person (an approval, a problem, an update) sits up here: in the footer it grew the
          sticky footer over the last rows of the list. */}
      <SandboxNotice />
      <ViewOnlyNotice />
      <AttentionIndicator
        load={backgroundReady ? controller.attention : undefined}
        loadApprovals={
          backgroundReady ? controller.pendingApprovals : undefined
        }
        conversations={state.conversations}
        onNavigate={openRoute}
      />
      <NavProjects
        onOpen={() => overlay.close()}
        onNewChat={creatingChat ? undefined : onNewProjectChat}
      />
      <div className="nav-section-header">
        <Button
          id={sectionHeadingId}
          className="nav-heading"
          variant="ghost"
          aria-expanded={sectionOpen}
          aria-controls={sectionId}
          onClick={() => setSectionOpen((open) => !open)}
        >
          {sectionOpen ? (
            <ChevronDown size={14} aria-hidden />
          ) : (
            <ChevronRight size={14} aria-hidden />
          )}
          Conversations
        </Button>
        {sectionOpen && (
          <Segmented
            size="sm"
            className="nav-type-filter"
            label="Filter conversations"
            value={type}
            onChange={setType}
            options={CONVERSATION_TYPES.map((option) => ({
              value: option.value,
              label: option.label,
              icon: TYPE_ICONS[option.value],
              hideLabel: true,
            }))}
          />
        )}
      </div>
      {!sectionOpen && activeTopLevel && (
        <ul className="conversation-list" aria-label="Current conversation">
          {conversationRow(activeTopLevel)}
        </ul>
      )}
      {!sectionOpen && selected?.parent_conversation_id && !selectedParent && (
        <div className="nav-child-parent">
          <Button
            variant="ghost"
            onClick={() =>
              navigate(`/conversations/${selected.parent_conversation_id}`)
            }
          >
            Parent conversation
          </Button>
          <span>{selected.title || 'Child conversation'}</span>
        </div>
      )}
      <section
        id={sectionId}
        className="nav-conversations"
        aria-labelledby={sectionHeadingId}
        hidden={!sectionOpen}
      >
        {sectionOpen && (
          <>
            {listing.error && (
              <div role="alert" className="nav-conversation-error">
                <p>{listing.error.message}</p>
                <Button
                  disabled={listing.loading}
                  onClick={() => void controller.loadMoreConversations(true)}
                >
                  Retry conversations
                </Button>
              </div>
            )}
            {rows.length === 0 &&
            (listing.loading || (listing.hasMore && !listing.error)) ? (
              <Skeleton label="Loading conversations" />
            ) : rows.length === 0 ? (
              <>
                <p className="muted nav-empty">{EMPTY_LABELS[type]}</p>
                {type === 'designer' && onPanel && (
                  <Button
                    variant="ghost"
                    className="nav-more nav-new-design"
                    onClick={openNewDesign}
                  >
                    <Palette size={14} aria-hidden />
                    New design
                  </Button>
                )}
              </>
            ) : (
              <>
                {pinnedRows.length > 0 && (
                  <div className="nav-conversation-group">
                    <h3>Pinned</h3>
                    <ul
                      className="conversation-list"
                      aria-label="Pinned conversations"
                    >
                      {pinnedRows.map((row) => conversationRow(row))}
                    </ul>
                  </div>
                )}
                {recentRows.length > 0 && (
                  <div className="nav-conversation-group">
                    <ul
                      className="conversation-list"
                      aria-label="Recent conversations"
                    >
                      {recentList(recentRows)}
                    </ul>
                  </div>
                )}
              </>
            )}
            {selected?.parent_conversation_id && !selectedParent && (
              <div className="nav-child-parent">
                <Button
                  variant="ghost"
                  onClick={() => {
                    void controller.selectConversation(
                      selected.parent_conversation_id!,
                    );
                    navigate(
                      `/conversations/${selected.parent_conversation_id}`,
                    );
                    onOpenConversation?.();
                    overlay.close();
                  }}
                >
                  Parent conversation
                </Button>
                <span
                  aria-current={
                    location.pathname === `/conversations/${selected.id}`
                      ? 'page'
                      : undefined
                  }
                >
                  {selected.title || 'Child conversation'}
                </span>
              </div>
            )}
            {/* Show all pages in the rest as the list scrolls; the preview
                reads on until it has its rows (a page can hold none). */}
            {listing.hasMore &&
              !listing.error &&
              (expanded || topLevel.length < PREVIEW_COUNT) && (
                <ListEnd loading={listing.loading} onReach={listing.loadMore} />
              )}
            <div className="nav-list-footer">
              {(topLevel.length > PREVIEW_COUNT ||
                (listing.hasMore && topLevel.length > 0)) && (
                <Button
                  className="nav-more"
                  variant="ghost"
                  aria-expanded={expanded}
                  onClick={() => setExpanded((show) => !show)}
                >
                  {expanded ? 'Show less' : 'Show all'}
                </Button>
              )}
              {expanded && listing.rows.length >= 1000 && (
                <Button
                  onClick={() => void controller.loadMoreConversations(true)}
                >
                  Return to newest conversations
                </Button>
              )}
              <Link
                className="button ghost nav-more nav-library"
                to="/library"
                aria-current={
                  location.pathname === '/library' ? 'page' : undefined
                }
                onClick={openRoute('/library')}
              >
                <Library size={14} aria-hidden />
                Conversation library
              </Link>
            </div>
          </>
        )}
      </section>
      {/* Agents, under the conversations: favourite profiles start a chat
          in one click; the library holds the rest. Runs belong to their
          conversation, so none show here (B268). */}
      {profileSession && (
        <section className="nav-agents" aria-labelledby={`${agentsId}-heading`}>
          <div className="nav-section-header">
            <Button
              id={`${agentsId}-heading`}
              className="nav-heading"
              variant="ghost"
              aria-expanded={agentsOpen}
              aria-controls={agentsId}
              onClick={toggleAgents}
            >
              {agentsOpen ? (
                <ChevronDown size={14} aria-hidden />
              ) : (
                <ChevronRight size={14} aria-hidden />
              )}
              Agents
            </Button>
          </div>
          <div id={agentsId} className="nav-agents-body" hidden={!agentsOpen}>
            {agentsOpen && (
              <>
                {favourites.length > 0 && (
                  <div
                    className="nav-agent-favourites"
                    role="group"
                    aria-label="Favourite agents"
                  >
                    {/* Each face carries its name; the tooltip says what a
                        click does and holds a name cut short. */}
                    {favourites.slice(0, FAVOURITE_COUNT).map((profile) => (
                      <Hint
                        key={profile.id}
                        label={`New chat with ${profile.display_name}`}
                      >
                        <Button
                          variant="ghost"
                          className="nav-agent-favourite"
                          aria-label={`New chat with ${profile.display_name}`}
                          disabled={profileChatDisabled}
                          onClick={() => startProfileChat(profile)}
                        >
                          <AgentAvatar
                            seed={agentSeed(profile.id, profile.id)}
                            size={22}
                          />
                          <span className="nav-agent-name">
                            {profile.display_name}
                          </span>
                        </Button>
                      </Hint>
                    ))}
                  </div>
                )}
                <Button
                  variant="ghost"
                  className="nav-all-agents"
                  aria-label={allAgentsLabel(profiles)}
                  onClick={(event) => openLibrary(event.currentTarget)}
                >
                  All agents
                  {profiles && (
                    <span className="nav-all-agents-count" aria-hidden>
                      {profiles.length}
                    </span>
                  )}
                  <ChevronRight size={14} aria-hidden />
                </Button>
              </>
            )}
          </div>
        </section>
      )}
      <footer className="nav-footer" aria-label="Workspace destinations">
        {showBuddy && <BuddySurface />}
        <WakeWordIndicator row />
        {/* Settings is its own row under Buddy's large avatar (B225). */}
        <Link
          className="button ghost nav-row nav-settings"
          to="/settings"
          aria-current={
            location.pathname.startsWith('/settings') ? 'page' : undefined
          }
          onClick={openRoute('/settings')}
        >
          <Settings size={16} aria-hidden />
          <span className="nav-row-label">Settings</span>
          <span
            className="nav-connection"
            data-state={state.status}
            title={CONNECTION_LABELS[state.status] ?? state.status}
            aria-hidden
          />
        </Link>
      </footer>
    </nav>
  );
}

/**
 * The collapsed desktop rail (B11): the same destinations as icons, each with
 * its full name as the accessible label and tooltip.
 */
export function NavigationRail({
  onNewChat,
  onStartProfileChat,
  creatingChat = false,
  railActions,
}: {
  onNewChat?: () => void;
  onStartProfileChat?: (profile: ProfileSummary) => void;
  creatingChat?: boolean;
  /** Expand and commands, owned by the workspace. */
  railActions: ReactNode;
}) {
  const state = useClientState('status', 'conversations', 'handshake');
  const { controller, goalProfileOwner } = useRuntime();
  const overlay = useOverlay();
  const location = useLocation();
  const session = goalProfileOwner?.get();
  // What needs the person is read once the first screen is up.
  const backgroundReady = useBackgroundReady();
  return (
    <nav className="navigation-rail" aria-label="Collapsed navigation">
      <div className="navigation-rail-group">
        {railActions}
        {/* The rail's one prominent action (B268). */}
        <IconButton
          label="New chat"
          shortcut={NEW_CHAT_SHORTCUT}
          className="navigation-rail-new-chat"
          disabled={!onNewChat || creatingChat || state.status !== 'ready'}
          onClick={() => onNewChat?.()}
        >
          <SquarePen size={18} aria-hidden />
        </IconButton>
        <Hint label="Home">
          <Link
            className="button ghost icon-button icon-action icon-action-md"
            to="/"
            aria-label="Home"
            aria-current={location.pathname === '/' ? 'page' : undefined}
          >
            <Home size={18} aria-hidden />
          </Link>
        </Hint>
        {session && (
          <IconButton
            label="Agents"
            onClick={(event) =>
              openProfiles(event.currentTarget, {
                overlay,
                controller,
                session,
                onStartProfileChat,
              })
            }
          >
            <Bot size={18} aria-hidden />
          </IconButton>
        )}
      </div>
      <div className="navigation-rail-group navigation-rail-footer">
        <SandboxNotice compact />
        <ViewOnlyNotice compact />
        <WakeWordIndicator />
        <AttentionIndicator
          load={backgroundReady ? controller.attention : undefined}
          loadApprovals={
            backgroundReady ? controller.pendingApprovals : undefined
          }
          conversations={state.conversations}
          compact
        />
        <Hint label="Settings">
          <Link
            className="button ghost icon-button icon-action icon-action-md"
            to="/settings/models"
            aria-label="Settings"
            aria-current={
              location.pathname.startsWith('/settings') ? 'page' : undefined
            }
          >
            <Settings size={18} aria-hidden />
          </Link>
        </Hint>
        <BuddySurface />
      </div>
    </nav>
  );
}
