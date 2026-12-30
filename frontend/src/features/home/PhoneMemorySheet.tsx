import { useEffect, useState } from 'react';
import {
  Archive,
  ArchiveRestore,
  Check,
  FolderOutput,
  GitMerge,
  Pencil,
  Trash2,
} from 'lucide-react';
import { clientError } from '../../api/errors';
import { Button } from '../../ui/primitives';
import { ModalTask } from '../../ui/overlays';
import { humanizeToken } from '../../ui/format';
import { sourceWords } from './KnowledgeList';
import type { KnowledgeLifecycleAction } from './KnowledgeReview';
import {
  SourceLink,
  type MemoryDetailRecord,
  type MemoryPanelServices,
} from './MemoryPanel';
import EarlierVersion from './EarlierVersion';
import UnaskedChanges from '../knowledge/UnaskedChanges';
import MemoryProvenance from './MemoryProvenance';
import { When, plural } from './home-format';
import type { KnowledgeHomeProps, MemorySummary } from './KnowledgeHome';

const LIST = new Intl.ListFormat('en');

/**
 * One memory on a phone: the desktop's panel as a bottom sheet. What it says,
 * where it came from and where it was used, what it links to, and what can be
 * done with it, each in words.
 */
export default function PhoneMemorySheet({
  memory,
  services,
  loadDetail,
  refreshKey,
  onOpen,
  onClose,
}: {
  memory: MemorySummary;
  services: MemoryPanelServices;
  loadDetail: KnowledgeHomeProps['loadDetail'];
  /** Changes when saved knowledge changes: the memory is read again. */
  refreshKey: string;
  /** Open another memory here: a link, or the one that replaces this. */
  onOpen: (memory: MemorySummary) => void;
  onClose: () => void;
}) {
  const { projectNames, onEdit, onMerge, onDelete, onLifecycle } = services;
  const { id } = memory;
  const [read, setRead] = useState<MemoryDetailRecord>({ state: 'loading' });
  const [again, setAgain] = useState(0);
  const [changing, setChanging] = useState(false);
  useEffect(() => {
    let left = false;
    loadDetail(id).then(
      (value) => {
        if (!left) setRead({ state: 'ready', value });
      },
      (cause: unknown) => {
        if (!left)
          setRead({ state: 'error', error: clientError(cause).message });
      },
    );
    return () => {
      left = true;
    };
  }, [again, id, loadDetail, refreshKey]);
  const value = read.value;
  const name = value?.subject || memory.subject;

  async function change(action: KnowledgeLifecycleAction) {
    if (!onLifecycle || !value?.revision) return;
    setChanging(true);
    try {
      await onLifecycle(id, value.revision, action, name);
    } finally {
      setChanging(false);
      // As it is now, also after a refusal: it may have changed since.
      setAgain((count) => count + 1);
    }
  }
  /** The editor takes the sheet's place, so one Back leaves it. */
  function leaveFor(open: (id: string) => void) {
    onClose();
    open(id);
  }

  const relations = value?.relations ?? [];
  const links = value?.relation_count ?? relations.length;
  return (
    <ModalTask
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      title={name || 'Memory'}
      description={
        [
          humanizeToken(value?.entity_type ?? memory.entity_type),
          value && sourceWords(value.source_bucket ?? '', value.source_label),
        ]
          .filter(Boolean)
          .join(' · ') || 'A saved memory'
      }
      kind="sheet"
      className="phone-memory-sheet"
    >
      {read.state === 'loading' && !memory.description && (
        <p className="home-caption" role="status">
          Loading this memory…
        </p>
      )}
      {read.state === 'error' && (
        <div className="phone-memory-sheet-alert" role="alert">
          <strong>This memory could not be read</strong>
          <p>{read.error}</p>
          <Button onClick={() => setAgain((count) => count + 1)}>
            Try again
          </Button>
        </div>
      )}
      <p className="phone-memory-sheet-words">
        {value ? value.description || 'No description.' : memory.description}
      </p>
      {services.unasked && (
        <UnaskedChanges
          key={`unasked-${id}`}
          id={id}
          revision={value && (value.revision ?? '')}
          service={services.unasked}
          onChanged={() => setAgain((count) => count + 1)}
        />
      )}
      {services.earlier && (
        <EarlierVersion
          key={id}
          id={id}
          revision={value && (value.revision ?? '')}
          service={services.earlier}
          onChanged={() => setAgain((count) => count + 1)}
        />
      )}
      {value?.status === 'needs_review' && (
        <div
          className="phone-memory-sheet-review"
          role="note"
          aria-label="Needs review"
        >
          <strong>Needs review</strong>
          {value.review_reason && <p>{value.review_reason}</p>}
          {onLifecycle && value.can_resolve && (
            <Button
              variant="secondary"
              disabled={changing}
              onClick={() => void change('knowledge.resolve')}
            >
              <Check size={16} aria-hidden />
              Mark as reviewed
            </Button>
          )}
        </div>
      )}
      {value?.status === 'archived' && (
        <p className="home-caption">
          Archived: Row-Bot keeps it but doesn’t recall it.
        </p>
      )}
      {value?.status === 'superseded' && value.superseded_by && (
        <p className="home-caption">
          A newer memory replaces this one.{' '}
          <button
            type="button"
            className="knowledge-caption-action"
            onClick={() => onOpen(known(value.superseded_by ?? ''))}
          >
            Open the newer memory
          </button>
        </p>
      )}
      {value && (
        <p className="home-caption">
          {value.project_ids === null
            ? 'Row-Bot can’t read which projects this belongs to right now'
            : value.project_ids?.length
              ? `Learned in ${LIST.format(
                  value.project_ids.map(
                    (project) => projectNames?.[project] ?? 'a project',
                  ),
                )}`
              : 'General memory'}
          {value.updated_at && (
            <>
              {value.project_ids === null ? '. Updated ' : ', updated '}
              <When value={value.updated_at} />
            </>
          )}
          .
        </p>
      )}
      {value && services.loadProvenance && (
        <MemoryProvenance
          id={id}
          revision={value.revision ?? ''}
          load={services.loadProvenance}
          onOpenConversation={services.onOpenConversation}
          fallback={
            <SourceLink
              context={value.source_context}
              onOpenConversation={services.onOpenConversation}
            />
          }
        />
      )}
      {links > 0 && (
        <section className="phone-memory-sheet-links" aria-label="Links">
          <h3>Linked to</h3>
          <ul>
            {relations.map((relation, index) => (
              <li key={`${relation.peer_id ?? ''}-${index}`}>
                <button
                  type="button"
                  disabled={!relation.peer_id}
                  onClick={() =>
                    onOpen(known(relation.peer_id!, relation.peer_subject))
                  }
                >
                  <span>{relation.peer_subject || 'Related memory'}</span>
                  <small>{humanizeToken(relation.relation_type)}</small>
                </button>
              </li>
            ))}
          </ul>
          {relations.length < links && (
            <p className="home-caption">
              {plural(links - relations.length, 'more link')}.
            </p>
          )}
        </section>
      )}
      <div
        className="phone-memory-sheet-actions"
        role="group"
        aria-label="Memory actions"
      >
        <Button variant="ghost" onClick={() => leaveFor(onEdit)}>
          <Pencil size={18} aria-hidden />
          Edit
        </Button>
        {onMerge && (
          <Button variant="ghost" onClick={() => leaveFor(onMerge)}>
            <GitMerge size={18} aria-hidden />
            Links and replacement
          </Button>
        )}
        {onLifecycle && !!value?.project_ids?.length && (
          <Button
            variant="ghost"
            disabled={changing}
            onClick={() => void change('knowledge.make_general')}
          >
            <FolderOutput size={18} aria-hidden />
            Move to general memory
          </Button>
        )}
        {onLifecycle && value?.can_archive && (
          <Button
            variant="ghost"
            disabled={changing}
            onClick={() => void change('knowledge.archive')}
          >
            <Archive size={18} aria-hidden />
            Archive
          </Button>
        )}
        {onLifecycle && value?.can_restore && (
          <Button
            variant="ghost"
            disabled={changing}
            onClick={() => void change('knowledge.restore')}
          >
            <ArchiveRestore size={18} aria-hidden />
            Restore
          </Button>
        )}
        {onDelete && (
          <Button
            variant="ghost"
            className="danger-text"
            onClick={() =>
              void onDelete(id, name).then((deleted) => {
                if (deleted) onClose();
              })
            }
          >
            <Trash2 size={18} aria-hidden />
            Delete
          </Button>
        )}
      </div>
    </ModalTask>
  );
}

/** A memory known by its id and perhaps its name; the sheet reads the rest. */
function known(id: string, subject = ''): MemorySummary {
  return { id, subject, entity_type: '', description: '', updated_at: '' };
}
