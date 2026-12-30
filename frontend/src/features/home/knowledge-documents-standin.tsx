/**
 * Stands in for Knowledge › Documents in tests of the rest of Knowledge,
 * which have no server connection: the view is offered, and holds and finds
 * nothing. Use it with
 * `vi.mock('./KnowledgeDocuments', () => import('./knowledge-documents-standin'))`.
 */
export const knowledgeDocumentsReady = true;
export default function KnowledgeDocumentsStandIn({
  addRequest = 0,
}: {
  addRequest?: number;
}) {
  return (
    <>
      <p>The document list</p>
      {addRequest > 0 && <p>The file picker, asked {addRequest}</p>}
    </>
  );
}
export const KnowledgeDocumentsReview = () => null;
export const useDocumentMatches = () => [];
