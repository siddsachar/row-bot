import { useCallback, useEffect, useState } from 'react';
import type { ClientController } from '../../../api/controller';
import type { ApprovalView } from '../../../api/types';
import {
  actionWords,
  answersInline,
  answerWords,
  approvalSays,
} from '../../shell/approval-inline';
import { resolveApproval } from '../../shell/resolve-approval';

/** Approve and Deny on Buddy's pill: the approval's question, and the person's answer. */
export type PillApproval = {
  words: string;
  /** Whether the question is all it says. The pill has room for no more, so anything else is approved on its card. */
  whole: boolean;
  /** The buttons' words: "Approve" and "Deny", or a download's "Download" and "Not now". */
  answers: { approve: string; reject: string };
  busy: boolean;
  decide: (decision: 'approve' | 'reject') => void;
};

/**
 * The approval computer use waits on in this chat, answered on the pill as
 * its card answers it (the nonce of the view read, bound to its revision).
 * Only one that is a plain yes or no: a payment, a price, a question or a
 * post to read in full stays on its card. One that says more than its
 * question can be denied here and is approved on its card, where all of it
 * shows. Computer use sends no input at all while it waits, so nothing
 * Row-Bot does can press these buttons.
 */
export function usePillApproval(
  controller: ClientController,
  conversationId: string,
  waiting: boolean,
): PillApproval | null {
  const [found, setFound] = useState<{
    id: string;
    view: ApprovalView;
  } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    setFound(null);
    setBusy(false);
    if (!waiting || !conversationId) return;
    const abort = new AbortController();
    void (async () => {
      const page = await controller.pendingApprovals(abort.signal);
      const item = (page?.items ?? [])
        .filter(
          (candidate) =>
            candidate.conversation_id === conversationId &&
            candidate.kind !== 'question',
        )
        .sort((a, b) => b.requested_at.localeCompare(a.requested_at))[0];
      if (!item || abort.signal.aborted) return;
      const view = await controller.approval(item.id, abort.signal);
      if (!abort.signal.aborted && view && answersInline(view))
        setFound({ id: item.id, view });
    })().catch(() => undefined);
    return () => abort.abort();
  }, [controller, conversationId, waiting]);
  const decide = useCallback(
    (decision: 'approve' | 'reject') => {
      if (!found || busy) return;
      setBusy(true);
      resolveApproval(controller, found.id, found.view, { decision }).catch(
        () => {
          // It could not go from here: the card in Row-Bot still can.
          setBusy(false);
          setFound(null);
        },
      );
    },
    [controller, found, busy],
  );
  return found
    ? {
        words: actionWords(found.view),
        whole: !approvalSays(found.view),
        answers: answerWords(found.view),
        busy,
        decide,
      }
    : null;
}
