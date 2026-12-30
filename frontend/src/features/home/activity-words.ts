import type { KnowledgeMemoryChange } from '../../api/types';
import type { KnowledgeDreamState } from './KnowledgeHome';
import type { DreamJournalEntry } from './MonitorHome';
import { plural } from './home-format';

/** One Dream Cycle run, as Monitor's journal records it. */
export type KnowledgeDreamRun = Pick<
  DreamJournalEntry,
  | 'timestamp'
  | 'summary'
  | 'merges'
  | 'enrichments'
  | 'inferred_relations'
  | 'errors'
  | 'replaced'
  | 'links_weakened'
  | 'links_removed'
  | 'insights'
  | 'prepared'
>;

/** What a row says, and the stored values it stands for (for support). */
export type ActivityWords = {
  title: string;
  /** Said after the time: counts, or who did it. */
  meta: string[];
  lines: string[];
  details: string[];
};

export const newestFirst = (runs: readonly KnowledgeDreamRun[] = []) =>
  [...runs].sort((left, right) =>
    right.timestamp.localeCompare(left.timestamp),
  );

/** Which part of a run went wrong, by how Dream Cycle records it. */
const DREAM_PROBLEMS: readonly [RegExp, string][] = [
  [
    /^Skipped: memory could not be backed up/i,
    "Your memories couldn't be backed up first. Dream Cycle tries again the next night.",
  ],
  [/^Compare error/i, "Some repeated memories couldn't be compared."],
  [/^Enrich error/i, "Some memories couldn't be filled in."],
  [/^Infer error/i, "Some memories couldn't be linked."],
  [/^Decay error/i, "Old links couldn't be cleared."],
  [
    /^(?:Insights?\b|Snapshot collection|JSON parse error)/i,
    "New insights couldn't be written.",
  ],
  [/^Preparing tomorrow/i, "Tomorrow couldn't be prepared."],
  [
    /^Saved knowledge (?:has pending projection|projection) repair/i,
    "Some changes haven't reached search yet.",
  ],
];

const unique = (values: string[]) => [...new Set(values)];

/** "Skipped — waits for 20 saved memories; …" as a sentence of its own. */
function skippedBecause(summary: string) {
  const reason = /^Skipped\s*[—–:-]\s*(.+)$/i
    .exec(summary.replace(/; prepared \d+ for tomorrow$/, ''))?.[1]
    ?.trim();
  return reason
    ? `${reason.charAt(0).toUpperCase()}${reason.slice(1).replace(/\.$/, '')}.`
    : '';
}

/** A Dream Cycle run in a person's words. */
export function dreamRunWords(run: KnowledgeDreamRun): ActivityWords {
  const tidied = [
    run.merges.length && plural(run.merges.length, 'merge'),
    run.replaced &&
      plural(
        run.replaced,
        'replaced by a newer memory',
        'replaced by newer memories',
      ),
    run.enrichments.length &&
      plural(run.enrichments.length, 'memory filled in', 'memories filled in'),
    run.inferred_relations.length &&
      plural(run.inferred_relations.length, 'new link'),
    run.links_weakened &&
      plural(run.links_weakened, 'old link', 'old links') + ' weakened',
    run.links_removed &&
      plural(run.links_removed, 'old link', 'old links') + ' removed',
  ].filter((item): item is string => Boolean(item));
  const also = [
    run.insights && plural(run.insights, 'new insight'),
    run.prepared && `${run.prepared} prepared for tomorrow`,
  ].filter((item): item is string => Boolean(item));
  const problems = unique(
    run.errors.map(
      (error) =>
        DREAM_PROBLEMS.find(([pattern]) => pattern.test(error))?.[1] ??
        'Something went wrong.',
    ),
  );
  const skipped = skippedBecause(run.summary);
  return {
    title: tidied.length
      ? 'Tidied up'
      : problems.length
        ? "Couldn't finish"
        : 'Nothing to tidy',
    meta: [
      ...tidied,
      ...also,
      ...(tidied.length && problems.length
        ? [plural(problems.length, 'problem')]
        : []),
    ],
    lines: problems.length ? problems : skipped ? [skipped] : [],
    details: unique([run.summary, ...run.errors].filter(Boolean)),
  };
}

/**
 * What to say of Dream Cycle: how the run started here ended, once the journal
 * has it as its newest run, in the words of its row (`listed`).
 */
export function dreamSays(
  dream: KnowledgeDreamState,
  runs?: readonly KnowledgeDreamRun[],
): { text: string; listed: boolean } {
  const newest = dream.summary ? newestFirst(runs)[0] : undefined;
  if (!newest || newest.summary !== dream.summary)
    return { text: dream.message, listed: false };
  const { title, meta, lines } = dreamRunWords(newest);
  return {
    text: [
      `${title}${meta.length ? `: ${meta.join(', ')}` : ''}.`,
      ...lines,
    ].join(' '),
    listed: true,
  };
}

/** What the log calls a memory that has since been deleted. */
const UNNAMED = 'Saved memory';
const isCode = (value: string) => /^[a-z0-9]+(?:_[a-z0-9]+)*$/.test(value);

/** The memories a change was about; ones deleted since have no name to show. */
function changedMemories(item: KnowledgeMemoryChange) {
  const named = item.subjects.filter((subject) => subject !== UNNAMED);
  const total = item.subjects.length + item.additional_subjects;
  if (!total) return '';
  if (!named.length) return plural(total, 'memory', 'memories');
  if (item.action === 'supersede' && named.length === 2)
    return `${named[0]} → ${named[1]}`;
  const more = total - named.length;
  return `${named.join(', ')}${more ? ` +${more} more` : ''}`;
}

function statusChange(item: KnowledgeMemoryChange, byPerson: boolean) {
  if (item.reason === 'Hold for review undone')
    return 'You undid a hold for review';
  switch (item.new_status) {
    case 'needs_review':
      return byPerson ? 'You held this for review' : 'Waiting for your review';
    case 'archived':
      return byPerson ? 'You archived this' : 'Archived';
    case 'superseded':
      return 'Replaced by a newer memory';
    case 'active':
      return byPerson ? 'You brought this back' : 'Back in use';
    default:
      return 'Memory changed';
  }
}

function changeTitle(item: KnowledgeMemoryChange, byPerson: boolean) {
  switch (item.action) {
    case 'user_modified':
      // Adding, editing, restoring and marking as reviewed are all recorded so.
      return item.reason === 'manual_memory_tool_update'
        ? 'Changed in a chat'
        : 'You added or changed this';
    case 'changed_in_chat':
      return 'Changed in a chat';
    case 'set_status':
      return statusChange(item, byPerson);
    case 'supersede':
      if (byPerson) return 'You replaced this with a newer memory';
      return item.actor === 'dream_cycle'
        ? 'Dream Cycle replaced this with a newer memory'
        : 'Replaced by a newer memory';
    case 'review':
      return "You approved a review's changes";
    case 'review_undo':
      return 'You undid a review';
    case 'import':
      return 'You imported memories';
    case 'import_undo':
      return 'You undid an import';
    case 'forgotten_by_source':
      return /document$/.test(item.reason)
        ? 'You forgot what a document taught'
        : 'You forgot what a chat taught';
    case 'forget_undone':
      return 'You brought back forgotten memories';
    case 'forget_copy_deleted':
      return 'You deleted the copy kept for Undo';
    case 'wiki_import':
      return 'You changed this in your vault';
    default:
      return 'Memory changed';
  }
}

/** Reasons worth a line: an import's source, or why a memory waits for review. */
function changeReason(item: KnowledgeMemoryChange) {
  if (!item.reason || isCode(item.reason)) return '';
  return item.action === 'import' ||
    (item.action === 'set_status' &&
      item.new_status === 'needs_review' &&
      item.actor !== 'manual')
    ? item.reason
    : '';
}

/** A change to saved memory in a person's words. */
export function memoryChangeWords(item: KnowledgeMemoryChange): ActivityWords {
  return {
    title: changeTitle(item, item.actor === 'manual'),
    meta: [],
    lines: [changedMemories(item), changeReason(item)].filter(Boolean),
    details: [
      [
        item.action,
        item.actor && `by ${item.actor}`,
        (item.old_status || item.new_status) &&
          `${item.old_status || 'unknown'} → ${item.new_status || 'unknown'}`,
        item.reason,
      ]
        .filter(Boolean)
        .join(' · '),
    ],
  };
}
