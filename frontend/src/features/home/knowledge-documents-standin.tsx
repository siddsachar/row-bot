/**
 * Stands in for Knowledge › Documents in tests of the rest of Knowledge,
 * which have no server connection: the view is offered, and holds and finds
 * nothing. Use it with
 * `vi.mock('./KnowledgeDocuments', () => import('./knowledge-documents-standin'))`.
 */
export const knowledgeDocumentsReady = true;
export default function KnowledgeDocumentsStandIn() {
  return <p>The document list</p>;
}
export const KnowledgeDocumentsReview = () => null;
export const useDocumentMatches = () => [];
