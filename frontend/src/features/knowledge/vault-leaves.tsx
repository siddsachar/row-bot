import type { KnowledgeMaintenanceReview } from '../../api/types';

type Leaves = NonNullable<KnowledgeMaintenanceReview['vault']>;

export const named = (names: readonly string[], count: number) =>
  names.join(', ') +
  (count > names.length ? ` and ${count - names.length} more` : '');

/**
 * What of the wiki vault stays when these memories go, said before the person
 * confirms: only when something does, and by name.
 */
export function VaultLeaves({
  leaves,
  gone,
}: {
  leaves?: Leaves | null;
  /** What the dialog calls the memories' text once they go. */
  gone: 'forgotten' | 'deleted';
}) {
  if (!leaves) return null;
  const { notes, unsynced, whole, away, synced } = leaves;
  return (
    <>
      {notes.length > 0 && (
        <p>
          Notes you added to these wiki articles are kept in “{leaves.folder}”
          in your vault until you delete them:{' '}
          {named(notes, leaves.notes_count)}.
        </p>
      )}
      {synced.length > 0 && (
        <p>
          Text synced from the vault into these memories goes too:{' '}
          {named(synced, leaves.synced_count)}.
        </p>
      )}
      {unsynced.length > 0 && (
        <p>
          These wiki articles have edits you haven’t synced, so they stay in
          your vault with the {gone} text until you delete them:{' '}
          {named(unsynced, leaves.unsynced_count)}.
        </p>
      )}
      {whole.length > 0 && (
        <p>
          Row-Bot can’t tell your notes from the {gone} text in its copies of
          these wiki articles, so the copies stay in your vault until you delete
          them in Settings › Memory &amp; documents:{' '}
          {named(whole, leaves.whole_count)}.
        </p>
      )}
      {away.length > 0 && (
        <p>
          These wiki vault folders aren’t connected now:{' '}
          {named(away, leaves.away_count)}. Row-Bot takes the {gone} text out of
          them once they are back, except from articles with edits you haven’t
          synced.
        </p>
      )}
    </>
  );
}
