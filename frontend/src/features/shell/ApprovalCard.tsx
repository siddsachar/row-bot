import { Fragment, useEffect, useState } from 'react';
import {
  CircleDollarSign,
  Clock,
  FlaskConical,
  Folder,
  HatGlasses,
  Infinity as AlwaysIcon,
  MessageSquare,
  Pencil,
  Power,
  Settings2,
  ShieldAlert,
  ShieldCheck,
  ShieldQuestion,
  SquareArrowOutUpRight,
  TriangleAlert,
  X,
} from 'lucide-react';
import type {
  ApprovalAnswer,
  ApprovalPayment,
  ApprovalPrice,
  ApprovalQuestion,
  ApprovalSetup,
  ApprovalView,
  CommandReceipt,
  SettingChange,
  XPostEdit,
} from '../../api/types';
import { AppLink } from '../../ui/app-link';
import { clientError } from '../../api/errors';
import { useClearsOnceBack } from './lost-line-error';
import { useRuntime } from '../../runtime';
import { noticesWait } from '../../ui/notice-clearance';
import { useOverlay } from '../../ui/overlays';
import {
  Button,
  Hint,
  IconButton,
  Kbd,
  Menu,
  Skeleton,
  type MenuAction,
} from '../../ui/primitives';
import { absoluteTime, humanizeToken, relativeTime } from '../../ui/format';
import { PHONE_LAYOUT, useMedia } from '../../ui/use-media';
import SandboxKeepCard, { keepIsCut } from './SandboxKeepCard';
import FolderSetupCard from './FolderSetupCard';
import { BrowserThumbnail } from '../browser/BrowserThumbnail';
import { ComputerThumbnail } from './ComputerStep';
import { requestBrowserPane } from '../browser/open-pane';
import QuestionCard, { ChangedNote } from './QuestionCard';
import {
  actionWords,
  answeredWords,
  answerWords,
  approvalCut,
  fieldsWritten,
  LONG_REASON,
  reasonWords,
  settingChangeTitle,
} from './approval-inline';
import XPostDetails, { XPostEditor } from './XPostDetails';
import { resolveApproval } from './resolve-approval';
import { closeReview, openReview } from './review-sheet';
import { AlwaysAllowSheet } from './AlwaysAllow';
import { AppIcon } from '../apps/parts';
import { WaitingSince } from './waiting-since';
import { readPendingApprovalsNow } from './pending-approvals';
import {
  approvalAction,
  rawToolName,
  approvalQuestion,
  keyArgument,
  plainApprovalReason,
  readableValue,
} from './tool-activity';

// The Ctrl ↵ hint only where a hardware keyboard is likely: a fine pointer on a wide layout, never a phone
// or a touch screen (B389). The shortcut itself works wherever a keyboard is.
const KEYBOARD_LAYOUT = '(pointer: fine) and (min-width: 641px)';

type Hint_ = {
  action_label?: string;
  reason?: string;
  risk_class?: string;
  setup?: ApprovalSetup | null;
  setting_change?: SettingChange | null;
  reviewer_reason?: string;
  question?: string;
  questions?: ApprovalQuestion[];
  memory_text?: string;
};

/** Under Auto: why the reviewer asked the person rather than approving it (quiet, one line). */
function ReviewerNote({ reason }: { reason?: string }) {
  if (!reason) return null;
  return (
    <small className="approval-card-meta approval-card-reviewer">
      <ShieldQuestion aria-hidden size={13} />
      The reviewer asked you: {reason}
    </small>
  );
}

/** Dollars as the card says them: "$0.40", or "under $0.01" for a fraction of a cent. */
function dollars(value: number, floor = false): string {
  if (value < 0.01) return floor ? '$0.01' : 'under $0.01';
  return `$${value.toFixed(2)}`;
}

/** A paid picture or video's price in words (D4): "About $0.40", "About $0.01–$0.21", "Price unknown". */
export function priceWords(price: ApprovalPrice): string {
  const { low_usd: low, high_usd: high } = price;
  if (price.status !== 'known' || low == null || high == null)
    return 'Price unknown';
  if (dollars(low) === dollars(high))
    return low < 0.01 ? 'Under $0.01' : `About ${dollars(low)}`;
  return `About ${dollars(low, true)}–${dollars(high)}`;
}

/** Where the price comes from, or why there is none. */
function priceBasis(price: ApprovalPrice): string {
  return price.status === 'known' && price.basis
    ? price.basis
    : 'Row-Bot has no list price for this model';
}

/** A paid picture or video: what it costs, roughly, and where that comes from (quiet, one line). */
function PriceNote({ price }: { price?: ApprovalPrice | null }) {
  if (!price) return null;
  return (
    <small
      className="approval-card-meta approval-card-price"
      data-status={price.status}
    >
      <CircleDollarSign aria-hidden size={13} />
      <span className="approval-card-price-words">{priceWords(price)}</span>
      <span className="approval-card-price-basis">({priceBasis(price)})</span>
    </small>
  );
}

/**
 * The payment card (PAY0): the total stands out as its main fact, then how
 * Row-Bot pays; a warning shows only when one applies.
 */
function PaymentParts({ payment }: { payment: ApprovalPayment }) {
  return (
    <div className="approval-card-payment">
      {payment.items?.length ? (
        <ul className="approval-card-payment-items">
          {payment.items.map((item, index) => (
            <li key={index}>
              <span>{item.name}</span>
              <span>{item.price}</span>
            </li>
          ))}
        </ul>
      ) : null}
      <p className="approval-card-payment-total">
        <span>Total</span>
        <strong>{payment.total}</strong>
      </p>
      {payment.how && (
        <span className="approval-card-reason">{payment.how}</span>
      )}
      {payment.warning && (
        <p className="approval-card-payment-warning" role="note">
          <TriangleAlert size={15} aria-hidden />
          <span>{payment.warning}</span>
        </p>
      )}
      <small className="approval-card-meta">
        Only you can approve payments.
      </small>
    </div>
  );
}

/** An action in Row-Bot's browser ("Browser Click"): its card shows the page. */
function browserAction(label: string | undefined) {
  return /^browser[ _]/i.test(label ?? '');
}

/** Answered elsewhere, or before this page was read: which way isn't known here. */
const WAS_ANSWERED = 'This request was answered.';

/** A notice's approval that is no longer waiting. */
const ANSWERED = new Set([
  'approval_expired',
  'approval_already_resolved',
  'not_found',
]);

const RISK: Record<string, string> = {
  low: 'Low risk',
  medium: 'Medium risk',
  high: 'High risk',
  critical: 'Critical risk',
};

/** What one approval lets happen, in the card's words: "This command only." (U7). */
function plainScope(scope: string | null | undefined, action: string): string {
  if (!scope || /^Only this requested action will be resolved\.?$/.test(scope))
    return /\bcommand\b/i.test(action)
      ? 'This command only.'
      : 'This action only.';
  const together =
    /^(\d+) requested actions will be resolved together\.?$/.exec(scope);
  return together ? `These ${together[1]} actions, together.` : scope;
}

/** `{"file_path":"notes.txt"}` reads "File path: notes.txt"; a list or mapping reads in words. */
function plainArguments(summary: string): string[] {
  try {
    const value: unknown = JSON.parse(summary);
    if (value && typeof value === 'object' && !Array.isArray(value)) {
      const lines = Object.entries(value).map(
        ([key, item]) => `${humanizeToken(key)}: ${readableValue(item)}`,
      );
      if (lines.length) return lines;
    }
  } catch {
    // Not JSON: show it as it is.
  }
  return [summary];
}

const ALLOW_IN_CHAT =
  'Approves this, and actions like it later in this chat, without asking. Sending, posting, deleting and paying still ask.';
const AUTO_IN_CHAT =
  'Approves this and switches this chat to Auto: a reviewer approves what matches your request, and anything else still asks you.';
const ALWAYS_ALLOW =
  'Approve this now and from now on, in any chat. You’ll see what it would have covered first.';

const FIELD_LABEL = /^([A-Z][A-Za-z ]{0,30}):(?= |$)/;

/** A reason written as labelled fields ("To: …", "Subject: …"): each label muted, its value as the card's text. */
function ReasonText({ text }: { text: string }) {
  const lines = text.split('\n');
  if (lines.length < 2 || !FIELD_LABEL.test(lines[0])) return <>{text}</>;
  return (
    <>
      {lines.map((line, index) => {
        const label = FIELD_LABEL.exec(line)?.[1];
        return (
          <Fragment key={index}>
            {index > 0 && '\n'}
            {label ? (
              <>
                <span className="approval-card-field-label">{label}:</span>
                {line.slice(label.length + 1)}
              </>
            ) : (
              line
            )}
          </Fragment>
        );
      })}
    </>
  );
}

const CHANGE_LINE: Record<string, string> = {
  '+': 'added',
  '-': 'removed',
  '@': 'place',
};

/**
 * A file's change, as the server wrote it: what happens to the file, then its
 * difference line by line. A line's first character alone says what it is, so
 * nothing in the file can pass for Row-Bot's own words.
 */
function ChangeText({ text }: { text: string }) {
  const [file, ...lines] = text.split('\n');
  const first = lines.findIndex((line) => line.startsWith('@@'));
  return (
    <span className="file-change">
      <strong>{file}</strong>
      {lines.map((line, index) => (
        <Fragment key={index}>
          {'\n'}
          {first < 0 || index < first ? (
            line
          ) : (
            <code data-line={CHANGE_LINE[line[0]]}>{line}</code>
          )}
        </Fragment>
      ))}
    </span>
  );
}

// How much of a file's change Review shows at first; "Show all of it" opens the rest.
const FIRST_LINES = 200;
const FIRST_CHARACTERS = 16_000;

/** A change's first lines, and how many more there are; null when it is short enough to show whole. */
export function firstLines(
  text: string,
): { text: string; more: number } | null {
  const lines = text.split('\n');
  if (lines.length <= FIRST_LINES && text.length <= FIRST_CHARACTERS)
    return null;
  const first = lines
    .slice(0, FIRST_LINES)
    .join('\n')
    .slice(0, FIRST_CHARACTERS);
  return { text: first, more: lines.length - first.split('\n').length };
}

/** What the files a card is about would change, in Review: a long one by its first lines until all of it is opened. */
function WaitingChanges({
  changes,
  opened,
}: {
  changes: string[];
  opened: boolean;
}) {
  return (
    <section className="approval-card-changes" aria-label="What changes">
      {changes.map((text, index) => {
        const first = opened ? null : firstLines(text);
        return (
          <div key={index} className="approval-card-file">
            <ChangeText text={first ? first.text : text} />
            {first && (
              <small className="approval-card-meta">
                {first.more
                  ? `and ${first.more.toLocaleString()} more ${first.more === 1 ? 'line' : 'lines'}`
                  : 'and more of this line'}
              </small>
            )}
          </div>
        );
      })}
    </section>
  );
}

/** Whether a card shows only the first lines of a text: Review has the rest, and the card says so. */
function isLong(text: string, characters = LONG_REASON, lines = 8): boolean {
  return text.length > characters || text.split('\n').length > lines;
}
/** How much of the one argument that says what a tool does a card shows. */
const ARGUMENT = 400;
const longAction = (words: string) => isLong(words, 400, 6);
/** A one-line change with the lines around it always shows whole. */
const longChange = (words: string) => isLong(words, 900, 10);

/** Whether the card shows less than the server sent of it: lines clamped in chat.css, or an argument's start. */
function longOnCard(view: ApprovalView): boolean {
  if (view.payment || view.memory_text || view.setting_change) return false;
  if (view.x_post)
    return (
      isLong(view.x_post.text ?? '') || isLong(view.x_post.target_text ?? '')
    );
  if (view.actions?.length)
    return view.actions.some(view.file_changes ? longChange : longAction);
  return (
    (view.file_changes ? longChange : isLong)(reasonWords(view)) ||
    (!fieldsWritten(view) &&
      keyArgument(view.safe_argument_summary, ARGUMENT).length >= ARGUMENT)
  );
}

/** In Review, under what Row-Bot itself doesn't have to its end: said before anyone approves it. */
function StillCut({ texts }: { texts: string[] }) {
  const long = texts
    .map((text) => /\(cut here: ([\d,]+) characters in all\)/.exec(text)?.[1])
    .find(Boolean);
  return (
    <small className="approval-card-meta approval-card-long" role="note">
      {long
        ? `This is ${long} characters long, too long to show in full. You see how it starts.`
        : 'Where this ends in “…”, there may be more than Row-Bot can show.'}
    </small>
  );
}

/** Every action one yes covers, each in full or with its own "…": none is left off the card. */
function ActionList({
  actions,
  fileChanges,
  whole,
}: {
  actions: string[];
  fileChanges?: boolean;
  /** Review: each to its end. */
  whole?: boolean;
}) {
  return (
    <ol className="approval-card-actions-list">
      {actions.map((words, index) => (
        <li
          key={index}
          data-long={
            (!whole && (fileChanges ? longChange : longAction)(words)) ||
            undefined
          }
        >
          {fileChanges ? (
            <ChangeText text={words} />
          ) : (
            <span>{plainApprovalReason(words)}</span>
          )}
        </li>
      ))}
    </ol>
  );
}

function ApprovalDetails({
  view,
  approveLabel = 'Approve',
  rejectLabel = 'Deny',
  decide,
}: {
  view: ApprovalView;
  approveLabel?: string;
  rejectLabel?: string;
  /** On a phone the details answer too, so reading them never means going back. */
  decide?: (decision: 'approve' | 'reject') => void;
}) {
  const risk = RISK[view.risk_class ?? ''];
  const reason = reasonWords(view);
  const action = view.sandbox?.action
    ? approvalAction(view.sandbox.action)
    : approvalAction(view.action_label || '', view.app);
  return (
    <div className="approval-detail stack">
      {view.actions?.length ? (
        <ActionList
          actions={view.actions}
          fileChanges={view.file_changes}
          whole
        />
      ) : (
        <p className="approval-detail-reason">
          {view.file_changes ? (
            <ChangeText text={reason} />
          ) : (
            reason || 'Row-Bot needs your go-ahead.'
          )}
        </p>
      )}
      <dl>
        {!view.actions?.length && (
          <>
            <dt>Action</dt>
            <dd>{action}</dd>
          </>
        )}
        {view.folder && (
          // By the folder's name, as Settings names it; never its path.
          <>
            <dt>Runs in</dt>
            <dd className="approval-detail-folder">
              <Folder size={14} aria-hidden />
              {view.folder}
            </dd>
          </>
        )}
        {rawToolName(view.action_label || '') && (
          <>
            <dt>Tool</dt>
            <dd>
              <code>{rawToolName(view.action_label || '')}</code>
            </dd>
          </>
        )}
        {risk && (
          <>
            <dt>Risk</dt>
            <dd>{risk}</dd>
          </>
        )}
        {view.price && (
          <>
            <dt>Price</dt>
            <dd>
              {priceWords(view.price)} ({priceBasis(view.price)})
            </dd>
          </>
        )}
        <dt>This approval covers</dt>
        <dd>
          {view.actions?.length
            ? `These ${view.actions.length} ${view.file_changes ? 'changes' : 'actions'}, together.`
            : plainScope(view.scope, action)}
        </dd>
        {view.reviewer_reason && (
          <>
            <dt>Reviewer</dt>
            <dd>Asked you: {view.reviewer_reason}</dd>
          </>
        )}
        {view.safe_argument_summary && !fieldsWritten(view) && (
          <>
            <dt>With</dt>
            <dd>
              {plainArguments(view.safe_argument_summary).map((line) => (
                <span key={line} className="approval-detail-argument">
                  {line}
                </span>
              ))}
            </dd>
          </>
        )}
        {view.expires_at && (
          <>
            <dt>Waits until</dt>
            <dd>
              <time dateTime={view.expires_at} title={view.expires_at}>
                {absoluteTime(view.expires_at) || view.expires_at} (
                {relativeTime(view.expires_at)})
              </time>
            </dd>
          </>
        )}
      </dl>
      {decide && (
        <div className="approval-card-decide">
          <Button onClick={() => decide('reject')}>{rejectLabel}</Button>
          <Button variant="primary" onClick={() => decide('approve')}>
            {approveLabel}
          </Button>
        </div>
      )}
    </div>
  );
}

function dialogOpen() {
  return Boolean(
    document.querySelector('[role="dialog"], [role="alertdialog"]'),
  );
}

/** Mod+Enter in a text field belongs to that field, never to an approval (B134). */
function editableTarget(target: EventTarget | null) {
  if (!(target instanceof Element)) return false;
  if (target instanceof HTMLElement && target.isContentEditable) return true;
  return Boolean(
    target.closest(
      'input, textarea, select, [contenteditable]:not([contenteditable="false"])',
    ),
  );
}

/**
 * An inline card anchored at the step that needs a decision: what will
 * happen, how risky it is, and Approve (⌘↵) / Deny. Under Auto it says, quietly,
 * why the reviewer asked rather than approving. "Use Auto in this chat"
 * switches the conversation to reviewed Auto, then approves. "Always allow…"
 * (D1, only on a card the server marks rule_eligible) shows the rule the server
 * would make from this card and its 30-day dry run, then saves it and approves.
 *
 * Turning on a tool the work needs is a setup card instead (decision 12):
 * "Turn on Web search?" with Turn on (⌘↵) / Not now, in place of sending
 * the person to Settings. A code folder the work needs is a folder card
 * (B277), answered only once the person has picked the folder.
 *
 * Row-Bot's question with options (N4) is a question card instead: answered
 * or skipped, never approved.
 *
 * A memory write in an incognito chat (N11) asks "Save to memory? This chat
 * is incognito." with the exact text, and Save / Don't save: only the person
 * answers it, so it offers neither Auto nor the rest of the turn.
 */
export default function ApprovalCard({
  id,
  hint,
  conversationId,
  onAllowInChat,
  onResolved,
  notice = false,
  shortcut = true,
  review = false,
  onLater,
}: {
  id: string;
  hint?: Hint_;
  /** The conversation a folder card binds the picked folder to. */
  conversationId?: string;
  onAllowInChat?: () => Promise<void>;
  /**
   * After the decision was accepted (a delegated agent's thread re-reads);
   * `counted` when the server says it is the request's answer.
   */
  onResolved?: (words: string, counted: boolean) => void;
  /**
   * The card sits on a delegated agent's notice in its parent conversation
   * (B162): no keyboard shortcut, and one quiet line once it was answered,
   * here (its words) or elsewhere.
   */
  notice?: boolean;
  /** False where several cards share a page (Home's Review): Ctrl+Enter answers none of them. */
  shortcut?: boolean;
  /**
   * The card in its Review: all of the request, however long, so Approve is
   * here once all of it is shown. Elsewhere a request that doesn't show whole
   * has Review in Approve's place.
   */
  review?: boolean;
  /** Not now: Home's Review sets the card aside; it keeps waiting. */
  onLater?: () => void;
}) {
  const { controller } = useRuntime();
  const overlay = useOverlay();
  const [view, setView] = useState<ApprovalView | null>(null);
  const [error, setError] = useState('');
  /** What a notice's line says once its request no longer waits. */
  const [answered, setAnswered] = useState('');
  const [busy, setBusy] = useState(false);
  const [resolution, setResolution] = useState('');
  const [editing, setEditing] = useState(false);
  const [reads, setReads] = useState(0);
  useClearsOnceBack(controller, error, () => {
    setError('');
    // It was the card itself that couldn't be read.
    if (!view) setReads(reads + 1);
  });
  // All of a long change was opened: here in Review, or a sandbox's item on its card.
  const [opened, setOpened] = useState(false);
  useEffect(() => {
    const abort = new AbortController();
    void controller
      .approval(id, abort.signal, review)
      .then(setView)
      .catch((error) => {
        if (abort.signal.aborted) return;
        const failure = clientError(error);
        if (notice && ANSWERED.has(failure.code))
          // The answer given here is known: a later read never takes its words.
          setAnswered((words) => words || WAS_ANSWERED);
        else setError(failure.message);
      });
    return () => abort.abort();
  }, [controller, id, notice, review, reads]);
  /**
   * The answer went in. A helper's notice stays in the chat's history, so
   * nothing takes its card away: once the server says the answer counted, its
   * line says which it was (U174). An answer that only waits its turn doesn't.
   */
  function sent(
    receipt: CommandReceipt,
    words: string,
    decision?: 'approve' | 'reject',
  ) {
    const counted = receipt?.status === 'completed';
    // A card that asks in its own words (Save, Turn on…) has no "Denied.".
    const plain =
      view &&
      !view.memory_text &&
      !view.setting_change &&
      !view.setup &&
      !view.sandbox_keep;
    const line = plain && decision ? answeredWords(view, decision) : '';
    setResolution(words);
    if (notice && counted) setAnswered(line || WAS_ANSWERED);
    readPendingApprovalsNow(controller.pendingApprovals);
    onResolved?.(line || WAS_ANSWERED, counted);
  }
  async function resolve(
    decision: 'approve' | 'reject',
    allow = false,
    // 'chat' also approves later actions of this kind in this conversation (F21, 5.3.1 B2).
    scope: 'once' | 'chat' = 'once',
  ) {
    if (!view || busy || resolution) return;
    setBusy(true);
    setError('');
    try {
      if (allow) await onAllowInChat?.();
      const receipt = await resolveApproval(
        controller,
        id,
        view,
        scope === 'chat' ? { decision, scope } : { decision },
      );
      sent(
        receipt,
        answeredWords(
          view,
          decision,
          'Approval submitted.',
          'Denial submitted.',
        ),
        decision,
      );
    } catch (cause) {
      setError(clientError(cause).message);
      setBusy(false);
    }
  }
  /**
   * Always allow… (D1): the server makes the rule from this card (the client
   * names only the approval, as the person saw it), then the same command
   * approves the card.
   */
  async function saveRule() {
    if (!view) return;
    const identity = crypto.randomUUID();
    let seen = view;
    const create = (nonce: string) =>
      controller.createApprovalRule({
        approval_id: id,
        nonce,
        command_id: identity,
      });
    try {
      await create(seen.nonce);
    } catch (cause) {
      if (clientError(cause).code !== 'approval_expired') throw cause;
      const fresh = await controller.approval(id).catch(() => null);
      if (!fresh?.nonce || fresh.revision !== view.revision) throw cause;
      seen = fresh;
      await create(fresh.nonce);
    }
    overlay.close();
    setBusy(true);
    try {
      const receipt = await resolveApproval(
        controller,
        id,
        seen,
        { decision: 'approve' },
        identity,
      );
      sent(receipt, 'Approved, and saved as a rule.', 'approve');
    } catch (cause) {
      setError(clientError(cause).message);
      setBusy(false);
    }
  }
  function openAlwaysAllow() {
    if (!view || busy || resolution) return;
    overlay.open({
      kind: 'sheet',
      // From an approval's sheet (Home on a phone), Back returns to it.
      over: true,
      title: 'Always allow this?',
      description: 'Approve it now and from now on, in any of your chats.',
      content: (
        <AlwaysAllowSheet
          approvalId={id}
          dryRun={(body, signal) => controller.dryRunApprovalRule(body, signal)}
          onSave={saveRule}
          onCancel={() => overlay.close()}
        />
      ),
    });
  }
  /** An X post edited on its card (G2): Row-Bot asks again with it. */
  async function saveEdit(edit: XPostEdit) {
    if (!view || busy || resolution) return;
    setBusy(true);
    setError('');
    try {
      const receipt = await resolveApproval(controller, id, view, {
        decision: 'edit',
        edit,
      });
      setEditing(false);
      sent(receipt, 'Edited. Row-Bot asks again with your version.');
    } catch (cause) {
      setError(clientError(cause).message);
      setBusy(false);
    }
  }
  /** A question's answers (one per question), or null to skip it. */
  async function answer(answers: ApprovalAnswer[] | null) {
    if (!view || busy || resolution) return;
    setBusy(true);
    setError('');
    try {
      const receipt = await resolveApproval(
        controller,
        id,
        view,
        answers ? { decision: 'approve', answers } : { decision: 'reject' },
      );
      sent(
        receipt,
        answers
          ? 'Answered. Row-Bot goes on with your answer.'
          : 'Skipped. Row-Bot goes on with its recommendation.',
      );
    } catch (cause) {
      setError(clientError(cause).message);
      setBusy(false);
    }
  }
  // What the card doesn't show to its end is approved only once it was opened.
  const keep = view?.sandbox_keep ?? null;
  const unread = !view
    ? false
    : keep
      ? keepIsCut(keep) && !opened
      : review
        ? !opened && Boolean(view.changes?.some((text) => firstLines(text)))
        : approvalCut(view) || longOnCard(view);
  /** In Approve's place while some of the request isn't shown: opens the rest. */
  function read(from?: HTMLElement) {
    if (keep || review) setOpened(true);
    else
      openReview(overlay, {
        returnFocusTo: from,
        content: (
          <ApprovalCard
            key={id}
            id={id}
            conversationId={conversationId}
            onAllowInChat={onAllowInChat}
            shortcut={false}
            review
            onResolved={(words, counted) => {
              setResolution('Answered.');
              if (notice && counted) setAnswered(words);
              onResolved?.(words, counted);
              closeReview(overlay);
            }}
          />
        ),
      });
  }
  const setup = view?.setup ?? hint?.setup ?? null;
  const questions = view?.questions?.length
    ? view.questions
    : (hint?.questions ?? []);
  // A folder card never answers without a picked folder, and a question is
  // never approved, so neither takes the shortcut.
  const folderCard = setup?.kind === 'folder' || setup?.kind === 'clone';
  const ready =
    Boolean(view) &&
    !busy &&
    !resolution &&
    !notice &&
    shortcut &&
    !editing &&
    !folderCard &&
    !questions.length;
  useEffect(() => {
    if (!ready) return;
    const key = (event: KeyboardEvent) => {
      if (
        event.key !== 'Enter' ||
        !(event.metaKey || event.ctrlKey) ||
        event.defaultPrevented ||
        event.isComposing ||
        editableTarget(event.target) ||
        dialogOpen()
      )
        return;
      event.preventDefault();
      if (unread) read();
      else void resolve('approve');
    };
    document.addEventListener('keydown', key);
    return () => document.removeEventListener('keydown', key);
  });
  const keyboard = useMedia(KEYBOARD_LAYOUT);
  // A phone shows Deny and Approve as two full-width buttons and keeps the
  // rest of the choices under More choices (D4).
  const phone = useMedia(PHONE_LAYOUT);
  const action = view?.action_label || hint?.action_label || '';
  // The app asking, shown as the catalog knows it.
  const app = view?.app ?? null;
  // The tool's own question when it has one ("Allow Row-Bot's browser to open localhost:5173 in this chat?").
  const question =
    (view?.sandbox?.action && actionWords(view)) ||
    view?.question ||
    hint?.question ||
    approvalQuestion(view?.action_label || action, app);
  const risk = view?.risk_class || hint?.risk_class || 'unknown';
  // A post on X (N7) shows exactly what goes out, and as whom, in place of the reason.
  const post = view?.x_post ?? null;
  const longReason =
    !!view &&
    !review &&
    (view.file_changes ? longChange : isLong)(reasonWords(view));
  // The reason names every field already when an app's tool asks; the key argument would repeat one.
  const argument =
    post || (view && fieldsWritten(view))
      ? ''
      : keyArgument(view?.safe_argument_summary, review ? Infinity : ARGUMENT);
  const settled = busy || Boolean(resolution);
  // A payment's button says what it does: "Pay £60.00". When an earlier
  // payment may have gone through, the person says they checked.
  const payment = view?.payment ?? null;
  const answers = answerWords(view);
  const approveLabel = payment
    ? payment.warning
      ? 'I’ve checked, pay again'
      : `Pay ${payment.total}`
    : post?.post_at
      ? 'Approve for then'
      : answers.approve;
  const canEditPost = Boolean(post && post.action !== 'delete' && !notice);
  const deny = (
    <Button disabled={settled} onClick={() => void resolve('reject')}>
      {answers.reject}
    </Button>
  );
  const readRest = (
    <Button
      variant="primary"
      aria-label={review ? 'Show all of it' : 'Review'}
      aria-keyshortcuts={
        notice || !shortcut ? undefined : 'Control+Enter Meta+Enter'
      }
      disabled={settled}
      onClick={(event) => read(event.currentTarget)}
    >
      {review ? 'Show all of it' : 'Review'}
      {!notice && shortcut && keyboard && (
        <span aria-hidden className="approval-card-kbd">
          <Kbd keys="Mod+Enter" />
        </span>
      )}
    </Button>
  );
  const approve = unread ? (
    readRest
  ) : (
    <Button
      variant="primary"
      aria-label={approveLabel}
      aria-keyshortcuts={
        notice || !shortcut ? undefined : 'Control+Enter Meta+Enter'
      }
      disabled={settled}
      onClick={() => void resolve('approve')}
    >
      {approveLabel}
      {!notice && shortcut && keyboard && (
        <span aria-hidden className="approval-card-kbd">
          <Kbd keys="Mod+Enter" />
        </span>
      )}
    </Button>
  );
  // Review has all that Details has to say of the request, so a card with Review needs no Details beside it.
  const details = view && !(unread && !review) && (
    <Button
      variant="ghost"
      disabled={settled}
      onClick={() =>
        overlay.open({
          title: question,
          description: 'What Row-Bot wants to do, and what it affects.',
          content: (
            <ApprovalDetails
              view={view}
              approveLabel={approveLabel}
              rejectLabel={answers.reject}
              decide={
                phone && !unread
                  ? (decision) => {
                      overlay.close();
                      void resolve(decision);
                    }
                  : undefined
              }
            />
          ),
        })
      }
    >
      Details
    </Button>
  );
  // Auto never answers what a sandbox asks for.
  const offersAuto = Boolean(onAllowInChat) && !view?.sandbox;
  // The choices beyond Deny and Approve, each saying what it does.
  const moreChoices: MenuAction[] = [
    ...(onLater
      ? [
          {
            // A download's own No reads "Not now"; setting it aside is then "Later".
            label: answers.reject === 'Not now' ? 'Later' : 'Not now',
            icon: <Clock size={16} />,
            description: 'It keeps waiting under Needs you',
            onSelect: onLater,
          },
        ]
      : []),
    ...(canEditPost
      ? [
          {
            label: 'Edit the post',
            icon: <Pencil size={16} />,
            onSelect: () => undefined,
            // Once the menu has let go of the keyboard, so the text takes it.
            afterClose: () => setEditing(true),
          },
        ]
      : []),
    ...(view?.repeatable && !unread
      ? [
          {
            label: 'Allow in this chat',
            // A command says what later ones it covers.
            description: view.covers || ALLOW_IN_CHAT,
            icon: <MessageSquare size={16} />,
            onSelect: () => void resolve('approve', false, 'chat'),
          },
        ]
      : []),
    ...(view?.rule_eligible && !unread
      ? [
          {
            label: 'Always allow…',
            description: ALWAYS_ALLOW,
            icon: <AlwaysIcon size={16} />,
            onSelect: openAlwaysAllow,
          },
        ]
      : []),
    ...(offersAuto && !unread
      ? [
          {
            label: 'Use Auto in this chat',
            description: AUTO_IN_CHAT,
            icon: <ShieldCheck size={16} />,
            onSelect: () => void resolve('approve', true),
          },
        ]
      : []),
  ];
  // On a phone, notices wait until it's answered.
  const card = resolution ? undefined : noticesWait;
  if (answered)
    return (
      // Announced when it was answered here, never for each one in the history.
      <p
        role={resolution ? 'status' : undefined}
        className="approval-card-answered"
      >
        <ShieldCheck aria-hidden />
        {answered}
      </p>
    );
  if (questions.length)
    return (
      <QuestionCard
        ref={card}
        questions={questions}
        changed={Boolean(view?.changed)}
        ready={Boolean(view) && !busy && !resolution}
        resolution={resolution}
        error={error}
        notice={notice}
        onSubmit={answer}
      />
    );
  if (setup && (setup.kind === 'folder' || setup.kind === 'clone'))
    return (
      <FolderSetupCard
        ref={card}
        setup={{ ...setup, kind: setup.kind }}
        reason={view?.reason || hint?.reason || ''}
        conversationId={notice ? undefined : conversationId}
        ready={Boolean(view) && !busy && !resolution}
        resolution={resolution}
        error={error}
        onDecide={(decision) => resolve(decision)}
      />
    );
  const memoryText = view?.memory_text || hint?.memory_text || '';
  if (memoryText)
    return (
      <aside
        ref={card}
        className="approval-card"
        data-kind="memory"
        aria-label={`Approval required: ${question}`}
      >
        <span className="approval-card-icon" aria-hidden>
          <HatGlasses />
        </span>
        <div className="approval-card-context">
          <strong>{question}</strong>
          <blockquote className="approval-card-memory">{memoryText}</blockquote>
          {view?.requested_at && (
            <small className="approval-card-meta">
              <WaitingSince value={view.requested_at} />
            </small>
          )}
        </div>
        <div className="approval-card-actions">
          <Button
            disabled={!view || busy || Boolean(resolution)}
            onClick={() => void resolve('reject')}
          >
            Don’t save
          </Button>
          <Button
            variant="primary"
            aria-keyshortcuts={notice ? undefined : 'Control+Enter Meta+Enter'}
            disabled={!view || busy || Boolean(resolution)}
            onClick={() => void resolve('approve')}
          >
            Save
            {!notice && keyboard && (
              <span aria-hidden className="approval-card-kbd">
                <Kbd keys="Mod+Enter" />
              </span>
            )}
          </Button>
        </div>
        {resolution && (
          <p role="status" className="approval-card-status">
            {resolution === 'Approval submitted.'
              ? 'Saving to memory…'
              : 'Not saved to memory.'}
          </p>
        )}
        {error && (
          <p role="alert" className="approval-card-status">
            {error}
          </p>
        )}
      </aside>
    );
  // Keeping one of a sandbox's workflows, skills or agents here (X2).
  if (keep)
    return (
      <SandboxKeepCard
        ref={card}
        keep={keep}
        settled={!view || busy || Boolean(resolution)}
        phone={phone}
        keyboard={keyboard}
        shortcut={shortcut}
        opened={opened}
        onOpen={() => setOpened(true)}
        resolution={resolution}
        error={error}
        onDecide={(decision) => void resolve(decision)}
      />
    );
  // A setting Row-Bot would change, or a tool it would turn on: the change in
  // words with its row, one primary button, and icons for Settings and Not now.
  const change = view?.setting_change ?? hint?.setting_change ?? null;
  if (change || setup?.kind === 'tool') {
    const turnOn = setup?.kind === 'tool' ? setup.label : '';
    // An action (Restart Telegram, Run the Dream Cycle now) is asked as itself, with its own verb.
    const selfAction = turnOn ? null : (change?.action ?? null);
    const title = turnOn
      ? `Turn on ${turnOn}?`
      : change
        ? settingChangeTitle(change)
        : '';
    // A change's reason is the change itself, shown above in words; Turn on and an action say why.
    const reason = turnOn
      ? view?.reason || hint?.reason || `Row-Bot needs ${turnOn} for this.`
      : selfAction
        ? view?.reason || hint?.reason || ''
        : '';
    const settled = !view || busy || Boolean(resolution);
    return (
      <aside
        ref={card}
        className="approval-card"
        data-kind="setting"
        data-layout={phone ? 'phone' : undefined}
        aria-label={title.replace(/\?$/, '')}
      >
        <span className="approval-card-icon" aria-hidden>
          {turnOn ? <Power /> : <Settings2 />}
        </span>
        <div className="approval-card-context">
          <strong>{title}</strong>
          {change && !turnOn && !selfAction && (
            <span className="approval-card-change">
              {change.before && (
                <>
                  <span className="approval-card-before">{change.before}</span>
                  <span aria-label="becomes"> → </span>
                </>
              )}
              <span className="approval-card-after">{change.after}</span>
            </span>
          )}
          {reason && <span className="approval-card-reason">{reason}</span>}
          <ReviewerNote
            reason={view?.reviewer_reason || hint?.reviewer_reason}
          />
        </div>
        <div className="approval-card-actions">
          {change?.href && (
            <Hint label="Show in Settings">
              <AppLink
                className="button ghost icon-button icon-action"
                to={change.href}
                aria-label="Show in Settings"
              >
                <SquareArrowOutUpRight size={16} aria-hidden />
              </AppLink>
            </Hint>
          )}
          <IconButton
            label="Not now"
            disabled={settled}
            onClick={() => void resolve('reject')}
          >
            <X size={16} aria-hidden />
          </IconButton>
          {unread ? (
            readRest
          ) : (
            <Button
              variant="primary"
              aria-keyshortcuts={
                shortcut ? 'Control+Enter Meta+Enter' : undefined
              }
              disabled={settled}
              onClick={() => void resolve('approve')}
            >
              {turnOn ? 'Turn on' : (selfAction?.verb ?? 'Change')}
              {keyboard && shortcut && (
                <span aria-hidden className="approval-card-kbd">
                  <Kbd keys="Mod+Enter" />
                </span>
              )}
            </Button>
          )}
        </div>
        {resolution && (
          <p role="status" className="approval-card-status">
            {resolution !== 'Approval submitted.'
              ? turnOn
                ? `${turnOn} stays off.`
                : (selfAction?.declined ?? `${change?.label} stays as it was.`)
              : turnOn
                ? `Turning on ${turnOn}…`
                : (selfAction?.doing ?? `Changing ${change?.label}…`)}
          </p>
        )}
        {error && (
          <p role="alert" className="approval-card-status">
            {error}
          </p>
        )}
      </aside>
    );
  }
  return (
    <aside
      ref={card}
      className="approval-card"
      aria-label={
        view?.question || hint?.question
          ? `Approval required: ${question}`
          : `Approval required for ${app?.tool || (rawToolName(action) ? approvalAction(action) : action) || 'requested action'}${app ? ` in ${app.name}` : ''}`
      }
      data-risk={risk}
      // Row-Bot never presses anything on a sandbox's page that shows one (browser/service.py).
      data-payment={Boolean(payment || view?.app_only) || undefined}
    >
      <span className="approval-card-icon" aria-hidden>
        {app ? (
          <AppIcon icon={app.icon} size={24} />
        ) : view?.sandbox ? (
          <FlaskConical />
        ) : (
          <ShieldAlert />
        )}
      </span>
      {view ? (
        <>
          <div className="approval-card-context">
            {view.sandbox && (
              <span className="question-card-chip approval-card-sandbox">
                Sandbox
              </span>
            )}
            {app && <span className="approval-card-app">{app.name}</span>}
            <strong>{question}</strong>
            {view.changed && <ChangedNote />}
            {conversationId && browserAction(view.action_label) && (
              <BrowserThumbnail
                conversationId={conversationId}
                onOpen={() => requestBrowserPane(conversationId)}
              />
            )}
            {conversationId && view.action_label === 'Computer activity' && (
              <ComputerThumbnail conversationId={conversationId} />
            )}
            {post && editing ? (
              <XPostEditor
                post={post}
                busy={busy}
                onSave={(edit) => void saveEdit(edit)}
                onCancel={() => setEditing(false)}
              />
            ) : post ? (
              <XPostDetails post={post} whole={review} />
            ) : payment ? (
              <PaymentParts payment={payment} />
            ) : view.actions?.length ? (
              <ActionList
                actions={view.actions}
                fileChanges={view.file_changes}
                whole={review}
              />
            ) : (
              <span
                className="approval-card-reason"
                data-fields={
                  fieldsWritten(view) ||
                  reasonWords(view).includes('\n') ||
                  undefined
                }
                data-long={longReason || undefined}
              >
                {view.file_changes ? (
                  <ChangeText text={reasonWords(view)} />
                ) : (
                  <ReasonText text={reasonWords(view)} />
                )}
              </span>
            )}
            {argument && (
              <code className="approval-card-argument">{argument}</code>
            )}
            {review && !!view.changes?.length && (
              <WaitingChanges changes={view.changes} opened={opened} />
            )}
            {review && view.cut && (
              <StillCut texts={[reasonWords(view), ...(view.actions ?? [])]} />
            )}
            {unread && !review && (
              <small className="approval-card-meta approval-card-long">
                There’s more to read. Review shows all of it.
              </small>
            )}
            {view.sandbox?.hint && (
              <small className="approval-card-meta">{view.sandbox.hint}</small>
            )}
            <PriceNote price={view.price} />
            <ReviewerNote
              reason={view.reviewer_reason || hint?.reviewer_reason}
            />
            <div className="approval-card-facts">
              {(risk === 'high' || risk === 'critical') && !payment && (
                <small className="approval-card-meta">{RISK[risk]}</small>
              )}
              {view.requested_at && (
                <small className="approval-card-meta">
                  <WaitingSince value={view.requested_at} />
                </small>
              )}
            </div>
          </div>
          <div
            className="approval-card-actions"
            data-layout={phone ? 'phone' : undefined}
            hidden={editing}
          >
            <div className="approval-card-more">
              {details}
              {moreChoices.length > 0 && (
                <Menu
                  label="More choices"
                  variant="ghost"
                  disabled={settled}
                  actions={moreChoices}
                >
                  More
                </Menu>
              )}
            </div>
            <div className="approval-card-decide">
              {deny}
              {approve}
            </div>
          </div>
        </>
      ) : (
        <div className="approval-card-context">
          <strong>
            {action ? approvalQuestion(action) : 'Approval needed'}
          </strong>
          <span className="approval-card-reason">
            {hint?.reason || 'Loading approval context…'}
          </span>
          <Skeleton label="Loading current approval" />
        </div>
      )}
      {resolution && (
        <p role="status" className="approval-card-status">
          {resolution}
        </p>
      )}
      {error && (
        <p role="alert" className="approval-card-status">
          {error}
        </p>
      )}
    </aside>
  );
}

/**
 * The same card for an approval the page asks for itself (a custom tool's
 * test command, parity row 34): what will run, why it needs approval, and
 * Deny / Approve. Nothing runs until Approve.
 */
export function CommandApprovalCard({
  question,
  reason,
  command,
  busy = false,
  onApprove,
  onDeny,
}: {
  question: string;
  reason: string;
  command: string;
  busy?: boolean;
  onApprove: () => void;
  onDeny: () => void;
}) {
  return (
    <aside
      className="approval-card"
      aria-label={`Approval required: ${question}`}
      data-risk="medium"
    >
      <span className="approval-card-icon" aria-hidden>
        <ShieldAlert />
      </span>
      <div className="approval-card-context">
        <strong>{question}</strong>
        <span className="approval-card-reason">{reason}</span>
        <code className="approval-card-argument">{command}</code>
      </div>
      <div className="approval-card-actions">
        <Button disabled={busy} onClick={onDeny}>
          Deny
        </Button>
        <Button
          variant="primary"
          aria-label="Approve"
          disabled={busy}
          onClick={onApprove}
        >
          Approve
        </Button>
      </div>
    </aside>
  );
}
