import { useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { Check, Copy, ExternalLink } from 'lucide-react';
import { writeClipboardText } from '../../platform/clipboard';
import { RuntimeContext } from '../../runtime';
import type {
  ClientError,
  SubscriptionAccountsSnapshot,
  SubscriptionFlowSnapshot,
  SubscriptionActionReview,
} from '../../api/types';
import { Button, Field, Input, Select, Skeleton } from '../../ui/primitives';
import { clientError, rejectedBeforeRunning } from '../../api/errors';
import {
  ProviderSettingsSession,
  useProviderSettingsValue,
} from './provider-settings-sessions';
import { When } from '../../ui/When';
import { humanizeToken } from '../../ui/format';
import {
  CHATGPT_ROUTE_TITLES,
  CONTINUE_WITH_CHATGPT,
  HOST_ID_LINE,
} from './ChatGptRoutes';

type Action = 'start' | 'check' | 'submit' | 'disconnect' | 'restore';
type Intent = {
  provider_id: SubscriptionFlowSnapshot['provider_id'];
  provider_revision: string;
  operation: Action;
  value?: string;
  flow_id?: string;
  server_epoch?: string;
};
type Reviewed = { intent: Intent; review: SubscriptionActionReview };
type Pending = Reviewed & { commandId: string };
type Result = {
  command_id: string;
  status: 'completed';
  accounts: SubscriptionAccountsSnapshot;
  flow?: SubscriptionFlowSnapshot;
};
export class SubscriptionAccountsSession extends ProviderSettingsSession {
  constructor() {
    super('subscription_accounts');
  }
  hasRetained() {
    const flow = this.get<SubscriptionFlowSnapshot | null>('flow', null);
    return (
      !!this.get('code', '') ||
      !!this.get('reviewed', null) ||
      this.retained() ||
      (!!flow &&
        (!flow.quiescent ||
          !['connected', 'cancelled', 'expired'].includes(flow.state)))
    );
  }
}
export type SubscriptionAccountsProps = {
  collapsedAtRest?: boolean;
  compact?: boolean;
  /** The dialog around it already names the account: no second heading. */
  titled?: boolean;
  initialProvider?: SubscriptionFlowSnapshot['provider_id'];
  initialAction?: 'connect' | 'manage' | 'disconnect';
  /** The saved sign-in can't be used any more: it says so and offers Reconnect (B342). */
  signInExpired?: boolean;
  /** Whether the provider's card counts the sign-in as connected: a saved one that can't be read isn't (R1). */
  connectedHere?: boolean;
  /** Start the sign-in at once, when nothing else is in progress (U3's one click). */
  autoStart?: boolean;
  /** Runs inside the click that starts a sign-in, before anything is sent. */
  beforeStart?: () => void;
  /** A Start finished: the sign-in's page and code, or null when it didn't start. */
  onStarted?: (flow: SubscriptionFlowSnapshot | null) => void;
  /** One line that replaces the numbered steps while a code waits (U3). */
  guide?: ReactNode;
  /**
   * Inside a first run (U3): the button above already names the sign-in, so
   * no title, account line, start notice or Close; Cancel ends it.
   */
  quiet?: boolean;
  /**
   * This browser isn't on the computer Row-Bot runs on (H5). Grok's page
   * returns to that computer's own address, so here it ends on a page that
   * doesn't load, and its address is pasted instead.
   */
  remote?: boolean;
  onClose?: () => void;
  /** The close button's words: "Back" where it returns to a list of choices. */
  closeLabel?: string;
  session?: SubscriptionAccountsSession;
  load: (signal?: AbortSignal) => Promise<SubscriptionAccountsSnapshot>;
  review: (
    intent: Intent,
    signal?: AbortSignal,
  ) => Promise<SubscriptionActionReview>;
  apply: (
    intent: Intent,
    review: SubscriptionActionReview,
    commandId: string,
  ) => Promise<Result>;
  readFlow: (
    identity: SubscriptionFlowSnapshot,
    signal?: AbortSignal,
  ) => Promise<SubscriptionFlowSnapshot>;
  cancel: (
    identity: SubscriptionFlowSnapshot,
    commandId: string,
  ) => Promise<Result>;
  cancelStart: (commandId: string) => Promise<SubscriptionFlowSnapshot>;
  receipt: (
    providerId: string,
    commandId: string,
    signal?: AbortSignal,
  ) => Promise<{
    command_id: string;
    status: 'completed' | 'rejected' | 'uncertain';
    published: boolean;
    accounts: SubscriptionAccountsSnapshot;
  }>;
  onSaved: (snapshot: SubscriptionAccountsSnapshot) => void;
};
const labels: Record<string, string> = {
  codex: 'ChatGPT / Codex',
  chatgpt_siwc: CHATGPT_ROUTE_TITLES.chatgpt_siwc,
  xai_oauth: 'xAI Grok',
};
/** A sign-in state in words (never the raw state token). */
export function signInStateLabel(state: SubscriptionFlowSnapshot['state']) {
  return (
    {
      starting: 'Starting sign-in…',
      waiting: 'Waiting for you to sign in',
      checking: 'Checking your sign-in…',
      exchanging: 'Finishing sign-in…',
      publishing: 'Finishing sign-in…',
      connected: 'Signed in',
      cancelled: 'Sign-in cancelled',
      expired: 'The sign-in expired. Start again.',
      uncertain: "Row-Bot couldn't confirm the sign-in. Check again.",
      draining: 'Finishing…',
    }[state] ?? 'Signing in…'
  );
}
/**
 * A refusal that settled the action: the server said no before anything ran,
 * so nothing is left to check (B413). A Start saves nothing, and a keychain
 * that refuses the sign-in ends it (B370); any other action keeps its original
 * request to check, as an exchange may have happened.
 */
function settledRefusal(operation: Action, error: ClientError) {
  return (
    rejectedBeforeRunning(error) &&
    (operation === 'start' ||
      error.code === 'subscription_storage_unavailable' ||
      // A pasted Grok address the server refused unread (H5): paste again.
      error.code === 'subscription_callback_invalid' ||
      error.code === 'subscription_denied')
  );
}
/** Every sign-in here is checked while it waits. */
const POLLED = new Set(['codex', 'chatgpt_siwc', 'xai_oauth']);
const POLL_MS = 5000;
function safeLogin(value: string | null) {
  try {
    const url = new URL(value ?? '');
    return url.protocol === 'https:' && !url.username && !url.password
      ? url.href
      : null;
  } catch {
    return null;
  }
}
export default function SubscriptionAccounts(props: SubscriptionAccountsProps) {
  const local = useRef<SubscriptionAccountsSession | null>(null);
  if (!local.current) local.current = new SubscriptionAccountsSession();
  const session = props.session ?? local.current;
  const [snapshot, setSnapshot] =
    useProviderSettingsValue<SubscriptionAccountsSnapshot | null>(
      session,
      'snapshot',
      null,
    );
  // Accounts re-read after a stale start, used by its one retry.
  const latest = useRef<SubscriptionAccountsSnapshot | null>(null);
  const [provider, setProvider] = useProviderSettingsValue<
    SubscriptionFlowSnapshot['provider_id']
  >(session, 'provider', 'codex');
  const [flow, setFlow] =
    useProviderSettingsValue<SubscriptionFlowSnapshot | null>(
      session,
      'flow',
      null,
    );
  const [code, setCode] = useProviderSettingsValue(session, 'code', '');
  const [reviewed, setReviewed] = useProviderSettingsValue<Reviewed | null>(
    session,
    'reviewed',
    null,
  );
  const [pending, setPending] = useProviderSettingsValue<Pending | null>(
    session,
    'pending',
    null,
  );
  const [busy, setBusy] = useProviderSettingsValue(session, 'busy', '');
  const [cancelling, setCancelling] = useProviderSettingsValue(
    session,
    'cancelling',
    false,
  );
  const [error, setError] = useProviderSettingsValue(session, 'error', '');
  const [notice, setNotice] = useProviderSettingsValue(session, 'notice', '');
  const epoch = useRef(0);
  // The sign-in page opens from the window that pressed Connect, in its own
  // browser (V3); the "Open sign-in page" link stays for a blocked one.
  const openPage = useContext(RuntimeContext)?.platform.openExternal;
  const locked = !!busy || !!pending || cancelling || !session.active;
  const account = snapshot?.accounts.find(
    (item) => item.provider_id === provider,
  );
  // Saved, but its card says it isn't connected: the sign-in can't be read here (R1). A sign-in that
  // connected in this dialog is newer than the card's word (S11).
  const savedButUnread =
    props.connectedHere === false &&
    provider === props.initialProvider &&
    flow?.state !== 'connected';
  // "Sign-in expired" is what the card said when the dialog opened: a sign-in that connected here is newer.
  const expired = !!props.signInExpired && flow?.state !== 'connected';
  const active =
    !!flow &&
    (!flow.quiescent ||
      !['connected', 'cancelled', 'expired'].includes(flow.state));
  const retained = session.hasRetained();
  // Grok's return page listens on this computer and finishes by itself, so pasting is only a fallback here;
  // from another device it is the way in (H5).
  const [pasting, setPasting] = useState(false);
  const pasteShown = !!props.remote || pasting;
  // Signed in here: the dialog closes, and the card behind it says Connected.
  const closeOnConnected =
    props.compact && !props.quiet ? props.onClose : undefined;
  const was = useRef(flow?.state);
  useEffect(() => {
    const before = was.current;
    was.current = flow?.state;
    if (before && before !== 'connected' && flow?.state === 'connected')
      closeOnConnected?.();
  }, [flow?.state, closeOnConnected]);
  // Waiting device-code (ChatGPT / Codex) and loopback (xAI) sign-ins are
  // checked every few seconds, so nobody has to press Check (U7). A failed
  // check stops the loop and leaves "Check now". ChatGPT's code is checked on
  // the server, page open or not (B342), so its loop only reads how it went.
  const polling = !!props.compact && active && POLLED.has(provider) && !error;
  // ChatGPT's Check reads the sign-in too: a Check command carries the
  // revision the page loaded, which the server's own finish has moved (B357).
  const checkNow = () =>
    provider === 'codex' ? inspect() : performDirect('check');
  const check = useRef<() => void>(() => undefined);
  check.current = () => {
    if (!locked) void checkNow();
  };
  useEffect(() => {
    if (!polling) return;
    const timer = window.setInterval(() => check.current(), POLL_MS);
    return () => window.clearInterval(timer);
  }, [polling]);
  async function load() {
    if (
      !session.active ||
      session.get('busy', '') ||
      session.get('pending', null) ||
      session.get('code', '')
    )
      return;
    const abort = session.read();
    setBusy('load');
    setError('');
    try {
      const value = await props.load(abort.signal);
      if (!abort.signal.aborted && session.active) {
        setSnapshot(value);
        setReviewed(null);
      }
    } catch (cause) {
      if (!abort.signal.aborted) setError(clientError(cause).message);
    } finally {
      session.finishRead(abort);
      setBusy('');
    }
  }
  useEffect(() => {
    epoch.current += 1;
    if (!session.get('snapshot', null) && !session.get('busy', '')) void load();
    return () => {
      epoch.current += 1;
      if (!props.session) session.dispose();
    };
    // Callback changes must not replace a retained private intent.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session]);
  useEffect(() => {
    if (
      props.initialProvider &&
      !session.hasRetained() &&
      provider !== props.initialProvider
    ) {
      setFlow(null);
      setCode('');
      setProvider(props.initialProvider);
    }
  }, [
    props.initialProvider,
    provider,
    retained,
    setCode,
    setFlow,
    setProvider,
    session,
  ]);
  async function performDirect(operation: Action, retried = false) {
    if (locked || !snapshot) return;
    const intent: Intent = {
      provider_id: provider,
      provider_revision:
        (retried && latest.current?.revision) || snapshot.revision,
      operation,
      ...(operation === 'submit' ? { value: code } : {}),
      ...(['check', 'submit'].includes(operation) && flow
        ? { flow_id: flow.flow_id, server_epoch: flow.server_epoch }
        : {}),
    };
    if (
      intent.value !== undefined &&
      (!intent.value.trim() ||
        new TextEncoder().encode(intent.value).length > 16384)
    ) {
      setError('Enter a code or token of at most 16 KiB.');
      return;
    }
    const generation = epoch.current;
    setBusy('review');
    setError('');
    setNotice('');
    let review: SubscriptionActionReview;
    try {
      review = await props.review(structuredClone(intent));
      if (
        review.provider_id !== intent.provider_id ||
        review.provider_revision !== intent.provider_revision ||
        review.operation !== intent.operation ||
        (review.flow_id ?? undefined) !== intent.flow_id ||
        (review.server_epoch ?? undefined) !== intent.server_epoch
      )
        throw { code: 'revision_conflict' };
    } catch (cause) {
      // Something else saved the accounts meanwhile (a model list, an expired
      // sign-in): read them again and start once more, instead of asking.
      if (
        operation === 'start' &&
        !retried &&
        clientError(cause).code === 'revision_conflict'
      ) {
        try {
          latest.current = await props.load();
          if (latest.current) {
            setSnapshot(latest.current);
            setBusy('');
            return performDirect(operation, true);
          }
        } catch {
          /* The conflict below is shown instead. */
        }
      }
      setBusy('');
      if (forgotten(cause)) return;
      setError(clientError(cause).message);
      if (operation === 'start') props.onStarted?.(null);
      return;
    }
    if (!session.active) return;
    const original: Pending = {
      intent,
      review,
      commandId: crypto.randomUUID(),
    };
    setPending(original);
    setBusy('apply');
    try {
      const result = await session.perform([original], () =>
        props.apply(
          structuredClone(intent),
          structuredClone(review),
          original.commandId,
        ),
      );
      if (!session.active) return;
      if (result.command_id !== original.commandId)
        throw { code: 'operation_uncertain' };
      setSnapshot(result.accounts);
      if (result.flow) setFlow(result.flow);
      setCode('');
      setPending(null);
      session.resolved();
      if (operation === 'start' && props.onStarted)
        props.onStarted(result.flow ?? null);
      else if (operation === 'start') {
        const page = safeLogin(result.flow?.authorization_url ?? null);
        if (page) void openPage?.(page);
      }
      // A check that is still waiting says nothing (the status line does).
      setNotice(
        operation === 'check'
          ? result.flow?.state === 'connected'
            ? `Signed in to ${labels[provider]}.`
            : ''
          : operation === 'start' && result.flow
            ? '' // the sign-in's own status line says where it is (U7)
            : `${labels[provider]} ${operation === 'start' ? 'sign-in started' : operation === 'disconnect' ? 'disconnected' : operation === 'submit' ? 'signed in' : 'updated'}.`,
      );
      if (generation === epoch.current) props.onSaved(result.accounts);
    } catch (cause) {
      if (forgotten(cause)) return;
      const refused = clientError(cause);
      setError(refused.message);
      if (operation === 'start') props.onStarted?.(null);
      if (settledRefusal(operation, refused)) {
        // The server said no and nothing was saved (a locked keychain, say):
        // only the reason shows, and Connect tries again (B413).
        setPending(null);
        session.resolved();
      } else
        setNotice(
          "Row-Bot couldn't confirm that. Check again before another action.",
        );
    } finally {
      setBusy('');
    }
  }
  const autoStarted = useRef(false);
  useEffect(() => {
    if (
      !props.autoStart ||
      autoStarted.current ||
      !props.compact ||
      !snapshot ||
      locked ||
      retained ||
      provider !== props.initialProvider ||
      account?.saved_state === 'saved'
    )
      return;
    autoStarted.current = true;
    void performDirect('start');
    // performDirect reads the current session; the guard runs it once.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [props.autoStart, snapshot, locked, retained, provider]);
  /**
   * The server no longer has this sign-in (Row-Bot restarted, or it ended):
   * it's cleared so Connect starts a new one (V3). False for any other refusal.
   */
  function forgotten(cause: unknown) {
    if (clientError(cause).code !== 'subscription_flow_unavailable')
      return false;
    setFlow(null);
    setPending(null);
    setCode('');
    session.resolved();
    setError('');
    setNotice('That sign-in has ended. Connect to start a new one.');
    return true;
  }
  async function readReceipt() {
    if (busy || !pending || !session.active) return;
    const abort = session.read();
    setBusy('receipt');
    setError('');
    try {
      const result = await props.receipt(
        pending.intent.provider_id,
        pending.commandId,
        abort.signal,
      );
      if (!session.active || abort.signal.aborted) return;
      if (result.command_id !== pending.commandId)
        throw { code: 'operation_uncertain' };
      setSnapshot(result.accounts);
      if (result.status === 'uncertain')
        setNotice('Still unconfirmed. Nothing was sent twice.');
      else {
        setPending(null);
        setCode('');
        session.resolved();
        setNotice(
          result.status === 'completed'
            ? 'The original action is confirmed.'
            : 'The original action was rejected. Review the current state before trying again.',
        );
      }
    } catch (cause) {
      if (!abort.signal.aborted) setError(clientError(cause).message);
    } finally {
      session.finishRead(abort);
      setBusy('');
    }
  }
  async function recover() {
    const original = session.get<Pending | null>('pending', null);
    if (!original || !session.active || session.get('busy', '')) return;
    const generation = epoch.current;
    setBusy('recovery');
    setError('');
    try {
      // Explicit same-command recovery is checked by the server against its
      // publication proof or retained tokens. Unknown exchanges are rejected.
      const result = await props.apply(
        structuredClone(original.intent),
        structuredClone(original.review),
        original.commandId,
      );
      if (!session.active) return;
      if (result.command_id !== original.commandId)
        throw { code: 'operation_uncertain' };
      setSnapshot(result.accounts);
      if (result.flow) setFlow(result.flow);
      setPending(null);
      setCode('');
      session.resolved();
      setNotice(
        'The original action is recovered. No authorization exchange was repeated.',
      );
      if (generation === epoch.current) props.onSaved(result.accounts);
    } catch (cause) {
      setError(clientError(cause).message);
      setNotice(
        'Recovery remains unconfirmed. The original request is retained.',
      );
    } finally {
      setBusy('');
    }
  }
  async function inspect() {
    if (!flow || busy || !session.active) return;
    const generation = epoch.current;
    const abort = session.read();
    setBusy('inspect');
    try {
      const current = await props.readFlow(structuredClone(flow), abort.signal);
      if (session.active && !abort.signal.aborted) {
        if (
          current.flow_id !== flow.flow_id ||
          current.server_epoch !== flow.server_epoch
        )
          throw { code: 'operation_uncertain' };
        setFlow(current);
        setError('');
        if (current.state === 'connected' && flow.state !== 'connected') {
          const accounts = await props.load(abort.signal);
          setSnapshot(accounts);
          setNotice(`Signed in to ${labels[provider]}.`);
          if (generation === epoch.current) props.onSaved(accounts);
        }
      }
    } catch (cause) {
      if (!abort.signal.aborted && !forgotten(cause))
        setError(clientError(cause).message);
    } finally {
      session.finishRead(abort);
      setBusy('');
    }
  }
  async function cancel() {
    const current = session.get<SubscriptionFlowSnapshot | null>('flow', null);
    const original = session.get<Pending | null>('pending', null);
    if (
      (!current && original?.intent.operation !== 'start') ||
      !session.active ||
      session.get('cancelling', false)
    )
      return;
    setCancelling(true);
    setReviewed(null);
    setError('');
    try {
      if (!current && original) {
        const stopped = await props.cancelStart(original.commandId);
        if (session.active) {
          if (stopped.provider_id !== original.intent.provider_id)
            throw { code: 'operation_uncertain' };
          setFlow(stopped);
          setNotice(
            stopped.state === 'connected'
              ? 'Sign-in completed before cancellation.'
              : stopped.quiescent
                ? 'Sign-in is cancelled.'
                : 'Cancellation requested. Waiting for the provider operation to finish.',
          );
        }
        return;
      }
      if (!current) return;
      const result = await props.cancel(
        structuredClone(current),
        crypto.randomUUID(),
      );
      if (session.active) {
        if (result.flow?.flow_id !== current.flow_id)
          throw { code: 'operation_uncertain' };
        setFlow(result.flow);
        setSnapshot(result.accounts);
        setCode('');
        setNotice(
          result.flow.state === 'connected'
            ? 'Sign-in completed before cancellation.'
            : result.flow.quiescent
              ? 'Sign-in is cancelled.'
              : 'Cancellation requested. Waiting for the provider operation to finish.',
        );
      }
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setCancelling(false);
    }
  }
  const login = safeLogin(flow?.authorization_url ?? null);
  // The sign-in's own line, while it runs or when it ended without connecting.
  const flowShown =
    !!flow && (active || ['expired', 'uncertain'].includes(flow.state));
  const needsAttention =
    !!flow || !!code || !!reviewed || !!pending || !!error || !!notice;
  // OpenAI's official sign-in (C1): its own button words and host-ID line.
  const official = provider === 'chatgpt_siwc';
  const startOffered =
    !active &&
    flow?.state !== 'connected' &&
    (props.initialAction === 'connect' || expired);
  if (
    props.compact &&
    props.initialProvider &&
    provider !== props.initialProvider &&
    retained
  )
    return (
      <section
        className="stack settings-provider-account-dialog"
        aria-label="Current subscription sign-in"
      >
        <h2>{labels[provider]} sign-in in progress</h2>
        <p>
          Finish or cancel this sign-in before opening{' '}
          {labels[props.initialProvider]}.
        </p>
        {flow && <p>{signInStateLabel(flow.state)}</p>}
        {pending && (
          <Button disabled={!!busy} onClick={() => void readReceipt()}>
            Check again
          </Button>
        )}
        {active && (
          <div className="actions">
            <Button
              disabled={locked}
              onClick={() =>
                void (POLLED.has(provider) ? checkNow() : inspect())
              }
            >
              Check now
            </Button>
            <Button disabled={cancelling} onClick={() => void cancel()}>
              Cancel sign-in
            </Button>
          </div>
        )}
        <Button onClick={props.onClose}>{props.closeLabel ?? 'Close'}</Button>
      </section>
    );
  if (props.compact)
    return (
      <section
        className="stack settings-provider-account-dialog"
        aria-label={`${labels[provider]} account`}
        aria-busy={!!busy}
      >
        {!props.quiet && !props.titled && <h2>{labels[provider]}</h2>}
        {busy === 'load' && <Skeleton label="Loading account" />}
        {error && <p role="alert">{error}</p>}
        {notice && !props.quiet && <p role="status">{notice}</p>}
        {account && !props.quiet && !flowShown && (
          <p>
            {account.saved_state === 'saved' && expired
              ? 'Sign-in expired'
              : account.saved_state === 'saved' && savedButUnread
                ? 'Not signed in'
                : account.saved_state === 'saved'
                  ? 'Signed in'
                  : account.saved_state === 'metadata_only'
                    ? 'CLI login referenced'
                    : 'Not signed in'}
            {/* No "Expires": the access token renews itself, so its hour asks nothing of the person. */}
          </p>
        )}
        {/* A finished sign-in is said once, by the notice above. */}
        {flowShown && flow && (
          <div className="stack subscription-flow">
            <p className="subscription-flow-state" role="status">
              {props.quiet && flow.state === 'expired' && provider === 'codex'
                ? 'This code expired.'
                : signInStateLabel(flow.state)}
              {active &&
                POLLED.has(provider) &&
                !error &&
                !props.guide &&
                // A loopback page can't come back to a browser elsewhere: it's pasted.
                !(props.remote && provider !== 'codex') && (
                  <span className="subscription-flow-auto">
                    {' '}
                    · Row-Bot notices when you're done
                  </span>
                )}
            </p>
            {active &&
              flow.device_code &&
              (props.guide ? (
                <p className="subscription-flow-guide">{props.guide}</p>
              ) : (
                <ol className="subscription-flow-steps">
                  <li>Open the sign-in page and sign in.</li>
                  <li>Enter this code when it asks.</li>
                </ol>
              ))}
            {active && !flow.device_code && provider !== 'codex' && (
              <p className="settings-help">
                {props.remote && provider === 'chatgpt_siwc'
                  ? "Sign in on the page that opens. If the browser ends on a page that doesn't load, copy its address and paste it here."
                  : props.remote
                    ? 'Sign in on the page that opens. It then sends you to a page that doesn’t load: copy that page’s address from the address bar and paste it below.'
                    : pasting
                      ? 'If the sign-in page ended on an error page, copy its address into the field below.'
                      : 'Sign in on the page that opens.'}
              </p>
            )}
            {/* The person's own server: OpenAI's page returns to that computer, so signing in there is simpler. */}
            {active && official && props.remote && (
              <p className="settings-help">
                Signing in on the computer Row-Bot runs on is easier.
              </p>
            )}
            {active && login && (
              <a
                className="button primary subscription-flow-open"
                href={login}
                target="_blank"
                rel="noopener noreferrer"
              >
                Open sign-in page
              </a>
            )}
            {active && flow.device_code && (
              <DeviceCode code={flow.device_code} expiresAt={flow.expires_at} />
            )}
            {active && flow.device_code && provider === 'codex' && (
              <p className="settings-help subscription-flow-device-login">
                If ChatGPT won’t take the code, enable device code login in your
                ChatGPT security settings, then try again.{' '}
                <a
                  href={CHATGPT_DEVICE_LOGIN_HELP}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  OpenAI’s steps <ExternalLink size={12} aria-hidden />
                </a>
              </p>
            )}
            {active && provider !== 'codex' && !pasteShown && (
              <Button
                className="settings-link subscription-flow-paste"
                onClick={() => setPasting(true)}
              >
                {provider === 'chatgpt_siwc'
                  ? 'Didn’t work? Paste the address'
                  : 'Didn’t work? Paste the code'}
              </Button>
            )}
            {active && (
              <div className="actions">
                {/* While Row-Bot checks by itself there is nothing to press;
                    a failed check stops that and brings Check now back (U4). */}
                {!polling && (
                  <Button disabled={locked} onClick={() => void checkNow()}>
                    Check now
                  </Button>
                )}
                <Button
                  variant="ghost"
                  disabled={cancelling}
                  onClick={() => void cancel()}
                >
                  Cancel sign-in
                </Button>
              </div>
            )}
          </div>
        )}
        {active && provider !== 'codex' && pasteShown && (
          <Field
            label={
              props.remote
                ? 'Address of the page that didn’t load'
                : 'Authorization code or callback URL'
            }
          >
            <Input
              type="password"
              value={code}
              disabled={locked}
              onChange={(event) => setCode(event.target.value)}
            />
          </Field>
        )}
        {/* OpenAI's programme sends it a random ID for this install: said before and while signing in. */}
        {official && (startOffered || active) && (
          <p className="settings-help subscription-host-id">{HOST_ID_LINE}</p>
        )}
        <div className="actions">
          {/* Signed in here: nothing is left to press but Close. */}
          {startOffered && (
            <Button
              variant={
                official || flow?.state === 'expired' ? 'primary' : undefined
              }
              className={official ? 'chatgpt-continue' : undefined}
              disabled={locked}
              onClick={() => {
                props.beforeStart?.();
                void performDirect('start');
              }}
            >
              {official
                ? CONTINUE_WITH_CHATGPT
                : flow?.state === 'expired' && provider === 'codex'
                  ? 'Get a new code'
                  : account?.saved_state === 'saved'
                    ? 'Sign in again'
                    : 'Connect'}
            </Button>
          )}
          {active && provider !== 'codex' && pasteShown && (
            <Button
              disabled={locked || !code}
              onClick={() => void performDirect('submit')}
            >
              Connect with code
            </Button>
          )}
          {!active &&
            props.initialAction === 'disconnect' &&
            account?.saved_state !== 'disconnected' && (
              <Button
                disabled={locked}
                onClick={() => void performDirect('disconnect')}
              >
                Disconnect
              </Button>
            )}
          {!active &&
            props.initialAction === 'manage' &&
            account?.has_recovery && (
              <Button
                disabled={locked}
                onClick={() => void performDirect('restore')}
              >
                Restore previous login
              </Button>
            )}
          {pending && (
            <Button disabled={!!busy} onClick={() => void readReceipt()}>
              Check again
            </Button>
          )}
          {/* One way out: Cancel sign-in while it waits, Close otherwise. */}
          {!props.quiet && !active && (
            <Button disabled={!!busy || !!pending} onClick={props.onClose}>
              {props.closeLabel ?? 'Close'}
            </Button>
          )}
        </div>
      </section>
    );
  return (
    <details
      className="settings-provider-secondary"
      open={props.collapsedAtRest && !needsAttention ? undefined : true}
    >
      <summary>
        <span>
          <strong>Subscription accounts</strong>
          <small>Sign-in, disconnect, and recovery</small>
        </span>
      </summary>
      <section
        className="stack settings-provider-secondary-content"
        aria-label="Subscription accounts"
      >
        <p>
          Connect an existing subscription account. Saved account status does
          not test provider readiness.
        </p>
        {busy === 'load' && <Skeleton label="Loading subscription accounts" />}
        {error && <p role="alert">{error}</p>}
        {notice && <p role="status">{notice}</p>}
        <Field label="Subscription provider">
          <Select
            aria-label="Subscription provider"
            value={provider}
            disabled={locked || active || !!code}
            onChange={(event) => {
              setProvider(
                event.target.value as SubscriptionFlowSnapshot['provider_id'],
              );
              setReviewed(null);
              setFlow(null);
            }}
          >
            {Object.entries(labels).map(([id, label]) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </Select>
        </Field>
        {account && (
          <p>
            Saved status: {account.saved_state.replaceAll('_', ' ')} ·
            Credential storage: {account.credential_storage} · Readiness:
            unknown
          </p>
        )}
        {flow && (
          <div className="stack" role="group" aria-label="Current sign-in">
            <p>
              Sign-in: {humanizeToken(flow.state).toLowerCase()}.{' '}
              {flow.quiescent
                ? 'No sign-in operation is running.'
                : 'A sign-in operation is still running.'}
            </p>
            {login && (
              <a href={login} target="_blank" rel="noopener noreferrer">
                Open {labels[provider]} sign-in
              </a>
            )}
            {flow.device_code && (
              <Field label="Device code">
                <Input
                  aria-label="Device code"
                  readOnly
                  value={flow.device_code}
                />
              </Field>
            )}
            {flow.expires_at && (
              <p>
                Sign-in expires <When value={flow.expires_at} />
              </p>
            )}
            <div className="actions">
              <Button
                onClick={() => void inspect()}
                disabled={!!busy || !session.active}
              >
                Read sign-in status
              </Button>
              <Button
                onClick={() => void cancel()}
                disabled={cancelling || !active || !session.active}
              >
                Cancel sign-in
              </Button>
            </div>
          </div>
        )}
        {!flow && pending?.intent.operation === 'start' && (
          <Button
            disabled={cancelling || !session.active}
            onClick={() => void cancel()}
          >
            Cancel sign-in
          </Button>
        )}
        {provider !== 'codex' && active && (
          <Field label="Authorization code or callback URL">
            <Input
              aria-label="Authorization code or callback URL"
              type="password"
              autoComplete="off"
              value={code}
              disabled={locked}
              onChange={(event) => {
                setCode(event.target.value);
                setReviewed(null);
              }}
            />
          </Field>
        )}
        <div className="actions">
          <Button
            disabled={locked || active || !snapshot}
            onClick={() => void performDirect('start')}
          >
            Start sign-in
          </Button>
          {active && (
            <Button
              disabled={locked || flow?.state === 'uncertain'}
              onClick={() => void checkNow()}
            >
              Check login
            </Button>
          )}
          {active && provider !== 'codex' && (
            <Button
              disabled={locked || !code || flow?.state === 'uncertain'}
              onClick={() => void performDirect('submit')}
            >
              Connect with code
            </Button>
          )}
          <Button
            disabled={
              locked ||
              active ||
              account?.saved_state === 'disconnected' ||
              !account
            }
            onClick={() => void performDirect('disconnect')}
          >
            Disconnect
          </Button>
          <Button
            disabled={locked || active || !account?.has_recovery}
            onClick={() => void performDirect('restore')}
          >
            Restore account
          </Button>
          <Button disabled={locked || !!code} onClick={() => void load()}>
            Reload saved status
          </Button>
        </div>
        {pending && (
          <div className="actions">
            <Button
              disabled={!!busy || !session.active}
              onClick={() => void readReceipt()}
            >
              Check account
            </Button>
            <Button
              disabled={!!busy || !session.active}
              onClick={() => void recover()}
            >
              Recover original account action
            </Button>
          </div>
        )}
      </section>
    </details>
  );
}

/**
 * OpenAI's Codex sign-in docs (F4). A ChatGPT account may need device code
 * login switched on first; OpenAI's own step: "Enable device code login in
 * your ChatGPT security settings". Its refusal shows on OpenAI's page, never
 * here: Row-Bot only sees a code nobody approved yet.
 */
const CHATGPT_DEVICE_LOGIN_HELP = 'https://developers.openai.com/codex/auth';

/** The device code, large, with Copy and how long it stays valid. */
function DeviceCode({
  code,
  expiresAt,
}: {
  code: string;
  expiresAt?: string | null;
}) {
  const [copied, setCopied] = useState(false);
  // The desktop window copies through its own bridge; browsers directly.
  const writer = useContext(RuntimeContext)?.platform.writeClipboard;
  const minutes = expiresAt
    ? Math.max(0, Math.round((Date.parse(expiresAt) - Date.now()) / 60000))
    : null;
  return (
    <div className="subscription-device-code">
      <span className="field-label" id="subscription-device-code-label">
        Device code
      </span>
      <div className="subscription-device-code-row">
        <output
          className="subscription-device-code-value"
          aria-labelledby="subscription-device-code-label"
        >
          {code}
        </output>
        <Button
          variant="ghost"
          aria-label="Copy device code"
          onClick={() => {
            void writeClipboardText(code, writer).then(setCopied);
          }}
        >
          {copied ? (
            <Check size={14} aria-hidden />
          ) : (
            <Copy size={14} aria-hidden />
          )}
          {copied ? 'Copied' : 'Copy'}
        </Button>
      </div>
      {minutes !== null && Number.isFinite(minutes) && (
        <small>
          {minutes > 0
            ? `Valid for about ${minutes} minute${minutes === 1 ? '' : 's'}.`
            : 'This code has expired. Start again.'}
        </small>
      )}
    </div>
  );
}
