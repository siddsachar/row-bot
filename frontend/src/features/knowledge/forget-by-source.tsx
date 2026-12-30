import { useCallback, useEffect, useState, useSyncExternalStore } from 'react';
import { Eraser, Undo2 } from 'lucide-react';
import { clientError } from '../../api/errors';
import type {
  KnowledgeForgetCopy,
  KnowledgeForgetSource,
  KnowledgeMaintenanceReview,
} from '../../api/types';
import { Button, type MenuAction } from '../../ui/primitives';
import { useOverlay } from '../../ui/overlays';
import { useRuntime } from '../../runtime';
import { useBackgroundReady } from '../../shell-settled';
import { AppLink } from '../../ui/app-link';
import { named, VaultLeaves } from './vault-leaves';
import {
  CHAT_SETTLED_MS,
  chatShown,
  watchChatShown,
} from '../../api/read-place';
import './forget-by-source.css';

const memories = (count: number) =>
  count === 1 ? '1 memory' : `${count} memories`;
const links = (count: number) => (count === 1 ? '1 link' : `${count} links`);
const day = (iso: string) =>
  new Date(iso).toLocaleDateString(undefined, {
    day: 'numeric',
    month: 'long',
  });
const COPIES_KEY = 'forget-copies';
const REVIEW_KEY = 'forget-review';

// A forget, a bring back or a deleted copy: what each chat's menu shows is read again.
const copiesChanged = new Set<() => void>();
const announceCopies = () => copiesChanged.forEach((read) => read());
/** Tells when memories were forgotten or brought back here; returns how to stop. */
export function watchForgotten(read: () => void): () => void {
  copiesChanged.add(read);
  return () => {
    copiesChanged.delete(read);
  };
}

type Kept = {
  status: 'loading' | 'ready' | 'failed';
  copies: KnowledgeForgetCopy[];
};
const LOADING: Kept = { status: 'loading', copies: [] };

/**
 * The kept copies of a source's forgets that can still be brought back. A read
 * that failed says so: it never passes for "nothing is kept".
 */
function useForgetCopies(
  source: KnowledgeForgetSource | null,
  /** Read once it has been on show this long (ms). */
  settle = 0,
): Kept {
  const { controller } = useRuntime();
  const kind = source?.kind;
  const id = source?.id;
  const key = kind && id ? `${kind}:${id}` : '';
  const [found, setFound] = useState<{ key: string; kept: Kept }>({
    key: '',
    kept: LOADING,
  });
  useEffect(() => {
    if (!kind || !id) return;
    let live = true;
    const read = () =>
      void controller.knowledgeForgetCopies({ kind, id }).then(
        (page) => {
          if (live)
            setFound({
              key: `${kind}:${id}`,
              kept: { status: 'ready', copies: page.copies },
            });
        },
        () => {
          if (live)
            setFound({
              key: `${kind}:${id}`,
              kept: { status: 'failed', copies: [] },
            });
        },
      );
    const timer = settle ? window.setTimeout(read, settle) : 0;
    if (!settle) read();
    copiesChanged.add(read);
    return () => {
      live = false;
      window.clearTimeout(timer);
      copiesChanged.delete(read);
    };
  }, [controller, kind, id, settle]);
  return found.key === key ? found.kept : LOADING;
}

type KeptMemory = NonNullable<KnowledgeMaintenanceReview['kept']>[number];

/** What the person knows a memory by, where a chat renamed it, and whether its earlier words are still there. */
function known({ called_before, put_back }: KeptMemory) {
  const says = [
    called_before && `called “${called_before}” before`,
    put_back && 'earlier words can be put back',
  ].filter(Boolean);
  return says.length > 0 && ` (${says.join('; ')})`;
}

/** Memories by name, each a link that opens it in Knowledge. */
export function MemoryLinks({
  label,
  items,
  count,
  onOpen,
}: {
  label: string;
  items: readonly KeptMemory[];
  count: number;
  onOpen: () => void;
}) {
  return (
    <ul aria-label={label}>
      {items.map((item) => (
        <li key={item.entity_id}>
          <AppLink
            to={`/?tab=knowledge&memory=${encodeURIComponent(item.entity_id)}`}
            onClick={onOpen}
          >
            {item.subject || 'A memory'}
          </AppLink>
          {known(item)}
        </li>
      ))}
      {count > items.length && <li>and {count - items.length} more</li>}
    </ul>
  );
}

/**
 * The memories a forget leaves, by name (U121, U122): what this source added
 * may still be in them, so each opens to be edited or deleted; and those whose
 * "Put it back" goes with the forget, to be opened first.
 */
export function ForgetKept({
  review,
  forgets,
  onOpen,
}: {
  review: KnowledgeMaintenanceReview;
  /** Whether anything is about to be forgotten. */
  forgets: boolean;
  onOpen: () => void;
}) {
  const kept = review.kept ?? [];
  const count = review.kept_elsewhere_count ?? 0;
  const chat = review.source?.kind !== 'document';
  const beside = review.put_back_elsewhere ?? [];
  const offers = [...kept, ...beside].filter((item) => item.put_back).length;
  const one = count === 1;
  return (
    <>
      {count > 0 && (
        <div className="forget-kept">
          <p>
            {one ? '1 memory stays' : `${count} memories stay`}, because{' '}
            {one ? 'it wasn’t' : 'they weren’t'} learned only{' '}
            {chat ? 'in this chat' : 'from this document'}. What{' '}
            {chat ? 'this chat' : 'it'} added may still be in{' '}
            {one ? 'it' : 'them'}. Open {one ? 'it' : 'one'} to edit or delete
            it:
          </p>
          <MemoryLinks
            label="Memories that stay"
            items={kept}
            count={count}
            onOpen={onOpen}
          />
        </div>
      )}
      {forgets && offers > 0 && (
        <div className="forget-kept">
          <p>
            Row-Bot also lets go of the earlier words it kept for “Put it back”.
            If you want them, open the memory and put them back first
            {beside.length > 0 ? ':' : '.'}
          </p>
          {beside.length > 0 && (
            <MemoryLinks
              label="Memories with earlier words"
              items={beside}
              count={beside.length}
              onOpen={onOpen}
            />
          )}
        </div>
      )}
    </>
  );
}

/** What the review found, in the dialog under its question (5.6 F2); also for removing a document, which deletes. */
export function ForgetReviewDetails({
  review,
  gone = 'forgotten',
  onOpen,
}: {
  review: KnowledgeMaintenanceReview;
  gone?: 'forgotten' | 'deleted';
  /** A named memory was opened: the dialog closes. */
  onOpen: () => void;
}) {
  const subjects = review.subjects ?? [];
  const more = review.entity_count - subjects.length;
  const returning = review.returning ?? [];
  const returningCount = review.returning_count ?? 0;
  const unrecorded = review.unrecorded_count ?? 0;
  return (
    <div className="forget-review">
      {subjects.length > 0 && (
        <ul
          aria-label={
            gone === 'deleted' ? 'Memories to delete' : 'Memories to forget'
          }
        >
          {subjects.map((subject, index) => (
            <li key={`${index}-${subject}`}>{subject}</li>
          ))}
          {more > 0 && <li>and {more} more</li>}
        </ul>
      )}
      {returningCount > 0 && (
        <p>
          {returningCount === 1
            ? 'Row-Bot uses this memory again, because what replaced it goes: '
            : 'Row-Bot uses these memories again, because what replaced them goes: '}
          {named(returning, returningCount)}.
        </p>
      )}
      <ForgetKept review={review} forgets onOpen={onOpen} />
      {unrecorded > 0 && (
        <p>
          {unrecorded === 1
            ? '1 memory saved by Row-Bot before 5.6 doesn’t record its chat.'
            : `${unrecorded} memories saved by Row-Bot before 5.6 don’t record their chat.`}
        </p>
      )}
      <VaultLeaves leaves={review.vault} gone={gone} />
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
      const kept = review.kept_elsewhere_count ?? 0;
      const close = () => overlay.dismiss(REVIEW_KEY);
      if (count === 0 && linkCount === 0 && kept > 0) {
        // Nothing to forget, but not nothing learned: say where it may be.
        overlay.open({
          key: REVIEW_KEY,
          kind: 'dialog',
          title: `Nothing was learned only ${source.kind === 'chat' ? 'in this chat' : 'from this document'}`,
          description: 'So there is nothing Row-Bot can forget by itself.',
          content: (
            <div className="forget-review">
              <ForgetKept review={review} forgets={false} onOpen={close} />
            </div>
          ),
          returnFocusTo: opener ?? null,
        });
        return;
      }
      if (count === 0 && linkCount === 0) {
        const unrecorded = review.unrecorded_count ?? 0;
        overlay.notify(
          // Also true right after a forget, when it did learn something (U102).
          `Row-Bot has nothing to forget ${learned}.` +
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
        key: REVIEW_KEY,
        kind: 'alert',
        title: `Forget ${what} Row-Bot learned ${learned}?`,
        description:
          (count > 0 && linkCount > 0
            ? `This also forgets ${links(linkCount)} learned there. `
            : '') +
          (count + linkCount === 1
            ? 'Row-Bot won’t recall it again. A copy is kept for 30 days so you can bring it back, then it’s deleted.'
            : 'Row-Bot won’t recall them again. A copy is kept for 30 days so you can bring them back, then it’s deleted.'),
        content: <ForgetReviewDetails review={review} onOpen={close} />,
        confirmLabel: `Forget ${what}`,
        returnFocusTo: opener ?? null,
        onConfirm: () => {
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
                        () => {
                          announceCopies();
                          overlay.notify(`Brought back what was forgotten.`);
                        },
                        (cause: unknown) =>
                          overlay.notify(clientError(cause).message, 'danger'),
                      ),
                  },
                );
                announceCopies();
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

/** One kept copy: what it holds in numbers, until when, and its two choices. */
function KeptCopy({
  copy,
  learned,
  onProblem,
}: {
  copy: KnowledgeForgetCopy;
  learned: string;
  onProblem: (message: string) => void;
}) {
  const { controller } = useRuntime();
  const overlay = useOverlay();
  const [busy, setBusy] = useState(false);
  const what =
    copy.forgotten_count > 0
      ? memories(copy.forgotten_count)
      : links(copy.link_count);
  const done = (message: string) => {
    announceCopies();
    overlay.dismiss(COPIES_KEY);
    overlay.notify(message);
  };
  const failed = (cause: unknown) => {
    setBusy(false);
    const error = clientError(cause);
    // Gone since it was listed: the dialog and the menu stop offering it.
    if (error.code === 'knowledge_undo_expired') announceCopies();
    // Said in the dialog: a notice waits until it closes.
    onProblem(error.message);
  };
  const deleteNow = () => {
    setBusy(true);
    onProblem('');
    void controller.deleteKnowledgeForgetCopy(copy.command_id).then(
      ({ stays, stays_count, away, away_count }) =>
        done(
          // Never "deleted" while a vault folder that isn't connected still has a copy.
          (away.length > 0
            ? `The ${what} forgotten ${learned} can’t be brought back now. These wiki vault folders aren’t connected: ${named(away, away_count)}. The copies there go once they are back, except from articles with edits you haven’t synced.`
            : `Deleted the copy of ${what} forgotten ${learned}.`) +
            (stays.length > 0
              ? ` Still in your vault: ${named(stays, stays_count)}.`
              : ''),
        ),
      failed,
    );
  };
  // What stays in the wiki vault is read first, so the question names it.
  const askToDelete = async (opener: HTMLElement) => {
    setBusy(true);
    onProblem('');
    try {
      const { vault } = await controller.knowledgeForgetCopy(copy.command_id);
      setBusy(false);
      overlay.open({
        kind: 'alert',
        title: 'Delete the copy now?',
        description: `The ${what} forgotten ${learned}${copy.forgotten_at ? ` on ${day(copy.forgotten_at)}` : ''} can’t be brought back after this.`,
        content: vault ? (
          <div className="forget-review">
            <VaultLeaves leaves={vault} gone="forgotten" />
          </div>
        ) : undefined,
        confirmLabel: 'Delete the copy',
        returnFocusTo: opener,
        onConfirm: deleteNow,
      });
    } catch (cause) {
      failed(cause);
    }
  };
  return (
    <li className="forget-copy">
      <p>
        <strong>{what}</strong> forgotten{' '}
        {copy.forgotten_at && copy.keep_until
          ? `on ${day(copy.forgotten_at)}. The copy is kept until ${day(copy.keep_until)}.`
          : `${learned}.`}
      </p>
      <div className="forget-copy-actions">
        <Button
          variant="primary"
          disabled={busy}
          onClick={() => {
            setBusy(true);
            onProblem('');
            void controller
              .undoKnowledgeForget(copy.command_id)
              .then(() => done(`Brought back ${what} ${learned}.`), failed);
          }}
        >
          Bring back {what}
        </Button>
        <Button
          variant="ghost"
          disabled={busy}
          onClick={(event) => void askToDelete(event.currentTarget)}
        >
          Delete the copy now
        </Button>
      </div>
    </li>
  );
}

function KeptCopies({ source }: { source: KnowledgeForgetSource }) {
  const { status, copies } = useForgetCopies(source);
  const [problem, setProblem] = useState('');
  const learned =
    source.kind === 'chat' ? 'from this chat' : 'from this document';
  if (status === 'loading') return <p>Looking for what is kept…</p>;
  if (status === 'failed')
    return (
      <p role="alert">
        Could not check what is kept. Close this and try again.
      </p>
    );
  if (copies.length === 0 && !problem)
    return <p>Nothing forgotten {learned} is kept to bring back.</p>;
  return (
    <>
      {copies.length > 0 && (
        <ul className="forget-copies" aria-label="Kept copies">
          {copies.map((copy) => (
            <KeptCopy
              key={copy.command_id}
              copy={copy}
              learned={learned}
              onProblem={setProblem}
            />
          ))}
        </ul>
      )}
      {problem && (
        <p className="forget-problem" role="alert">
          {problem}
        </p>
      )}
    </>
  );
}

/**
 * Bring back what was forgotten from one chat or document, for the 30 days its
 * copy is kept, or delete that copy now so it is gone today.
 */
export function useBringBackForgotten(): (
  source: KnowledgeForgetSource,
  opener?: HTMLElement | null,
) => void {
  const overlay = useOverlay();
  return useCallback(
    (source, opener) =>
      overlay.open({
        key: COPIES_KEY,
        title: `Bring back what Row-Bot forgot ${source.kind === 'chat' ? 'from this chat' : 'from this document'}?`,
        description:
          'Row-Bot keeps a copy of what was forgotten for 30 days, then deletes it. You can delete it sooner.',
        content: <KeptCopies source={source} />,
        footer: false,
        returnFocusTo: opener ?? null,
      }),
    [overlay],
  );
}

/**
 * A chat menu's items: "Forget what Row-Bot learned from this chat", and,
 * while a copy of an earlier forget is kept, "Bring back what Row-Bot forgot".
 * None in an incognito chat, which Row-Bot never learns from. With no
 * *conversationId* (the chat list's rows) nothing is read for the second.
 */
export function useForgetChatMenu(
  conversationId: string | null,
): (conversation: { id: string; incognito?: boolean }) => MenuAction[] {
  const forget = useForgetBySource();
  const bringBack = useBringBackForgotten();
  // The menu is closed on the first screen, so its read never competes with it.
  const ready = useBackgroundReady();
  const shown = useSyncExternalStore(watchChatShown, () =>
    chatShown(conversationId),
  );
  const { copies } = useForgetCopies(
    ready && shown && conversationId
      ? { kind: 'chat', id: conversationId }
      : null,
    CHAT_SETTLED_MS,
  );
  const kept = copies.length > 0;
  return useCallback(
    (conversation) => {
      if (!conversation.id || conversation.incognito) return [];
      const source: KnowledgeForgetSource = {
        kind: 'chat',
        id: conversation.id,
      };
      const items: MenuAction[] = [
        {
          label: 'Forget what Row-Bot learned from this chat…',
          icon: <Eraser size={16} />,
          onSelect: (opener) => void forget(source, opener),
        },
      ];
      if (kept && conversation.id === conversationId)
        items.push({
          label: 'Bring back what Row-Bot forgot from this chat…',
          icon: <Undo2 size={16} />,
          onSelect: (opener) => bringBack(source, opener),
        });
      return items;
    },
    [forget, bringBack, kept, conversationId],
  );
}
