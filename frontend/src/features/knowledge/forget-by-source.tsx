import { useCallback } from 'react';
import { Eraser } from 'lucide-react';
import { clientError } from '../../api/errors';
import type {
  KnowledgeForgetSource,
  KnowledgeMaintenanceReview,
} from '../../api/types';
import type { MenuAction } from '../../ui/primitives';
import { useOverlay } from '../../ui/overlays';
import { useRuntime } from '../../runtime';
import './forget-by-source.css';

const memories = (count: number) =>
  count === 1 ? '1 memory' : `${count} memories`;
const links = (count: number) => (count === 1 ? '1 link' : `${count} links`);

/** What the review found, in the dialog under its question (5.6 F2). */
export function ForgetReviewDetails({
  review,
  from,
}: {
  review: KnowledgeMaintenanceReview;
  from: string;
}) {
  const subjects = review.subjects ?? [];
  const more = review.entity_count - subjects.length;
  const kept = review.kept_elsewhere_count ?? 0;
  const unrecorded = review.unrecorded_count ?? 0;
  return (
    <div className="forget-review">
      {subjects.length > 0 && (
        <ul aria-label="Memories to forget">
          {subjects.map((subject, index) => (
            <li key={`${index}-${subject}`}>{subject}</li>
          ))}
          {more > 0 && <li>and {more} more</li>}
        </ul>
      )}
      {kept > 0 && (
        <p>
          {kept === 1
            ? `1 memory first learned elsewhere and updated ${from} stays.`
            : `${kept} memories first learned elsewhere and updated ${from} stay.`}
        </p>
      )}
      {unrecorded > 0 && (
        <p>
          {unrecorded === 1
            ? '1 memory saved by Row-Bot before 5.6 doesn’t record its chat.'
            : `${unrecorded} memories saved by Row-Bot before 5.6 don’t record their chat.`}
        </p>
      )}
    </div>
  );
}

/**
 * Forget what Row-Bot learned from one chat or one document: the count comes
 * first, the reviewed command runs it, and the notice offers Undo. A source
 * Row-Bot learned nothing from says so and asks nothing.
 */
export function useForgetBySource(): (
  source: KnowledgeForgetSource,
  opener?: HTMLElement | null,
) => Promise<void> {
  const { controller } = useRuntime();
  const overlay = useOverlay();
  return useCallback(
    async (source, opener) => {
      const from = source.kind === 'chat' ? 'in this chat' : 'by this document';
      const learned =
        source.kind === 'chat' ? 'from this chat' : 'from this document';
      let review: KnowledgeMaintenanceReview;
      try {
        review = await controller.reviewKnowledgeMaintenance({
          action: 'knowledge.forget_source',
          // The review reads the source's own revision; no catalog is asked.
          catalog_revision: '0'.repeat(64),
          targets: [],
          source,
        });
      } catch (cause) {
        overlay.notify(
          `Could not count what Row-Bot learned ${learned}: ${clientError(cause).message}`,
          'danger',
        );
        return;
      }
      const count = review.entity_count;
      const linkCount = review.link_count ?? 0;
      if (count === 0 && linkCount === 0) {
        const unrecorded = review.unrecorded_count ?? 0;
        overlay.notify(
          `Row-Bot hasn’t learned anything ${learned}.` +
            (source.kind === 'chat' && unrecorded > 0
              ? unrecorded === 1
                ? ' 1 memory saved by Row-Bot before 5.6 doesn’t record its chat.'
                : ` ${unrecorded} memories saved by Row-Bot before 5.6 don’t record their chat.`
              : ''),
        );
        return;
      }
      const what = count > 0 ? memories(count) : links(linkCount);
      overlay.open({
        kind: 'alert',
        title: `Forget ${what} Row-Bot learned ${learned}?`,
        description:
          (count > 0 && linkCount > 0
            ? `This also forgets ${links(linkCount)} learned there. `
            : '') +
          'Row-Bot won’t recall them again. A copy is kept for 30 days so you can bring them back, then it’s deleted.',
        content: <ForgetReviewDetails review={review} from={from} />,
        confirmLabel: `Forget ${what}`,
        returnFocusTo: opener ?? null,
        onConfirm: () => {
          overlay.close();
          const commandId = crypto.randomUUID();
          void controller
            .executeKnowledgeMaintenance({
              command_id: commandId,
              type: 'knowledge.forget_source',
              payload: {
                catalog_revision: review.catalog_revision,
                targets: [],
                action_digest: review.action_digest,
                review_id: review.review_id,
                source,
              },
            })
            .then(
              (receipt) => {
                if (receipt.status === 'rejected') {
                  overlay.notify(
                    receipt.code === 'knowledge_changed'
                      ? `What Row-Bot learned ${learned} changed, so nothing was forgotten. Try again.`
                      : 'Nothing was forgotten.',
                    'warning',
                  );
                  return;
                }
                const gone = receipt.deleted_count ?? receipt.deleted.length;
                const goneLinks = receipt.links_deleted_count ?? 0;
                overlay.notify(
                  `Forgot ${gone > 0 ? memories(gone) : links(goneLinks)} ${learned}.`,
                  undefined,
                  {
                    label: 'Undo',
                    onAction: () =>
                      void controller.undoKnowledgeForget(commandId).then(
                        () =>
                          overlay.notify(`Brought back what was forgotten.`),
                        (cause: unknown) =>
                          overlay.notify(clientError(cause).message, 'danger'),
                      ),
                  },
                );
              },
              (cause: unknown) =>
                overlay.notify(clientError(cause).message, 'danger'),
            );
        },
      });
    },
    [controller, overlay],
  );
}

/**
 * "Forget what Row-Bot learned from this chat", an item for a chat's menu;
 * null in an incognito chat, which Row-Bot never learns from.
 */
export function useForgetChatMenu(): (conversation: {
  id: string;
  incognito?: boolean;
}) => MenuAction | null {
  const forget = useForgetBySource();
  return useCallback(
    (conversation) =>
      !conversation.id || conversation.incognito
        ? null
        : {
            label: 'Forget what Row-Bot learned from this chat…',
            icon: <Eraser size={16} />,
            onSelect: (opener) =>
              void forget({ kind: 'chat', id: conversation.id }, opener),
          },
    [forget],
  );
}
