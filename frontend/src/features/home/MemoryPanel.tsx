import { useCallback, useMemo, useState } from 'react';
import {
  Archive,
  ArchiveRestore,
  ArrowLeft,
  ArrowRight,
  FolderOutput,
  GitMerge,
  Pencil,
  Trash2,
} from 'lucide-react';
import { Button, Disclosure, IconButton } from '../../ui/primitives';
import { Drawer } from '../../ui/overlays';
import { humanizeToken } from '../../ui/format';
import { sourceWords } from './KnowledgeList';
import type { KnowledgeLifecycleAction } from './KnowledgeReview';
import type { KnowledgeGraphNode, MemorySummary } from './KnowledgeHome';
import { memoryTierLabel } from './MemoriesView';
import { When, plural } from './home-format';
import MemoryProvenance, {
  type LoadMemoryProvenance,
} from './MemoryProvenance';
import EarlierVersion, { type EarlierVersionService } from './EarlierVersion';
import UnaskedChanges, {
  type UnaskedChangesService,
} from '../knowledge/UnaskedChanges';

export type KnowledgeNodeRelation = {
  relation_type: string;
  direction?: string;
  peer_id?: string;
  peer_subject?: string;
};

export type KnowledgeNodeDetail = {
  id: string;
  revision?: string;
  subject: string;
  description?: string;
  entity_type?: string;
  source?: string;
  updated_at?: string;
  relation_count?: number;
  status?: string;
  tier?: string;
  confidence?: number | null;
  aliases?: string[];
  tags?: string[];
  relations?: KnowledgeNodeRelation[];
  source_context?: string[];
  source_bucket?: string;
  source_label?: string;
  /** The projects whose chats or documents taught it; none is general. */
  project_ids?: string[] | null;
  created_at?: string;
  last_user_modified_at?: string;
  last_evolved_at?: string;
  last_recalled_at?: string;
  recall_count?: number | null;
  review_reason?: string;
  superseded_by?: string;
  evidence?: string[];
  evidence_count?: number;
  can_archive?: boolean;
  can_restore?: boolean;
  can_resolve?: boolean;
};

/** A memory's detail as it is being read. */
export type MemoryDetailRecord = {
  state: 'loading' | 'ready' | 'error';
  value?: KnowledgeNodeDetail;
  error?: string;
};

/**
 * What the panel asks of Home. Knowledge's props include these, and the shell
 * hands them over whole, so a new one is added here and in Home only.
 */
export type MemoryPanelServices = {
  /** Project names by id: a memory learned in a project's chats shows and filters by it. */
  projectNames?: Readonly<Record<string, string>>;
  onEdit: (id: string) => void;
  /** Open the editor's relations and replacement for this memory. */
  onMerge?: (id: string) => void;
  /** Review, confirm and delete one memory; resolves once it is gone. */
  onDelete?: (id: string, subject: string) => Promise<boolean>;
  /** Archive, restore or mark reviewed at the revision shown; true once done. */
  onLifecycle?: (
    id: string,
    revision: string,
    action: KnowledgeLifecycleAction,
    subject: string,
  ) => Promise<boolean>;
  onOpenConversation?: (id: string) => void;
  /** Where a memory came from and where it was used (5.6 F1). */
  loadProvenance?: LoadMemoryProvenance;
  /** What a kept copy says of a memory and the memory doesn't any more (U50). */
  earlier?: EarlierVersionService;
  /** What a chat's update of a memory changed unasked (U92). */
  unasked?: UnaskedChangesService;
};

/** "thread id: abc" lines from the detail's source context. */
function contextValue(lines: readonly string[] | undefined, key: string) {
  const line = lines?.find((item) => item.startsWith(`${key}: `));
  return line ? line.slice(key.length + 2).trim() : '';
}

/** A memory known by id alone (a connection, the newer memory). */
function byId(id: string, subject = ''): MemorySummary {
  return { id, subject, entity_type: '', description: '', updated_at: '' };
}

/** The selected memory: what it says, where it came from, its connections. */
export default function MemoryPanel({
  services,
  container,
  memory,
  detail,
  onClose,
  onOpenMemory,
  onReload,
}: {
  services: MemoryPanelServices;
  /** The stage the panel slides over. */
  container: HTMLElement;
  memory: KnowledgeGraphNode | null;
  detail: MemoryDetailRecord | undefined;
  onClose: () => void;
  /** Open another memory: a connection, or the one that replaces this. */
  onOpenMemory: (memory: MemorySummary) => void;
  /** Read the memory again: after a change, or when its read failed. */
  onReload: (id: string) => Promise<void>;
}) {
  const { projectNames, onEdit, onMerge, onDelete, onLifecycle } = services;
  const { onOpenConversation, loadProvenance } = services;
  const [changing, setChanging] = useState(false);
  // A long summary opened stays open for that memory only.
  const [summaryOpenFor, setSummaryOpenFor] = useState<string | null>(null);
  const summaryOpen = Boolean(memory) && summaryOpenFor === memory?.id;
  const value = detail?.state === 'ready' ? detail.value : undefined;
  // "Where it came from" says it better: the Source fact is for a memory that
  // has none there, or whose provenance can't be read.
  const [origin, setOrigin] = useState({ id: '', known: false });
  const noteOrigin = useCallback(
    (id: string, known: boolean) => setOrigin({ id, known }),
    [],
  );
  const showSource =
    !loadProvenance ||
    detail?.state === 'error' ||
    (origin.id === memory?.id && !origin.known);
  const source = memory
    ? sourceWords(
        value?.source_bucket ?? memory.source,
        value?.source_label ?? memory.source_label,
      )
    : '';
  const sourceLink = (
    <SourceLink
      context={detail?.value?.source_context}
      onOpenConversation={onOpenConversation}
    />
  );

  async function changeLifecycle(action: KnowledgeLifecycleAction) {
    if (!onLifecycle || !memory || !value?.revision) return;
    const id = memory.id;
    setChanging(true);
    try {
      await onLifecycle(
        id,
        value.revision,
        action,
        value.subject || memory.subject,
      );
      // Show the memory as it is now, also after a refusal: it may have
      // changed since it was read.
      await onReload(id);
    } finally {
      setChanging(false);
    }
  }

  return (
    <Drawer
      open={Boolean(memory)}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      container={container}
      title={detail?.value?.subject ?? memory?.subject ?? ''}
      description={
        memory
          ? `${humanizeToken(detail?.value?.entity_type ?? memory.entity_type)} · ${source}`
          : undefined
      }
      closeLabel="Close memory detail"
      className="knowledge-inspector"
      actions={
        memory && (
          <>
            <IconButton
              size="sm"
              label="Edit memory"
              onClick={() => onEdit(memory.id)}
            >
              <Pencil size={14} aria-hidden />
            </IconButton>
            {onMerge && (
              <IconButton
                size="sm"
                label="Merge or replace"
                onClick={() => onMerge(memory.id)}
              >
                <GitMerge size={14} aria-hidden />
              </IconButton>
            )}
            {onLifecycle && value?.can_archive && (
              <IconButton
                size="sm"
                label="Archive memory"
                disabled={changing}
                onClick={() => void changeLifecycle('knowledge.archive')}
              >
                <Archive size={14} aria-hidden />
              </IconButton>
            )}
            {onLifecycle && value?.can_restore && (
              <IconButton
                size="sm"
                label="Restore memory"
                disabled={changing}
                onClick={() => void changeLifecycle('knowledge.restore')}
              >
                <ArchiveRestore size={14} aria-hidden />
              </IconButton>
            )}
            {onDelete && (
              <IconButton
                size="sm"
                label="Delete memory"
                variant="danger"
                onClick={() =>
                  void onDelete(memory.id, memory.subject).then((deleted) => {
                    if (deleted) onClose();
                  })
                }
              >
                <Trash2 size={14} aria-hidden />
              </IconButton>
            )}
          </>
        )
      }
    >
      {memory && (
        <div
          className="knowledge-detail"
          aria-label="Selected memory detail"
          role="region"
        >
          {detail?.state === 'loading' && (
            <p className="home-caption" role="status">
              Loading memory detail…
            </p>
          )}
          {detail?.state === 'error' && (
            <div className="task-builder-alert" role="alert">
              <strong>Memory detail unavailable</strong>
              <p>{detail.error}</p>
              <Button
                className="small"
                onClick={() => {
                  setSummaryOpenFor(null);
                  void onReload(memory.id);
                }}
              >
                Try again
              </Button>
            </div>
          )}
          <p
            className="knowledge-detail-summary"
            data-clamped={summaryOpen ? undefined : 'true'}
          >
            {(detail?.value?.description ?? memory.description) ||
              'No description.'}
          </p>
          {(detail?.value?.description ?? memory.description).length > 420 && (
            <button
              type="button"
              className="knowledge-detail-more"
              aria-expanded={summaryOpen}
              onClick={() => setSummaryOpenFor(summaryOpen ? null : memory.id)}
            >
              {summaryOpen ? 'Show less' : 'Show more'}
            </button>
          )}
          {services.unasked && (
            <UnaskedChanges
              key={`unasked-${memory.id}`}
              id={memory.id}
              revision={value && (value.revision ?? '')}
              service={services.unasked}
              onChanged={onReload}
            />
          )}
          {services.earlier && (
            <EarlierVersion
              key={memory.id}
              id={memory.id}
              // The panel reads the detail again after a change: this stays.
              revision={value && (value.revision ?? '')}
              service={services.earlier}
              onChanged={onReload}
            />
          )}
          {value?.status === 'needs_review' && (
            <div
              className="knowledge-review-note"
              role="note"
              aria-label="Needs review"
            >
              <strong>Needs review</strong>
              {value.review_reason && <p>{value.review_reason}</p>}
              {onLifecycle && value.can_resolve && (
                <Button
                  className="small"
                  disabled={changing}
                  onClick={() => void changeLifecycle('knowledge.resolve')}
                >
                  Mark as reviewed
                </Button>
              )}
            </div>
          )}
          {value?.status === 'superseded' && value.superseded_by && (
            <p className="home-caption">
              A newer memory replaces this one.{' '}
              <button
                type="button"
                className="knowledge-caption-action"
                onClick={() => onOpenMemory(byId(value.superseded_by ?? ''))}
              >
                Open the newer memory
              </button>
            </p>
          )}
          <dl className="knowledge-detail-facts">
            <div>
              <dt>Updated</dt>
              <dd>
                <When value={detail?.value?.updated_at ?? memory.updated_at} />
              </dd>
            </div>
            {showSource && (
              <div>
                <dt>Source</dt>
                <dd>{source}</dd>
              </div>
            )}
            {value?.project_ids === null && (
              <div>
                <dt>Learned in</dt>
                <dd>Can’t be read right now</dd>
              </div>
            )}
            {!!value?.project_ids?.length && (
              <div>
                <dt>Learned in</dt>
                <dd className="knowledge-detail-project">
                  <span>
                    {value.project_ids
                      .map((id) => projectNames?.[id] ?? 'A project')
                      .join(', ')}
                  </span>
                  {onLifecycle && (
                    <IconButton
                      size="sm"
                      label="Move to general memory"
                      disabled={changing}
                      onClick={() =>
                        void changeLifecycle('knowledge.make_general')
                      }
                    >
                      <FolderOutput size={14} aria-hidden />
                    </IconButton>
                  )}
                </dd>
              </div>
            )}
            {detail?.value?.tier && (
              <div>
                <dt>Kept as</dt>
                <dd>{memoryTierLabel(detail.value.tier)}</dd>
              </div>
            )}
            {detail?.value?.status && detail.value.status !== 'active' && (
              <div>
                <dt>Status</dt>
                <dd>{humanizeToken(detail.value.status)}</dd>
              </div>
            )}
            {detail?.value?.confidence != null && (
              <div>
                <dt>Confidence</dt>
                <dd>{Math.round(detail.value.confidence * 100)}%</dd>
              </div>
            )}
          </dl>
          {loadProvenance && value ? (
            <MemoryProvenance
              id={memory.id}
              revision={value.revision ?? ''}
              load={loadProvenance}
              onOpenConversation={onOpenConversation}
              onOrigin={noteOrigin}
              fallback={sourceLink}
            />
          ) : (
            sourceLink
          )}
          {(!!detail?.value?.aliases?.length ||
            !!detail?.value?.tags?.length) && (
            <p className="knowledge-detail-chips">
              {detail?.value?.aliases?.map((alias) => (
                <span key={`alias-${alias}`} className="knowledge-chip">
                  {alias}
                </span>
              ))}
              {detail?.value?.tags?.map((tag) => (
                <span
                  key={`tag-${tag}`}
                  className="knowledge-chip"
                  data-kind="tag"
                >
                  #{tag}
                </span>
              ))}
            </p>
          )}
          <Connections
            relations={detail?.value?.relations ?? []}
            total={detail?.value?.relation_count ?? memory.relation_count}
            onOpen={(id, subject) => onOpenMemory(byId(id, subject))}
            onShowAll={onMerge ? () => onMerge(memory.id) : undefined}
          />
          {value && <MemoryRecord detail={value} />}
        </div>
      )}
    </Drawer>
  );
}

/** The conversation or document a memory was learned from. */
export function SourceLink({
  context,
  onOpenConversation,
}: {
  context: readonly string[] | undefined;
  onOpenConversation?: (id: string) => void;
}) {
  const thread = contextValue(context, 'thread id');
  const name = contextValue(context, 'thread name');
  const document = contextValue(context, 'document title');
  if (thread && onOpenConversation)
    return (
      <Button
        variant="ghost"
        className="small knowledge-source-link"
        onClick={() => onOpenConversation(thread)}
      >
        Open source conversation{name ? `: ${name}` : ''}
      </Button>
    );
  if (document)
    return <p className="home-caption">From document “{document}”</p>;
  return null;
}

function Connections({
  relations,
  total,
  onOpen,
  onShowAll,
}: {
  relations: readonly KnowledgeNodeRelation[];
  total: number;
  onOpen: (id: string, subject: string) => void;
  /** Every connection, in the editor's relations. */
  onShowAll?: () => void;
}) {
  const groups = useMemo(() => {
    const map = new Map<string, KnowledgeNodeRelation[]>();
    for (const relation of relations) {
      const key = humanizeToken(relation.relation_type) || 'Related';
      if (!map.has(key)) map.set(key, []);
      map.get(key)!.push(relation);
    }
    return [...map].sort((left, right) => right[1].length - left[1].length);
  }, [relations]);
  if (!total) return <p className="home-caption">No connections yet.</p>;
  return (
    <section className="knowledge-connections" aria-label="Connections">
      <h3>
        Connections <span className="overview-count">{total}</span>
      </h3>
      {groups.map(([label, items]) => (
        <div key={label} className="knowledge-connection-group">
          <h4>{label}</h4>
          <ul>
            {items.map((relation, index) => (
              <li key={`${relation.peer_id ?? relation.peer_subject}-${index}`}>
                <button
                  type="button"
                  className="knowledge-connection"
                  disabled={!relation.peer_id}
                  onClick={() =>
                    relation.peer_id &&
                    onOpen(relation.peer_id, relation.peer_subject ?? '')
                  }
                >
                  {relation.direction === 'incoming' ? (
                    <ArrowLeft size={12} aria-hidden />
                  ) : (
                    <ArrowRight size={12} aria-hidden />
                  )}
                  <span className="visually-hidden">
                    {relation.direction === 'incoming' ? 'from ' : 'to '}
                  </span>
                  <span>{relation.peer_subject ?? 'Related memory'}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      ))}
      {relations.length < total && (
        <p className="home-caption">
          {plural(total - relations.length, 'more connection')}.{' '}
          {onShowAll && (
            <button
              type="button"
              className="knowledge-caption-action"
              aria-label="Show all connections"
              onClick={onShowAll}
            >
              Show all
            </button>
          )}
        </p>
      )}
    </section>
  );
}

/** The memory's record: when it changed, where it came from, its evidence. */
function MemoryRecord({ detail }: { detail: KnowledgeNodeDetail }) {
  const times: [string, string | undefined][] = [
    ['Created', detail.created_at],
    ['Edited by you', detail.last_user_modified_at],
    ['Refined by Row-Bot', detail.last_evolved_at],
    ['Last recalled', detail.last_recalled_at],
  ];
  const evidence = detail.evidence ?? [];
  const context = detail.source_context ?? [];
  return (
    <Disclosure summary="Details" className="knowledge-record">
      <dl className="knowledge-detail-facts">
        <div>
          <dt>ID</dt>
          <dd title={detail.id}>{detail.id}</dd>
        </div>
        {times
          .filter(([, value]) => value)
          .map(([label, value]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>
                <When value={value} />
              </dd>
            </div>
          ))}
      </dl>
      {context.length > 0 && (
        <div className="knowledge-record-list">
          <h4>Where it came from</h4>
          <ul>
            {context.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </div>
      )}
      {evidence.length > 0 && (
        <div className="knowledge-record-list">
          <h4>Evidence</h4>
          <ul>
            {evidence.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
          {(detail.evidence_count ?? 0) > evidence.length && (
            <p className="home-caption">
              {plural(
                (detail.evidence_count ?? 0) - evidence.length,
                'more piece',
                'more pieces',
              )}{' '}
              of evidence
            </p>
          )}
        </div>
      )}
    </Disclosure>
  );
}
