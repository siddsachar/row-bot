import {
  useCallback,
  useEffect,
  useEffectEvent,
  useId,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { FileText, Pin, X } from 'lucide-react';
import type {
  ProjectDocument,
  ProjectDocumentList,
  ProjectView,
} from '../../api/types';
import { clientError } from '../../api/errors';
import { lastKnown } from '../../api/behind-page';
import { useClientState, useRuntime } from '../../runtime';
import { useOverlay } from '../../ui/overlays';
import { Button, IconButton, ListSkeleton } from '../../ui/primitives';
import { KnowledgePicker } from './KnowledgePicker';
import { selectBatch, useAddAndRead } from '../knowledge/add-and-read';
import { useDocumentSettings } from '../knowledge/document-settings';
import {
  DocumentProcessingPanel,
  type DocumentProcessingOwner,
} from '../knowledge/DocumentProcessingPanel';
import { DocumentModelSetting } from '../settings/SettingsSnapshotPanels';
import {
  DocumentUploadPanel,
  type DocumentUploadOwner,
} from '../knowledge/DocumentUploadPanel';
import { KNOWLEDGE_DOCUMENTS_HREF } from '../knowledge/document-words';

const ALWAYS_HINT =
  'Always include: send it in full with every message. Best for short documents.';
const STOP_HINT = 'Stop always including: search it like the others instead.';

/**
 * Documents (5.6 P4): documents from Knowledge that this project's chats
 * search, each one optionally sent in full with every message. Added from
 * Knowledge or uploaded (through Knowledge's own upload and its review).
 */
export function ProjectDocuments({ project }: { project: ProjectView }) {
  const {
    controller,
    documentUploadOwner,
    documentQueueOwner,
    documentProcessingOwner,
  } = useRuntime();
  const overlay = useOverlay();
  const navigate = useNavigate();
  const headingId = useId();
  const [list, setList] = useState<ProjectDocumentList | null>(null);
  const [error, setError] = useState('');
  const ticket = useRef(0);
  const read = useCallback(() => {
    const mine = ++ticket.current;
    Promise.resolve()
      .then(() => controller.projectDocuments(project.id))
      .then(
        (next) => {
          if (mine !== ticket.current || !next) return;
          setList(next);
          setError('');
        },
        (cause) => {
          if (mine === ticket.current) setError(clientError(cause).message);
        },
      );
  }, [controller, project.id]);
  // Read again whenever the window's projects are: `project` is new each time
  // (projects-store). Not on the live update itself, which also comes when this
  // project is deleted, before its page is gone.
  useEffect(() => read(), [read, project]);
  // Reading that was just started, and one that ends, show here by themselves.
  const processing = documentProcessingOwner?.get();
  const readAgain = useEffectEvent(read);
  useEffect(() => {
    if (!processing) return;
    let started = processing.getSnapshot().receipt?.command_id;
    return processing.subscribe(() => {
      const { receipt } = processing.getSnapshot();
      if (receipt?.status !== 'completed' || receipt.command_id === started)
        return;
      started = receipt.command_id;
      readAgain();
    });
  }, [processing]);
  const reading = list?.items.some((item) => item.state === 'reading');
  useEffect(() => {
    if (!reading) return;
    const timer = setInterval(read, 5000);
    return () => clearInterval(timer);
  }, [reading, read]);
  // Held here, not in the upload's dialog: closing that doesn't call it off.
  const addAndRead = useAddAndRead(
    documentQueueOwner?.get(),
    processing,
    (batch) => {
      if (!processing) return;
      try {
        selectBatch(processing, batch);
      } catch {
        return; // Another one is just being started: this one waits, as its row says.
      }
      void processing.review().catch(() => undefined);
    },
  );
  /** A change: the list it returns is shown; a refusal is said in the card. */
  const change = async (operation: () => Promise<ProjectDocumentList>) => {
    const mine = ++ticket.current;
    try {
      const next = await operation();
      if (mine === ticket.current) setList(next);
      setError('');
      return true;
    } catch (cause) {
      setError(clientError(cause).message);
      return false;
    }
  };
  const items = list?.items ?? [];
  const open = !project.archived;
  const uploads = documentUploadOwner?.get();
  const addFromKnowledge = (opener: HTMLElement) =>
    overlay.open({
      title: 'Add from Knowledge',
      description: `Chats in ${project.name} search the documents you add.`,
      kind: 'dialog',
      returnFocusTo: opener,
      content: (
        <KnowledgePicker
          held={new Set(items.map((item) => item.id))}
          onAdd={async (ids) => {
            const next = await controller.addProjectDocuments(project.id, ids);
            ++ticket.current;
            setList(next);
            setError('');
            overlay.close();
          }}
        />
      ),
    });
  const upload = (opener: HTMLElement, owner: DocumentUploadOwner) =>
    overlay.open({
      title: 'Upload documents',
      description: `They're added to Knowledge and to ${project.name}.`,
      kind: 'dialog',
      returnFocusTo: opener,
      content: (
        <ProjectUpload
          owner={owner}
          processing={documentQueueOwner?.get() && processing}
          onAddAndRead={addAndRead}
          onUploaded={async (ids) => {
            try {
              const next = await controller.addProjectDocuments(
                project.id,
                ids,
              );
              ++ticket.current;
              setList(next);
              setError('');
              return '';
            } catch (cause) {
              const problem = clientError(cause).message;
              setError(problem);
              return problem;
            }
          }}
          onView={() => {
            overlay.close();
            navigate(KNOWLEDGE_DOCUMENTS_HREF);
          }}
        />
      ),
    });
  const remove = async (item: ProjectDocument) => {
    const removed = await change(() =>
      controller.removeProjectDocument(project.id, item.id),
    );
    if (!removed || !open) return;
    // It stays in Knowledge, so taking it back is one add (and its setting).
    overlay.notify(`Removed '${item.name}' from this project.`, undefined, {
      label: 'Undo',
      onAction: () =>
        void change(async () => {
          const back = await controller.addProjectDocuments(project.id, [
            item.id,
          ]);
          return item.always_include
            ? controller.updateProjectDocument(project.id, item.id, true)
            : back;
        }),
    });
  };
  const actions = open && (
    <div className="project-document-actions">
      <button
        type="button"
        className="project-text-action"
        onClick={(event) => addFromKnowledge(event.currentTarget)}
      >
        Add from Knowledge
      </button>
      {uploads && (
        <button
          type="button"
          className="project-text-action"
          onClick={(event) => upload(event.currentTarget, uploads)}
        >
          Upload
        </button>
      )}
    </div>
  );
  return (
    <section className="project-card" aria-labelledby={headingId}>
      <div className="project-section-head">
        <h2 id={headingId}>Documents</h2>
      </div>
      {!list && !error ? (
        <ListSkeleton label="Reading documents" rows={2} />
      ) : items.length ? (
        <ul className="project-documents" aria-labelledby={headingId}>
          {items.map((item) => (
            <li key={item.id}>
              <FileText size={14} aria-hidden />
              <span className="project-document-text">
                <span className="project-document-name" title={item.name}>
                  {item.name}
                </span>
                {item.state === 'waiting' ? (
                  <span className="project-document-state">
                    Not read yet ·{' '}
                    <Link to={KNOWLEDGE_DOCUMENTS_HREF}>
                      {list?.memory_off ? 'Make searchable' : 'Start reading'}
                    </Link>
                  </span>
                ) : item.state !== 'ready' ? (
                  <span className="project-document-state">
                    {item.state === 'reading'
                      ? 'Being read…'
                      : "Couldn't be read"}
                  </span>
                ) : (
                  item.always_include && (
                    <span className="project-document-state is-always">
                      Always included
                    </span>
                  )
                )}
              </span>
              {/* Its name says what pressing it does now: include it, or stop. */}
              <IconButton
                size="sm"
                label={
                  item.always_include
                    ? `Stop always including ${item.name}`
                    : `Always include ${item.name}`
                }
                hint={item.always_include ? STOP_HINT : ALWAYS_HINT}
                disabled={!open}
                className={
                  item.always_include
                    ? 'project-document-always is-on'
                    : 'project-document-always'
                }
                onClick={() =>
                  void change(() =>
                    controller.updateProjectDocument(
                      project.id,
                      item.id,
                      !item.always_include,
                    ),
                  )
                }
              >
                <Pin size={14} aria-hidden />
              </IconButton>
              <IconButton
                size="sm"
                label={`Remove ${item.name} from project`}
                className="project-document-remove"
                onClick={() => void remove(item)}
              >
                <X size={14} aria-hidden />
              </IconButton>
            </li>
          ))}
        </ul>
      ) : (
        list && (
          <p className="project-empty">
            {open
              ? 'Chats in this project search these documents. Add some from Knowledge or upload new ones.'
              : 'No documents.'}
          </p>
        )
      )}
      {items.some((item) => item.always_include) && (
        <p className="project-hint">
          Always-included documents go in full with every message, as far as the
          model&rsquo;s window allows; the rest are searched.
        </p>
      )}
      {error && (
        <p className="project-error" role="alert">
          {error}{' '}
          {!list && (
            <Button variant="ghost" onClick={read}>
              Try again
            </Button>
          )}
        </p>
      )}
      {(list || !error) && actions}
    </section>
  );
}

/**
 * Upload: Knowledge's own upload, review and all. Each upload that lands
 * while it is open (or that was on its way when it closed) joins the project.
 */
function ProjectUpload({
  owner,
  onUploaded,
  onView,
  processing,
  onAddAndRead,
}: {
  owner: DocumentUploadOwner;
  processing?: DocumentProcessingOwner;
  onAddAndRead: (batchId: string, mayRead: boolean) => void;
  /** Adds the uploaded documents to the project; what went wrong, or ''. */
  onUploaded: (ids: string[]) => Promise<string>;
  onView: () => void;
}) {
  const { session } = owner;
  const [problem, setProblem] = useState('');
  const settings = useDocumentSettings();
  const models =
    lastKnown(useClientState('handshake', 'lastHandshake'))?.models ?? [];
  const modelControl = settings.documents && settings.mutation && (
    <DocumentModelSetting
      snapshot={settings.documents}
      mutation={settings.mutation}
      models={models}
    />
  );
  // The upload this dialog asked to be read: another one's review isn't shown here.
  const [asked, setAsked] = useState('');
  const uploaded = useRef(onUploaded);
  useEffect(() => {
    uploaded.current = onUploaded;
  });
  useEffect(() => {
    // An upload that finished before this opened isn't this project's.
    let handled = session.getSnapshot().receipt?.command_id ?? '';
    const check = () => {
      const receipt = session.getSnapshot().receipt;
      if (
        receipt?.status !== 'completed' ||
        !receipt.files?.length ||
        receipt.command_id === handled
      )
        return false;
      handled = receipt.command_id;
      void uploaded
        .current(receipt.files.map((file) => file.id))
        .then(setProblem);
      return true;
    };
    const stop = session.subscribe(check);
    return () => {
      stop();
      if (!session.isPending()) return;
      // Closed while the files were on their way: they join once they land.
      const later = session.subscribe(() => {
        if (check() || !session.isPending()) later();
      });
    };
  }, [session]);
  return (
    <>
      <DocumentUploadPanel
        owner={owner}
        onView={onView}
        memoryOff={settings.memoryOff}
        modelControl={modelControl}
        onAddAndProcess={
          processing &&
          ((id) => {
            setAsked(id);
            onAddAndRead(id, !settings.memoryOff);
          })
        }
      />
      {processing && asked && (
        <Reading
          owner={processing}
          batchId={asked}
          model={settings.documents?.processing_model ?? ''}
          modelControl={models.some((model) => model.available) && modelControl}
        />
      )}
      {problem && (
        <p className="project-error" role="alert">
          {problem}
        </p>
      )}
    </>
  );
}

/** How the upload is read, or the one question before a cloud model gets it. */
function Reading({
  owner,
  batchId,
  model,
  modelControl,
}: {
  owner: DocumentProcessingOwner;
  batchId: string;
  model: string;
  modelControl: ReactNode;
}) {
  const state = useSyncExternalStore(owner.subscribe, owner.getSnapshot);
  if (state.selection?.batchId !== batchId) return null;
  if (state.receipt?.status === 'completed')
    return (
      <p role="status" className="project-hint">
        Row-Bot is working on it. You can close this.
      </p>
    );
  return (
    <DocumentProcessingPanel
      owner={owner}
      model={model}
      modelControl={modelControl}
    />
  );
}
