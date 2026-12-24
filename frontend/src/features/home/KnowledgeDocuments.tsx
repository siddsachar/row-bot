/**
 * Knowledge › Documents (track C fills this file in): the drop zone,
 * admission, the list and each file's state, the documents that need the
 * person (shown in Review) and the documents the header search finds.
 * Until it does, Knowledge doesn't offer the view: `knowledgeDocumentsReady`
 * is false, and the stand-ins below show and find nothing.
 */
export type KnowledgeDocumentsProps = {
  /** The Knowledge scope: '' everything, 'general' outside any project, or a project's id. */
  scope: string;
  /** Project names by id. */
  projectNames: Readonly<Record<string, string>>;
  /** The document chosen in the header search, to show first. */
  focusId?: string | null;
  /** Grows by one each time + Add › Documents is chosen: open the file picker. */
  addRequest?: number;
};

/** A document the header search found. */
export type KnowledgeDocumentMatch = {
  id: string;
  name: string;
  /** A few words under the name: its pages, its state. */
  meta?: string;
};

/** True once the documents view is built and Knowledge should offer it. */
export const knowledgeDocumentsReady: boolean = false;

export default function KnowledgeDocuments(_props: KnowledgeDocumentsProps) {
  return null;
}

/**
 * Review › documents that need the person (paused, failed), each with its
 * action. Renders nothing while none do.
 */
export function KnowledgeDocumentsReview(_props: KnowledgeDocumentsProps) {
  return null;
}

const NO_MATCHES: readonly KnowledgeDocumentMatch[] = [];

/** The documents in scope whose names match the header search (two letters or more). */
export function useDocumentMatches(
  _query: string,
  _scope: string,
): readonly KnowledgeDocumentMatch[] {
  return NO_MATCHES;
}
