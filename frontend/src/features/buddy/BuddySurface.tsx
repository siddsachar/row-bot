import { useEffect, useMemo, useState, useSyncExternalStore } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useClientSelector, useClientState, useRuntime } from '../../runtime';
import { useBackgroundReady } from '../../shell-settled';
import { Button, EmptyState, StatusDot } from '../../ui/primitives';
import { useOverlay } from '../../ui/overlays';
import BuddyPanel, { type BuddyPanelSession } from './BuddyPanel';
import { BuddyCard, buddyStatus } from './BuddyCard';
import { BuddyAvatar, rememberBuddyMedia } from './BuddyAvatar';
import {
  BuddyDockButton,
  BuddyDragHandle,
  useBuddyPlacement,
} from './BuddyGesture';
import type { BuddyPack, BuddySnapshot } from '../shell/BuddyControls';
import glyph from '../../assets/row_bot_glyph_256.png';
import { useProactiveGlance } from '../proactive/SidebarMoment';

/** Buddy settings before there is any chat: say why, and where to start one. */
export function BuddyNeedsChat() {
  return (
    <EmptyState
      title="Start a chat for Buddy"
      action={
        <Link className="button" to="/">
          Start a chat
        </Link>
      }
    >
      Buddy follows the profile and approvals of the chat you start.
    </EmptyState>
  );
}

export {
  BuddyAvatar,
  rememberBuddyMedia,
  type BuddyMediaLoader,
} from './BuddyAvatar';

function Avatar(props: Omit<Parameters<typeof BuddyAvatar>[0], 'loadMedia'>) {
  const { controller } = useRuntime();
  const loadMedia = useMemo(
    () =>
      rememberBuddyMedia(
        controller,
        (conversation, pack, asset, revision, signal) =>
          conversation
            ? controller.buddyMedia(conversation, pack, asset, revision, signal)
            : controller.globalBuddyMedia(pack, asset, revision, signal),
      ),
    [controller],
  );
  // Proactive: a moment waiting gives Buddy its "something for you" face.
  const glance = useProactiveGlance();
  return (
    <BuddyAvatar
      {...props}
      glance={!props.preview && glance}
      loadMedia={loadMedia}
    />
  );
}

function GlobalBuddy() {
  const { controller, platform } = useRuntime();
  const buddyPlacement = useBuddyPlacement(platform);
  const navigate = useNavigate();
  const [snapshot, setSnapshot] = useState<BuddySnapshot | null>(null);
  const [pack, setPack] = useState<BuddyPack | null>(null);
  const [error, setError] = useState(false);
  const [attempt, setAttempt] = useState(0);
  // While Row-Bot isn't answering, Buddy says so with the banner (R12): its
  // last status would still say Ready.
  const reconnecting = useClientSelector(
    (state) => state.status === 'reconnecting',
  );
  // Buddy's reads wait until the first screen is up (B29), and for Row-Bot
  // to answer: back after a restart, it is read at once.
  const ready = useBackgroundReady();
  const connected = useClientSelector((state) => state.status === 'ready');
  useEffect(() => {
    if (!ready || !connected) return;
    const request = new AbortController();
    let timer = 0;
    const load = async () => {
      try {
        const next = await controller.globalBuddy(request.signal);
        if (request.signal.aborted) return;
        const selected = await controller.globalBuddyPack(
          next.preferences.pack_id,
          request.signal,
        );
        if (request.signal.aborted) return;
        setSnapshot(next);
        setPack(selected);
        setError(false);
        timer = window.setTimeout(load, 30000);
      } catch {
        if (!request.signal.aborted) {
          setError(true);
          timer = window.setTimeout(load, 15000);
        }
      }
    };
    void load();
    return () => {
      request.abort();
      window.clearTimeout(timer);
    };
  }, [attempt, connected, controller, ready]);
  if (snapshot && !snapshot.preferences.visible) return null;
  if (buddyPlacement.placement === 'desktop' && buddyPlacement.visible)
    return <BuddyDockButton dock={buddyPlacement.dock} />;
  if (buddyPlacement.placement === 'desktop') return null;
  if (!snapshot)
    return (
      <aside
        className="buddy-companion buddy-companion-state"
        aria-label="Buddy companion"
        aria-busy={!error}
        data-state={error ? 'unavailable' : 'loading'}
      >
        <img className="buddy-state-glyph" src={glyph} alt="" />
        <p>
          {error ? 'Buddy could not load its saved view.' : 'Buddy is loading…'}
        </p>
        {error && (
          <Button onClick={() => setAttempt((value) => value + 1)}>
            Retry Buddy
          </Button>
        )}
      </aside>
    );
  return (
    <BuddyCard
      snapshot={snapshot}
      avatar={
        <BuddyDragHandle
          platform={platform}
          onTornOff={() => buddyPlacement.setPlacement('desktop')}
        >
          <Avatar conversation={null} pack={pack} snapshot={snapshot} />
        </BuddyDragHandle>
      }
      portrait={<Avatar conversation={null} pack={pack} snapshot={snapshot} />}
      showStatus={
        snapshot.preferences.bubble_verbosity !== 'quiet' &&
        !snapshot.preferences.collapsed
      }
      notice={reconnecting ? 'Reconnecting…' : undefined}
      onSettings={() => navigate('/settings/buddy')}
      onUndock={
        buddyPlacement.supported
          ? () => void buddyPlacement.tearOff()
          : undefined
      }
    />
  );
}

/** Row-Bot's glyph in Buddy's frame until Buddy's view is known. */
function PortraitGlyph() {
  return (
    <span className="buddy-avatar-frame" aria-hidden="true">
      <img className="buddy-avatar" src={glyph} alt="" />
    </span>
  );
}

function GlobalPortrait() {
  const { controller } = useRuntime();
  const [view, setView] = useState<{
    snapshot: BuddySnapshot;
    pack: BuddyPack | null;
  } | null>(null);
  const ready = useBackgroundReady();
  const connected = useClientState('status').status === 'ready';
  useEffect(() => {
    if (!ready || !connected) return;
    const request = new AbortController();
    void (async () => {
      try {
        const snapshot = await controller.globalBuddy(request.signal, true);
        const pack = await controller.globalBuddyPack(
          snapshot.preferences.pack_id,
          request.signal,
          true,
        );
        if (!request.signal.aborted) setView({ snapshot, pack });
      } catch {
        // The sidebar's Buddy reports and retries; the glyph stays here.
      }
    })();
    return () => request.abort();
  }, [connected, controller, ready]);
  if (!view) return <PortraitGlyph />;
  if (!view.snapshot.preferences.visible) return null;
  return (
    <Avatar conversation={null} pack={view.pack} snapshot={view.snapshot} />
  );
}

function SessionPortrait({
  conversation,
  session,
}: {
  conversation: string;
  session: BuddyPanelSession;
}) {
  const view = useSyncExternalStore(session.subscribe, session.getSnapshot);
  const settled = useBackgroundReady();
  useEffect(() => {
    if (!settled) return;
    let stop: () => void;
    try {
      stop = session.observe();
    } catch {
      // Signed out: the session is revoked and shows nothing new.
      return;
    }
    // A closed phone drawer mounts no other Buddy: read the session here,
    // after a Buddy mounting now has.
    const timer = window.setTimeout(() => {
      const current = session.getSnapshot();
      if (!current.snapshot && !current.busy && !current.revoked)
        void session.load().catch(() => undefined);
    }, 0);
    return () => {
      window.clearTimeout(timer);
      stop();
    };
  }, [session, settled]);
  if (!view.snapshot) return <PortraitGlyph />;
  if (!view.snapshot.preferences.visible) return null;
  return (
    <Avatar
      conversation={conversation}
      pack={view.selectedPack}
      snapshot={view.snapshot}
    />
  );
}

/**
 * Buddy's live avatar on its own, beside Overview's greeting (B269). It is
 * the sidebar's Buddy: the open conversation's shared session (no extra
 * reads) or, with none open, the global Buddy read once.
 */
export function BuddyPortrait() {
  const { buddyOwner } = useRuntime();
  const conversation = useClientState(
    'selectedConversationId',
    'handshake',
  ).selectedConversationId;
  if (!conversation) return <GlobalPortrait />;
  let session: BuddyPanelSession | undefined;
  try {
    session = buddyOwner?.get()?.get(conversation);
  } catch {
    session = undefined;
  }
  return session ? (
    <SessionPortrait
      key={conversation}
      conversation={conversation}
      session={session}
    />
  ) : (
    <PortraitGlyph />
  );
}

function SessionStatus({
  conversation,
  session,
}: {
  conversation: string;
  session: BuddyPanelSession;
}) {
  const view = useSyncExternalStore(session.subscribe, session.getSnapshot);
  if (!view.snapshot) return null;
  const snapshot = view.snapshot;
  const name = snapshot.preferences.display_name || 'Buddy';
  const status = buddyStatus(snapshot);
  return (
    <section className="phone-buddy-status" aria-label={`${name} now`}>
      <span className="phone-buddy-status-face" aria-hidden>
        {snapshot.preferences.visible ? (
          <Avatar
            conversation={conversation}
            pack={view.selectedPack}
            snapshot={snapshot}
          />
        ) : (
          <PortraitGlyph />
        )}
      </span>
      <span className="phone-buddy-status-text">
        <strong>{name}</strong>
        <span role="status">
          <StatusDot
            tone={status.tone}
            pulse={status.pulse}
            label={status.text}
            showLabel
          />
        </span>
      </span>
    </section>
  );
}

/**
 * Buddy's status at the top of a phone's Buddy & Proactive (C3): its face,
 * name and what it is doing, which a computer shows in the sidebar's card.
 * It reads the conversation's shared Buddy session (no extra reads). Pop out
 * is not here: the desktop companion needs Row-Bot's desktop app.
 */
export function BuddyStatusCard({
  conversationId,
}: {
  conversationId?: string | null;
}) {
  const { buddyOwner } = useRuntime();
  const state = useClientState('selectedConversationId', 'handshake');
  const [search] = useSearchParams();
  const conversation =
    (search.get('conversation') ?? conversationId) ||
    state.selectedConversationId;
  if (!conversation) return null;
  let session: BuddyPanelSession | undefined;
  try {
    session = buddyOwner?.get()?.get(conversation);
  } catch {
    session = undefined;
  }
  return session ? (
    <SessionStatus
      key={conversation}
      conversation={conversation}
      session={session}
    />
  ) : null;
}

function OwnedBuddy({
  conversation,
  session,
  settings,
  initialPrompt,
}: {
  conversation: string;
  session: BuddyPanelSession;
  settings: boolean;
  initialPrompt?: string;
}) {
  const navigate = useNavigate();
  const overlay = useOverlay();
  const { platform } = useRuntime();
  const buddyPlacement = useBuddyPlacement(platform);
  const reconnecting = useClientSelector(
    (state) => state.status === 'reconnecting',
  );
  const view = useSyncExternalStore(session.subscribe, session.getSnapshot);
  useEffect(() => session.observe(), [session]);
  return (
    <>
      {buddyPlacement.placement === 'desktop' && buddyPlacement.visible && (
        <BuddyDockButton dock={buddyPlacement.dock} />
      )}
      <BuddyPanel
        scopeKey={conversation}
        session={session}
        settingsOpen={settings}
        initialPrompt={initialPrompt}
        reconnecting={reconnecting}
        companionVisible={!settings && buddyPlacement.placement === 'docked'}
        desktopPet={buddyPlacement.supported}
        onSettings={() => {
          // Navigate before closing (B17): closing first queues a history
          // step back that would land after the push and undo the route.
          navigate(
            `/settings/buddy?conversation=${encodeURIComponent(conversation)}`,
          );
          overlay.close();
        }}
        onUndock={
          buddyPlacement.supported && !settings
            ? () => void buddyPlacement.tearOff()
            : undefined
        }
        renderAvatar={(snapshot) => (
          <BuddyDragHandle
            platform={platform}
            onTornOff={() => buddyPlacement.setPlacement('desktop')}
          >
            <Avatar
              conversation={conversation}
              pack={view.selectedPack}
              snapshot={snapshot}
            />
          </BuddyDragHandle>
        )}
        renderPortrait={(snapshot) => (
          <Avatar
            conversation={conversation}
            pack={view.selectedPack}
            snapshot={snapshot}
          />
        )}
        renderPackPreview={(pack) =>
          view.snapshot && (
            <Avatar
              conversation={conversation}
              pack={pack}
              snapshot={view.snapshot}
              preview
            />
          )
        }
      />
    </>
  );
}

export default function BuddySurface({
  settings = false,
  initialPrompt,
  conversationId,
}: {
  settings?: boolean;
  initialPrompt?: string;
  /** Settings: the conversation whose profile and approvals Buddy uses. */
  conversationId?: string | null;
}) {
  const { buddyOwner, controller } = useRuntime();
  const state = useClientState('selectedConversationId', 'handshake');
  // Buddy's reads wait until the first screen is up (B29).
  const shellSettled = useBackgroundReady();
  const [search] = useSearchParams();
  const conversation =
    (settings ? (search.get('conversation') ?? conversationId) : null) ||
    state.selectedConversationId;
  const [, refresh] = useState(0);
  if (!conversation) return settings ? <BuddyNeedsChat /> : <GlobalBuddy />;
  if (!settings && buddyOwner?.get() && !shellSettled)
    return (
      <aside
        className="buddy-companion buddy-companion-state"
        aria-label="Buddy companion"
        aria-busy="true"
        data-state="loading"
      >
        <img className="buddy-state-glyph" src={glyph} alt="" />
        <p>Buddy is loading…</p>
      </aside>
    );
  if (!buddyOwner?.get())
    return settings ? (
      <EmptyState
        title="Buddy is reconnecting"
        action={
          <Button onClick={() => void controller.reconnect()}>Try again</Button>
        }
      >
        Buddy comes back when Row-Bot reconnects.
      </EmptyState>
    ) : (
      <aside
        className="buddy-companion buddy-companion-state"
        aria-label="Buddy companion"
        aria-busy="true"
        data-state="unavailable"
      >
        <img className="buddy-state-glyph" src={glyph} alt="" />
        <p>Buddy is reconnecting…</p>
      </aside>
    );
  let session: BuddyPanelSession;
  try {
    session = buddyOwner.get()!.get(conversation);
  } catch {
    return settings ? (
      <EmptyState
        title="Buddy sessions need attention"
        action={
          <Button onClick={() => refresh((value) => value + 1)}>
            Check Buddy sessions
          </Button>
        }
      >
        Finish or discard retained Buddy edits before opening another session.
      </EmptyState>
    ) : (
      <aside
        className="buddy-companion buddy-companion-state"
        aria-label="Buddy companion"
        data-state="unavailable"
      >
        <img className="buddy-state-glyph" src={glyph} alt="" />
        <p>Buddy needs attention.</p>
        <Button onClick={() => refresh((value) => value + 1)}>
          Retry Buddy
        </Button>
      </aside>
    );
  }
  return (
    <OwnedBuddy
      key={conversation}
      conversation={conversation}
      session={session}
      settings={settings}
      initialPrompt={initialPrompt}
    />
  );
}
