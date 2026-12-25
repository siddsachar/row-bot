import { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { LibraryBig } from 'lucide-react';
import { clientError } from '../../api/errors';
import type {
  DocumentKeepReceipt,
  DocumentKeepReview,
  ErrorAction,
} from '../../api/types';
import { useOptionalRuntime, useRuntime } from '../../runtime';
import { AppLink } from '../../ui/app-link';
import { useDialogFooter } from '../../ui/dialog-footer';
import { useOverlay } from '../../ui/overlays';
import { Button, ErrorState, IconButton } from '../../ui/primitives';
import ErrorFix from '../shell/ErrorFix';
import { modelRefName } from '../shell/model-choices';
import { KNOWLEDGE_DOCUMENTS_HREF } from './document-words';
import { whereItReads, whoGetsIt, whoMakesItSearchable } from './reading-place';

/** The files Knowledge can keep: the server refuses any other. */
const KEEPABLE = /\.(pdf|docx|txt|md|html?|epub)$/i;

/** Whether Knowledge can keep a file with this name. */
export const canKeep = (name: string) => KEEPABLE.test(name);

type Depth = 'read' | 'search';

/**
 * What Read all takes, before anything starts (H2): "About 40 reads with
 * qwen3.8:27b on this computer." Then, when it leaves here, who gets it.
 */
export function readCostWords(review: DocumentKeepReview) {
  if (!review.chat) return [];
  const where = whereItReads(review.chat);
  const reader = whoGetsIt(review.chat);
  const reads = review.reads ?? 0;
  const lines = [
    `About ${reads.toLocaleString('en-US')} ${reads === 1 ? 'read' : 'reads'} with ${modelRefName(review.chat.model_ref)}${where && ` ${where}`}.`,
  ];
  if (reader)
    lines.push(
      `Reading it all sends the document to ${reader}${review.chat.execution_location === 'remote' ? '' : ', and may cost money'}.`,
    );
  return lines;
}

const pageOf = (id: string | null | undefined) =>
  id
    ? `${KNOWLEDGE_DOCUMENTS_HREF}&doc=${encodeURIComponent(id)}`
    : KNOWLEDGE_DOCUMENTS_HREF;

/** A line on where the document is now, and its page. */
function Placed({
  words,
  documentId,
}: {
  words: string;
  documentId?: string | null;
}) {
  const overlay = useOverlay();
  return (
    <p role="status">
      {words}{' '}
      <AppLink to={pageOf(documentId)} onClick={() => overlay.close()}>
        Open it in Knowledge
      </AppLink>
    </p>
  );
}

function placedWords(receipt: DocumentKeepReceipt, depth: Depth) {
  if (receipt.processing === 'duplicate') return 'Already in Knowledge.';
  if (receipt.processing !== 'admitted')
    return "It's in Knowledge, but reading didn't start. You can start it there.";
  return depth === 'read'
    ? 'Row-Bot is reading it. Its page shows how far it is.'
    : 'Row-Bot is making it searchable.';
}

const STATE_WORDS: Partial<Record<DocumentKeepReview['state'], string>> = {
  in_knowledge: 'Already in Knowledge.',
  adding: 'Row-Bot is already adding it.',
};

/**
 * Keep in Knowledge (H2): one look at what it takes, then one press. The
 * press covers the model it names; nothing runs before it.
 */
export function KeepInKnowledge({
  conversation,
  reference,
  reason,
}: {
  conversation: string;
  reference: string;
  /** Why it is offered: the file is longer than the chat's model sees. */
  reason?: string;
}) {
  const { controller } = useRuntime();
  const overlay = useOverlay();
  const footer = useDialogFooter(true);
  const [review, setReview] = useState<DocumentKeepReview | null>(null);
  const [receipt, setReceipt] = useState<DocumentKeepReceipt | null>(null);
  const [depth, setDepth] = useState<Depth>('read');
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<{
    message: string;
    action?: ErrorAction;
  } | null>(null);
  // The press that wasn't answered: checked again, never sent as a new one.
  const [unsure, setUnsure] = useState('');
  const look = useRef<AbortController | null>(null);
  const read = useCallback(() => {
    look.current?.abort();
    const abort = new AbortController();
    look.current = abort;
    setReview(null);
    setProblem(null);
    controller.reviewDocumentKeep(conversation, reference, abort.signal).then(
      (value) => {
        if (!abort.signal.aborted) setReview(value);
      },
      (error) => {
        if (abort.signal.aborted) return;
        const { message, action } = clientError(error);
        setProblem({ message, action: action ?? undefined });
      },
    );
  }, [controller, conversation, reference]);
  useEffect(() => {
    read();
    return () => look.current?.abort();
  }, [read]);

  const settle = (value: DocumentKeepReceipt) => {
    if (value.status === 'completed') {
      setUnsure('');
      setReceipt(value);
    } else setUnsure(value.command_id);
  };
  // What came of a press that ended in an error. Its receipt knows: none at
  // all means nothing was kept, so the file is looked at afresh.
  const find = async (command: string, message = '') => {
    try {
      settle(await controller.documentKeepReceipt(conversation, command));
    } catch (error) {
      if (clientError(error).code !== 'document_upload_unavailable') {
        setUnsure(command);
        return;
      }
      setUnsure('');
      read();
      if (message) setProblem({ message });
    }
  };
  const keep = async (how: Depth) => {
    if (busy || !review?.review_id) return;
    const command_id = crypto.randomUUID();
    setBusy(true);
    setDepth(how);
    setProblem(null);
    try {
      settle(
        await controller.executeDocumentKeep({
          command_id,
          type: 'document.keep',
          payload: {
            conversation_id: conversation,
            attachment_ref: reference,
            depth: how,
            review_id: review.review_id,
          },
        }),
      );
    } catch (error) {
      await find(command_id, clientError(error).message);
    } finally {
      setBusy(false);
    }
  };
  const check = async () => {
    setBusy(true);
    await find(unsure);
    setBusy(false);
  };

  const ready =
    review?.state === 'ready' && !!review.review_id && !receipt && !unsure;
  const searchable =
    review?.embedding && whoMakesItSearchable(review.embedding);
  const actions = (
    <>
      <Button onClick={() => overlay.close()}>
        {receipt || (review && !ready) ? 'Close' : 'Cancel'}
      </Button>
      {ready && (
        <>
          <Button
            variant={review.memory_off ? 'primary' : undefined}
            disabled={busy}
            onClick={() => void keep('search')}
          >
            Only make it searchable
          </Button>
          {!review.memory_off && (
            <Button
              variant="primary"
              disabled={busy}
              onClick={() => void keep('read')}
            >
              Read all
            </Button>
          )}
        </>
      )}
      {unsure && (
        <Button variant="primary" disabled={busy} onClick={() => void check()}>
          Check again
        </Button>
      )}
      {!review && problem && (
        <Button variant="primary" onClick={read}>
          Try again
        </Button>
      )}
    </>
  );
  return (
    <div className="keep-in-knowledge" aria-busy={busy || undefined}>
      {problem && (
        <ErrorState
          title="It wasn't kept"
          action={problem.action && <ErrorFix action={problem.action} />}
        >
          {problem.message}
        </ErrorState>
      )}
      {unsure ? (
        <p role="alert">
          Row-Bot couldn&apos;t confirm it was kept. Check again before keeping
          it once more.
        </p>
      ) : receipt ? (
        <Placed
          words={placedWords(receipt, depth)}
          documentId={receipt.document_id}
        />
      ) : !review ? (
        !problem && <p className="muted">Looking at the file…</p>
      ) : STATE_WORDS[review.state] ? (
        <Placed
          words={STATE_WORDS[review.state]!}
          documentId={review.document_id}
        />
      ) : !ready ? (
        <p>
          {review.state === 'no_text'
            ? 'Row-Bot found no text in this file. A scanned document needs its text recognised first.'
            : "Row-Bot couldn't read this file. It may be damaged or need a password."}
        </p>
      ) : (
        <>
          {reason && <p>{reason}</p>}
          {review.memory_off ? (
            <p>Memory is off, so Row-Bot only makes it searchable.</p>
          ) : (
            <p>
              <strong>Read all</strong> has Row-Bot read every page, write a
              summary you can check, and remember what it learns.{' '}
              {readCostWords(review).join(' ')}
            </p>
          )}
          <p>
            <strong>Only make it searchable</strong> lets any chat find passages
            in it. No model reads it, and there is no summary.
          </p>
          {searchable && (
            <p>
              {review.memory_off ? 'Its' : 'Either way, its'} text goes to{' '}
              {searchable} to make it searchable.
            </p>
          )}
        </>
      )}
      {footer ? (
        createPortal(actions, footer)
      ) : (
        <div className="keep-in-knowledge-actions">{actions}</div>
      )}
    </div>
  );
}

/**
 * The icon button that opens it, on one of a chat's files. Shown only for a
 * document Knowledge can keep.
 */
export function KeepInKnowledgeButton({
  reference,
  name,
  reason,
  className,
}: {
  reference: string;
  name: string;
  reason?: string;
  className?: string;
}) {
  const controller = useOptionalRuntime()?.controller;
  const overlay = useOverlay();
  const conversation = reference.slice(0, reference.lastIndexOf(':'));
  if (!controller || !conversation || !canKeep(name)) return null;
  return (
    <IconButton
      size="sm"
      className={className}
      label={`Keep ${name} in Knowledge`}
      hint="Keep in Knowledge"
      onClick={() =>
        overlay.open({
          title: `Keep ${name} in Knowledge?`,
          description: 'Any chat can then use it, not just this one.',
          content: (
            <KeepInKnowledge
              conversation={conversation}
              reference={reference}
              reason={reason}
            />
          ),
        })
      }
    >
      <LibraryBig size={16} aria-hidden />
    </IconButton>
  );
}
