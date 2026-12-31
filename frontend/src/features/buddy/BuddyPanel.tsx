import { ProviderSettingsSession } from '../settings/provider-settings-sessions';
import { useEffect, useState, useSyncExternalStore } from 'react';
import { MAY_BE_SAVED } from '../../api/behind-page';
import BuddyControls, {
  type BuddyControlsProps,
  type BuddyPack,
  type BuddyPackPage,
  type BuddyPreferences,
  type BuddySnapshot,
} from '../shell/BuddyControls';
import BuddyHatch, {
  hatchProgress,
  type HatchRequest,
  type HatchReview,
  type HatchResult,
  type HatchRemoval,
} from '../shell/BuddyHatch';
import { Button, ErrorState } from '../../ui/primitives';
import { ModalTask } from '../../ui/overlays';
import { SettingsGroup } from '../settings/anatomy';
import glyph from '../../assets/row_bot_glyph_256.png';
import './BuddySurface.css';

export type BuddyCommand = {
  command_id: string;
  type: 'buddy.update' | 'buddy.hatch' | 'buddy.remove' | 'buddy.cancel';
  payload: Record<string, unknown>;
};
export type BuddyReceipt = {
  command_id: string;
  status: string;
  code?: string;
  buddy_revision?: string;
  hatch?: HatchResult;
  removal?: HatchRemoval;
  cancel_requested?: boolean;
};
export type BuddyPanelTransport = {
  snapshot(signal?: AbortSignal): Promise<BuddySnapshot>;
  packs(cursor?: string): Promise<BuddyPackPage>;
  pack(id: string): Promise<BuddyPack>;
  /** The first Buddy that shows this session mounted, or the last one went. */
  observed?(): void;
  review(request: HatchRequest): Promise<HatchReview>;
  execute(command: BuddyCommand): Promise<BuddyReceipt>;
  receipt(commandId: string): Promise<BuddyReceipt>;
};
type Attempt = {
  command: BuddyCommand;
  receipt: BuddyReceipt | null;
  uncertain: boolean;
};
type State = {
  snapshot: BuddySnapshot | null;
  packs: BuddyPackPage | null;
  selectedPack: BuddyPack | null;
  result: HatchResult | null;
  busy: boolean;
  pending: boolean;
  revoked: boolean;
  error: string;
  statusError: string;
};

// The saved view is read every 2 s while it changes, a Hatch runs or the open
// chat's turn runs. An unchanged read doubles the wait, up to 16 s; chat
// activity or the tab coming back reads it soon again (F19: an idle open chat
// polled every 2 s). A turn holds the fast pace: its status can move several
// seconds after it starts, and a backed-off read showed it up to 16 s late.
const POLL_FAST_MS = 2000;
const POLL_IDLE_MS = 16000;

/** Private controller/auth-lifetime buffers, never browser persistence.
 * Root owns the session across panel mounts, wires pending to beforeunload and
 * calls purge on authentication loss. The guard runs before and after I/O.
 */
export function createBuddyPanelSession(
  transport: BuddyPanelTransport,
  guard: () => void,
  newId: () => string = () => crypto.randomUUID(),
) {
  const preferencesEditor = new ProviderSettingsSession('buddy-preferences');
  const hatchEditor = new ProviderSettingsSession('buddy-hatch');
  let state: State = {
    snapshot: null,
    packs: null,
    selectedPack: null,
    result: null,
    busy: false,
    pending: false,
    revoked: false,
    error: '',
    statusError: '',
  };
  const listeners = new Set<() => void>();
  const attempts = new Map<string, Attempt>();
  let reviewed: {
    request: HatchRequest;
    review: HatchReview;
    command: BuddyCommand;
  } | null = null;
  let currentAttempt: Attempt | null = null;
  let operation: Promise<unknown> | null = null;
  let cancellation: Promise<void> | null = null;
  let cancellationJob: string | null = null;
  let epoch = 0;
  let viewVersion = 0;
  let observers = 0;
  // A plain read of the saved view is running (nothing to lose on reload).
  let reading = false;
  // A repeating read at the current pace; a change of pace restarts it.
  let timer: ReturnType<typeof setInterval> | null = null;
  let timerDelay = 0;
  let delay = POLL_FAST_MS;
  // The open chat's turn runs: unchanged reads keep the fast pace.
  let held = false;
  let observation: AbortController | null = null;
  const emit = (patch: Partial<State>) => {
    state = { ...state, ...patch };
    listeners.forEach((notify) => notify());
  };
  function authority(captured = epoch) {
    if (state.revoked || captured !== epoch)
      throw new Error('authentication_required');
    guard();
  }
  async function owned<T>(read: () => Promise<T>): Promise<T> {
    const captured = epoch;
    authority(captured);
    const value = await read();
    authority(captured);
    return value;
  }
  const running = (value?: HatchResult) =>
    !!value && ['queued', 'running', 'cancelling'].includes(value.status);
  function accept(attempt: Attempt, receipt: BuddyReceipt) {
    if (
      receipt.command_id !== attempt.command.command_id ||
      (receipt.hatch && receipt.hatch.command_id !== receipt.command_id)
    )
      throw new Error('buddy_receipt_changed');
    attempt.receipt = receipt;
    if (
      receipt.status === 'completed' &&
      reviewed?.command.command_id === receipt.command_id
    )
      reviewed = null;
    attempt.uncertain = receipt.status !== 'completed' && !receipt.hatch;
    emit({
      result: receipt.hatch ?? state.result,
      pending: admitted(),
      error: '',
    });
  }
  function admitted(): boolean {
    return [...attempts.values()].some(
      (attempt) => attempt.uncertain || running(attempt.receipt?.hatch),
    );
  }
  function makeRoom() {
    if (attempts.size < 32) return;
    const settled = [...attempts].find(
      ([, attempt]) =>
        attempt !== currentAttempt &&
        !attempt.uncertain &&
        attempt.receipt?.status === 'completed' &&
        !running(attempt.receipt.hatch) &&
        attempt.command.command_id !== reviewed?.command.command_id &&
        !(
          attempt.command.type === 'buddy.cancel' &&
          attempt.command.payload.source_command_id ===
            currentAttempt?.command.command_id
        ),
    );
    if (!settled) throw new Error('buddy_session_full');
    attempts.delete(settled[0]);
  }
  function reserve(command: BuddyCommand) {
    if (admitted()) throw new Error('buddy_outcome_uncertain');
    makeRoom();
    const attempt: Attempt = {
      command: structuredClone(command),
      receipt: null,
      uncertain: true,
    };
    attempts.set(command.command_id, attempt);
    currentAttempt = attempt;
    emit({ pending: true });
    return attempt;
  }
  async function dispatch(attempt: Attempt) {
    // This function is called exactly once for each reserved intent. Lost
    // acknowledgements retain the original command and use receipt() only.
    try {
      const receipt = await owned(() =>
        transport.execute(structuredClone(attempt.command)),
      );
      accept(attempt, receipt);
      return receipt;
    } catch (error) {
      if (!state.revoked)
        emit({
          pending: true,
          error:
            'Row-Bot couldn’t tell whether your last change to Buddy went through. Check again to see where it stands.',
        });
      throw error;
    }
  }
  async function exclusive<T>(action: () => Promise<T>): Promise<T> {
    authority();
    if (operation) throw new Error('buddy_busy');
    viewVersion += 1;
    emit({ busy: true });
    const captured = epoch;
    const pending = Promise.resolve().then(action);
    operation = pending;
    try {
      return await pending;
    } finally {
      if (operation === pending) operation = null;
      if (captured === epoch) emit({ busy: false });
    }
  }
  async function load() {
    const snapshot = await owned(() => transport.snapshot());
    const [packs, pack] = await Promise.all([
      owned(() => transport.packs()),
      owned(() => transport.pack(snapshot.preferences.pack_id)),
    ]);
    authority();
    if (pack.id !== snapshot.preferences.pack_id)
      throw new Error('buddy_pack_changed');
    emit({ snapshot, packs, selectedPack: pack, error: '' });
    return snapshot;
  }
  function schedule() {
    if (timer && observers > 0 && timerDelay === delay) return;
    if (timer) clearInterval(timer);
    timer = null;
    if (observers === 0) return;
    timerDelay = delay;
    timer = setInterval(poll, delay);
  }
  function poll() {
    if (
      state.revoked ||
      !state.snapshot ||
      state.busy ||
      observation ||
      document.hidden
    ) {
      if (!observation) schedule();
      return;
    }
    const version = viewVersion;
    const abort = new AbortController();
    observation = abort;
    // A running Hatch is followed too: its progress, then the new look once
    // it ends, without asking for a refresh (F8).
    const hatching =
      state.result && running(state.result)
        ? attempts.get(state.result.command_id)
        : undefined;
    if (hatching) {
      delay = POLL_FAST_MS;
      void owned(() => transport.receipt(hatching.command.command_id))
        .then(async (receipt) => {
          if (abort.signal.aborted || state.busy || version !== viewVersion)
            return;
          accept(hatching, receipt);
          if (receipt.hatch && !running(receipt.hatch)) await load();
        })
        .catch(() => {
          if (!abort.signal.aborted && !state.revoked)
            emit({
              statusError:
                'Buddy status could not be refreshed. Reload the saved view.',
            });
        })
        .finally(() => {
          if (observation === abort) observation = null;
          schedule();
        });
      return;
    }
    void owned(() => transport.snapshot(abort.signal))
      .then(async (snapshot) => {
        if (abort.signal.aborted) return;
        let pack = state.selectedPack;
        if (pack?.id !== snapshot.preferences.pack_id)
          pack = await owned(() =>
            transport.pack(snapshot.preferences.pack_id),
          );
        if (abort.signal.aborted || state.busy || version !== viewVersion)
          return;
        if (pack?.id !== snapshot.preferences.pack_id)
          throw new Error('buddy_pack_changed');
        if (JSON.stringify(snapshot) !== JSON.stringify(state.snapshot)) {
          delay = POLL_FAST_MS;
          emit({ snapshot, selectedPack: pack, statusError: '' });
        } else {
          delay = held ? POLL_FAST_MS : Math.min(delay * 2, POLL_IDLE_MS);
          if (state.statusError) emit({ statusError: '' });
        }
      })
      .catch(() => {
        if (!abort.signal.aborted && !state.revoked)
          emit({
            statusError:
              'Buddy status could not be refreshed. Reload the saved view.',
          });
      })
      .finally(() => {
        if (observation === abort) observation = null;
        schedule();
      });
  }
  function onVisible() {
    if (!document.hidden) session.nudge();
  }
  const session = {
    preferencesEditor,
    hatchEditor,
    observe() {
      authority();
      observers += 1;
      if (observers === 1) {
        delay = POLL_FAST_MS;
        schedule();
        document.addEventListener('visibilitychange', onVisible);
        transport.observed?.();
      }
      let released = false;
      return () => {
        if (released) return;
        released = true;
        observers -= 1;
        if (observers === 0) {
          if (timer) clearInterval(timer);
          timer = null;
          observation?.abort();
          document.removeEventListener('visibilitychange', onVisible);
          transport.observed?.();
        }
      };
    },
    /** Whether a Buddy that shows this session is on the page. */
    isObserved: () => observers > 0,
    /** The open chat's turn runs (or has ended): hold the fast pace meanwhile. */
    hold(running: boolean) {
      if (held === running) return;
      held = running;
      if (running) session.nudge();
    },
    /** Row-Bot answers again: a first read that was lost goes once more. */
    again() {
      if (!state.snapshot && state.error && !state.busy && !state.revoked)
        void session.load().catch(() => undefined);
    },
    /** The chat moved on: read the saved view soon, not after an idle wait. */
    nudge() {
      if (observers === 0 || delay === POLL_FAST_MS) return;
      delay = POLL_FAST_MS;
      if (!observation) schedule();
    },
    // Reading the saved view holds nothing the person would lose: a reload
    // meanwhile never asks to leave.
    hasRetained: () =>
      state.pending ||
      (state.busy && !reading) ||
      !!reviewed ||
      preferencesEditor.get('dirty', false) ||
      preferencesEditor.get('busy', false) ||
      !!hatchEditor.get('prompt', '') ||
      !!hatchEditor.get('review', null) ||
      hatchEditor.get('busy', false),

    getSnapshot: () => state,
    subscribe(notify: () => void) {
      listeners.add(notify);
      return () => {
        listeners.delete(notify);
      };
    },
    async load() {
      try {
        return await exclusive(async () => {
          reading = true;
          try {
            return await load();
          } finally {
            reading = false;
          }
        });
      } catch (error) {
        if (!state.revoked)
          emit({
            error: 'Buddy settings could not be read. Retry the saved view.',
          });
        throw error;
      }
    },
    loadPacks: (cursor: string) => owned(() => transport.packs(cursor)),
    async save(changes: Partial<BuddyPreferences>, revision: string) {
      return exclusive(async () => {
        const attempt = reserve({
          command_id: newId(),
          type: 'buddy.update',
          payload: { changes, config_revision: revision },
        });
        const receipt = await dispatch(attempt);
        if (receipt.status !== 'completed')
          throw new Error('buddy_outcome_uncertain');
        return load();
      });
    },
    async review(request: HatchRequest) {
      return exclusive(async () => {
        if (admitted()) throw new Error('buddy_outcome_uncertain');
        reviewed = null;
        const captured = structuredClone(request);
        const review = await owned(() => transport.review(captured));
        if (
          review.action !== captured.action ||
          review.config_revision !== captured.config_revision ||
          !review.review_id
        )
          throw new Error('buddy_review_changed');
        reviewed = {
          request: captured,
          review,
          command: {
            command_id: newId(),
            type: captured.action === 'remove' ? 'buddy.remove' : 'buddy.hatch',
            payload: {
              request: captured,
              review_id: review.review_id,
              ...(review.nonce ? { nonce: review.nonce } : {}),
            },
          },
        };
        return review;
      });
    },
    dismissReview() {
      authority();
      if (operation || admitted()) throw new Error('buddy_busy');
      reviewed = null;
    },
    async confirm(reviewId: string): Promise<HatchResult | HatchRemoval> {
      return exclusive(async () => {
        if (!reviewed || reviewed.review.review_id !== reviewId)
          throw new Error('buddy_review_changed');
        const existing = attempts.get(reviewed.command.command_id);
        const attempt = existing ?? reserve(reviewed.command);
        const receipt = existing
          ? await owned(() => transport.receipt(attempt.command.command_id))
          : await dispatch(attempt);
        accept(attempt, receipt);
        if (receipt.hatch) return receipt.hatch;
        if (receipt.removal) {
          emit({ result: null });
          await load();
          return receipt.removal;
        }
        throw new Error('buddy_outcome_uncertain');
      });
    },
    async refresh(commandId: string) {
      return exclusive(async () => {
        const attempt = attempts.get(commandId);
        if (!attempt) throw new Error('buddy_command_unavailable');
        const receipt = await owned(() => transport.receipt(commandId));
        accept(attempt, receipt);
        if (!receipt.hatch) throw new Error('buddy_outcome_uncertain');
        if (!running(receipt.hatch)) await load();
        return receipt.hatch;
      });
    },
    async recover() {
      return exclusive(async () => {
        const attempt = currentAttempt;
        if (!attempt) return;
        const receipt = await owned(() =>
          transport.receipt(attempt.command.command_id),
        );
        accept(attempt, receipt);
        // An uncertain Stop has its own identity even after generation ends.
        // Reconcile it read-only before allowing the retained session to clear.
        for (const pending of [...attempts.values()]) {
          if (pending.command.type === 'buddy.cancel' && pending.uncertain) {
            accept(
              pending,
              await owned(() => transport.receipt(pending.command.command_id)),
            );
          }
        }
        if (
          receipt.status === 'completed' ||
          (receipt.hatch && !running(receipt.hatch))
        )
          await load();
      });
    },
    async cancel(jobId: string) {
      authority();
      if (cancellation) {
        if (cancellationJob !== jobId) throw new Error('hatch_job_unavailable');
        return cancellation;
      }
      // Stop is independent of slow passive reads and preference operations.
      // Reserve synchronously below; concurrent Stop calls share this promise.
      const pending = Promise.resolve().then(async () => {
        authority();
        const prior = currentAttempt;
        const result = prior?.receipt?.hatch;
        if (!prior || !result || result.job_id !== jobId || !running(result))
          throw new Error('hatch_job_unavailable');
        const previous = [...attempts.values()].find(
          (item) =>
            item.command.type === 'buddy.cancel' &&
            item.command.payload.job_id === jobId,
        );
        if (previous) {
          const receipt =
            previous.receipt?.status === 'completed'
              ? previous.receipt
              : await owned(() =>
                  transport.receipt(previous.command.command_id),
                );
          accept(previous, receipt);
          emit({ pending: admitted() });
          return;
        }
        // Preserve the generation as the recovery target. Stop has its own
        // durable identity and may never be substituted for another worker.
        const command: BuddyCommand = {
          command_id: newId(),
          type: 'buddy.cancel',
          payload: { source_command_id: result.command_id, job_id: jobId },
        };
        makeRoom();
        const attempt: Attempt = { command, receipt: null, uncertain: true };
        attempts.set(command.command_id, attempt);
        await dispatch(attempt);
        emit({ pending: admitted() });
      });
      cancellation = pending;
      cancellationJob = jobId;
      try {
        await pending;
      } finally {
        if (cancellation === pending) {
          cancellation = null;
          cancellationJob = null;
        }
      }
    },
    /** What was typed stays; a change that waited for its answer is let go of, never sent again by itself. */
    signedOut() {
      const unsure = state.pending;
      epoch += 1;
      operation = null;
      observation?.abort();
      observation = null;
      reviewed = null;
      currentAttempt = null;
      cancellation = null;
      cancellationJob = null;
      attempts.clear();
      hatchEditor.set('review', null);
      hatchEditor.set('busy', false);
      preferencesEditor.set('busy', false);
      emit({
        result: null,
        pending: false,
        busy: false,
        error: unsure ? MAY_BE_SAVED : '',
        statusError: '',
      });
    },
    purge() {
      epoch += 1;
      if (timer) clearInterval(timer);
      timer = null;
      observation?.abort();
      preferencesEditor.dispose();
      hatchEditor.dispose();
      reviewed = null;
      currentAttempt = null;
      cancellation = null;
      cancellationJob = null;
      attempts.clear();
      emit({
        snapshot: null,
        packs: null,
        selectedPack: null,
        result: null,
        pending: false,
        busy: false,
        revoked: true,
        error: '',
        statusError: '',
      });
    },
  };
  return session;
}
export type BuddyPanelSession = ReturnType<typeof createBuddyPanelSession>;
export type BuddyPanelProps = Pick<
  BuddyControlsProps,
  | 'scopeKey'
  | 'renderAvatar'
  | 'renderPortrait'
  | 'renderPackPreview'
  | 'previewUrl'
  | 'companionVisible'
  | 'onUndock'
  | 'desktopPet'
> & {
  session: BuddyPanelSession;
  settingsOpen: boolean;
  initialPrompt?: string;
  /** Row-Bot is reconnecting (SB9): a failed refresh says that, not "Couldn't refresh". */
  reconnecting?: boolean;
  onSettings(): void;
};

const noBuddyGenerationStop = () => Promise.resolve();

function BuddyPanelState({
  state,
  busy = false,
  onRetry,
}: {
  state: 'loading' | 'error' | 'unavailable';
  busy?: boolean;
  onRetry?: () => void;
}) {
  const copy =
    state === 'loading'
      ? 'Buddy is loading…'
      : state === 'error'
        ? 'Buddy could not load its saved view.'
        : 'Buddy session ended.';
  return (
    <aside
      className="buddy-companion buddy-companion-state"
      aria-label="Buddy companion"
      aria-busy={state === 'loading' || busy}
      data-state={state}
    >
      <img className="buddy-state-glyph" src={glyph} alt="" />
      <p>{copy}</p>
      {onRetry && (
        <Button disabled={busy} onClick={onRetry}>
          Retry Buddy
        </Button>
      )}
    </aside>
  );
}

export default function BuddyPanel(props: BuddyPanelProps) {
  const [hatchOpen, setHatchOpen] = useState(false);
  const state = useSyncExternalStore(
    props.session.subscribe,
    props.session.getSnapshot,
  );
  useEffect(() => {
    if (
      !props.session.getSnapshot().snapshot &&
      !props.session.getSnapshot().revoked
    )
      void props.session.load().catch(() => {});
  }, [props.session]);
  if (state.revoked)
    return props.settingsOpen ? (
      <ErrorState title="Buddy session ended">
        Reopen Buddy after authentication is restored.
      </ErrorState>
    ) : props.companionVisible === false ? null : (
      <BuddyPanelState state="unavailable" />
    );
  const retry = () => void props.session.load().catch(() => {});
  const generating = !!state.result;
  const hatch = (
    <BuddyHatch
      editor={props.session.hatchEditor}
      scopeKey={props.scopeKey}
      configRevision={state.snapshot?.revision ?? null}
      initialPrompt={props.initialPrompt}
      selectedPack={state.selectedPack}
      personality={state.snapshot?.preferences.personality ?? 'warm_mystical'}
      styleNotes={state.snapshot?.preferences.personality_description ?? ''}
      result={state.result}
      review={props.session.review}
      confirm={props.session.confirm}
      dismissReview={props.session.dismissReview}
      refresh={props.session.refresh}
      cancel={props.session.cancel}
    />
  );
  return (
    <>
      {!state.snapshot && props.companionVisible !== false && (
        <BuddyPanelState
          state={state.error ? 'error' : 'loading'}
          busy={state.busy}
          onRetry={state.error ? retry : undefined}
        />
      )}
      <BuddyControls
        {...props}
        currentRunId={null}
        stop={noBuddyGenerationStop}
        editor={props.session.preferencesEditor}
        snapshot={state.snapshot}
        packs={state.packs}
        save={props.session.save}
        loadPacks={props.session.loadPacks}
        reload={props.session.load}
        onNewLook={
          props.settingsOpen
            ? () =>
                generating
                  ? document
                      .querySelector('[data-setting-anchor="buddy-new-look"]')
                      ?.scrollIntoView?.({ block: 'nearest' })
                  : setHatchOpen(true)
            : undefined
        }
        newLookStatus={
          state.result && ['queued', 'running'].includes(state.result.status)
            ? hatchProgress(state.result) || 'Painting…'
            : undefined
        }
        // The sidebar and rail have room for a few words only: the card says
        // it in place of Buddy's status, and the poll tries again (G3).
        // Reconnecting shows at once, with the app's banner, not only when
        // Buddy's own slower poll fails: until then it said Ready (R12).
        statusNotice={
          props.settingsOpen
            ? undefined
            : props.reconnecting
              ? 'Reconnecting…'
              : state.statusError
                ? "Couldn't refresh"
                : undefined
        }
      />
      {state.statusError && props.settingsOpen && (
        <p role="status">{state.statusError}</p>
      )}
      {props.settingsOpen &&
        (!state.snapshot || generating || state.pending || state.error) && (
          <section aria-label="Buddy appearance" aria-busy={state.busy}>
            {!state.snapshot && !state.error && <p>Loading Buddy settings…</p>}
            {!state.snapshot && state.error && (
              <Button disabled={state.busy} onClick={retry}>
                Retry Buddy settings
              </Button>
            )}
            {/* Once a generation has started, its progress and Stop stay on
                the page (B258). */}
            {generating && (
              <SettingsGroup title="New look" anchor="buddy-new-look">
                <div className="settings-divided settings-buddy-hatch">
                  {hatch}
                </div>
              </SettingsGroup>
            )}
            {state.pending && (
              <Button
                disabled={state.busy}
                onClick={() => void props.session.recover().catch(() => {})}
              >
                Check again
              </Button>
            )}
            {state.error && (
              <ErrorState title="Not sure that went through">
                {state.error}
              </ErrorState>
            )}
          </section>
        )}
      {/* The generation flow opens from the "New look…" tile (B258). */}
      {props.settingsOpen && !generating && (
        <ModalTask
          open={hatchOpen}
          onOpenChange={setHatchOpen}
          title="New look"
          description="Your image model paints the Buddy you describe, then eight small edits: six expressions and two mouth shapes for talking. That is nine image requests, which may cost provider credits. Row-Bot brings it to life on this device, and your current look stays until the new one is ready."
        >
          {hatch}
        </ModalTask>
      )}
    </>
  );
}
