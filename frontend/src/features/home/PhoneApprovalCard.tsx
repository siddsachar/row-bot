import { useEffect, useState } from 'react';
import { MessageCircleQuestion, ShieldAlert } from 'lucide-react';
import type { ApprovalView, PendingApproval } from '../../api/types';
import { clientError } from '../../api/errors';
import { useRuntime } from '../../runtime';
import { useOverlay } from '../../ui/overlays';
import { Button } from '../../ui/primitives';
import { useWholeText } from '../../ui/use-whole-text';
import { openApprovalSheet, WaitingSince } from '../shell/InPlaceApproval';
import { readPendingApprovalsNow } from '../shell/pending-approvals';
import { resolveApproval } from '../shell/resolve-approval';
import {
  actionWords,
  answeredWords,
  answerWords,
  approvalCut,
  approvalSays,
  yesOrNo,
} from '../shell/approval-inline';

/**
 * A waiting approval on the phone's Home (D4): the action, the chat it is in
 * and why, with Deny and Approve, answered exactly as its card answers them
 * (the nonce of the view shown, bound to its revision). Approve is here only
 * while every word of the approval is on screen: when some of it is cut, or
 * its own card says more, Review stands in its place and opens that card, as a
 * tap on this one does, in a sheet with every other choice. Always allow and
 * Allow in this chat are never on Home.
 */
export default function PhoneApprovalCard({
  item,
  onChanged,
}: {
  item: PendingApproval;
  /** After it was answered: Needs you reads again. */
  onChanged: () => void;
}) {
  const { controller } = useRuntime();
  const overlay = useOverlay();
  const [view, setView] = useState<ApprovalView | null>(null);
  const [busy, setBusy] = useState(false);
  const [answered, setAnswered] = useState('');
  const [error, setError] = useState('');
  const question = item.kind === 'question';
  useEffect(() => {
    if (question) return;
    const abort = new AbortController();
    controller.approval(item.id, abort.signal).then(
      (value) => {
        if (!abort.signal.aborted) setView(value);
      },
      () => undefined,
    );
    return () => abort.abort();
  }, [controller, item.id, question]);
  const action = question
    ? 'Row-Bot has a question'
    : view
      ? actionWords(view)
      : 'Approval needed';
  const inline = Boolean(view && yesOrNo(view));
  const answers = answerWords(view);
  // A payment's question is the heading and says it all: its card's lines stay on the card.
  const said = view?.payment ? '' : view ? approvalSays(view) : item.what;
  const reason = said === action ? '' : said;
  const text = useWholeText(reason);
  const readable = Boolean(
    view && !approvalCut(view) && (!reason || text.whole),
  );

  const review = (from: HTMLElement) =>
    openApprovalSheet(overlay, {
      approvalId: item.id,
      subject: item.title,
      kind: item.kind,
      onResolved: onChanged,
      returnFocusTo: from,
    });

  async function decide(decision: 'approve' | 'reject') {
    if (!view || busy || answered) return;
    // Measured again as it is pressed: what isn't all on screen is never approved.
    if (decision === 'approve' && reason && !text.check()) return;
    setBusy(true);
    setError('');
    try {
      await resolveApproval(controller, item.id, view, { decision });
      setAnswered(answeredWords(view, decision));
      readPendingApprovalsNow(controller.pendingApprovals);
      onChanged();
    } catch (cause) {
      setError(clientError(cause).message);
      setBusy(false);
      // It may have arrived all the same: then the card is no longer waiting.
      readPendingApprovalsNow(controller.pendingApprovals);
    }
  }

  return (
    <li
      className="phone-approval"
      data-kind={question ? 'question' : 'approval'}
    >
      <button
        type="button"
        className="phone-approval-open"
        aria-label={`Open ${action}, ${item.title}`}
        onClick={(event) => review(event.currentTarget)}
      >
        <span className="overview-tile" data-tone="warning" aria-hidden>
          {question ? (
            <MessageCircleQuestion size={16} />
          ) : (
            <ShieldAlert size={16} />
          )}
        </span>
        <span className="phone-approval-text">
          <strong className="phone-approval-action">{action}</strong>
          <span className="phone-approval-where">
            {item.title}
            {item.requested_at && (
              <>
                {' · '}
                <WaitingSince value={item.requested_at} />
              </>
            )}
          </span>
          {reason && (
            <span ref={text.ref} className="phone-approval-reason">
              {reason}
            </span>
          )}
        </span>
      </button>
      {answered ? (
        <p role="status" className="phone-approval-status">
          {answered}
        </p>
      ) : (
        view && (
          <div className="phone-approval-decide">
            {inline && (
              <Button
                aria-label={`${answers.reject}: ${action}`}
                disabled={busy}
                onClick={() => void decide('reject')}
              >
                {answers.reject}
              </Button>
            )}
            {inline && readable ? (
              <Button
                variant="primary"
                aria-label={`${answers.approve}: ${action}`}
                disabled={busy}
                onClick={() => void decide('approve')}
              >
                {answers.approve}
              </Button>
            ) : (
              <Button
                variant="primary"
                aria-label={`Review: ${action}`}
                disabled={busy}
                onClick={(event) => review(event.currentTarget)}
              >
                Review
              </Button>
            )}
          </div>
        )
      )}
      {error && (
        <p role="alert" className="phone-approval-status">
          {error}
        </p>
      )}
    </li>
  );
}
