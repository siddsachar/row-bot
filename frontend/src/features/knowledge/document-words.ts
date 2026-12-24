import { currentPlace } from '../../api/place';

/**
 * Plain words for saved document states. The server sends codes (never a
 * failure's raw message, which can hold local paths); people read these.
 */

const FAILURES: Record<string, string> = {
  upload_rejected:
    "The file couldn't be added. It may be empty, larger than 256 MB, or the disk may be nearly full.",
  upload_failed: "The upload didn't finish. Add the file again.",
  missing_staged_source:
    "Row-Bot's saved copy of this file is missing. Add the file again.",
  parse_failed:
    "Row-Bot couldn't read this file. It may be damaged, password-protected or in a format Row-Bot can't read.",
  embed_failed:
    "Row-Bot couldn't prepare this file for search. Check the search model, then try again.",
  // The search model itself failed: the reason, and how to fix it (T34).
  search_key_missing:
    'Row-Bot has no API key for the search model. Save one in Settings › Models, then try again.',
  search_key_refused:
    "The search model's provider refused the API key saved in Row-Bot. Check it in Settings › Models, then try again.",
  search_no_credit:
    "Your account with the search model's provider has no credit left. Add credit there, then try again.",
  search_rate_limited:
    "The search model's provider says your API key has reached its limit for now. Wait a few minutes, then try again.",
  search_unreachable:
    "Row-Bot couldn't reach the search model's provider. Check your internet connection, then try again.",
  search_model_missing:
    "The search model isn't available with your API key. Choose another in Settings › Models › Search model, then try again.",
  search_service_failed:
    "The search model's provider had a problem. Wait a few minutes, then try again.",
  // {on}: where Row-Bot runs ("on this computer", "on the computer Row-Bot runs on").
  local_model_missing:
    "The search model isn't {on}. Download it in Settings › Models › Search model, then try again.",
  local_model_failed:
    "The search model {on} didn't load. Repair it in Settings › Models › Search model, then try again.",
  local_runtime_import_failed:
    "The search model {on} didn't load. Try again; if this stays, restart Row-Bot.",
  index_commit_failed: "Row-Bot couldn't save this file to search. Try again.",
  compatibility_index_failed:
    "Row-Bot couldn't save this file to search. Try again.",
  knowledge_map_failed:
    "The file is searchable, but Row-Bot couldn't pull knowledge from it. Check the model, then try again.",
  knowledge_reduce_failed:
    "The file is searchable, but Row-Bot couldn't pull knowledge from it. Check the model, then try again.",
  knowledge_commit_failed:
    "The file is searchable, but Row-Bot couldn't save the knowledge it found. Try again.",
  finalize_failed: "Row-Bot couldn't finish adding this file. Try again.",
  finalization_incomplete:
    "Row-Bot couldn't finish adding this file. Try again.",
  cancelled: 'Cancelled before it finished.',
};

/** Why a document stopped, in words; `null` when it didn't. */
export function documentFailure(
  status: string,
  code: string | null | undefined,
): string | null {
  if (status === 'cancelled')
    return code && code !== 'cancelled' && FAILURES[code]
      ? FAILURES[code]
      : FAILURES.cancelled;
  if (status === 'skipped_duplicate')
    return 'Skipped: the same file is already in your documents.';
  if (status !== 'failed') return null;
  return (
    (code && FAILURES[code]?.replace('{on}', currentPlace().on)) ??
    'Something went wrong while adding this file. Try again, or add it again.'
  );
}

const JOB_STATUS: Record<string, string> = {
  staging: 'Uploading',
  queued: 'Waiting',
  indexing: 'Reading',
  searchable: 'Searchable',
  extracting: 'Finding knowledge',
  completed: 'Done',
  failed: 'Failed',
  cancelled: 'Cancelled',
  skipped_duplicate: 'Skipped (duplicate)',
};

/** One document's state in the queue, in words. */
export function jobStatus(status: string) {
  return JOB_STATUS[status] ?? 'Unknown';
}

/** A batch with nothing left to do: finished, cancelled, or being cancelled. */
export function finishedBatch(item: {
  status: string;
  cancel_requested: boolean;
}) {
  return terminalBatch.has(item.status) || item.cancel_requested;
}
export const terminalBatch = new Set([
  'completed',
  'completed_with_errors',
  'cancelled',
]);

/** A batch reads as its first document, and how many more it holds. */
export function batchTitle(item: {
  id: string;
  name: string;
  document_count?: number | null;
}) {
  const count = item.document_count ?? null;
  if (!item.name) return item.id.startsWith('client_') ? 'Upload' : 'Documents';
  return count && count > 1 ? `${item.name} and ${count - 1} more` : item.name;
}

/** Knowledge › Documents, where the library lives (C1). */
export const KNOWLEDGE_DOCUMENTS_HREF = '/?tab=knowledge&view=documents';
/** Where the search model is chosen and downloaded. */
export const SEARCH_MODEL_HREF = '/settings/models#search-model';
