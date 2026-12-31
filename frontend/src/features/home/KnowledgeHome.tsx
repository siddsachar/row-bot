/**
 * Home › Knowledge: the tab's entry (Home loads it as its own chunk) and the
 * types its parts share. `KnowledgeShell` puts the tab together:
 * - `MemoriesView`: the graph and the list, their filters and legend;
 * - `MemoryPanel`: the selected memory;
 * - `KnowledgeDocuments`: the documents view;
 * - `PhoneKnowledge`: Knowledge on a phone.
 */
import type {
  EntitySummary,
  EntitySummaryPage,
  KnowledgeMemoryChangePage,
  KnowledgeRecallPage,
} from '../../api/types';
import type { ReactNode } from 'react';
import type { KnowledgeDreamRun } from './activity-words';
import type { KnowledgeNodeDetail, MemoryPanelServices } from './MemoryPanel';

export { default } from './KnowledgeShell';
export type { KnowledgeNodeDetail, KnowledgeNodeRelation } from './MemoryPanel';

export type KnowledgeStatus =
  'active' | 'needs_review' | 'superseded' | 'archived';
export type KnowledgeTier = 'core' | 'semantic' | 'episodic' | 'resource';

export type KnowledgeGraphNode = {
  id: string;
  revision: string;
  subject: string;
  description: string;
  entity_type: string;
  source: string;
  updated_at: string;
  relation_count: number;
  orphan: boolean;
  is_user: boolean;
  status: KnowledgeStatus;
  tier: KnowledgeTier;
  /** The app an imported memory came from ("ChatGPT"). */
  source_label?: string;
  /** The projects whose chats or documents taught it; none is general, null while they can't be read. */
  project_ids?: string[] | null;
};

export type KnowledgeGraphEdge = {
  id: string;
  source_id: string;
  target_id: string;
  relation_type: string;
  updated_at: string;
};

export type KnowledgeGraphSnapshot = {
  schema_version: 1;
  availability: 'available' | 'missing' | 'unavailable' | 'corrupt';
  revision: string;
  nodes: KnowledgeGraphNode[];
  edges: KnowledgeGraphEdge[];
  total_entities: number;
  total_relations: number;
  shown_entities: number;
  shown_relations: number;
  truncated: boolean;
  center_id: string | null;
  entity_types: string[];
  sources: string[];
  /** Every saved memory's status, not only the shown ones. */
  status_counts: Partial<Record<KnowledgeStatus, number>>;
  /**
   * The scope it was read for: '' everything, 'general' or a project's id. The
   * memories, links and totals above are its own; the rest is every memory's.
   */
  project: string;
  /** Every saved memory. */
  saved_entities: number;
  /** How many memories each project has. */
  project_counts: Readonly<Record<string, number>>;
  /** Memories in no scope: which projects they belong to can't be read now. */
  left_out: number;
};

/** A read of every saved memory, or a scope's (search, the review queue). */
export type KnowledgeMemoryQuery = {
  query?: string;
  status?: KnowledgeStatus;
  /** '' everything, 'general' or a project's id. */
  project?: string;
  entityType?: string;
  source?: string;
};

/** Knowledge's views; Memories shows as a graph or a list. */
export type KnowledgeView =
  'graph' | 'list' | 'documents' | 'review' | 'activity';

/** What is known of a memory opened from outside the loaded map. */
export type MemorySummary = Pick<
  EntitySummary,
  'id' | 'subject' | 'entity_type' | 'description' | 'updated_at'
>;

export type KnowledgeDreamState = {
  available: boolean;
  enabled: boolean;
  state: 'idle' | 'reviewing' | 'running' | 'success' | 'error';
  message: string;
  /** The stored summary of a run started here, once it ended: finds its row. */
  summary?: string;
};

/**
 * What Home gives Knowledge. The memory panel's own needs (edit, merge,
 * delete, lifecycle, the source conversation) are `MemoryPanelServices`, so
 * the panel can grow without the shell passing each new one on.
 */
export type KnowledgeHomeProps = MemoryPanelServices & {
  snapshot: KnowledgeGraphSnapshot | null;
  /** Open filtered to one project's memories (a project page's link). */
  initialProject?: string;
  /** The scope chosen: the snapshot is read for it when not all is loaded. */
  onScopeChange?: (project: string) => void;
  /** Open on this view (a link); otherwise the last one chosen, or Graph. */
  initialView?: KnowledgeView;
  /** Open Documents on this document (a link: ?tab=knowledge&doc=<id>). */
  initialDocument?: string;
  /** Open a document's own page (C2), or close it: the address says which. */
  onDocument?: (id: string | null) => void;
  /** Open this memory (a link: ?tab=knowledge&memory=<id>) once the map is read. */
  initialMemory?: string;
  /** The memory the link named is open: the address can forget it. */
  onMemoryOpened?: () => void;
  loading: boolean;
  error: string;
  reload: () => void;
  loadDetail: (id: string) => Promise<KnowledgeNodeDetail>;
  /** Add memory: opens a blank knowledge editor. */
  onAdd?: () => void;
  /** Import memories: what other assistants know, reviewed before it is saved. */
  onImport?: () => void;
  /** Documents: the files Row-Bot searches and learns from. */
  onDocuments?: () => void;
  /** Review's clean-up suggestions: keep, merge, rewrite or remove, approved in a list. */
  cleanUp?: ReactNode;
  /** Clean-up suggestions wait for an answer: Review doesn't say all is settled. */
  cleanUpWaiting?: boolean;
  /** The search status pill (the search model's state, one line and its action). */
  searchStatus?: ReactNode;
  /** ⋯ › Export memories: those of the scope chosen ('' is every memory). */
  onExportMemories?: (scope: string) => void;
  /** ⋯ › Memory & documents settings. */
  onMemorySettings?: () => void;
  /** ⋯ › Search model settings. */
  onSearchSettings?: () => void;
  /** Review, confirm and delete up to 100 memories at once. */
  onDeleteMany?: (
    memories: { id: string; subject: string }[],
  ) => Promise<boolean>;
  /** Search and review the whole saved library, not only what is loaded. */
  listMemories?: (
    query: KnowledgeMemoryQuery,
    cursor?: string,
    signal?: AbortSignal,
  ) => Promise<EntitySummaryPage>;
  loadRecalls?: (signal?: AbortSignal) => Promise<KnowledgeRecallPage>;
  loadChangeLog?: (signal?: AbortSignal) => Promise<KnowledgeMemoryChangePage>;
  /** True once every memory up to the server limit is loaded. */
  showingAll?: boolean;
  onShowAll?: () => void;
  dream: KnowledgeDreamState;
  dreamLastRun?: string | null;
  /** Monitor's Dream Cycle journal, listed in Activity. */
  dreamRuns?: readonly KnowledgeDreamRun[];
  onDream: () => void | Promise<void>;
};
