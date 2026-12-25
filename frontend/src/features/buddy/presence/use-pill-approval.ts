import { useCallback, useEffect, useState } from 'react';
import type { ClientController } from '../../../api/controller';
import type { ApprovalView } from '../../../api/types';
import {
  actionWords,
  answerWords,
  approvalCut,
  approvalSays,
  yesOrNo,
} from '../../shell/approval-inline';
import { resolveApproval } from '../../shell/resolve-approval';

/** Approve and Deny on Buddy's pill: the approval's question, and the person's answer. */
export type PillApproval = {
  words: string;
  /** All it says beside its question; the pill grows to show it. */
  says: string;
  /** The server had to cut it: the pill can't show it all, so it is approved on its card. */
  cut: boolean;
  /** The buttons' words: "Approve" and "Deny", or a download's "Download" and "Not now". */
  answers: { approve: string; reject: string };
  busy: boolean;
  decide: (decision: 'approve' | 'reject') => void;
};

/**
 * The approval computer use waits on in this chat, answered on the pill as
 * its card answers it (the nonce of the view read, bound to its revision).
 * Only one that is a plain yes or no: a payment, a price, a question or a
 * post to read in full stays on its card. Computer use sends no input at all while it waits, so nothing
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
  const [read, setRead] = useState(0);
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
      if (!abort.signal.aborted && view && yesOrNo(view))
        setFound({ id: item.id, view });
    })().catch(() => undefined);
    return () => abort.abort();
  }, [controller, conversationId, waiting, read]);
  const decide = useCallback(
    (decision: 'approve' | 'reject') => {
      if (!found || busy) return;
      setBusy(true);
      resolveApproval(controller, found.id, found.view, { decision }).catch(
        () => {
          // Nothing was answered: the request changed, or another one waits now. Read what waits and ask with that.
          setBusy(false);
          setFound(null);
          setRead((count) => count + 1);
        },
      );
    },
    [controller, found, busy],
  );
  return found
    ? {
        words: actionWords(found.view),
        says: approvalSays(found.view),
        cut: approvalCut(found.view),
        answers: answerWords(found.view),
        busy,
        decide,
      }
    : null;
}
