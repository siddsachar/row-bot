import {
  Fragment,
  createContext,
  useCallback,
  useContext,
  useMemo,
  useEffect,
  useEffectEvent,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import * as Toast from '@radix-ui/react-toast';
import { PanelLeftClose, X } from 'lucide-react';
import { Button, Hint, IconButton } from './primitives';
import { DialogFooterContext, type FooterSlot } from './dialog-footer';
import { installFieldFocus } from './keep-field-focus';
import { noticesHeld } from './notice-clearance';
import {
  installSheetBack,
  installSheetSwipe,
  phoneSheets,
} from './sheet-swipe';
import { useBackLayer, useBackLevels } from './back-stack';
import { PHONE_LAYOUT, useMedia } from './use-media';
import './styles/phone-overlays.css';

type Overlay = {
  key?: string;
  className?: string;
  /** Usually text; a node can follow live state, e.g. a renamed item. */
  title: ReactNode;
  description: string;
  content?: ReactNode;
  /** A palette has no header or footer chrome; Escape closes it. */
  kind?: 'dialog' | 'sheet' | 'drawer' | 'alert' | 'palette';
  confirmLabel?: string;
  /** The alert's way out when "Cancel" would read as the action itself ("Cancel the run?" › "Keep running"). */
  cancelLabel?: string;
  onConfirm?: () => void;
  returnFocusTo?: HTMLElement | null;
  /** A chooser that closes on its choice has no footer: its × is the way out. */
  footer?: false;
  /**
   * A step aside from the shown task (an approval's "Always allow…"): on a
   * phone it opens over that task, and Back, × or Cancel return there.
   * Otherwise a new task replaces the shown one.
   */
  over?: boolean;
};
type Task = Overlay & {
  opener: HTMLElement | null;
  /** A task opened over another gets its own; a replacement keeps it (and its content's state). */
  layer: number;
};
export type NoticeTone = 'warning' | 'danger';
/** One action on a notice, e.g. Undo after an easy-to-regret removal. */
export type NoticeAction = {
  label: string;
  /** Its full name when the label is short ("Review" › "Review in Knowledge"): its tooltip and accessible name. */
  title?: string;
  onAction: () => void;
  /**
   * Runs once when the notice ends without its action: it timed out, was
   * dismissed or was pushed out by newer notices. Work that waits for the
   * Undo window (a delete) runs here; such a notice is never merged with
   * another.
   */
  onEnd?: () => void;
};
/** Whether what is in an element (*inside* it, where that grows by itself) is taller than the element. */
function useOverflowing(
  element: HTMLElement | null,
  inside?: HTMLElement | null,
): boolean {
  const [overflowing, setOverflowing] = useState(false);
  useLayoutEffect(() => {
    if (!element || typeof ResizeObserver === 'undefined') return;
    const read = () =>
      setOverflowing(element.scrollHeight > element.clientHeight + 1);
    const observer = new ResizeObserver(read);
    observer.observe(element);
    if (inside) observer.observe(inside);
    read();
    return () => observer.disconnect();
  }, [element, inside]);
  return Boolean(element) && overflowing;
}

/** A notice's words. Where they scroll, a keyboard reaches them. */
function NoticeMessage({ children }: { children: string }) {
  const [element, setElement] = useState<HTMLElement | null>(null);
  const scrolls = useOverflowing(element);
  return (
    <Toast.Description
      ref={setElement}
      className="toast-message"
      {...(scrolls && { tabIndex: 0, role: 'group', 'aria-label': 'Notice' })}
    >
      {children}
    </Toast.Description>
  );
}

/**
 * A dialog's title and description. Large text on a phone holds them to part of
 * the screen; where that makes them scroll, a keyboard reaches them.
 */
export function DialogHeading({
  title,
  description,
  descriptionId,
}: {
  title: ReactNode;
  description: ReactNode;
  descriptionId?: string;
}) {
  const [element, setElement] = useState<HTMLElement | null>(null);
  const scrolls = useOverflowing(element);
  return (
    <div ref={setElement} tabIndex={scrolls ? 0 : undefined}>
      <Dialog.Title className="dialog-title">{title}</Dialog.Title>
      <Dialog.Description
        className="dialog-description"
        {...(descriptionId && { id: descriptionId })}
      >
        {description}
      </Dialog.Description>
    </div>
  );
}

type Notice = {
  id: number;
  message: string;
  tone?: NoticeTone;
  action?: NoticeAction;
};
/** What the provider shows: a task, tasks it opened over itself (phone), a confirmation. */
type Shown = { below: Task[]; task: Task | null; confirmation: Task | null };
const NOTHING: Shown = { below: [], task: null, confirmation: null };

/** Where a task opened `over` the shown one stacks on it (a phone). */
const phoneLayout = () =>
  typeof matchMedia === 'function' && matchMedia(PHONE_LAYOUT).matches;

/** How long a notice stays (Radix holds it while hovered or focused). An Undo
 * notice goes soon after the change it offers to take back; a warning stays
 * long enough to read. */
export const NOTICE_MS = 5000;
export const ACTION_NOTICE_MS = 6000;
export const TONED_NOTICE_MS = 8000;

const OverlayContext = createContext<{
  open: (overlay: Overlay) => void;
  close: (returnFocusTo?: HTMLElement | null) => void;
  /** Closes the task with this key and any opened over it; false when none is shown. */
  dismiss: (key: string) => boolean;
  /**
   * A short notice that goes away by itself (5 s; warnings and errors 8 s
   * and announced; with an action such as Undo 6 s, run at most once).
   * Hovering or focusing one holds it.
   */
  notify: (message: string, tone?: NoticeTone, action?: NoticeAction) => void;
} | null>(null);

/** A single Radix modal focus/scroll scope; confirmation suspends a mounted task. */
export function OverlayProvider({ children }: { children: ReactNode }) {
  const [shownState, setShown] = useState<Shown>(NOTHING);
  const { task, confirmation, below } = shownState;
  const [notices, setNotices] = useState<Notice[]>([]);
  // A phone sheet (a menu, a popover) holds the notices as a task does: one
  // would cover the sheet, and its Escape would close the notice first.
  const sheetOpen = useSyncExternalStore(
    phoneSheets.subscribe,
    phoneSheets.open,
    phoneSheets.open,
  );
  // So does a question or approval waiting on a phone's screen: a notice would
  // cover the words the person approves by. A larger window has room for both:
  // there the notices go to the top, away from the card's buttons (U142).
  const phone = useMedia(PHONE_LAYOUT);
  const cardShown = useSyncExternalStore(
    noticesHeld.subscribe,
    noticesHeld.now,
    noticesHeld.now,
  );
  const cardWaits = cardShown && phone;
  // Content that put its own actions in the footer (useDialogFooter): they
  // render into footerHost, and the footer's Close steps aside meanwhile.
  const [footerHost, setFooterHost] = useState<HTMLElement | null>(null);
  const [footerClaims, setFooterClaims] = useState(0);
  const claimFooter = useCallback(() => {
    setFooterClaims((count) => count + 1);
    return () => setFooterClaims((count) => Math.max(0, count - 1));
  }, []);
  const footerSlot = useMemo<FooterSlot>(
    () => ({ host: footerHost, claim: claimFooter }),
    [footerHost, claimFooter],
  );
  // The notices as last set, so an ending runs its callback exactly once.
  const live = useRef<Notice[]>([]);
  const nextNotice = useRef(1);
  const returningTo = useRef<HTMLElement | null>(null);
  const resumeFocus = useRef<HTMLElement | null>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const current = confirmation ?? task;
  const noticesWait = Boolean(current) || sheetOpen || cardWaits;
  // Phone sheets close with a swipe down too (menus, popovers, sheet tasks).
  useEffect(() => installSheetSwipe(), []);
  // Back closes a phone's menus, popovers and other dialogs too.
  useEffect(() => installSheetBack(), []);
  // A dialog's button stays under the finger while the phone's keyboard is open.
  useEffect(() => installFieldFocus(), []);
  // Handlers inside an overlay's content were created when it opened; closing
  // and dismissing act on the overlays shown now, not on that render's state.
  // It changes at once, so a close and then an open in one handler see it.
  const shown = useRef<Shown>(NOTHING);
  const layers = useRef(0);
  const show = (next: Shown) => {
    shown.current = next;
    setShown(next);
  };
  const shownClass = `dialog ${confirmation ? 'alert-dialog' : task?.kind === 'sheet' ? 'sheet' : task?.kind === 'drawer' ? 'drawer' : task?.kind === 'palette' ? 'palette' : ''} ${current?.className ?? ''}`;
  // A closing surface keeps its presentation. Dropping the kind class would
  // switch it to the base dialog animation, which Radix treats as an exit
  // animation: an empty card would fade in for a moment and its outside-
  // dismiss would swallow the next tap (reopening the drawer at once).
  const [closingClass, setClosingClass] = useState(shownClass);
  if (current && closingClass !== shownClass) setClosingClass(shownClass);
  const palette = !confirmation && task?.kind === 'palette';
  // One history entry per shown layer, so each Back closes one.
  const level = below.length + (task ? 1 : 0) + (confirmation ? 1 : 0);
  const activeElement = () =>
    document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null;
  function open(overlay: Overlay) {
    const { task, below } = shown.current;
    if (overlay.kind === 'alert') {
      show({
        ...shown.current,
        confirmation: {
          ...overlay,
          opener: overlay.returnFocusTo ?? activeElement(),
          layer: 0,
        },
      });
      return;
    }
    const over = task !== null && overlay.over === true && phoneLayout();
    show({
      below: over ? [...below, task] : below,
      task: {
        ...overlay,
        layer: over || !task ? (layers.current += 1) : task.layer,
        opener:
          overlay.returnFocusTo ??
          (over ? activeElement() : (task?.opener ?? activeElement())),
      },
      confirmation: null,
    });
  }
  function close(returnFocusTo?: HTMLElement | null) {
    const { task, confirmation, below } = shown.current;
    if (confirmation) {
      if (task) resumeFocus.current = confirmation.opener;
      else returningTo.current = confirmation.opener;
      show({ ...shown.current, confirmation: null });
    } else if (below.length > 0)
      // Back to the task it was opened from (which shows afresh).
      show({ below: below.slice(0, -1), task: below.at(-1)!, confirmation });
    else {
      returningTo.current = returnFocusTo ?? task?.opener ?? null;
      show(NOTHING);
    }
  }
  function dismiss(key: string) {
    const { task, below } = shown.current;
    const tasks = task ? [...below, task] : below;
    const at = tasks.findIndex((item) => item.key === key);
    if (at < 0) return false;
    if (at === tasks.length - 1) close();
    else if (at === 0) {
      returningTo.current = tasks[0].opener;
      show(NOTHING);
    } else
      show({
        below: tasks.slice(0, at - 1),
        task: tasks[at - 1],
        confirmation: null,
      });
    return true;
  }
  useBackLevels(level, () => close());
  useEffect(() => {
    if (confirmation) cancelRef.current?.focus();
    else if (resumeFocus.current?.isConnected) {
      resumeFocus.current.focus();
      resumeFocus.current = null;
    }
  }, [confirmation]);
  const showNotices = (next: Notice[]) => {
    live.current = next;
    setNotices(next);
  };
  const notify = (
    message: string,
    tone?: NoticeTone,
    action?: NoticeAction,
  ) => {
    const previous = live.current;
    if (!action?.onEnd && previous.some((notice) => notice.message === message))
      return;
    const next = [
      ...previous,
      { id: nextNotice.current++, message, tone, action },
    ];
    // At most three show. The oldest plain notices go first, so one still
    // holding work for its Undo (a delete) keeps its full time; only past
    // three of those does the oldest end, and its work is sent.
    const pushedOut = [
      ...next.filter((notice) => !notice.action?.onEnd),
      ...next.filter((notice) => notice.action?.onEnd),
    ].slice(0, Math.max(0, next.length - 3));
    showNotices(next.filter((notice) => !pushedOut.includes(notice)));
    pushedOut.forEach((notice) => notice.action?.onEnd?.());
  };
  // Focus on a notice pauses every notice, and one that closes holding focus
  // hands it to the notices themselves, where the pause outlives it: a notice
  // waiting to delete would never end. So before a notice's own button closes
  // it, focus goes back where it was before it entered the notices.
  const layer = useRef<HTMLDivElement>(null);
  // Not all fit: their list scrolls.
  const [list, setList] = useState<HTMLElement | null>(null);
  const crowded = useOverflowing(
    notices.length > 0 && list ? list.parentElement : null,
    list,
  );
  const focusBefore = useRef<HTMLElement | null>(null);
  const releaseFocus = () => {
    const active = document.activeElement;
    if (!(active instanceof HTMLElement) || !layer.current?.contains(active))
      return;
    const back = focusBefore.current;
    if (back?.isConnected) back.focus();
    else active.blur();
  };
  /** A notice goes: its action was chosen, or it ended without it. */
  const finish = (id: number, chosen: boolean) => {
    const notice = live.current.find((item) => item.id === id);
    if (!notice) return;
    showNotices(live.current.filter((item) => item.id !== id));
    if (chosen) notice.action?.onAction();
    else notice.action?.onEnd?.();
  };
  // What consumers get keeps its identity: the handlers act on what is shown
  // now, so a notice or a dialog changes nothing a consumer reads. New ones
  // with every notice drew a long chat's every reply again (L-b).
  const handlers = useRef({ open, close, dismiss, notify });
  useLayoutEffect(() => {
    handlers.current = { open, close, dismiss, notify };
  });
  const overlays = useMemo(
    () => ({
      open: (overlay: Overlay) => handlers.current.open(overlay),
      close: (returnFocusTo?: HTMLElement | null) =>
        handlers.current.close(returnFocusTo),
      dismiss: (key: string) => handlers.current.dismiss(key),
      notify: (message: string, tone?: NoticeTone, action?: NoticeAction) =>
        handlers.current.notify(message, tone, action),
    }),
    [],
  );
  return (
    <OverlayContext.Provider value={overlays}>
      <Toast.Provider duration={NOTICE_MS} swipeDirection="right">
        <div className="overlay-layout">
          <div className="overlay-content">{children}</div>
          <Dialog.Root
            open={Boolean(current)}
            onOpenChange={(value) => {
              if (!value) close();
            }}
          >
            <Dialog.Portal>
              <Dialog.Overlay className="overlay-backdrop" />
              <Dialog.Content
                aria-modal="true"
                data-back-held=""
                role={confirmation ? 'alertdialog' : 'dialog'}
                className={current ? shownClass : closingClass}
                onOpenAutoFocus={(event) => {
                  const search = document.querySelector<HTMLElement>(
                    '[role="dialog"] [data-initial-focus]',
                  );
                  if (confirmation) {
                    event.preventDefault();
                    cancelRef.current?.focus();
                  } else if (search) {
                    event.preventDefault();
                    search.focus();
                  }
                }}
                onCloseAutoFocus={(event) => {
                  event.preventDefault();
                  if (returningTo.current?.isConnected)
                    returningTo.current.focus();
                }}
              >
                <header
                  className={`dialog-header ${palette ? 'visually-hidden' : ''}`}
                >
                  <DialogHeading
                    title={current?.title}
                    description={current?.description}
                  />
                  {!confirmation && !palette && (
                    <Button
                      iconOnly
                      variant="ghost"
                      aria-label={
                        task?.kind === 'drawer'
                          ? 'Back to conversation'
                          : 'Close dialog'
                      }
                      onClick={() => close()}
                    >
                      {task?.kind === 'drawer' ? (
                        <PanelLeftClose size={20} aria-hidden />
                      ) : (
                        <X size={20} aria-hidden />
                      )}
                    </Button>
                  )}
                </header>
                <div
                  className="dialog-body"
                  hidden={Boolean(confirmation)}
                  inert={Boolean(confirmation)}
                >
                  <DialogFooterContext.Provider value={footerSlot}>
                    <Fragment key={task?.layer}>{task?.content}</Fragment>
                  </DialogFooterContext.Provider>
                </div>
                {confirmation && (
                  <div className="dialog-body">{confirmation.content}</div>
                )}
                {(confirmation ||
                  (!palette &&
                    (footerClaims > 0 ||
                      (task?.kind !== 'sheet' && task?.footer !== false)))) && (
                  <footer className="dialog-footer">
                    {confirmation ? (
                      <>
                        <Button ref={cancelRef} onClick={() => close()}>
                          {confirmation.cancelLabel ?? 'Cancel'}
                        </Button>
                        <Button
                          variant="danger"
                          onClick={() => {
                            confirmation.onConfirm?.();
                            close();
                          }}
                        >
                          {confirmation.confirmLabel ?? 'Confirm'}
                        </Button>
                      </>
                    ) : (
                      <>
                        {footerClaims === 0 && (
                          <Button onClick={() => close()}>Close</Button>
                        )}
                        <div
                          ref={setFooterHost}
                          className="dialog-footer-slot"
                        />
                      </>
                    )}
                  </footer>
                )}
              </Dialog.Content>
            </Dialog.Portal>
          </Dialog.Root>
          {/* Floats at the bottom centre, above the composer and the app
              notice, never over a page header, and takes no room in the
              layout (styles.css). While a card waits for an answer it is
              under the page header instead. */}
          <div
            ref={layer}
            className="notification-layer"
            hidden={noticesWait || notices.length === 0}
            data-crowded={crowded || undefined}
            data-top={(cardShown && !phone) || undefined}
            onFocus={(event) => {
              const from = event.relatedTarget;
              if (from instanceof HTMLElement && !layer.current?.contains(from))
                focusBefore.current = from;
            }}
          >
            <Toast.Viewport
              ref={setList}
              className="toast-viewport"
              label="Notifications"
            />
          </div>
          {!noticesWait &&
            notices.map((notice) => (
              <Toast.Root
                className="toast"
                key={notice.id}
                data-tone={notice.tone}
                type={
                  notice.tone || notice.action ? 'foreground' : 'background'
                }
                duration={
                  notice.action
                    ? ACTION_NOTICE_MS
                    : notice.tone
                      ? TONED_NOTICE_MS
                      : NOTICE_MS
                }
                onOpenChange={(value) => {
                  if (!value) finish(notice.id, false);
                }}
              >
                <NoticeMessage>{notice.message}</NoticeMessage>
                {notice.action &&
                  (() => {
                    const { label, title } = notice.action;
                    // One line: the message wraps beside it, never the action.
                    const action = (
                      <Toast.Action altText={title ?? label} asChild>
                        <Button
                          variant="ghost"
                          className="small toast-action"
                          aria-label={title}
                          onClick={() => {
                            releaseFocus();
                            finish(notice.id, true);
                          }}
                        >
                          {label}
                        </Button>
                      </Toast.Action>
                    );
                    return title ? <Hint label={title}>{action}</Hint> : action;
                  })()}
                <Toast.Close asChild>
                  <Button
                    iconOnly
                    variant="ghost"
                    aria-label="Dismiss notification"
                    onClick={releaseFocus}
                  >
                    <X size={16} aria-hidden />
                  </Button>
                </Toast.Close>
              </Toast.Root>
            ))}
        </div>
      </Toast.Provider>
    </OverlayContext.Provider>
  );
}

type ModalTaskProps = {
  open: boolean;
  title: string;
  description: string;
  children: ReactNode;
  onOpenChange: (open: boolean) => void;
  ariaLabel?: string;
  kind?: 'dialog' | 'sheet';
  dismissible?: boolean;
  returnFocusTo?: HTMLElement | null;
  fallbackFocusTo?: HTMLElement | null;
  /** Extra class on the dialog, e.g. a wider task such as the workflow builder. */
  className?: string;
};

/** Declarative settings/setup task using the same Radix/back/focus contract. */
export function ModalTask({
  open,
  title,
  description,
  children,
  onOpenChange,
  ariaLabel,
  kind = 'dialog',
  dismissible = true,
  returnFocusTo,
  fallbackFocusTo,
  className = '',
}: ModalTaskProps) {
  const opener = useRef<HTMLElement | null>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const wasOpen = useRef(open);
  const focusTarget = () =>
    [returnFocusTo, opener.current, fallbackFocusTo].find(
      (target) => target?.isConnected,
    );
  const restoreFocus = () => {
    queueMicrotask(() => {
      focusTarget()?.focus();
    });
  };
  const restoreAfterClose = useEffectEvent(restoreFocus);
  useEffect(() => {
    if (wasOpen.current && !open) restoreAfterClose();
    wasOpen.current = open;
  }, [open]);
  // Its entry goes when it closes or unmounts (a phone sheet that the window
  // outgrows unmounts open); one that cannot be dismissed stays on Back.
  useBackLayer(open, () => {
    if (!dismissible) return false;
    onOpenChange(false);
  });
  const close = () => {
    if (!dismissible) return;
    onOpenChange(false);
  };
  return (
    <Dialog.Root
      open={open}
      onOpenChange={(value) => {
        if (!value) close();
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="overlay-backdrop" />
        <Dialog.Content
          ref={contentRef}
          className={`dialog shared-dialog-task ${kind === 'sheet' ? 'sheet' : ''} ${className}`}
          aria-label={ariaLabel}
          aria-modal="true"
          data-back-held=""
          data-testid="shared-dialog-task"
          data-overlay-kind={kind}
          onOpenAutoFocus={(event) => {
            const active =
              document.activeElement instanceof HTMLElement
                ? document.activeElement
                : null;
            if (active && !contentRef.current?.contains(active))
              opener.current = active;
            const initial = contentRef.current?.querySelector<HTMLElement>(
              '[data-initial-focus]',
            );
            if (initial) {
              event.preventDefault();
              initial.focus();
            }
          }}
          onCloseAutoFocus={(event) => {
            const target = focusTarget();
            if (!target) return;
            event.preventDefault();
            target.focus();
          }}
        >
          <header className="dialog-header">
            <DialogHeading title={title} description={description} />
            <Button
              iconOnly
              variant="ghost"
              aria-label="Close dialog"
              data-sheet-close=""
              disabled={!dismissible}
              onClick={close}
            >
              <X size={20} aria-hidden />
            </Button>
          </header>
          <div className="dialog-body">{children}</div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
type DrawerProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description?: string;
  children: ReactNode;
  /** Extra header icon actions shown before Close. */
  actions?: ReactNode;
  side?: 'right' | 'left';
  /**
   * Inspectors default to non-modal: the canvas stays interactive, focus moves
   * to the drawer heading and Escape or Close dismisses it.
   */
  modal?: boolean;
  /** Render inside a positioned container instead of the viewport edge. */
  container?: HTMLElement | null;
  closeLabel?: string;
  className?: string;
};

/** Side inspector for details (knowledge node, tool step, workflow run). */
export function Drawer({
  open,
  onOpenChange,
  title,
  description,
  children,
  actions,
  side = 'right',
  modal = false,
  container,
  closeLabel,
  className = '',
}: DrawerProps) {
  const heading = useRef<HTMLHeadingElement>(null);
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange} modal={modal}>
      <Dialog.Portal container={container ?? undefined}>
        {modal && <Dialog.Overlay className="overlay-backdrop" />}
        <Dialog.Content
          className={`drawer-panel ${className}`}
          data-side={side}
          data-contained={container ? 'true' : undefined}
          // Radix expects an explicit opt-out when no description renders.
          {...(description ? {} : { 'aria-describedby': undefined })}
          onOpenAutoFocus={(event) => {
            if (modal) return;
            event.preventDefault();
            heading.current?.focus({ preventScroll: true });
          }}
          onInteractOutside={(event) => {
            if (!modal) event.preventDefault();
          }}
        >
          <header className="drawer-header">
            <div className="drawer-heading">
              <Dialog.Title
                ref={heading}
                tabIndex={-1}
                className="drawer-title"
              >
                {title}
              </Dialog.Title>
              {description && (
                <Dialog.Description className="drawer-description">
                  {description}
                </Dialog.Description>
              )}
            </div>
            <div className="drawer-actions">
              {actions}
              <Dialog.Close asChild>
                <IconButton
                  size="sm"
                  label={closeLabel ?? `Close ${title}`}
                  shortcut="Escape"
                >
                  <X size={16} aria-hidden />
                </IconButton>
              </Dialog.Close>
            </div>
          </header>
          <div className="drawer-body">{children}</div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

const noNotify = () => {};

/** notify() where an OverlayProvider may be missing (then it does nothing). */
export function useNotify(): (
  message: string,
  tone?: NoticeTone,
  action?: NoticeAction,
) => void {
  return useContext(OverlayContext)?.notify ?? noNotify;
}

export function useOverlay() {
  const context = useContext(OverlayContext);
  if (!context) throw new Error('OverlayProvider is required');
  return context;
}

/** The overlays, or null outside the app (a message rendered on its own). */
export function useOptionalOverlay() {
  return useContext(OverlayContext);
}
