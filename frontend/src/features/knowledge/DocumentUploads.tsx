import { formatBytes } from '../shell/MediaPreview';
import { useId, useState, useSyncExternalStore, type ReactNode } from 'react';
import { Check, FileUp, Plus, X } from 'lucide-react';
import { Button, ErrorState, IconButton } from '../../ui/primitives';
import { MAY_BE_SAVED } from '../../api/behind-page';
import { clientError } from '../../api/errors';
import { plural } from '../home/home-format';
import { useTouchFirst } from '../../ui/use-media';

export type DocumentUploadFile = { name: string; size_bytes: number };
export type DocumentUploadReview = {
  review_id: string;
  action: 'document.upload';
  files: DocumentUploadFile[];
  file_count: number;
  total_bytes: number;
  intent_digest: string;
  processing: 'paused';
  provider_work: false;
};
export type DocumentUploadCommand = {
  command_id: string;
  type: 'document.upload';
  payload: { files: DocumentUploadFile[]; review_id: string };
};
export type DocumentUploadReceipt = {
  command_id: string;
  status: 'completed' | 'partial' | 'rejected';
  code?: string;
  batch_id?: string;
  processing?: 'paused';
  files?: (DocumentUploadFile & {
    id: string;
    status: 'queued' | 'skipped_duplicate';
  })[];
};
export type DocumentUploadTransport = {
  review(files: DocumentUploadFile[]): Promise<DocumentUploadReview>;
  upload(
    command: DocumentUploadCommand,
    files: readonly File[],
  ): Promise<DocumentUploadReceipt>;
  receipt(commandId: string): Promise<DocumentUploadReceipt>;
};
type State = {
  files: readonly File[];
  review: DocumentUploadReview | null;
  receipt: DocumentUploadReceipt | null;
  busy: boolean;
  pending: boolean;
  revoked: boolean;
  error: string;
};
const maximum = 256 * 1024 * 1024;
function metadata(files: readonly File[]): DocumentUploadFile[] {
  if (
    !files.length ||
    files.length > 50 ||
    files.some(
      (file) =>
        !file.name ||
        file.name.length > 256 ||
        /[\\/]/.test(file.name) ||
        Array.from(file.name).some(
          (character) => character.charCodeAt(0) < 32,
        ) ||
        !/\.(pdf|docx|txt|md|html?|epub)$/i.test(file.name) ||
        !Number.isSafeInteger(file.size) ||
        file.size <= 0 ||
        file.size > maximum,
    )
  )
    throw new Error('invalid_document_upload');
  return files.map((file) => ({ name: file.name, size_bytes: file.size }));
}

/** Root retains this session and original File references until auth loss. */
export function createDocumentUploadsSession(
  transport: DocumentUploadTransport,
  guard: () => void,
  newId: () => string = () => crypto.randomUUID(),
) {
  let state: State = {
    files: [],
    review: null,
    receipt: null,
    busy: false,
    pending: false,
    revoked: false,
    error: '',
  };
  type Attempt = {
    command: DocumentUploadCommand;
    review: DocumentUploadReview;
    files: readonly File[];
  };
  // Retain the current exact original; settled history lives in server receipts.
  // Never keep unreachable historical payloads or File references here.
  let attempt: Attempt | null = null;
  let epoch = 0;
  let operation: Promise<unknown> | null = null;
  const listeners = new Set<() => void>();
  const emit = (patch: Partial<State>) => {
    state = { ...state, ...patch };
    listeners.forEach((listener) => listener());
  };
  function authority(ticket = epoch) {
    if (ticket !== epoch || state.revoked)
      throw new Error('authentication_required');
    guard();
  }
  async function read<T>(callback: () => Promise<T>) {
    const ticket = epoch;
    authority(ticket);
    const result = await callback();
    authority(ticket);
    return result;
  }
  async function run<T>(callback: () => Promise<T>, recovery = false) {
    authority();
    if (operation || (state.pending && !recovery))
      throw new Error('document_upload_pending');
    const ticket = epoch;
    emit({ busy: true, error: '' });
    const promise = Promise.resolve().then(callback);
    operation = promise;
    try {
      return await promise;
    } catch (error) {
      if (ticket === epoch)
        emit({
          error: state.pending
            ? "Row-Bot couldn't confirm the upload. Check again before adding more."
            : clientError(error).message,
        });
      throw error;
    } finally {
      if (operation === promise) operation = null;
      if (ticket === epoch) emit({ busy: false });
    }
  }
  function accept(receipt: DocumentUploadReceipt) {
    if (
      !attempt ||
      receipt.command_id !== attempt.command.command_id ||
      !['completed', 'partial', 'rejected'].includes(receipt.status)
    )
      throw new Error('document_upload_receipt_mismatch');
    if (receipt.status === 'completed') {
      if (
        receipt.batch_id !==
          `client_${attempt.command.command_id.replaceAll('-', '')}` ||
        receipt.processing !== 'paused' ||
        !receipt.files ||
        receipt.files.length !== attempt.command.payload.files.length ||
        receipt.files.some(
          (file, index) =>
            !/^upload_[a-f0-9]{32}$/.test(file.id) ||
            !['queued', 'skipped_duplicate'].includes(file.status) ||
            file.name !== attempt!.command.payload.files[index].name ||
            file.size_bytes !==
              attempt!.command.payload.files[index].size_bytes,
        ) ||
        new Set(receipt.files.map((file) => file.id)).size !==
          receipt.files.length
      )
        throw new Error('document_upload_receipt_mismatch');
    }
    emit({
      receipt,
      pending: receipt.status === 'partial',
      review: receipt.status === 'partial' ? state.review : null,
    });
  }
  return {
    getSnapshot: () => state,
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    isPending: () => state.busy || state.pending,
    select(files: readonly File[]) {
      authority();
      if (operation || state.pending)
        throw new Error('document_upload_pending');
      try {
        metadata(files);
        emit({
          files: Object.freeze([...files]),
          review: null,
          receipt: null,
          error: '',
        });
      } catch (error) {
        emit({
          // An old Word file says what to do with it (H1's words).
          error: files.some((file) => /\.doc$/i.test(file.name))
            ? "Old Word files (.doc) can't be read. Open it in Word, save it as .docx (Word Document), and add that file instead."
            : 'Choose up to 50 files Row-Bot can read, none empty and each up to 256 MB.',
        });
        throw error;
      }
    },
    review: () =>
      run(async () => {
        const files = metadata(state.files);
        const review = await read(() => transport.review(files));
        if (
          review.action !== 'document.upload' ||
          !review.review_id ||
          !review.intent_digest ||
          review.processing !== 'paused' ||
          review.provider_work !== false ||
          review.file_count !== files.length ||
          review.total_bytes !==
            files.reduce((total, file) => total + file.size_bytes, 0) ||
          JSON.stringify(review.files) !== JSON.stringify(files)
        )
          throw new Error('document_upload_review_mismatch');
        emit({ review: structuredClone(review), receipt: null });
      }),
    confirm: () =>
      run(async () => {
        if (
          !state.review ||
          JSON.stringify(metadata(state.files)) !==
            JSON.stringify(state.review.files)
        )
          throw new Error('document_upload_review_required');
        const command: DocumentUploadCommand = {
          command_id: newId(),
          type: 'document.upload',
          payload: {
            files: structuredClone(state.review.files),
            review_id: state.review.review_id,
          },
        };
        attempt = {
          command,
          review: structuredClone(state.review),
          files: state.files,
        };
        emit({ pending: true });
        accept(
          await read(() =>
            transport.upload(structuredClone(command), attempt!.files),
          ),
        );
      }),
    async start() {
      await this.review();
      await this.confirm();
    },
    refresh: () =>
      run(async () => {
        if (!attempt) throw new Error('document_upload_command_required');
        accept(
          await read(() => transport.receipt(attempt!.command.command_id)),
        );
      }, true),
    /** The files stay chosen; an upload that waited for its answer is let go of, never sent again by itself. */
    signedOut() {
      epoch += 1;
      operation = null;
      attempt = null;
      emit({
        review: null,
        receipt: null,
        busy: false,
        pending: false,
        error: state.pending ? MAY_BE_SAVED : '',
      });
    },
    purge() {
      epoch += 1;
      attempt = null;
      emit({
        files: [],
        review: null,
        receipt: null,
        busy: false,
        pending: false,
        revoked: true,
        error: '',
      });
    },
  };
}
export type DocumentUploadsSession = ReturnType<
  typeof createDocumentUploadsSession
>;

export function DocumentUploads({
  session,
  modelControl,
  onAddAndProcess,
  onView,
  compact = false,
  memoryOff = false,
}: {
  session: DocumentUploadsSession;
  /** The "Read documents with" choice, shown beside the actions (F26). */
  modelControl?: ReactNode;
  /** Opens processing for the batch just added: "Add and read" (F26). */
  onAddAndProcess?: (batchId: string) => void;
  /** Shows the added batch in Your documents. */
  onView?: () => void;
  /** One line to tap, for a phone whose documents are what counts. */
  compact?: boolean;
  /** Memory is off: files are only made searchable, so nothing here promises reading. */
  memoryOff?: boolean;
}) {
  const state = useSyncExternalStore(session.subscribe, session.getSnapshot);
  const inputId = useId();
  const touch = useTouchFirst();
  const [dragging, setDragging] = useState(false);
  const disabled = state.busy || state.pending || state.revoked;
  const invoke = (callback: () => Promise<unknown>) => {
    void callback().catch(() => undefined);
  };
  const choose = (files: readonly File[]) => {
    try {
      session.select(files);
    } catch {
      /* Session exposes the recoverable error. */
    }
  };
  // One list: chosen files turn into one "added" line once the upload lands (F26).
  const added = state.receipt?.status === 'completed' ? state.receipt : null;
  const [processing, setProcessing] = useState<'' | 'read' | 'search'>('');
  const add = (andProcess: boolean) =>
    invoke(async () => {
      setProcessing(!andProcess ? '' : memoryOff ? 'search' : 'read');
      await session.start();
      const receipt = session.getSnapshot().receipt;
      if (andProcess && receipt?.status === 'completed' && receipt.batch_id)
        onAddAndProcess?.(receipt.batch_id);
    });
  const duplicates =
    added?.files?.filter((file) => file.status === 'skipped_duplicate')
      .length ?? 0;
  // The same file twice is one document (U87).
  const count = (added?.files?.length ?? state.files.length) - duplicates;
  const one = count === 1;
  return (
    <section
      aria-label="Document uploads"
      className="document-uploads"
      data-setting-anchor="document-upload"
    >
      <div
        className="document-dropzone"
        data-compact={compact ? 'true' : undefined}
        data-dragging={dragging ? 'true' : undefined}
        data-disabled={disabled ? 'true' : undefined}
        onDragEnter={(event) => {
          if (disabled || !event.dataTransfer.types.includes('Files')) return;
          event.preventDefault();
          setDragging(true);
        }}
        onDragOver={(event) => {
          if (disabled || !event.dataTransfer.types.includes('Files')) return;
          event.preventDefault();
          event.dataTransfer.dropEffect = 'copy';
        }}
        onDragLeave={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget as Node))
            setDragging(false);
        }}
        onDrop={(event) => {
          event.preventDefault();
          setDragging(false);
          if (disabled) return;
          choose(Array.from(event.dataTransfer.files));
        }}
      >
        <span className="settings-row-icon" aria-hidden>
          <FileUp size={16} aria-hidden />
        </span>
        <div className="document-dropzone-text">
          <strong>{touch ? 'Add files' : 'Drop files here'}</strong>
          <small>
            {compact
              ? 'PDF, Word, EPUB… up to 256 MB'
              : 'PDF, Word, text, Markdown, web pages or EPUB · up to 256 MB each. Spreadsheets go in a chat.'}
          </small>
        </div>
        {compact ? (
          <Plus size={18} aria-hidden />
        ) : (
          <label htmlFor={inputId} className="button document-dropzone-choose">
            Choose files…
          </label>
        )}
        <input
          id={inputId}
          aria-label="Choose documents"
          className="document-dropzone-input"
          type="file"
          multiple
          accept=".pdf,.docx,.txt,.md,.html,.htm,.epub"
          disabled={disabled}
          onChange={(event) => choose(Array.from(event.target.files ?? []))}
        />
      </div>
      {state.files.length > 0 && !added && (
        <ul className="document-staged-files" aria-label="Selected documents">
          {state.files.map((file, index) => (
            <li key={`${index}:${file.name}`}>
              <span>
                {file.name} · {formatBytes(file.size)}
              </span>
              <IconButton
                size="sm"
                label={`Don't add ${file.name}`}
                disabled={disabled}
                onClick={() =>
                  choose(state.files.filter((_, other) => other !== index))
                }
              >
                <X size={14} aria-hidden />
              </IconButton>
            </li>
          ))}
        </ul>
      )}
      {state.error && (
        <ErrorState title="Upload needs attention">{state.error}</ErrorState>
      )}
      {state.files.length > 0 && !added && (
        <div className="document-add-actions">
          {!memoryOff && modelControl}
          <div className="action-cluster">
            {onAddAndProcess && (
              <Button
                variant="primary"
                disabled={disabled}
                onClick={() => add(true)}
              >
                {memoryOff ? 'Add and make searchable' : 'Add and read'}
              </Button>
            )}
            <Button
              variant={onAddAndProcess ? 'ghost' : 'primary'}
              disabled={disabled}
              onClick={() => add(false)}
            >
              {onAddAndProcess ? 'Add only' : 'Add documents'}
            </Button>
          </div>
        </div>
      )}
      {state.pending && (
        <Button
          disabled={state.busy || state.revoked}
          onClick={() => invoke(session.refresh)}
        >
          Check again
        </Button>
      )}
      {added ? (
        <p role="status" className="document-added">
          <Check size={15} aria-hidden />
          <span>
            {count
              ? `${plural(count, 'document')} added`
              : 'Nothing new to add'}
            {duplicates > 0 && ` (${duplicates} already in your documents)`}
            {!count
              ? '.'
              : memoryOff
                ? processing
                  ? `. Memory is off, so Row-Bot only makes ${one ? 'it' : 'them'} searchable, below.`
                  : `. ${one ? 'It waits' : 'They wait'} until you choose Make searchable.`
                : processing === 'search'
                  ? `. Memory is on now, so choose below whether Row-Bot reads ${one ? 'it' : 'them'}.`
                  : processing
                    ? '. Reading starts below, unless a cloud model needs your OK or memory is off.'
                    : one
                      ? '. It waits until you start reading it.'
                      : '. They wait until you start reading them.'}
          </span>
          {onView && (
            <Button variant="ghost" className="settings-link" onClick={onView}>
              Show in the list
            </Button>
          )}
        </p>
      ) : (
        state.receipt && (
          <p role="status">
            {state.receipt.status === 'partial'
              ? "Row-Bot couldn't confirm the upload yet."
              : "The files weren't added. Try again."}
          </p>
        )
      )}
    </section>
  );
}
