import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
} from 'react';
import {
  ArrowLeft,
  ArrowRight,
  ClipboardPaste,
  Globe,
  KeyRound,
  Laptop,
  MoreHorizontal,
  PictureInPicture2,
  Presentation,
  RotateCw,
  Square,
  UserRoundCheck,
  X,
} from 'lucide-react';
import type { BrowserPaneAction, BrowserPaneState } from '../../api/types';
import { clientError } from '../../api/errors';
import { usePlace } from '../../api/place';
import { useClientSelector, useRuntime } from '../../runtime';
import {
  Button,
  IconButton,
  Menu,
  Skeleton,
  StatusDot,
} from '../../ui/primitives';
import { useNotify, useOverlay } from '../../ui/overlays';
import { writeClipboardText } from '../../platform/clipboard';
import { LocalAddresses } from './LocalAddresses';
import {
  answerQuestion,
  readQuestion,
  waitingApproval,
  type WaitingQuestion,
} from '../shell/answer-question';
import { BrowserSites } from './BrowserSites';
import BrowserDemo, { demoBlocked } from './BrowserDemo';
import { PHONE_LAYOUT, useMedia } from '../../ui/use-media';
import {
  BUTTONS,
  createInputQueue,
  pageKey,
  pagePoint,
  shownBox,
  useBrowserLive,
  usePaneSize,
  type LiveFrame,
} from './live';

/** How long the ring stays after its action, fading out (browser.css). */
const RING_STAYS_MS = 1100;

/** The last place shown, kept a moment after it is gone. */
function useLingering<T extends object>(value: T | null): T | null {
  const last = useRef<T | null>(null);
  const [, refresh] = useState(0);
  if (value) last.current = value;
  const gone = !value;
  useEffect(() => {
    if (!gone || !last.current) return;
    const timer = setTimeout(() => {
      last.current = null;
      refresh((count) => count + 1);
    }, RING_STAYS_MS);
    return () => clearTimeout(timer);
  }, [gone]);
  return value ?? last.current;
}

/** What the pane says Row-Bot is doing: "Clicking button "Next"" reads as "Clicking "Next"". */
export function actingWords(acting: string) {
  return acting.replace(
    /^(\w+ing(?: into)?) (?:button|link|textbox|searchbox|radio|checkbox|combobox|option|tab|menuitem|switch|control) /,
    '$1 ',
  );
}

const SIGN_IN: Record<
  Exclude<BrowserPaneState['sign_in'], ''>,
  { title: string; text: string }
> = {
  password: {
    title: 'Sign in here.',
    text: "Row-Bot doesn't type passwords: click the page and sign in.",
  },
  code: {
    title: 'Enter the code here.',
    text: "Row-Bot doesn't type one-time codes: click the page and enter it.",
  },
  card: {
    title: 'Enter your card details here.',
    text: "Row-Bot doesn't type card numbers: click the page and enter them.",
  },
};

/** Where the pop-out opens: a client route showing only this conversation's browser. */
export function browserRoute(conversationId: string) {
  return `/app-v2/browser/${encodeURIComponent(conversationId)}`;
}

/**
 * Row-Bot's browser for one conversation (N12-A): the live page Row-Bot is
 * using, with tabs, an address bar, Back, Forward and Reload, and Stop. The
 * page is shared, with no hand-over: the person clicks, types, pastes and
 * copies whenever they like, and Row-Bot's next step waits until they're
 * still. When Row-Bot asks them for something there (a sign-in), the
 * question and its answer show above the page.
 */
export default function BrowserPane({
  conversationId,
  mode = 'docked',
  visible = true,
}: {
  conversationId: string;
  mode?: 'docked' | 'window';
  visible?: boolean;
}) {
  const place = usePlace();
  const { controller, platform } = useRuntime();
  const overlay = useOverlay();
  const notify = useNotify();
  const viewport = useRef<HTMLDivElement>(null);
  const picture = useRef<HTMLImageElement>(null);
  const keys = useRef<HTMLTextAreaElement>(null);
  // The page lays out at the pane's size, so the site is legible and the picture is 1:1.
  const size = usePaneSize(viewport);
  const { state, frame, connection } = useBrowserLive({
    conversationId,
    view: 'pane',
    width: size?.width ?? 1280,
    height: size?.height,
    scale: size?.scale,
    enabled: visible && size !== null,
  });
  const generation = useClientSelector((value) =>
    value.conversation?.id === conversationId
      ? value.projection?.generation
      : undefined,
  );
  const revision = useClientSelector((value) =>
    value.conversation?.id === conversationId
      ? value.conversation.revision
      : undefined,
  );
  const running = Boolean(generation && !generation.quiesced);
  // What Row-Bot's turn asks the person, when it waits on one question.
  const waitingId = useClientSelector((value) =>
    value.conversation?.id === conversationId ? waitingApproval(value) : null,
  );
  const [asked, setAsked] = useState<WaitingQuestion | null>(null);
  useEffect(() => {
    setAsked(null);
    if (!waitingId) return;
    const abort = new AbortController();
    readQuestion(controller, waitingId, abort.signal)
      .then((question) => {
        if (!abort.signal.aborted) setAsked(question);
      })
      .catch(() => undefined); // Its card in the chat says what went wrong.
    return () => abort.abort();
  }, [controller, waitingId]);
  // A turn parked on an approval is still this conversation's turn.
  const turn = running || generation?.status === 'waiting_approval';
  const [busy, setBusy] = useState(false);
  const [address, setAddress] = useState('');
  const [editing, setEditing] = useState(false);
  const shownUrl = state?.url ?? '';
  useEffect(() => {
    if (!editing) setAddress(shownUrl);
  }, [shownUrl, editing]);

  const act = useCallback(
    async (action: BrowserPaneAction) => {
      setBusy(true);
      try {
        await controller.browserAction(conversationId, action);
      } catch (cause) {
        notify(clientError(cause).message, 'warning');
      } finally {
        setBusy(false);
      }
    },
    [controller, conversationId, notify],
  );
  const stop = useCallback(async () => {
    if (!revision) return;
    try {
      await controller.intent(
        conversationId,
        'conversation.stop',
        {},
        revision,
      );
    } catch (cause) {
      notify(clientError(cause).message, 'warning');
    }
  }, [controller, conversationId, notify, revision]);
  const popOut = useCallback(async () => {
    const route = browserRoute(conversationId);
    const opened = await platform.managedWindow(route);
    if (opened.status !== 'ok')
      window.open(route, `row-bot-browser-${conversationId}`);
  }, [conversationId, platform]);

  const input = useMemo(
    () =>
      createInputQueue((events) =>
        controller.browserInput(conversationId, events),
      ),
    [controller, conversationId],
  );
  const copy = useCallback(async () => {
    try {
      const result = await controller.browserInput(conversationId, [
        { type: 'copy' },
      ]);
      if (!result.copied) return;
      if (await writeClipboardText(result.copied, platform.writeClipboard))
        notify('Copied');
      else notify("Couldn't copy: the clipboard isn't available.", 'warning');
    } catch (cause) {
      notify(clientError(cause).message, 'warning');
    }
  }, [controller, conversationId, notify, platform]);
  const answer = useCallback(
    async (question: WaitingQuestion, choice: number) => {
      setBusy(true);
      try {
        await answerQuestion(controller, question, { choices: [choice] });
        setAsked(null);
      } catch (cause) {
        notify(clientError(cause).message, 'warning');
      } finally {
        setBusy(false);
      }
    },
    [controller, notify],
  );

  const status = state?.status ?? 'stopped';
  const acting = state?.acting ?? '';
  // Where the picture sits in the pane: read once it shows and whenever the pane or picture changes size.
  const [placed, setPlaced] = useState<{
    left: number;
    top: number;
    width: number;
    height: number;
  } | null>(null);
  useLayoutEffect(() => {
    const image = picture.current;
    const next = image
      ? {
          left: image.offsetLeft,
          top: image.offsetTop,
          width: image.offsetWidth,
          height: image.offsetHeight,
        }
      : null;
    setPlaced((current) =>
      current &&
      next &&
      Object.keys(next).every(
        (key) =>
          current[key as keyof typeof next] === next[key as keyof typeof next],
      )
        ? current
        : next,
    );
  }, [frame?.cssWidth, frame?.cssHeight, size]);
  const aim =
    acting && state?.target && frame && placed
      ? shownBox(state.target, placed, frame)
      : null;
  const ring = useLingering(aim);
  const waiting = state?.waiting ?? '';
  const signIn = state?.sign_in || '';
  const tabs = state?.tabs ?? [];
  const page = status === 'running' && tabs.length > 0;
  // Show Row-Bot how (C3): the person does a task; Row-Bot keeps the steps.
  const phone = useMedia(PHONE_LAYOUT);
  const demo = state?.demo ?? null;
  const incognito = useClientSelector(
    (value) =>
      value.conversation?.id === conversationId &&
      Boolean(value.conversation.incognito),
  );
  const chatTitle = useClientSelector((value) =>
    value.conversation?.id === conversationId ? value.conversation.title : '',
  );
  // The steps panel floats over the page, beside it rather than inside it (the page takes the input).
  const [stage, setStage] = useState<HTMLDivElement | null>(null);
  const blocked = demoBlocked({
    page: page && Boolean(state?.url),
    acting: Boolean(acting),
    incognito,
  });
  const startDemo = useCallback(async () => {
    setBusy(true);
    try {
      await controller.startBrowserDemo(conversationId);
    } catch (cause) {
      notify(clientError(cause).message, 'warning');
    } finally {
      setBusy(false);
    }
  }, [controller, conversationId, notify]);

  function point(
    event: { clientX: number; clientY: number },
    shown: LiveFrame,
  ) {
    const rect = picture.current?.getBoundingClientRect();
    return rect ? pagePoint(event.clientX, event.clientY, rect, shown) : null;
  }
  const touch = useRef<{ x: number; y: number; moved: boolean } | null>(null);
  function onPointerDown(event: ReactPointerEvent) {
    if (!frame || !page) return;
    keys.current?.focus({ preventScroll: true });
    const at = point(event, frame);
    if (!at) return;
    if (event.pointerType === 'touch') {
      touch.current = { x: event.clientX, y: event.clientY, moved: false };
      return;
    }
    event.preventDefault();
    event.currentTarget.setPointerCapture?.(event.pointerId);
    input.push({
      type: 'mouse',
      action: 'down',
      ...at,
      button: BUTTONS[event.button] ?? 'left',
      clicks: Math.min(3, Math.max(1, event.detail || 1)),
    });
  }
  const lastMove = useRef(0);
  function onPointerMove(event: ReactPointerEvent) {
    if (!frame || !page) return;
    if (event.pointerType === 'touch' && touch.current) {
      const dy = touch.current.y - event.clientY;
      const dx = touch.current.x - event.clientX;
      if (Math.abs(dy) + Math.abs(dx) < 6) return;
      touch.current = { x: event.clientX, y: event.clientY, moved: true };
      const at = point(event, frame);
      if (at)
        input.push({
          type: 'mouse',
          action: 'wheel',
          ...at,
          dx: dx * 2,
          dy: dy * 2,
        });
      return;
    }
    const now = performance.now();
    if (now - lastMove.current < 33) return;
    lastMove.current = now;
    const at = point(event, frame);
    if (at) input.push({ type: 'mouse', action: 'move', ...at });
  }
  function onPointerUp(event: ReactPointerEvent) {
    if (!frame || !page) return;
    const at = point(event, frame);
    if (!at) return;
    if (event.pointerType === 'touch') {
      const tapped = touch.current && !touch.current.moved;
      touch.current = null;
      if (!tapped) return;
      input.push({
        type: 'mouse',
        action: 'down',
        ...at,
        button: 'left',
        clicks: 1,
      });
    }
    input.push({
      type: 'mouse',
      action: 'up',
      ...at,
      button: BUTTONS[event.button] ?? 'left',
      clicks: Math.min(3, Math.max(1, event.detail || 1)),
    });
  }
  function onWheel(event: React.WheelEvent) {
    if (!frame || !page) return;
    const at = point(event, frame);
    if (!at) return;
    const scale = event.deltaMode === 1 ? 40 : event.deltaMode === 2 ? 800 : 1;
    input.push({
      type: 'mouse',
      action: 'wheel',
      ...at,
      dx: event.deltaX * scale,
      dy: event.deltaY * scale,
    });
  }
  function onKey(
    event: ReactKeyboardEvent<HTMLTextAreaElement>,
    action: 'down' | 'up',
  ) {
    if (!page || event.nativeEvent.isComposing) return;
    const key = pageKey(event.key);
    if (!key) return;
    const command = event.ctrlKey || event.metaKey;
    // The person's paste reaches the page as text (below), not as the keystroke.
    if (command && event.key.toLowerCase() === 'v') return;
    // Copy reads the page's selection onto the person's clipboard.
    if (command && event.key.toLowerCase() === 'c') {
      event.preventDefault();
      if (action === 'down') void copy();
      return;
    }
    event.preventDefault();
    input.push({ type: 'key', action, key });
  }
  function onText(text: string) {
    if (page && text) input.push({ type: 'text', text });
  }
  /** The person's paste reaches the page as its own paste, so code boxes and editors that read it get it. */
  function paste(text: string) {
    if (page && text) input.push({ type: 'paste', text });
  }
  async function pasteFromMenu() {
    const pasted = await platform.readClipboard();
    if (pasted.status === 'ok' && pasted.value) {
      paste(pasted.value);
      keys.current?.focus({ preventScroll: true });
    } else
      notify(
        "Row-Bot couldn't read the clipboard. Click the field in the page, then paste with the keyboard.",
        'warning',
      );
  }

  const menu = [
    // On a phone the pane is touch-first: Show Row-Bot how lives here.
    ...(phone && !demo
      ? [
          {
            label: 'Show Row-Bot how',
            description:
              blocked ||
              'Do a task yourself and Row-Bot turns your steps into a skill',
            icon: <Presentation size={16} aria-hidden />,
            disabled: Boolean(blocked) || busy,
            onSelect: () => void startDemo(),
          },
        ]
      : []),
    {
      label: 'Paste into the page',
      separatorBefore: phone && !demo,
      icon: <ClipboardPaste size={16} aria-hidden />,
      disabled: !page,
      onSelect: () => void pasteFromMenu(),
    },
    {
      label: 'Signed-in sites…',
      separatorBefore: true,
      icon: <UserRoundCheck size={16} aria-hidden />,
      onSelect: () =>
        overlay.open({
          title: 'Signed-in sites',
          description:
            "Sites you're signed in to in Row-Bot's browser. Sign out of one, or all of them.",
          content: <BrowserSites />,
        }),
    },
    {
      label: `Addresses on ${place.name}…`,
      icon: <Laptop size={16} aria-hidden />,
      onSelect: () =>
        overlay.open({
          title: `Addresses on ${place.name}`,
          description:
            'Addresses like localhost:5173 that Row-Bot’s browser may open in this chat.',
          content: (
            <LocalAddresses
              conversationId={conversationId}
              load={controller.browserLocalAddresses}
              remove={controller.removeBrowserLocalAddress}
            />
          ),
        }),
    },
    {
      label: 'Restart browser',
      icon: <RotateCw size={16} aria-hidden />,
      separatorBefore: true,
      onSelect: () => void act({ action: 'restart' }),
    },
  ];

  const driving = Boolean(acting);
  return (
    <section className="browser-pane" data-mode={mode} aria-label="Browser">
      <div className="browser-chrome">
        <div className="browser-nav">
          <IconButton
            label="Back"
            size="sm"
            disabled={!page || busy}
            onClick={() => void act({ action: 'back' })}
          >
            <ArrowLeft aria-hidden />
          </IconButton>
          <IconButton
            label="Forward"
            size="sm"
            disabled={!page || busy}
            onClick={() => void act({ action: 'forward' })}
          >
            <ArrowRight aria-hidden />
          </IconButton>
          {state?.loading ? (
            <IconButton
              label="Stop loading"
              size="sm"
              onClick={() => void act({ action: 'stop_loading' })}
            >
              <X aria-hidden />
            </IconButton>
          ) : (
            <IconButton
              label="Reload"
              size="sm"
              disabled={!page || busy}
              onClick={() => void act({ action: 'reload' })}
            >
              <RotateCw aria-hidden />
            </IconButton>
          )}
        </div>
        <form
          className="browser-address"
          role="search"
          onSubmit={(event: FormEvent) => {
            event.preventDefault();
            const target = address.trim();
            if (!target) return;
            setEditing(false);
            (document.activeElement as HTMLElement | null)?.blur();
            void act({ action: 'navigate', url: target });
          }}
        >
          <Globe size={14} aria-hidden className="browser-address-icon" />
          <input
            aria-label="Address"
            placeholder="Type an address"
            value={address}
            spellCheck={false}
            autoCapitalize="off"
            autoCorrect="off"
            inputMode="url"
            onFocus={(event) => {
              setEditing(true);
              event.currentTarget.select();
            }}
            onBlur={() => setEditing(false)}
            onChange={(event) => setAddress(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Escape') {
                setAddress(shownUrl);
                event.currentTarget.blur();
              }
            }}
          />
        </form>
        <div className="browser-tools">
          {!phone && !demo && (
            <IconButton
              label={
                blocked ||
                'Show Row-Bot how: do a task yourself and Row-Bot turns your steps into a skill'
              }
              size="sm"
              className="browser-demo-start"
              disabled={Boolean(blocked) || busy}
              onClick={() => void startDemo()}
            >
              <Presentation aria-hidden />
            </IconButton>
          )}
          {mode === 'docked' && (
            <IconButton
              label="Pop out"
              size="sm"
              className="browser-pop-out"
              onClick={() => void popOut()}
            >
              <PictureInPicture2 aria-hidden />
            </IconButton>
          )}
          <Menu
            label="More browser actions"
            iconOnly
            variant="ghost"
            actions={menu}
          >
            <MoreHorizontal size={16} aria-hidden />
          </Menu>
        </div>
      </div>
      {tabs.length > 1 && (
        <div className="browser-tabs" role="tablist" aria-label="Tabs">
          {tabs.map((tab) => (
            <div key={tab.id} className="browser-tab" data-active={tab.active}>
              <button
                type="button"
                role="tab"
                aria-selected={tab.active}
                className="browser-tab-title"
                onClick={() => void act({ action: 'switch_tab', tab: tab.id })}
                title={tab.url}
              >
                {tab.title || siteOf(tab.url) || 'New tab'}
              </button>
              <IconButton
                label={`Close ${tab.title || 'tab'}`}
                size="sm"
                onClick={() => void act({ action: 'close_tab', tab: tab.id })}
              >
                <X aria-hidden />
              </IconButton>
            </div>
          ))}
        </div>
      )}
      {!demo && (
        <PaneStatus
          status={status}
          acting={acting}
          waiting={turn ? waiting : ''}
          signIn={signIn}
          asked={asked}
          busy={busy}
          running={running && Boolean(generation?.can_stop)}
          onAnswer={(choice) => asked && void answer(asked, choice)}
          onStop={() => void stop()}
        />
      )}
      <BrowserDemo
        conversationId={conversationId}
        current={demo}
        signIn={Boolean(signIn)}
        chatTitle={chatTitle}
        stage={stage}
      />
      <div className="browser-stage" ref={setStage}>
        <div
          ref={viewport}
          className="browser-viewport"
          data-driving={driving ? 'agent' : undefined}
          data-demo={demo?.status === 'recording' ? 'recording' : undefined}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onWheel={onWheel}
          onContextMenu={(event) => page && event.preventDefault()}
        >
          {state?.loading && (
            <span
              className="browser-loading"
              role="progressbar"
              aria-label="Loading the page"
            />
          )}
          {status === 'crashed' ? (
            <div className="browser-state" role="alert">
              <strong>Row-Bot&apos;s browser stopped. Restart it?</strong>
              <p>
                Signed-in sites stay signed in. Row-Bot opens the page again
                when it carries on.
              </p>
              <Button
                variant="primary"
                disabled={busy}
                onClick={() => void act({ action: 'restart' })}
              >
                Restart
              </Button>
            </div>
          ) : status === 'starting' ? (
            <div className="browser-state">
              <Skeleton label="Starting Row-Bot's browser" />
              <p>Starting Row-Bot&apos;s browser…</p>
            </div>
          ) : !page || !frame ? (
            state && connection !== 'offline' ? (
              <div className="browser-state">
                <Globe size={28} aria-hidden className="browser-state-icon" />
                <strong>Nothing open yet</strong>
                <p>
                  Row-Bot opens pages here as it works, and you stay signed in
                  to sites. Type an address above to open one yourself.
                </p>
              </div>
            ) : (
              <div className="browser-state">
                <Skeleton label="Connecting to Row-Bot's browser" />
              </div>
            )
          ) : (
            <img
              ref={picture}
              className="browser-picture"
              src={frame.src}
              alt={`Live page: ${state?.title || state?.site || 'the page'}`}
              draggable={false}
            />
          )}
          {page && frame && ring && (
            // Buddy's vocabulary (WP11): a ring on the control Row-Bot is about to use, its spark inside.
            <span
              className="browser-aim"
              aria-hidden="true"
              data-leaving={aim ? undefined : true}
              style={ring}
            >
              <span className="browser-aim-spark" />
            </span>
          )}
          {page && frame && connection === 'offline' && (
            <span className="browser-reconnecting" role="status">
              Reconnecting…
            </span>
          )}
          <textarea
            ref={keys}
            className="browser-keys"
            aria-label={`Type into the page${state?.title ? `: ${state.title}` : ''}`}
            tabIndex={page ? 0 : -1}
            autoCapitalize="off"
            autoCorrect="off"
            spellCheck={false}
            onKeyDown={(event) => onKey(event, 'down')}
            onKeyUp={(event) => onKey(event, 'up')}
            onPaste={(event) => {
              event.preventDefault();
              paste(event.clipboardData.getData('text/plain'));
            }}
            onInput={(event) => {
              const target = event.currentTarget;
              const native = event.nativeEvent as InputEvent;
              if (native.inputType === 'deleteContentBackward') {
                input.push({ type: 'key', action: 'down', key: 'Backspace' });
                input.push({ type: 'key', action: 'up', key: 'Backspace' });
              } else if (
                native.inputType?.startsWith('insert') &&
                !native.isComposing &&
                target.value
              ) {
                // Phone keyboards send text, not keys.
                onText(target.value);
              }
              target.value = '';
            }}
            onCompositionEnd={(event) => {
              onText(event.data);
              event.currentTarget.value = '';
            }}
          />
        </div>
      </div>
    </section>
  );
}

function siteOf(url: string) {
  try {
    return new URL(url).hostname.replace(/^www\./, '');
  } catch {
    return '';
  }
}

/**
 * One line under the address bar: what Row-Bot asks the person here (with
 * its answer), a sign-in only they can type, or what Row-Bot is doing.
 */
function PaneStatus({
  status,
  acting,
  waiting,
  signIn,
  asked,
  busy,
  running,
  onAnswer,
  onStop,
}: {
  status: BrowserPaneState['status'];
  acting: string;
  waiting: string;
  signIn: BrowserPaneState['sign_in'];
  asked: WaitingQuestion | null;
  busy: boolean;
  running: boolean;
  onAnswer: (choice: number) => void;
  onStop: () => void;
}) {
  if (status !== 'running') return null;
  if (asked) {
    // A recommended option answers it here in one press. With none, each of
    // a few options is offered alike, so none is picked for the person (F14);
    // more, and an answer in words, are on its card in the chat.
    const options = asked.question.options;
    const recommended = options.findIndex((option) => option.recommended);
    const choices =
      recommended >= 0
        ? [recommended]
        : options.length <= 3
          ? options.map((_option, index) => index)
          : [];
    return (
      <div
        className="browser-status"
        data-tone="accent"
        data-choices={choices.length > 0 || undefined}
        role="status"
      >
        <KeyRound size={16} aria-hidden className="browser-status-icon" />
        <span className="browser-status-text">
          <strong>Row-Bot is waiting for you.</strong> {asked.question.question}
          {!choices.length && ' Answer it in the chat.'}
        </span>
        {choices.length > 0 && (
          <span className="browser-status-choices">
            {choices.map((choice) => (
              <Button
                key={choice}
                variant={recommended >= 0 ? 'primary' : 'secondary'}
                disabled={busy}
                onClick={() => onAnswer(choice)}
              >
                {options[choice]?.label ?? 'Done'}
              </Button>
            ))}
          </span>
        )}
      </div>
    );
  }
  if (signIn)
    return (
      <div className="browser-status" data-tone="info" role="status">
        <KeyRound size={16} aria-hidden className="browser-status-icon" />
        <span className="browser-status-text">
          <strong>{SIGN_IN[signIn].title}</strong> {SIGN_IN[signIn].text}
        </span>
      </div>
    );
  if (acting || waiting)
    return (
      <div className="browser-status" role="status">
        <StatusDot
          tone="accent"
          pulse={Boolean(acting)}
          label="Row-Bot is using the browser"
        />
        <span className="browser-status-text">
          {acting ? `Row-Bot: ${actingWords(acting)}` : waiting}
        </span>
        {running && (
          // The composer's Stop: a round ink button with a filled square.
          <IconButton
            label="Stop"
            size="sm"
            variant="secondary"
            className="composer-stop browser-stop"
            onClick={onStop}
          >
            <Square className="composer-primary-stop" size={12} aria-hidden />
          </IconButton>
        )}
      </div>
    );
  return null;
}
