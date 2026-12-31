import {
  memo,
  Suspense,
  useEffect,
  useEffectEvent,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
} from 'react';
import * as DockTabs from '@radix-ui/react-tabs';
import { Link, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { Group, Panel, Separator, usePanelRef } from 'react-resizable-panels';
import {
  Activity,
  ArrowDownToLine,
  ArrowRightToLine,
  Bot,
  BookOpen,
  Brain,
  ChevronLeft,
  Clapperboard,
  PanelsTopLeft,
  Code2,
  Columns3,
  Compass,
  Copy,
  Globe,
  LayoutTemplate,
  Home as HomeIcon,
  Library,
  Lightbulb,
  Loader2,
  MessageSquare,
  Maximize2,
  Minimize2,
  MoreHorizontal,
  PanelLeft,
  PanelRight,
  Palette,
  PanelRightClose,
  PencilLine,
  RotateCcw,
  Search,
  Settings as SettingsIcon,
  SquareTerminal,
  Workflow,
  X,
  type LucideIcon,
} from 'lucide-react';
import {
  Button,
  EmptyState,
  ErrorState,
  Hint,
  IconButton,
  Menu,
  Skeleton,
  type MenuAction,
} from '../../ui/primitives';
import { useOverlay } from '../../ui/overlays';
import { appPwaClient } from '../../pwa/client';
import { useClientSelector, useRuntime } from '../../runtime';
import { useBackgroundReady } from '../../shell-settled';
import {
  closeAllPanels,
  closePanel,
  closeResourcePanels,
  focusPanel,
  movePanel,
  navigationInDrawer,
  navigationIsRail,
  openPanel,
  panelKey,
  panelPresentation,
  panelRegistry,
  panelStatus,
  regionBounds,
  resetLayout,
  resizeRegion,
  widenSide,
  samplePanels,
  toggleRegion,
  type PanelInstance,
  type PanelLayout,
  type PanelPlacement,
} from '../panels/model';
import { PanelSubscriptions } from '../panels/subscriptions';
import { useDeletingConversations } from './delete-with-undo';
import { bindVisualViewportState, useWorkspaceLayout } from './layout';
import CommandPalette, {
  type PaletteCommand,
  type PaletteFile,
} from './CommandPalette';
import { outputTitle } from './outputs';
import {
  SETTINGS_CHANGED,
  saveSwitch,
  settingsSwitches,
  type PaletteSwitch,
} from './palette-switches';
import { lastKnown } from '../../api/behind-page';
import { clientError } from '../../api/errors';
import Navigation, { NavigationRail } from './Navigation';
import PhoneTabBar, { phoneTabFor, type PhoneTab } from './PhoneTabBar';
import PhoneNotices from './PhoneNotices';
import { MomentStrip } from '../proactive/MomentStrip';
import { proactivePaletteCommands } from '../proactive/palette';
import { useProactive, useProactiveOn } from '../proactive/proactive-state';
import { installEdgeSwipe } from './edge-swipe';
import { ContextHostContext, useContextHostOwner } from './context-host';
import Home from './Home';
import useNewChat from './useNewChat';
import { WakeWordHost } from '../voice/WakeWord';
import { reconcilePanelPresentation } from '../panels/presentation';
import Conversation from './Conversation';
import { canAutoOpenDesign } from './design-auto-open';
import type {
  ClientStatus,
  ConversationView,
  PanelDescriptor,
  ResourceView,
  SearchHit,
} from '../../api/types';
import {
  onResourcePanelRequest,
  type ResourcePanelRequest,
} from '../panels/panel-requests';
import { designCommandSets } from '../panels/design-commands';
import { BROWSER_PANEL, onBrowserPaneRequest } from '../browser/open-pane';
import PagePanel from '../pages/PagePanel';
import { SurfacePanel } from './surfaces/SurfacePanel';
import {
  onSurfaceRequest,
  SURFACE_PANEL_KIND,
  type SurfaceRequest,
} from './surfaces/open-surface';
import { loadedPage, loadTheRest } from './loaded-page';
import {
  VIDEO_PANEL_KIND,
  onVideoRequest,
  takeWaitingVideo,
  type VideoRequest,
} from '../video/open-video';
import { forgetVideosOf } from '../video/video-drafts';
import {
  PAGE_PANEL_KIND,
  onPageRequest,
  requestPagePanel,
  takeWaitingPage,
  type PageRequest,
} from '../pages/open-page';
import {
  TERMINAL_MIN_HEIGHT,
  TerminalSlot,
  useTerminalDock,
} from '../panels/terminal-dock';
import {
  WorkspaceActionsContext,
  type WorkspaceActions,
} from './workspace-actions';
import { openAgentProfiles } from './agent-profiles';
import { useBackgroundNotices } from './background-notices';
import { useApprovalNotices } from './InPlaceApproval';
import type { ProfileSummary } from '../settings/GoalProfileSettings';
import { rememberOutsideSettings } from '../settings/return-path';
import { showChat } from '../../api/read-place';
import '../../ui/styles/phone-shell.css';

const subscriptions = new PanelSubscriptions();
const ResourcePanel = loadedPage(() => import('../panels/ResourcePanel'));
const BrowserPane = loadedPage(() => import('../browser/BrowserPane'));
const VideoPanel = loadedPage(() => import('../video/VideoPanel'));

/** A phone's header names the place; Home is Row-Bot's own (D1). */
const PHONE_TITLES: Record<PhoneTab, string> = {
  home: 'Row-Bot',
  chats: 'Chats',
  workflows: 'Workflows',
  settings: 'Settings',
};

/** A monochrome glyph per panel kind for the right region's tabs. */
function panelIcon(descriptor: PanelDescriptor): LucideIcon {
  return descriptor.panel_kind === 'artifact.preview'
    ? Palette
    : descriptor.panel_kind === 'workspace.inspector'
      ? Code2
      : descriptor.panel_kind === 'browser.live'
        ? Globe
        : descriptor.panel_kind === PAGE_PANEL_KIND
          ? LayoutTemplate
          : descriptor.panel_kind === VIDEO_PANEL_KIND
            ? Clapperboard
            : descriptor.panel_kind === SURFACE_PANEL_KIND
              ? PanelsTopLeft
              : BookOpen;
}

/** The sheet header names the kind; the panel itself shows the resource. */
function panelKindLabel(descriptor: PanelDescriptor): string {
  return descriptor.panel_kind === 'artifact.preview'
    ? 'Design'
    : descriptor.panel_kind === 'workspace.inspector'
      ? 'Developer'
      : descriptor.panel_kind === 'browser.live'
        ? 'Browser'
        : descriptor.title;
}

/** A page beside its chat (N5); its id is the panel's subresource key. */
function PagePanelContent({
  panel,
  visible,
}: {
  panel: PanelInstance;
  visible: boolean;
}) {
  const conversationId = useClientSelector(
    (value) => value.selectedConversationId,
  );
  const pageId = panel.descriptor.subresource_key ?? '';
  if (!conversationId || !pageId) return null;
  return (
    <PagePanel
      conversationId={conversationId}
      pageId={pageId}
      visible={visible}
    />
  );
}

/** An interface a reply drew, beside its chat ("Open bigger"); its surface id is the subresource key. */
function SurfacePanelContent({ panel }: { panel: PanelInstance }) {
  const conversationId = useClientSelector(
    (value) => value.selectedConversationId,
  );
  const surfaceId = panel.descriptor.subresource_key ?? '';
  if (!conversationId || !surfaceId) return null;
  return <SurfacePanel conversationId={conversationId} surfaceId={surfaceId} />;
}

/** A video project beside its chat (5.3.1 B3); its id is the subresource key. */
function VideoPanelContent({
  panel,
  visible,
}: {
  panel: PanelInstance;
  visible: boolean;
}) {
  const conversationId = useClientSelector(
    (value) => value.selectedConversationId,
  );
  const projectId = panel.descriptor.subresource_key ?? '';
  if (!conversationId || !projectId) return null;
  return (
    <VideoPanel
      conversationId={conversationId}
      projectId={projectId}
      visible={visible}
    />
  );
}

/** Ctrl+` toggles the terminal: Control on every platform, as in VS Code. */
function terminalShortcut(event: globalThis.KeyboardEvent): boolean {
  return (
    !event.isComposing &&
    event.ctrlKey &&
    !event.metaKey &&
    !event.altKey &&
    !event.shiftKey &&
    !event.repeat &&
    event.code === 'Backquote'
  );
}

/** Keyboard shortcut match: Mod is Command on macOS and Control elsewhere. */
function shortcut(
  event: globalThis.KeyboardEvent,
  key: string,
  shift = false,
): boolean {
  return (
    !event.isComposing &&
    !event.altKey &&
    event.shiftKey === shift &&
    !event.repeat &&
    (event.ctrlKey || event.metaKey) &&
    event.key.toLowerCase() === key
  );
}
export const panelMetrics = Object.assign(subscriptions.metrics, {
  renders: 0,
});

const SamplePanel = memo(function SamplePanel({
  panel,
  visible,
}: {
  panel: PanelInstance;
  visible: boolean;
}) {
  if (import.meta.env.VITE_ENABLE_FIXTURES === '1') panelMetrics.renders += 1;
  const { controller } = useRuntime();
  const [revision, setRevision] = useState('0');
  useEffect(() => {
    const observer = subscriptions.acquire(
      panelKey(panel.descriptor),
      (notify) => {
        const publish = () => notify(panel.descriptor.resource_revision ?? '1');
        publish();
        return controller.subscribe(publish);
      },
      setRevision,
      visible,
    );
    return observer.release;
  }, [controller, panel.descriptor, visible]);
  const status = panelStatus(panel.descriptor, {
    capabilities: new Set(),
    resources: new Map(),
  });
  if (status !== 'ready')
    return (
      <EmptyState title={`Panel ${status.replaceAll('-', ' ')}`}>
        The resource is not available in this workspace. Close the panel or try
        again when access is restored.
      </EmptyState>
    );
  return (
    <div className="sample-panel stack">
      <span className="eyebrow">Sample panel</span>
      <h2>{panel.descriptor.title}</h2>
      <p>
        {panel.descriptor.panel_kind === 'fake.info'
          ? 'Keep useful context beside your conversation. These sample notes stay separate from your conversations and files.'
          : 'Activity will appear here as you work. This preview uses a local sample and does not start any tasks.'}
      </p>
      <div className="sample-card">
        <MessageSquare size={20} aria-hidden />
        <div>
          <strong>Your conversation stays in place</strong>
          <p className="muted">Move, resize or close this panel at any time.</p>
        </div>
      </div>
      <small>View revision {revision}</small>
    </div>
  );
});

function BrowserPanel({ visible }: { visible: boolean }) {
  const conversationId = useClientSelector(
    (value) => value.selectedConversationId,
  );
  if (!visible) return null;
  if (!conversationId)
    return (
      <EmptyState title="No conversation open">
        Open a conversation to see the pages Row-Bot uses in it.
      </EmptyState>
    );
  return <BrowserPane conversationId={conversationId} visible={visible} />;
}

function PanelContent(props: { panel: PanelInstance; visible: boolean }) {
  return (
    <Suspense fallback={<Skeleton label="Opening panel" />}>
      <PanelView {...props} />
    </Suspense>
  );
}

function PanelView({
  panel,
  visible,
}: {
  panel: PanelInstance;
  visible: boolean;
}) {
  return panel.descriptor.panel_kind === 'artifact.preview' ||
    panel.descriptor.panel_kind === 'workspace.inspector' ? (
    <ResourcePanel panel={panel} visible={visible} />
  ) : panel.descriptor.panel_kind === 'browser.live' ? (
    <BrowserPanel visible={visible} />
  ) : panel.descriptor.panel_kind === PAGE_PANEL_KIND ? (
    <PagePanelContent panel={panel} visible={visible} />
  ) : panel.descriptor.panel_kind === VIDEO_PANEL_KIND ? (
    <VideoPanelContent panel={panel} visible={visible} />
  ) : panel.descriptor.panel_kind === SURFACE_PANEL_KIND ? (
    <SurfacePanelContent panel={panel} />
  ) : import.meta.env.VITE_ENABLE_FIXTURES === '1' ? (
    <SamplePanel panel={panel} visible={visible} />
  ) : (
    <EmptyState title="Panel unavailable">
      Choose a bound resource to open its panel.
    </EmptyState>
  );
}

/** Connection problems offer Reconnect or Reload, never another app (B110). */
function connectionTitle(status: ClientStatus) {
  return status === 'incompatible'
    ? 'Reload to continue'
    : status === 'unauthorized'
      ? 'Connect to continue'
      : 'Connection interrupted';
}
function connectionMessage(status: ClientStatus, message: string) {
  return status === 'disconnected'
    ? 'Disconnected. What you last saw is kept, and your unsent message stays on this device. Sending and live updates resume when Row-Bot reconnects.'
    : message;
}
/**
 * A reconnect fixes itself, maybe after minutes (SB9): a calm notice that says
 * so, with Try now, not the red error kept for being offline.
 */
/** How long a chat may load before Row-Bot not answering is said (R32a). */
const STALLED_MS = 10000;
/** True once *waiting* has lasted `STALLED_MS`; false again when it ends. */
function useStalled(waiting: boolean): boolean {
  const [stalled, setStalled] = useState(false);
  useEffect(() => {
    if (!waiting) return;
    const timer = setTimeout(() => setStalled(true), STALLED_MS);
    return () => {
      clearTimeout(timer);
      setStalled(false);
    };
  }, [waiting]);
  return waiting && stalled;
}
/** `what` picks up by itself: the open chat, or Home with none open (R12). */
function ReconnectingNotice({
  onTryNow,
  what = 'the chat',
}: {
  onTryNow: () => void;
  what?: string;
}) {
  return (
    <div className="reconnecting-notice" role="status">
      <div className="reconnecting-notice-head">
        <Loader2 size={16} className="spin" aria-hidden />
        <strong>Reconnecting…</strong>
        <Hint label="Reconnect now">
          <Button onClick={onTryNow}>Try now</Button>
        </Hint>
      </div>
      <p>
        Row-Bot isn’t answering yet. What you last saw is kept, and {what} picks
        up by itself when it’s back.
      </p>
    </div>
  );
}

export default function Workspace() {
  const state = {
    status: useClientSelector((value) => value.status),
    error: useClientSelector((value) => value.error),
    handshake: useClientSelector((value) => value.handshake),
    // Panels stay open while the line is down: which Row-Bot they belong to doesn't change.
    instance: useClientSelector((value) => lastKnown(value)?.instance_id),
    workspace: useClientSelector((value) => value.workspace),
    selectedConversationId: useClientSelector(
      (value) => value.selectedConversationId,
    ),
    loadingConversation: useClientSelector(
      (value) => value.loadingConversation,
    ),
    suggestions: useClientSelector((value) => value.suggestions),
    generation: useClientSelector((value) => value.projection?.generation),
    // Looked at once a reply has ended: the shell isn't drawn again with every
    // word of one that is streaming in.
    endedRows: useClientSelector((value) =>
      value.projection?.generation?.status === 'running'
        ? undefined
        : (value.history ?? value.projection)?.rows,
    ),
  };
  const { controller, goalProfileOwner } = useRuntime();
  const overlay = useOverlay();
  // Proactive's palette commands and moments are read once the first screen
  // is up (Home's For you reads at once).
  const backgroundReady = useBackgroundReady();
  useEffect(() => {
    if (backgroundReady) void loadTheRest();
  }, [backgroundReady]);
  const proactiveOn = useProactiveOn(backgroundReady ? undefined : null);
  const { store: proactive } = useProactive(backgroundReady ? undefined : null);
  const paletteSequence = useRef(0);
  const agentProfiles = useRef(new Map<string, ProfileSummary>());
  const location = useLocation();
  const navigate = useNavigate();
  const routeConversation = /^\/conversations\/([^/]+)$/.exec(
    location.pathname,
  )?.[1];
  const conversationId = routeConversation
    ? decodeURIComponent(routeConversation)
    : null;
  const homeOpen = location.pathname === '/';
  const routeOpen = !homeOpen && !routeConversation;
  // A server that stops answering (asleep, frozen) fails nothing: a chat
  // that keeps loading says so, with Try now (R32a).
  const loadStalled = useStalled(
    state.status === 'loading' || state.loadingConversation,
  );
  const settingsOpen = location.pathname.startsWith('/settings');
  // Close settings goes back to where the person was (a chat, Workflows), not always Home.
  useEffect(() => {
    if (!settingsOpen)
      rememberOutsideSettings(location.pathname + location.search);
  }, [settingsOpen, location.pathname, location.search]);
  const [layout, setLayout] = useWorkspaceLayout(
    state.instance,
    conversationId ?? 'home',
  );
  const creation = useNewChat();
  // The installed app's New chat shortcut opens /app-v2/?new=chat: once per visit.
  const shortcutVisit = useRef('');
  const newChatShortcut =
    homeOpen && new URLSearchParams(location.search).get('new') === 'chat';
  useEffect(() => {
    if (
      !newChatShortcut ||
      state.status !== 'ready' ||
      shortcutVisit.current === location.key
    )
      return;
    shortcutVisit.current = location.key;
    // Back from the new chat (a phone's ‹) lands on plain Home, which a
    // reload must not take for the shortcut again. The address alone changes:
    // a route change would stop New chat from opening the chat it makes.
    window.history.replaceState(
      window.history.state,
      '',
      window.location.pathname,
    );
    void creation.newChat();
  }, [newChatShortcut, state.status, location.key, creation]);
  // The desktop terminal (B249): a dock under the conversation, a
  // full-screen sheet on phones. Closing it keeps the session.
  const terminal = useTerminalDock();
  const terminalRef = usePanelRef();
  const terminalSlot = useRef<HTMLDivElement>(null);
  const terminalButton = useRef<HTMLButtonElement>(null);
  const terminalFocusReturn = useRef(false);
  const terminalAvailable =
    Boolean(conversationId) &&
    Boolean(
      state.handshake?.application_capabilities?.includes('native:terminal'),
    );
  useBackgroundNotices(
    conversationId,
    (id) => navigate(`/conversations/${encodeURIComponent(id)}`),
    (id) => navigate(`/?tab=workflows&workflow=${encodeURIComponent(id)}`),
  );
  const homeTab = new URLSearchParams(location.search).get('tab') ?? '';
  useApprovalNotices(
    conversationId,
    location.pathname === '/' && (homeTab === '' || homeTab === 'overview'),
  );
  const connectionAction =
    state.error?.recovery === 'update' ? (
      <Button onClick={() => window.location.reload()}>Reload</Button>
    ) : (
      <Button onClick={() => void controller.reconnect()}>Reconnect</Button>
    );
  const { host: contextHost, parking: contextParking } = useContextHostOwner();
  // Mod+. toggles the conversation's Context card; each press bumps this.
  const [contextToggle, setContextToggle] = useState(0);
  const pendingPanel = useRef<{
    descriptor: (typeof samplePanels)[number];
    selectionVersion: number;
    originRouteKey: string;
    instance: string | undefined;
  } | null>(null);
  const observedGeneration = useRef<{
    id: string;
    designRevision: string;
  } | null>(null);
  const designBaseline = useRef<{
    conversation: string;
    revision: string;
  } | null>(null);
  if (
    conversationId &&
    state.workspace?.conversation_id === conversationId &&
    designBaseline.current?.conversation !== conversationId
  ) {
    designBaseline.current = {
      conversation: conversationId,
      revision:
        state.workspace.resources.find(
          (item) => item.binding.kind === 'artifact',
        )?.resource_revision ?? '',
    };
  }
  const handledGeneration = useRef('');
  const pendingDesignGeneration = useRef('');
  const [completedDesign, setCompletedDesign] = useState<{
    conversation: string;
    binding: string;
  } | null>(null);
  const [maximizedPanelId, setMaximizedPanelId] = useState<string | null>(null);
  const [phoneSlot, setPhoneSlot] = useState<HTMLElement | null>(null);
  const [phoneTitle, setPhoneTitle] = useState<HTMLElement | null>(null);
  const autoOpenDesign = useEffectEvent(
    (
      panel: (typeof samplePanels)[number],
      resources: readonly ResourceView[],
    ) => showPanel(panel, undefined, resources, { wide: true }),
  );
  // A panel asked for another resource's panel (a design it duplicated), or
  // to close its own (a design it deleted).
  const openRequestedPanel = useEffectEvent((request: ResourcePanelRequest) => {
    if (request.conversationId !== conversationId) return;
    if (request.close) {
      setLayout((previous) =>
        closeResourcePanels(previous, request.resourceRef),
      );
      return;
    }
    void controller
      .workspaceFor(request.conversationId)
      .then((fresh) => {
        const item = fresh.resources.find(
          (entry) =>
            entry.resource_ref === request.resourceRef && entry.available,
        );
        if (
          !item ||
          controller.getSnapshot().selectedConversationId !==
            request.conversationId
        )
          return;
        showPanel(
          {
            panel_kind:
              item.binding.kind === 'artifact'
                ? 'artifact.preview'
                : 'workspace.inspector',
            title: item.title,
            resource_ref: item.resource_ref,
            resource_kind: item.binding.kind,
            resource_revision: item.resource_revision,
          },
          undefined,
          fresh.resources,
          { wide: true },
        );
      })
      .catch(() => {
        // The copy stays listed in Context if the read fails.
      });
  });
  useEffect(() => onResourcePanelRequest(openRequestedPanel), []);
  // Chats › Files opens a design or code folder with its chat (A2).
  const requestedResource = (
    location.state as { openResource?: unknown } | null
  )?.openResource;
  useEffect(() => {
    if (conversationId && typeof requestedResource === 'string')
      openRequestedPanel({ conversationId, resourceRef: requestedResource });
  }, [conversationId, requestedResource]);
  // The live browser step or an approval's picture opens the Browser pane (N12-A).
  const openBrowserPane = useEffectEvent((conversation: string) => {
    if (conversation === conversationId)
      showPanel({
        ...BROWSER_PANEL,
        required_capabilities: [...BROWSER_PANEL.required_capabilities],
      });
  });
  useEffect(() => onBrowserPaneRequest(openBrowserPane), []);
  // A page card's Open, or Library › Pages, opens the page beside its chat (N5).
  const openPage = useEffectEvent((request: PageRequest) => {
    if (request.conversationId !== conversationId) return false;
    showPanel(
      {
        panel_kind: PAGE_PANEL_KIND,
        title: request.title,
        subresource_key: request.pageId,
      },
      undefined,
      undefined,
      { wide: true },
    );
    return true;
  });
  useEffect(() => onPageRequest(openPage), []);
  useEffect(() => {
    const waiting = conversationId ? takeWaitingPage(conversationId) : null;
    if (waiting) openPage(waiting);
  }, [conversationId]);
  // A video project's card opens the Video panel beside its chat (5.3.1 B3).
  const openVideo = useEffectEvent((request: VideoRequest) => {
    if (request.conversationId !== conversationId) return false;
    showPanel(
      {
        panel_kind: VIDEO_PANEL_KIND,
        title: request.title,
        subresource_key: request.projectId,
      },
      undefined,
      undefined,
      { wide: true },
    );
    return true;
  });
  useEffect(() => onVideoRequest(openVideo), []);
  // A surface's Open bigger shows the interface beside its chat (generative UI).
  const openSurface = useEffectEvent((request: SurfaceRequest) => {
    if (request.conversationId !== conversationId) return false;
    showPanel(
      {
        panel_kind: SURFACE_PANEL_KIND,
        title: request.title,
        subresource_key: request.surfaceId,
      },
      undefined,
      undefined,
      { wide: true },
    );
    return true;
  });
  useEffect(() => onSurfaceRequest(openSurface), []);
  useEffect(() => {
    const waiting = conversationId ? takeWaitingVideo(conversationId) : null;
    if (waiting) openVideo(waiting);
  }, [conversationId]);
  const presentationScope = useRef({
    conversationId,
    routeKey: location.key,
    setLayout,
  });
  useEffect(() => {
    if (!maximizedPanelId) return;
    // An Escape that closed a menu, a presentation or a selection inside
    // the panel was already handled (marked as such); only a free one leaves.
    const restore = (event: globalThis.KeyboardEvent) => {
      if (event.key === 'Escape' && !event.defaultPrevented)
        setMaximizedPanelId(null);
    };
    document.addEventListener('keydown', restore);
    return () => document.removeEventListener('keydown', restore);
  }, [maximizedPanelId]);
  useEffect(() => {
    if (
      maximizedPanelId &&
      !layout.panels.some(
        (panel) =>
          panel.instance_id === maximizedPanelId &&
          (!panel.descriptor.resource_ref ||
            panel.descriptor.resource_ref.startsWith(`${conversationId}:`)),
      )
    )
      setMaximizedPanelId(null);
  }, [conversationId, layout.panels, maximizedPanelId]);
  useLayoutEffect(() => {
    presentationScope.current = {
      conversationId,
      routeKey: location.key,
      setLayout,
    };
  });
  const restoredScope = useRef('');
  const currentLayout = useRef(layout);
  useLayoutEffect(() => {
    currentLayout.current = layout;
  }, [layout]);
  const workspaceRef = useRef<HTMLDivElement>(null);
  const openPanelRef = useRef<HTMLButtonElement>(null);
  const panelFocusPending = useRef(false);
  const navRef = usePanelRef();
  const sideRef = usePanelRef();
  const bottomRef = usePanelRef();
  const desktop = layout.widthClass === 'desktop';
  // Just past a tablet's width the sidebar doesn't fit beside a chat and a panel: its rail opens it as a drawer.
  const navigationDrawer = !desktop || navigationInDrawer(layout);
  const navigationRail = navigationIsRail(layout);
  // Phones get one 48px conversation header (back, title, ⋯); tablets keep
  // their icon actions in the same single row.
  const phone = layout.widthClass === 'phone';
  const terminalDocked = terminalAvailable && terminal.open && !phone;
  const terminalSheet = terminalAvailable && terminal.open && phone;
  // The conversation keeps at least 30% of the height.
  const terminalMax = Math.max(
    TERMINAL_MIN_HEIGHT,
    Math.round(layout.height * 0.7),
  );
  const sidePanels = layout.panels.filter(
    (panel) =>
      panel.placement === 'side' &&
      (!panel.descriptor.resource_ref ||
        panel.descriptor.resource_ref.startsWith(
          `${state.selectedConversationId}:`,
        )),
  );
  const bottomPanels = layout.panels.filter(
    (panel) =>
      panel.placement === 'bottom' &&
      (!panel.descriptor.resource_ref ||
        panel.descriptor.resource_ref.startsWith(
          `${state.selectedConversationId}:`,
        )),
  );
  const sideVisible =
    Boolean(conversationId) &&
    desktop &&
    sidePanels.length > 0 &&
    !layout.side.collapsed;
  const bottomVisible =
    Boolean(conversationId) &&
    desktop &&
    bottomPanels.length > 0 &&
    !layout.bottom.collapsed;
  const compact =
    conversationId && !desktop
      ? layout.panels.find(
          (panel) =>
            panel.instance_id === layout.activePanelId &&
            (!panel.descriptor.resource_ref ||
              panel.descriptor.resource_ref.startsWith(
                `${state.selectedConversationId}:`,
              )) &&
            panelPresentation(layout, panel) === 'tab',
        )
      : undefined;
  const chatOpening = state.status === 'loading' || state.loadingConversation;
  // Home and an open chat have the connection banner. On other pages, behind a
  // full panel or terminal, and while a chat opens, the app's own offline line
  // says it.
  const bannerShown =
    state.status === 'disconnected' &&
    Boolean(state.error) &&
    (homeOpen || !(chatOpening || routeOpen || compact || terminalSheet));
  // A panel over the chat still shows this chat; Home and the other pages don't.
  const shownChat = homeOpen || routeOpen ? null : state.selectedConversationId;
  useLayoutEffect(() => {
    showChat(shownChat);
    return () => showChat(undefined);
  }, [shownChat]);
  useLayoutEffect(() => {
    appPwaClient.showBanner(bannerShown);
    return () => appPwaClient.showBanner(false);
  }, [bannerShown]);
  // Before anything shows: the chat that was open stays on the page behind the others, and drawing a long one
  // again took longer than opening the new one.
  // Only as the address changes: a press in a list picks the chat first, and the address follows it.
  const [drawnFor, setDrawnFor] = useState(conversationId);
  const chatChanging =
    Boolean(state.handshake && conversationId) &&
    conversationId !== drawnFor &&
    conversationId !== state.selectedConversationId;
  useLayoutEffect(() => {
    setDrawnFor(conversationId);
    if (
      conversationId &&
      conversationId !== controller.getSnapshot().selectedConversationId
    )
      void controller.selectConversation(conversationId);
  }, [controller, conversationId]);
  // The open conversation was deleted in another window (or found deleted): go Home and say so, rather than
  // leave an empty chat with no composer on its address. Only the server saying so counts: a sign-in
  // replaced after a restart also closes the chat for a moment, and reopens it.
  const deletedConversation = useClientSelector(
    (value) => value.deletedConversationId ?? null,
  );
  // One the person is deleting here already says so, with Undo.
  const deletingHere = useDeletingConversations();
  useEffect(() => {
    if (deletedConversation) forgetVideosOf(deletedConversation);
    if (!conversationId || deletedConversation !== conversationId) return;
    navigate('/', { replace: true });
    if (!deletingHere.has(conversationId))
      overlay.notify('That conversation was deleted.');
  }, [deletedConversation, conversationId, navigate, overlay, deletingHere]);
  const reconcileResources = useEffectEvent(() => {
    const workspace = state.workspace;
    if (
      !conversationId ||
      state.loadingConversation ||
      workspace?.conversation_id !== conversationId ||
      state.selectedConversationId !== conversationId
    )
      return;
    const scope = JSON.stringify([state.instance, conversationId]);
    const source = restoredScope.current === scope ? 'update' : 'restore';
    restoredScope.current = scope;
    const result = reconcilePanelPresentation(currentLayout.current, {
      conversationId,
      activeConversationId: state.selectedConversationId,
      resources: workspace.resources,
      hints: state.suggestions
        .filter((item) => item.conversation_id === conversationId)
        .map((item) => item.descriptor),
      source,
      autoOpenResources: false,
    });
    currentLayout.current = result.layout;
    setLayout(result.layout);
    if (result.available.length)
      overlay.notify(
        `${result.available.map((item) => item.title).join(', ')} available in panels`,
      );
    const waiting = pendingPanel.current;
    if (waiting?.descriptor.resource_ref?.startsWith(`${conversationId}:`)) {
      pendingPanel.current = null;
      showPanel(waiting.descriptor);
    }
  });
  useEffect(() => {
    const waiting = pendingPanel.current;
    if (
      waiting &&
      (waiting.selectionVersion !== controller.getSelectionVersion() ||
        waiting.instance !== state.instance ||
        (waiting.originRouteKey !== location.key &&
          !waiting.descriptor.resource_ref?.startsWith(`${conversationId}:`)))
    )
      pendingPanel.current = null;
    reconcileResources();
  }, [
    controller,
    location.key,
    conversationId,
    state.workspace,
    state.suggestions,
    state.loadingConversation,
    state.selectedConversationId,
    state.instance,
  ]);
  useEffect(() => {
    const generation = state.generation;
    const design = state.workspace?.resources.find(
      (item) => item.binding.kind === 'artifact',
    );
    if (
      !conversationId ||
      state.selectedConversationId !== conversationId ||
      !generation
    )
      return;
    if (
      generation.status === 'running' &&
      designBaseline.current?.conversation !== conversationId
    ) {
      observedGeneration.current = {
        id: generation.generation_id,
        designRevision: design?.resource_revision ?? '',
      };
      return;
    }
    if (
      generation.status !== 'completed' ||
      handledGeneration.current === generation.generation_id ||
      pendingDesignGeneration.current === generation.generation_id ||
      (observedGeneration.current?.id !== generation.generation_id &&
        designBaseline.current?.conversation !== conversationId)
    )
      return;
    pendingDesignGeneration.current = generation.generation_id;
    const baseline =
      designBaseline.current?.conversation === conversationId
        ? designBaseline.current.revision
        : (observedGeneration.current?.designRevision ?? '');
    void controller
      .workspaceFor(conversationId)
      .then((fresh) => {
        if (
          fresh.conversation_id !== conversationId ||
          controller.getSnapshot().selectedConversationId !== conversationId
        )
          return;
        const currentDesign = fresh.resources.find(
          (item) => item.binding.kind === 'artifact',
        );
        designBaseline.current = {
          conversation: conversationId,
          revision: currentDesign?.resource_revision ?? '',
        };
        // Only a design the turn actually changed opens; the wording of a
        // message never does (decision 12, B113).
        const updated = fresh.resources.find(
          (item) =>
            item.binding.kind === 'artifact' &&
            item.available &&
            item.resource_revision !== baseline,
        );
        if (!updated) return;
        handledGeneration.current = generation.generation_id;
        if (
          canAutoOpenDesign(
            conversationId,
            location.pathname,
            document.visibilityState,
            document.activeElement,
            controller.getDraft(conversationId).text,
          )
        ) {
          autoOpenDesign(
            {
              panel_kind: 'artifact.preview',
              title: updated.title,
              resource_ref: updated.resource_ref,
              resource_kind: 'artifact',
              resource_revision: updated.resource_revision,
            },
            fresh.resources,
          );
        } else {
          setCompletedDesign({
            conversation: conversationId,
            binding: updated.binding.binding_id,
          });
        }
      })
      .catch(() => {
        // The bound design remains accessible in Context if a refresh fails.
      })
      .finally(() => {
        if (pendingDesignGeneration.current === generation.generation_id)
          pendingDesignGeneration.current = '';
      });
  }, [
    controller,
    conversationId,
    location.pathname,
    state.generation,
    state.endedRows,
    state.selectedConversationId,
    state.workspace,
  ]);
  const closeCompactSheet = useEffectEvent(() =>
    overlay.dismiss('workspace-panel'),
  );
  // Anything in the navigation drawer that changes the route (Buddy,
  // Agents, a destination) leaves the drawer behind. Closing after the
  // navigation keeps its history step from undoing the new route.
  const closeNavigationDrawer = useEffectEvent(() =>
    overlay.dismiss('navigation-drawer'),
  );
  useEffect(() => {
    closeNavigationDrawer();
  }, [location.pathname]);
  useEffect(() => {
    if (desktop) closeCompactSheet();
  }, [desktop]);
  function openSearchHit(hit: SearchHit) {
    const ticket = ++paletteSequence.current;
    void controller
      .selectConversation(hit.conversation_id)
      .then(async () => {
        if (
          ticket !== paletteSequence.current ||
          controller.getSnapshot().selectedConversationId !==
            hit.conversation_id ||
          controller.getSnapshot().conversation?.id !== hit.conversation_id
        )
          return;
        const selection = controller.getSelectionVersion();
        if (hit.message_id) await controller.showHistory(hit.message_id);
        if (
          ticket !== paletteSequence.current ||
          controller.getSelectionVersion() !== selection
        )
          return;
        navigate(`/conversations/${hit.conversation_id}`, { replace: true });
        const target = Array.from(
          document.querySelectorAll<HTMLElement>('[data-message-id]'),
        ).find((element) => element.dataset.messageId === hit.message_id);
        overlay.close(target);
      })
      .catch(() =>
        overlay.notify('That result is no longer available. Search again.'),
      );
  }
  /**
   * A settings switch turned from ⌘K, saved as its Settings page saves it;
   * the notice offers Undo, and an open Settings page reads it again.
   */
  async function applySwitch(target: PaletteSwitch, on: boolean) {
    const state = on ? 'on' : 'off';
    try {
      if ((await saveSwitch(controller, target, on)) === 'partial') {
        overlay.notify(
          `Row-Bot couldn't confirm that ${target.label} turned ${state}. Check it in Settings.`,
          'warning',
        );
        return;
      }
      window.dispatchEvent(new Event(SETTINGS_CHANGED));
      overlay.notify(`${target.label} turned ${state}`, undefined, {
        label: 'Undo',
        onAction: () => void applySwitch({ ...target, on }, !on),
      });
    } catch (cause) {
      overlay.notify(
        `Couldn't turn ${state} ${target.label}. ${clientError(cause).message}`,
        'danger',
      );
    }
  }
  function openCommands(from?: HTMLElement | null) {
    const opener =
      from ??
      (document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null);
    // The route replaces the palette's own history step, so Back from what
    // it opened returns to where it was opened.
    const go = (to: string) => {
      navigate(to, { replace: true });
      overlay.close();
    };
    if (phone) {
      openSearch(opener, go);
      return;
    }
    const session = goalProfileOwner?.get();
    const resourcePanels: PanelDescriptor[] = [
      ...(state.workspace?.conversation_id === conversationId
        ? (state.workspace?.resources ?? [])
        : []
      ).map((resource) => ({
        panel_kind:
          resource.binding.kind === 'artifact'
            ? 'artifact.preview'
            : 'workspace.inspector',
        title: resource.title.slice(0, 160),
        resource_ref: resource.resource_ref,
        resource_kind: resource.binding.kind,
        resource_revision: resource.resource_revision,
      })),
    ];
    const commands: PaletteCommand[] = [
      {
        id: 'new-chat',
        label: 'New chat',
        keywords: 'new conversation start compose',
        icon: <PencilLine size={16} />,
        shortcut: 'Mod+Shift+O',
        run: () => {
          overlay.close();
          void creation.newChat();
        },
      },
      {
        id: 'home',
        label: 'Home',
        keywords: 'start overview',
        icon: <HomeIcon size={16} />,
        run: () => go('/'),
      },
      ...(proactiveOn
        ? proactivePaletteCommands(proactive, go, () => overlay.close())
        : []),
      {
        id: 'library',
        label: 'Conversation library',
        keywords: 'browse conversations history search manage delete',
        icon: <Library size={16} />,
        run: () => go('/library'),
      },
      {
        id: 'workflows',
        label: 'Workflows',
        keywords: 'tasks reminders schedules automations',
        icon: <Workflow size={16} />,
        run: () => go('/?tab=workflows'),
      },
      {
        id: 'knowledge',
        label: 'Knowledge graph',
        keywords: 'memory memories wiki',
        icon: <Brain size={16} />,
        run: () => go('/?tab=knowledge'),
      },
      {
        id: 'monitor',
        label: 'Monitor',
        keywords: 'health logs status diagnosis',
        icon: <Activity size={16} />,
        run: () => go('/?tab=monitor'),
      },
      {
        id: 'insights',
        label: 'Insights',
        keywords: 'suggestions findings',
        icon: <Lightbulb size={16} />,
        run: () => go('/?tab=insights'),
      },
      {
        id: 'setup',
        label: 'Setup Center',
        keywords: 'onboarding getting started guide progress',
        icon: <Compass size={16} />,
        run: () => go('/setup'),
      },
      {
        id: 'settings',
        label: 'Settings',
        keywords: 'configuration providers models',
        icon: <SettingsIcon size={16} />,
        run: () => go('/settings/models'),
      },
      ...(session
        ? [
            {
              id: 'agents',
              label: 'Agents',
              keywords: 'agents agent profiles library',
              icon: <Bot size={16} />,
              run: () =>
                openAgentProfiles({
                  overlay,
                  controller,
                  session,
                  returnFocusTo: opener,
                  onStartProfileChat: (profile) =>
                    void creation.newChat('', profile),
                }),
            },
          ]
        : []),
      ...(desktop
        ? [
            {
              id: 'toggle-navigation',
              label: 'Toggle sidebar',
              keywords: 'navigation collapse expand',
              icon: <PanelLeft size={16} />,
              run: () => {
                overlay.close();
                if (navigationDrawer) openNavigationDrawer();
                else update((previous) => toggleRegion(previous, 'navigation'));
              },
            },
          ]
        : []),
      ...(desktop && conversationId
        ? [
            {
              id: 'toggle-context',
              label: 'Conversation details',
              keywords: 'context panel inspector resources agents toggle',
              icon: <PanelRight size={16} />,
              shortcut: 'Mod+.',
              run: () => {
                overlay.close();
                setContextToggle((count) => count + 1);
              },
            },
          ]
        : []),
      ...(terminalAvailable
        ? [
            {
              id: 'toggle-terminal',
              label: 'Toggle terminal',
              keywords:
                'interactive terminal shell console command line prompt powershell',
              icon: <SquareTerminal size={16} />,
              shortcut: 'Ctrl+`',
              run: () => {
                const opening = !terminal.open;
                toggleTerminal();
                // Closing, the palette gives focus to the terminal instead.
                overlay.close(opening ? terminalSlot.current : undefined);
              },
            },
          ]
        : []),
      ...[
        ...resourcePanels,
        ...(import.meta.env.VITE_ENABLE_FIXTURES === '1' ? samplePanels : []),
      ].map((panel) => {
        const Icon = panelIcon(panel);
        return {
          id: `panel:${panelKey(panel)}`,
          label: `Open ${panel.title}`,
          keywords: 'panel',
          icon: <Icon size={16} />,
          run: () => {
            overlay.close();
            showPanel(panel, opener);
          },
        };
      }),
      // The shown design's own actions (present, export, share, …).
      ...designCommandSets().flatMap((set) =>
        set.commands.map((command) => ({
          id: `design:${set.resourceId}:${command.id}`,
          label: command.label,
          keywords: command.keywords,
          icon: <Palette size={16} />,
          run: () => {
            overlay.close();
            command.run();
          },
        })),
      ),
      {
        id: 'reset-layout',
        label: 'Reset layout',
        keywords: 'panels sizes',
        icon: <RotateCcw size={16} />,
        run: () => {
          overlay.close();
          update(resetLayout);
        },
      },
    ];
    overlay.open({
      kind: 'palette',
      className: 'command-palette-dialog',
      // From the phone header's ⋯ the focused element is a menu item that
      // is about to unmount; return to the menu's trigger instead.
      returnFocusTo: opener,
      title: 'Workspace commands',
      description:
        'Search conversations, commands, settings and agents. Press Escape to return to your workspace.',
      content: (
        <CommandPalette
          commands={commands}
          loadAgents={
            session
              ? async (signal) => {
                  const page = await controller.profiles(
                    '',
                    undefined,
                    undefined,
                    signal,
                  );
                  agentProfiles.current = new Map(
                    page.items.map((profile) => [profile.id, profile]),
                  );
                  return page.items
                    .filter((profile) => profile.enabled)
                    .map((profile) => ({
                      id: profile.id,
                      label: profile.display_name,
                      description: profile.description,
                    }));
                }
              : undefined
          }
          onStartAgent={(agent) => {
            const profile = agentProfiles.current.get(agent.id);
            overlay.close();
            if (profile) void creation.newChat('', profile);
          }}
          onOpenConversation={(row: ConversationView) => {
            void controller.askForConversation(row.id);
            go(`/conversations/${row.id}`);
          }}
          onOpenSearchHit={openSearchHit}
          onOpenSetting={go}
          loadSwitches={async (signal) =>
            settingsSwitches(
              await controller.settingsSnapshot(signal),
              (target, on) => {
                overlay.close();
                void applySwitch(target, on);
              },
            )
          }
          onClose={() => overlay.close()}
          loadWorkflows={async (signal) =>
            (
              await controller.savedTasks('', undefined, undefined, signal)
            ).items.map((task) => ({
              id: task.id,
              label: task.name,
              description: task.description ?? undefined,
            }))
          }
          onOpenWorkflow={(workflow) =>
            go(`/?tab=workflows&workflow=${encodeURIComponent(workflow.id)}`)
          }
        />
      ),
    });
  }
  /** A phone's Search (D15): chats, files and settings, and no commands. */
  function openSearch(opener: HTMLElement | null, go: (to: string) => void) {
    overlay.open({
      kind: 'palette',
      className: 'command-palette-dialog phone-search-dialog',
      returnFocusTo: opener,
      title: 'Search',
      description: 'Find a chat, something Row-Bot made, or a setting.',
      content: (
        <CommandPalette
          phone
          commands={[]}
          loadFiles={loadFiles}
          onOpenConversation={(row: ConversationView) => {
            void controller.askForConversation(row.id);
            go(`/conversations/${row.id}`);
          }}
          onOpenSearchHit={openSearchHit}
          onOpenSetting={go}
          onOpenFile={(file) => {
            if (file.pageId)
              requestPagePanel({
                conversationId: file.conversationId,
                pageId: file.pageId,
                title: file.label,
              });
            go(`/conversations/${encodeURIComponent(file.conversationId)}`);
          }}
          onClose={() => overlay.close()}
        />
      ),
    });
  }
  /** What Row-Bot made, for Search: its pages, then its pictures, videos and sounds. */
  async function loadFiles(signal: AbortSignal): Promise<PaletteFile[]> {
    const [pages, media] = await Promise.all([
      controller.pages(undefined, signal),
      controller.outputs({ show: 'made' }, signal),
    ]);
    return [
      ...(pages?.items ?? []).map((page) => ({
        id: `page:${page.page_id}`,
        label: page.title,
        kind: 'page' as const,
        conversationId: page.conversation_id,
        conversationTitle: page.conversation_title ?? '',
        pageId: page.page_id,
      })),
      ...(media?.items ?? []).map((item) => ({
        id: `media:${item.conversation_id}:${item.id}`,
        label: outputTitle(item),
        kind: item.kind,
        conversationId: item.conversation_id,
        conversationTitle: item.conversation_title ?? '',
      })),
    ];
  }
  const shellShortcut = useEffectEvent((event: globalThis.KeyboardEvent) => {
    if (shortcut(event, 'k')) {
      event.preventDefault();
      openCommands();
    } else if (shortcut(event, 'o', true) || shortcut(event, 'n')) {
      if (creation.creatingChat) return;
      event.preventDefault();
      overlay.close();
      void creation.newChat();
    } else if (shortcut(event, '.')) {
      if (!conversationId || !desktop || homeOpen || routeOpen) return;
      event.preventDefault();
      setContextToggle((count) => count + 1);
    } else if (terminalShortcut(event)) {
      if (!terminalAvailable) return;
      event.preventDefault();
      toggleTerminal();
    }
  });
  useEffect(() => {
    const keydown = (event: globalThis.KeyboardEvent) => shellShortcut(event);
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  }, []);
  useEffect(() => {
    const visibility = () =>
      controller.setVisible(document.visibilityState !== 'hidden');
    document.addEventListener('visibilitychange', visibility);
    visibility();
    return () => document.removeEventListener('visibilitychange', visibility);
  }, [controller]);
  useEffect(() => bindVisualViewportState(document.documentElement), []);
  useEffect(() => {
    navRef.current?.resize(
      desktop ? (navigationRail ? 48 : layout.navigation.size) : 0,
    );
    sideRef.current?.resize(sideVisible ? layout.side.size : 0);
    bottomRef.current?.resize(bottomVisible ? layout.bottom.size : 0);
  }, [
    desktop,
    sideVisible,
    bottomVisible,
    navigationRail,
    layout.navigation.size,
    layout.side.size,
    layout.bottom.size,
    navRef,
    sideRef,
    bottomRef,
  ]);
  // The panel library reads a width change's new limits only when it next
  // measures, so the resize above can be clamped to the old ones: back from a
  // phone width the open sidebar stayed folded to 48 px with its content
  // clipped. Whatever the library settles on, the columns follow the layout
  // again (B340).
  function restoreColumns() {
    if (!desktop) return;
    const nav = navRef.current;
    if (nav && nav.isCollapsed() !== navigationRail)
      nav.resize(navigationRail ? 48 : layout.navigation.size);
    const side = sideRef.current;
    if (side && side.isCollapsed() === sideVisible)
      side.resize(sideVisible ? layout.side.size : 0);
  }
  useEffect(() => {
    terminalRef.current?.resize(terminalDocked ? terminal.height : 0);
  }, [terminalDocked, terminal.height, terminalRef]);
  // Closed from inside, the terminal gives focus back to its button (the
  // conversation on phones).
  useEffect(() => {
    if (terminal.open || !terminalFocusReturn.current) return;
    terminalFocusReturn.current = false;
    (terminalButton.current ?? document.getElementById('conversation'))?.focus({
      preventScroll: true,
    });
  }, [terminal.open]);
  function closeTerminal(returnFocus?: boolean) {
    terminalFocusReturn.current =
      returnFocus ??
      Boolean(
        document.activeElement instanceof HTMLElement &&
        document.activeElement.closest('.terminal-slot'),
      );
    terminal.hide();
  }
  function toggleTerminal() {
    if (terminal.open) closeTerminal();
    else terminal.show();
  }
  // Dragged shut, the dock closes; otherwise it keeps its new height.
  function settleTerminal(pixels: number | undefined) {
    if (pixels === undefined || !Number.isFinite(pixels)) return;
    if (pixels < 0.5) closeTerminal();
    else if (pixels >= TERMINAL_MIN_HEIGHT - 0.5) terminal.resize(pixels);
  }
  function terminalKeyResize(event: KeyboardEvent) {
    if (!['ArrowUp', 'ArrowDown', 'Home', 'End', 'Enter'].includes(event.key))
      return;
    event.preventDefault();
    event.stopPropagation();
    if (event.key === 'Enter') return closeTerminal(true);
    const step =
      (event.shiftKey ? 48 : 16) * (event.key === 'ArrowUp' ? 1 : -1);
    terminal.resize(
      event.key === 'Home'
        ? TERMINAL_MIN_HEIGHT
        : event.key === 'End'
          ? terminalMax
          : Math.min(terminalMax, terminal.height + step),
    );
  }
  const update = (action: (previous: PanelLayout) => PanelLayout) =>
    setLayout(action);
  function settleResize(
    previous: PanelLayout,
    region: 'navigation' | PanelPlacement,
    pixels: number | undefined,
  ): PanelLayout {
    if (pixels === undefined || !Number.isFinite(pixels)) return previous;
    const collapsedSize = region === 'navigation' ? 48 : 0;
    // A rail that only stands in for a sidebar without room is no choice to keep.
    if (region === 'navigation' && navigationInDrawer(previous))
      return previous;
    if (Math.abs(pixels - collapsedSize) < 0.5)
      return previous[region].collapsed
        ? previous
        : toggleRegion(previous, region);
    return pixels >= regionBounds(previous, region).min - 0.5
      ? resizeRegion(previous, region, pixels)
      : previous;
  }
  function showPanel(
    panel: (typeof samplePanels)[number],
    opener?: HTMLElement | null,
    resourceSnapshot?: readonly ResourceView[],
    options: { wide?: boolean } = {},
  ) {
    // Command contents stay mounted while the workspace can change breakpoint.
    // Read the current layout when the action runs, not when it was opened.
    const snapshot = controller.getSnapshot();
    const scope = presentationScope.current;
    const target = panel.resource_ref?.slice(
      0,
      panel.resource_ref.lastIndexOf(':'),
    );
    if (
      target &&
      (snapshot.workspace?.conversation_id !== target ||
        scope.conversationId !== target)
    ) {
      if (snapshot.selectedConversationId === target)
        pendingPanel.current = {
          descriptor: panel,
          selectionVersion: controller.getSelectionVersion(),
          originRouteKey: scope.routeKey,
          instance: snapshot.handshake?.instance_id,
        };
      return;
    }
    const wasOpen = currentLayout.current.panels.some(
      (value) => panelKey(value.descriptor) === panelKey(panel),
    );
    let next = target
      ? reconcilePanelPresentation(currentLayout.current, {
          conversationId: target,
          activeConversationId: snapshot.selectedConversationId,
          resources: resourceSnapshot ?? snapshot.workspace?.resources ?? [],
          source: 'explicit',
          descriptor: panel,
        }).layout
      : openPanel(currentLayout.current, panel);
    const opened = next.panels.find(
      (value) => value.instance_id === next.activePanelId,
    );
    // A design that was just made opens wide, so it isn't a thumbnail at
    // "Fit · 21%" beside the chat (U36); people can narrow it again.
    if (options.wide && !wasOpen && opened?.placement === 'side')
      next = widenSide(next);
    currentLayout.current = next;
    scope.setLayout(next);
    const instance = next.panels.find(
      (value) => value.instance_id === next.activePanelId,
    );
    if (!instance || panelKey(instance.descriptor) !== panelKey(panel)) {
      overlay.notify(
        'This resource view changed. Open its current binding to continue.',
      );
      return;
    }
    if (next.widthClass !== 'desktop') {
      if (panelPresentation(next, instance) === 'sheet')
        overlay.open({
          kind: 'sheet',
          key: 'workspace-panel',
          title: panel.title,
          description:
            panelRegistry[panel.panel_kind as keyof typeof panelRegistry]
              ?.title ?? 'Resource panel',
          content: <PanelContent panel={instance} visible />,
          returnFocusTo: opener,
        });
      else
        scope.setLayout((previous) =>
          focusPanel(previous, instance.instance_id),
        );
    }
  }
  function keyboardResize(
    event: KeyboardEvent,
    region: 'navigation' | PanelPlacement,
  ) {
    if (
      ![
        'ArrowLeft',
        'ArrowRight',
        'ArrowUp',
        'ArrowDown',
        'Home',
        'End',
        'Enter',
      ].includes(event.key)
    )
      return;
    event.preventDefault();
    event.stopPropagation();
    if (event.key === 'Enter' && region !== 'navigation')
      openPanelRef.current?.focus({ preventScroll: true });
    update((previous) => {
      if (event.key === 'Enter') return toggleRegion(previous, region);
      const bounds = regionBounds(previous, region);
      const delta =
        (event.shiftKey ? 48 : 16) *
        (['ArrowRight', 'ArrowDown'].includes(event.key) ? 1 : -1) *
        (region === 'navigation' ? 1 : -1);
      return resizeRegion(
        previous,
        region,
        event.key === 'Home'
          ? bounds.min
          : event.key === 'End'
            ? bounds.max
            : previous[region].size + delta,
      );
    });
  }
  function pane(panel: PanelInstance) {
    const isVisible =
      panel.instance_id ===
      (layout.panels.find(
        (value) =>
          value.placement === panel.placement &&
          value.instance_id === layout.activePanelId,
      )?.instance_id ??
        layout.panels.find((value) => value.placement === panel.placement)
          ?.instance_id);
    return (
      <DockTabs.Content
        key={panel.instance_id}
        value={panel.instance_id}
        forceMount
        className="panel-content"
        hidden={!isVisible}
      >
        <PanelContent
          panel={panel}
          visible={isVisible && desktop && !layout[panel.placement].collapsed}
        />
      </DockTabs.Content>
    );
  }
  // Exactly one "Close all panels" is on screen: in the side region, else
  // the bottom region, else the rail that lists hidden panels.
  const closeAllHost = sideVisible ? 'side' : bottomVisible ? 'bottom' : 'rail';
  const closeAll = (
    <IconButton
      size="sm"
      label="Close all panels"
      onClick={() => {
        openPanelRef.current?.focus({ preventScroll: true });
        update(closeAllPanels);
      }}
    >
      <X size={16} aria-hidden />
    </IconButton>
  );
  function dock(panels: PanelInstance[], placement: PanelPlacement) {
    const side = placement === 'side';
    const active =
      panels.find((panel) => panel.instance_id === layout.activePanelId) ??
      panels[0];
    return (
      <DockTabs.Root
        asChild
        value={active?.instance_id ?? ''}
        onValueChange={(id) => update((previous) => focusPanel(previous, id))}
      >
        <section
          className={`dock ${side ? 'right-region' : 'bottom-region'} ${active && maximizedPanelId === active.instance_id ? 'maximized' : ''}`}
          aria-label={`${side ? 'Side' : 'Bottom'} panels`}
        >
          <header className="dock-header">
            <DockTabs.List
              className="dock-tabs"
              aria-label={`${placement} panel tabs`}
            >
              {panels.map((panel) => {
                const Icon = panelIcon(panel.descriptor);
                return (
                  <DockTabs.Trigger
                    asChild
                    value={panel.instance_id}
                    key={panel.instance_id}
                  >
                    <Button
                      variant="ghost"
                      className="dock-tab"
                      title={panel.descriptor.title}
                    >
                      <Icon size={14} aria-hidden />
                      <span>{panel.descriptor.title}</span>
                    </Button>
                  </DockTabs.Trigger>
                );
              })}
            </DockTabs.List>
            <div className="dock-actions">
              {active && (
                <IconButton
                  size="sm"
                  label={
                    maximizedPanelId === active.instance_id
                      ? 'Exit focus mode'
                      : 'Focus mode'
                  }
                  pressed={maximizedPanelId === active.instance_id}
                  onClick={() =>
                    setMaximizedPanelId((current) =>
                      current === active.instance_id
                        ? null
                        : active.instance_id,
                    )
                  }
                >
                  {maximizedPanelId === active.instance_id ? (
                    <Minimize2 size={16} aria-hidden />
                  ) : (
                    <Maximize2 size={16} aria-hidden />
                  )}
                </IconButton>
              )}
              {active && (
                <Menu
                  label="Panel actions"
                  iconOnly
                  variant="ghost"
                  className="dock-menu"
                  focusAfterClose={() => {
                    if (!panelFocusPending.current) return null;
                    panelFocusPending.current = false;
                    return (
                      workspaceRef.current?.querySelector<HTMLElement>(
                        '[role="tab"][aria-selected="true"]',
                      ) ?? openPanelRef.current
                    );
                  }}
                  actions={[
                    {
                      label: `Move to ${side ? 'bottom' : 'side'}`,
                      icon: side ? (
                        <ArrowDownToLine size={16} />
                      ) : (
                        <ArrowRightToLine size={16} />
                      ),
                      onSelect: () => {
                        panelFocusPending.current = true;
                        update((previous) =>
                          movePanel(
                            previous,
                            active.instance_id,
                            side ? 'bottom' : 'side',
                          ),
                        );
                      },
                    },
                    {
                      label: 'Open another copy',
                      icon: <Copy size={16} />,
                      onSelect: () =>
                        update((previous) =>
                          openPanel(
                            previous,
                            active.descriptor,
                            placement,
                            true,
                          ),
                        ),
                    },
                    {
                      label: 'Make panel smaller',
                      separatorBefore: true,
                      onSelect: () =>
                        update((previous) =>
                          resizeRegion(
                            previous,
                            placement,
                            previous[placement].size - 48,
                          ),
                        ),
                    },
                    {
                      label: 'Make panel larger',
                      onSelect: () =>
                        update((previous) =>
                          resizeRegion(
                            previous,
                            placement,
                            previous[placement].size + 48,
                          ),
                        ),
                    },
                    {
                      label: 'Collapse panel',
                      icon: <PanelRightClose size={16} />,
                      shortcut: side ? 'Mod+.' : undefined,
                      onSelect: () => {
                        panelFocusPending.current = true;
                        update((previous) => toggleRegion(previous, placement));
                      },
                    },
                    {
                      label: 'Close panel',
                      icon: <X size={16} />,
                      separatorBefore: true,
                      onSelect: () => {
                        panelFocusPending.current = true;
                        update((previous) =>
                          closePanel(previous, active.instance_id),
                        );
                      },
                    },
                  ]}
                >
                  <MoreHorizontal size={16} aria-hidden />
                </Menu>
              )}
              {closeAllHost === placement && closeAll}
            </div>
          </header>
          {panels.map(pane)}
        </section>
      </DockTabs.Root>
    );
  }
  // The magnifier is where people look for search: its tooltip says so (the palette searches and runs commands).
  const commandsButton = (
    <Hint label="Search and commands" shortcut="Mod+K">
      <IconButton
        size="sm"
        label="Workspace commands"
        shortcut="Mod+K"
        tooltip={false}
        onClick={() => openCommands()}
      >
        <Search size={16} aria-hidden />
      </IconButton>
    </Hint>
  );
  // A phone's magnifier opens Search: no commands, no shortcut to show.
  // A phone has no sidebar: a sandbox or a view-only tab says so in its header,
  // Settings' included (R7).
  const phoneNotices = <PhoneNotices />;
  const searchButton = (
    <IconButton size="sm" label="Search" onClick={() => openCommands()}>
      <Search size={20} aria-hidden />
    </IconButton>
  );
  const navigationToggle = (
    <IconButton
      size="sm"
      label={
        desktop && navigationRail ? 'Expand navigation' : 'Toggle navigation'
      }
      // Desktop shows and hides the sidebar in place; tablets open it as a drawer.
      aria-expanded={navigationDrawer ? undefined : !navigationRail}
      aria-haspopup={navigationDrawer ? 'dialog' : undefined}
      onClick={() =>
        navigationDrawer
          ? openNavigationDrawer()
          : update((previous) => toggleRegion(previous, 'navigation'))
      }
    >
      <PanelLeft size={16} aria-hidden />
    </IconButton>
  );
  // ‹ in a phone chat goes back to the place it was opened from (D1). A chat
  // opened straight from a link has nowhere to go back to: Chats lists it.
  function goBack() {
    if (location.key === 'default') navigate('/library', { replace: true });
    else navigate(-1);
  }
  // What routed views and Home can ask of the workspace (Home's Agents card opens the library).
  const workspaceActions: WorkspaceActions = {
    resetLayout: () => update(resetLayout),
    startProfileChat: (profile) => void creation.newChat('', profile),
    newChat: (draft, options) =>
      void creation.newChat(draft, undefined, {
        send: false,
        documents: options?.documents,
      }),
    newProjectChat: (project, firstMessage = '', options) =>
      void creation.newChat(firstMessage, undefined, {
        project,
        coordinator: options?.coordinator,
      }),
    openAgentProfiles: (returnFocusTo) => {
      const session = goalProfileOwner?.get();
      if (session)
        openAgentProfiles({
          overlay,
          controller,
          session,
          returnFocusTo,
          onStartProfileChat: (profile) => void creation.newChat('', profile),
        });
    },
    phoneHeaderSlot: phoneSlot,
    phoneTitleSlot: phoneTitle,
    // A phone has no drawer (D1): its tab bar goes to each place.
    compactControls: desktop
      ? undefined
      : phone
        ? {
            navigation: null,
            commands: (
              <>
                {phoneNotices}
                {searchButton}
              </>
            ),
          }
        : { navigation: navigationToggle, commands: commandsButton },
  };
  function openNavigationDrawer() {
    overlay.open({
      kind: 'drawer',
      key: 'navigation-drawer',
      title: 'Conversations',
      description: 'Choose a conversation',
      content: navigation(false),
    });
  }
  const panelChoices: PanelDescriptor[] = [
    ...(state.workspace?.resources ?? []).map((resource) => ({
      panel_kind:
        resource.binding.kind === 'artifact'
          ? 'artifact.preview'
          : 'workspace.inspector',
      title: resource.title.slice(0, 160),
      resource_ref: resource.resource_ref,
      resource_kind: resource.binding.kind,
      resource_revision: resource.resource_revision,
    })),
    ...(import.meta.env.VITE_ENABLE_FIXTURES === '1' ? samplePanels : []),
  ];
  const panelActions = (label: (title: string) => string): MenuAction[] => [
    ...panelChoices.map((panel) => {
      const Icon = panelIcon(panel);
      return {
        label: label(panel.title),
        icon: <Icon size={16} />,
        onSelect: (opener: HTMLButtonElement | null) =>
          showPanel(panel, opener),
      };
    }),
    // The terminal opens in its own dock, not as a panel (B249).
    ...(terminalAvailable
      ? [
          {
            label: label('Interactive terminal'),
            icon: <SquareTerminal size={16} />,
            shortcut: 'Ctrl+`',
            onSelect: () => terminal.show(),
            afterClose: () => terminalSlot.current?.focus(),
          },
        ]
      : []),
  ];
  // Shown only when there is something to open: no empty menu (W10).
  const openable = panelActions((title) => title);
  const openPanelMenu = openable.length > 0 && (
    <Menu
      label="Open panel"
      triggerRef={openPanelRef}
      iconOnly
      variant="ghost"
      className="open-panel-menu"
      hint="Open panel"
      actions={openable}
    >
      <Columns3 size={16} aria-hidden />
    </Menu>
  );
  const terminalToggle = terminalAvailable && (
    <IconButton
      ref={terminalButton}
      label="Terminal"
      shortcut="Ctrl+`"
      pressed={terminal.open}
      onClick={toggleTerminal}
    >
      <SquareTerminal size={16} aria-hidden />
    </IconButton>
  );
  // The phone header's ⋯: every panel this thread has. Search lives in the
  // Chats tab (D15), not in a chat.
  const phoneMenu: MenuAction[] = panelActions((title) => `Open ${title}`).map(
    (action, index) =>
      index === 0 ? { ...action, separatorBefore: true } : action,
  );
  const conversationVisible =
    Boolean(conversationId) && !homeOpen && !routeOpen && !compact;
  // A phone moves between its four places with a tab bar (D1); a
  // conversation and a panel sheet take the whole height.
  const phoneTab =
    phone && !conversationVisible && !compact
      ? phoneTabFor(location.pathname, location.search)
      : null;
  // In a phone chat a swipe in from the left edge is ‹, as on iOS.
  const edgeSwipeBack = useEffectEvent(() => {
    if (conversationVisible) goBack();
  });
  useEffect(
    () => (phone ? installEdgeSwipe(() => edgeSwipeBack()) : undefined),
    [phone],
  );
  const backButton = (
    <IconButton size="sm" label="Back" onClick={goBack}>
      <ChevronLeft size={20} aria-hidden />
    </IconButton>
  );
  const navigation = (inPane: boolean) => (
    <Navigation
      showBuddy={!navigationRail}
      headerActions={
        inPane ? (
          <>
            {commandsButton}
            {navigationToggle}
          </>
        ) : undefined
      }
      onNewChat={() => void creation.newChat()}
      onNewIncognitoChat={() =>
        void creation.newChat('', undefined, { incognito: true })
      }
      onNewProjectChat={(project) =>
        void creation.newChat('', undefined, { project })
      }
      onStartProfileChat={(profile) => void creation.newChat('', profile)}
      creatingChat={creation.creatingChat}
      onPanel={(panel, options) =>
        showPanel(panel, undefined, undefined, options)
      }
      onOpenConversation={() =>
        update((previous) =>
          previous.widthClass !== 'desktop' && previous.activePanelId !== null
            ? focusPanel(previous, null)
            : previous,
        )
      }
    />
  );
  // Panels whose region is hidden stay one click away on the rail.
  const railPanels = desktop
    ? layout.panels.filter(
        (panel) =>
          (panel.placement === 'side' && !sideVisible) ||
          (panel.placement === 'bottom' && !bottomVisible),
      )
    : layout.panels;
  return (
    <ContextHostContext.Provider value={contextHost}>
      <div
        className={`workspace ${navigationRail ? 'navigation-collapsed' : ''} ${layout.panels.length > 0 ? 'has-resource-panels' : ''}`}
        data-phone-tab={phoneTab ?? undefined}
        ref={workspaceRef}
      >
        {/* Settings has its own "Skip to settings"; the conversation is hidden there. */}
        {!settingsOpen && (
          <a className="skip-link" href="#conversation">
            Skip to conversation
          </a>
        )}
        <div className="context-parking" ref={contextParking} hidden />
        <WakeWordHost
          startInNewChat={() =>
            creation.newChat('', undefined, { voice: 'talk' })
          }
        />
        {!desktop && !conversationVisible && !compact && !settingsOpen && (
          // Home and routed views: one 48px bar. A conversation and Settings
          // carry these controls in their own header (B119); a panel sheet
          // covers the whole height.
          <div className={`compact-controls${phone ? ' phone-header' : ''}`}>
            <div
              className="workspace-controls"
              role="group"
              aria-label="Workspace controls"
            >
              {phone ? (
                // A phone: the place's name and Search (D1, D15).
                <>
                  {phoneTab && (
                    <span className="compact-controls-title">
                      {location.pathname.startsWith('/projects')
                        ? 'Projects'
                        : PHONE_TITLES[phoneTab]}
                    </span>
                  )}
                  <span className="phone-title-slot" ref={setPhoneTitle} />
                  <span className="phone-header-end">
                    {/* A phone has no sidebar: a sandbox or a view-only tab says so here (R7). */}
                    {phoneNotices}
                    {searchButton}
                    <span className="phone-header-slot" ref={setPhoneSlot} />
                  </span>
                </>
              ) : (
                <>
                  {navigationToggle}
                  {homeOpen && (
                    <span className="compact-controls-title">Home</span>
                  )}
                  {commandsButton}
                </>
              )}
            </div>
          </div>
        )}
        {creation.error && (
          <aside className="shell-recovery" role="alert">
            <span>{creation.error}</span>
            <Button
              disabled={creation.creatingChat}
              onClick={() => void creation.tryAgain()}
            >
              Try again
            </Button>
          </aside>
        )}
        {homeOpen && state.error && state.status === 'reconnecting' ? (
          <ReconnectingNotice
            what="Home"
            onTryNow={() => void controller.reconnect()}
          />
        ) : homeOpen && state.error ? (
          <ErrorState
            title={connectionTitle(state.status)}
            action={connectionAction}
          >
            {connectionMessage(state.status, state.error.message)}
          </ErrorState>
        ) : null}
        <Group
          id="workspace-columns"
          className="workspace-columns"
          orientation="horizontal"
          resizeTargetMinimumSize={{ fine: 12, coarse: 44 }}
          onLayoutChanged={(_, meta) => {
            if (meta.isUserInteraction && desktop) {
              const size = navRef.current?.getSize().inPixels;
              const side = sideRef.current?.getSize().inPixels;
              if (sideVisible && side !== undefined && side < 0.5)
                openPanelRef.current?.focus({ preventScroll: true });
              update((previous) => {
                let next = settleResize(previous, 'navigation', size);
                if (sideVisible) next = settleResize(next, 'side', side);
                return next;
              });
            } else if (desktop) queueMicrotask(restoreColumns);
          }}
        >
          <Panel
            id="navigation-pane"
            panelRef={navRef}
            minSize={desktop ? 200 : 0}
            maxSize={desktop ? 320 : 0}
            defaultSize={desktop ? layout.navigation.size : 0}
            collapsible
            collapsedSize={desktop ? 48 : 0}
            className={
              navigationRail ? 'navigation-pane collapsed' : 'navigation-pane'
            }
          >
            {desktop &&
              (navigationRail ? (
                <NavigationRail
                  railActions={
                    <>
                      {navigationToggle}
                      {commandsButton}
                    </>
                  }
                  onNewChat={() => void creation.newChat()}
                  onStartProfileChat={(profile) =>
                    void creation.newChat('', profile)
                  }
                  creatingChat={creation.creatingChat}
                />
              ) : (
                navigation(true)
              ))}
          </Panel>
          {!navigationDrawer && (
            <Separator
              className="resize-handle"
              aria-label="Resize navigation"
              onKeyDownCapture={(event) => keyboardResize(event, 'navigation')}
            />
          )}
          <Panel id="conversation-area" minSize={desktop ? 400 : 0}>
            {/* The terminal docks under the conversation and its bottom dock,
                in a group of its own: a panel resized in code takes room from
                the one after it, so each dock is the last of its group (B249). */}
            <Group
              id="workspace-terminal-rows"
              orientation="vertical"
              resizeTargetMinimumSize={{ fine: 12, coarse: 44 }}
              onLayoutChanged={(_, meta) => {
                if (meta.isUserInteraction && terminalDocked)
                  settleTerminal(terminalRef.current?.getSize().inPixels);
              }}
            >
              <Panel id="workspace-rows-pane" minSize={desktop ? 240 : 0}>
                <Group
                  id="workspace-rows"
                  orientation="vertical"
                  resizeTargetMinimumSize={{ fine: 12, coarse: 44 }}
                  onLayoutChanged={(_, meta) => {
                    if (meta.isUserInteraction && bottomVisible) {
                      const size = bottomRef.current?.getSize().inPixels;
                      if (size !== undefined && size < 0.5)
                        openPanelRef.current?.focus({ preventScroll: true });
                      update((previous) =>
                        settleResize(previous, 'bottom', size),
                      );
                    }
                  }}
                >
                  <Panel id="conversation-pane" minSize={desktop ? 240 : 0}>
                    <main className="conversation-area">
                      <section
                        id="conversation"
                        tabIndex={-1}
                        data-testid="conversation-workspace"
                        className="conversation"
                        aria-label="Conversation"
                        hidden={
                          homeOpen ||
                          routeOpen ||
                          chatChanging ||
                          Boolean(compact) ||
                          terminalSheet
                        }
                      >
                        <div className="conversation-heading">
                          {/* Announced, not drawn: the sidebar footer shows a
                          status dot and a disconnection shows the banner
                          below (B7). */}
                          <span
                            className={`connection-status visually-hidden ${state.status === 'ready' ? 'connected' : ''}`}
                            role="status"
                          >
                            {state.status === 'ready'
                              ? 'Connected'
                              : state.status}
                          </span>
                        </div>
                        {chatOpening ? (
                          <>
                            {loadStalled && (
                              <ReconnectingNotice
                                onTryNow={() => void controller.reconnect()}
                              />
                            )}
                            {/* A chat that is opening shows this in its own
                            transcript: a second one above it would push the
                            chat down and back up as it opens. */}
                            {!state.loadingConversation && (
                              <Skeleton label="Opening conversation" />
                            )}
                          </>
                        ) : state.error && state.status === 'reconnecting' ? (
                          <ReconnectingNotice
                            onTryNow={() => void controller.reconnect()}
                          />
                        ) : state.error ? (
                          <ErrorState
                            title={connectionTitle(state.status)}
                            action={connectionAction}
                          >
                            {connectionMessage(
                              state.status,
                              state.error.message,
                            )}
                          </ErrorState>
                        ) : null}
                        <Conversation
                          onPanel={(panel, options) =>
                            showPanel(panel, undefined, undefined, options)
                          }
                          completedDesignId={
                            completedDesign?.conversation === conversationId
                              ? completedDesign.binding
                              : undefined
                          }
                          onResourceOpened={(binding) => {
                            if (completedDesign?.binding === binding)
                              setCompletedDesign(null);
                          }}
                          onResourceRemoved={(reference) =>
                            update((previous) =>
                              closeResourcePanels(previous, reference),
                            )
                          }
                          onNewChat={() => void creation.newChat()}
                          movesToNewChat={creation.movesTyped}
                          newChatTakesTyped={creation.takesTyped}
                          onStartProfileChat={(profile) =>
                            void creation.newChat('', profile)
                          }
                          focusConversationId={creation.focusConversationId}
                          onComposerFocused={creation.onComposerFocused}
                          firstPrompt={creation.firstPrompt}
                          onFirstPromptConsumed={creation.onFirstPromptConsumed}
                          contextPlacement={desktop ? 'inline' : 'compact'}
                          contextToggle={contextToggle}
                          headerActions={
                            desktop ? (
                              <>
                                {terminalToggle}
                                {openPanelMenu}
                              </>
                            ) : phone ? undefined : (
                              <>
                                {commandsButton}
                                {terminalToggle}
                                {openPanelMenu}
                              </>
                            )
                          }
                          headerLeading={
                            desktop
                              ? undefined
                              : phone
                                ? backButton
                                : navigationToggle
                          }
                          headerMenu={phone ? phoneMenu : undefined}
                        />
                      </section>
                      {homeOpen && (
                        <WorkspaceActionsContext.Provider
                          value={workspaceActions}
                        >
                          <Home
                            onAsk={(text, options) =>
                              void creation.newChat(text, undefined, {
                                ...options,
                                home: true,
                              })
                            }
                            asking={creation.creatingChat}
                            takesTyped={creation.takesTyped}
                            onPanel={(panel, options) =>
                              showPanel(panel, undefined, undefined, options)
                            }
                          />
                        </WorkspaceActionsContext.Provider>
                      )}
                      {compact && !routeOpen && !terminalSheet && (
                        <section
                          className="compact-tab panel-sheet"
                          aria-label="Compact panel"
                        >
                          <header className="panel-sheet-header">
                            <IconButton
                              label="Back to conversation"
                              onClick={() => {
                                openPanelRef.current?.focus({
                                  preventScroll: true,
                                });
                                update((previous) =>
                                  focusPanel(previous, null),
                                );
                              }}
                            >
                              <ChevronLeft size={18} aria-hidden />
                            </IconButton>
                            <span className="panel-sheet-title">
                              {(() => {
                                const Icon = panelIcon(compact.descriptor);
                                return <Icon size={15} aria-hidden />;
                              })()}
                              <span title={compact.descriptor.title}>
                                {panelKindLabel(compact.descriptor)}
                              </span>
                            </span>
                            <IconButton
                              label="Close panel"
                              onClick={() => {
                                openPanelRef.current?.focus({
                                  preventScroll: true,
                                });
                                update((previous) =>
                                  closePanel(previous, compact.instance_id),
                                );
                                update((previous) =>
                                  focusPanel(previous, null),
                                );
                              }}
                            >
                              <X size={18} aria-hidden />
                            </IconButton>
                          </header>
                          <div className="panel-sheet-body">
                            <PanelContent panel={compact} visible />
                          </div>
                        </section>
                      )}
                      {terminalSheet && (
                        <div className="compact-tab panel-sheet">
                          <TerminalSlot
                            open
                            focusKey={terminal.focusKey}
                            onClose={() => closeTerminal()}
                          />
                        </div>
                      )}
                      {routeOpen && (
                        <div
                          className={`routed-view${settingsOpen ? ' settings-route' : ''}`}
                        >
                          {/* A phone's tab bar is the way to Home. */}
                          {!settingsOpen && !phoneTab && (
                            <Link className="button ghost routed-home" to="/">
                              <ChevronLeft size={18} aria-hidden />
                              Home
                            </Link>
                          )}
                          <Suspense
                            fallback={<Skeleton label="Opening view" />}
                          >
                            <WorkspaceActionsContext.Provider
                              value={workspaceActions}
                            >
                              <Outlet />
                            </WorkspaceActionsContext.Provider>
                          </Suspense>
                        </div>
                      )}
                    </main>
                  </Panel>
                  {bottomVisible && (
                    <Separator
                      className="resize-handle horizontal"
                      aria-label="Resize bottom panel"
                      onKeyDownCapture={(event) =>
                        keyboardResize(event, 'bottom')
                      }
                    />
                  )}
                  <Panel
                    id="bottom-pane"
                    panelRef={bottomRef}
                    minSize={desktop ? 160 : 0}
                    maxSize={desktop ? regionBounds(layout, 'bottom').max : 0}
                    defaultSize={0}
                    collapsible
                    collapsedSize={0}
                  >
                    {bottomVisible && dock(bottomPanels, 'bottom')}
                  </Panel>
                </Group>
              </Panel>
              {terminalDocked && (
                <Separator
                  className="resize-handle horizontal"
                  aria-label="Resize terminal"
                  onKeyDownCapture={terminalKeyResize}
                />
              )}
              <Panel
                id="terminal-pane"
                panelRef={terminalRef}
                minSize={phone ? 0 : TERMINAL_MIN_HEIGHT}
                maxSize={phone ? 0 : terminalMax}
                defaultSize={0}
                collapsible
                collapsedSize={0}
                groupResizeBehavior="preserve-pixel-size"
              >
                <TerminalSlot
                  ref={terminalSlot}
                  open={terminalDocked}
                  focusKey={terminal.focusKey}
                  onClose={() => closeTerminal()}
                />
              </Panel>
            </Group>
          </Panel>
          {sideVisible && (
            <Separator
              className="resize-handle"
              aria-label="Resize side panel"
              onKeyDownCapture={(event) => keyboardResize(event, 'side')}
            />
          )}
          <Panel
            id="side-pane"
            panelRef={sideRef}
            minSize={desktop ? 320 : 0}
            maxSize={desktop ? regionBounds(layout, 'side').max : 0}
            defaultSize={0}
            collapsible
            collapsedSize={0}
          >
            {sideVisible && dock(sidePanels, 'side')}
          </Panel>
        </Group>
        {/* Proactive below 1024px: a moment Buddy delivers, above the tab bar,
            once the first screen is up. */}
        {backgroundReady && <MomentStrip hidden={Boolean(conversationId)} />}
        {phoneTab && <PhoneTabBar current={phoneTab} />}
        {conversationId &&
          railPanels.length > 0 &&
          // A page full screen on a phone has Back and × at the top: no third way out (N5).
          compact?.descriptor.panel_kind !== PAGE_PANEL_KIND &&
          compact?.descriptor.panel_kind !== VIDEO_PANEL_KIND &&
          compact?.descriptor.panel_kind !== SURFACE_PANEL_KIND && (
            <aside
              className={`panel-rail ${desktop ? 'panel-rail-docked' : ''}`}
              aria-label="Panel rail"
            >
              {railPanels.map((panel) => {
                const Icon = panelIcon(panel.descriptor);
                return (
                  <Button
                    key={panel.instance_id}
                    variant="ghost"
                    className="panel-rail-item"
                    title={panel.descriptor.title}
                    onClick={() => {
                      if (!desktop) {
                        if (panelPresentation(layout, panel) === 'sheet')
                          overlay.open({
                            kind: 'sheet',
                            key: 'workspace-panel',
                            title: panel.descriptor.title,
                            description:
                              panelRegistry[
                                panel.descriptor
                                  .panel_kind as keyof typeof panelRegistry
                              ]?.title ?? 'Resource panel',
                            content: <PanelContent panel={panel} visible />,
                          });
                        else
                          update((previous) =>
                            focusPanel(previous, panel.instance_id),
                          );
                      } else
                        update((previous) =>
                          openPanel(
                            previous,
                            panel.descriptor,
                            panel.placement,
                          ),
                        );
                    }}
                  >
                    <Icon size={16} aria-hidden />
                    <span>{panel.descriptor.title}</span>
                  </Button>
                );
              })}
              {(!desktop || closeAllHost === 'rail') && closeAll}
            </aside>
          )}
      </div>
    </ContextHostContext.Provider>
  );
}
