import { Button } from '../../ui/primitives';
import { PhoneMemoryList } from './KnowledgeList';
import type { KnowledgeHomeProps } from './KnowledgeHome';
import { GENERAL, availabilityCopy, inProject } from './MemoriesView';

const NO_NAMES: Readonly<Record<string, string>> = {};

/**
 * Knowledge on a phone: memories to search, open, edit and delete (D12 A).
 * The project scope is the shell's, so the desktop keeps it when the window
 * widens again.
 */
export default function PhoneKnowledge({
  snapshot,
  projectNames = NO_NAMES,
  loading,
  error,
  reload,
  onEdit,
  onAdd,
  onDocuments,
  onDelete,
  showingAll = false,
  onShowAll,
  project,
  onProjectChange,
}: KnowledgeHomeProps & {
  /** '' every memory, GENERAL general memory only, or one project's id. */
  project: string;
  onProjectChange: (project: string) => void;
}) {
  return (
    <section
      className="knowledge-home phone-memory"
      aria-labelledby="knowledge-home-title"
    >
      <h2 id="knowledge-home-title" className="visually-hidden">
        Knowledge
      </h2>
      {error && (
        <div className="phone-memory-empty" role="alert">
          <strong>Memories could not be refreshed</strong>
          <p>{error}</p>
          <Button onClick={reload}>Try again</Button>
        </div>
      )}
      {loading && !snapshot && !error && (
        <p className="phone-memory-empty" role="status">
          Loading memories…
        </p>
      )}
      {snapshot && snapshot.availability !== 'available' && (
        <div className="phone-memory-empty">
          <strong>Memories unavailable</strong>
          <p>{availabilityCopy(snapshot.availability)}</p>
          <Button onClick={reload}>Try again</Button>
        </div>
      )}
      {snapshot?.availability === 'available' && project && (
        <p className="phone-memory-scope">
          <span>
            {project === GENERAL
              ? 'General memory'
              : `Learned in ${projectNames[project] ?? 'this project'}`}
          </span>
          <Button className="small ghost" onClick={() => onProjectChange('')}>
            Show all
          </Button>
        </p>
      )}
      {snapshot?.availability === 'available' && (
        <PhoneMemoryList
          nodes={
            project
              ? snapshot.nodes.filter((node) => inProject(node, project))
              : snapshot.nodes
          }
          total={
            project
              ? snapshot.nodes.filter((node) => inProject(node, project)).length
              : snapshot.total_entities
          }
          sources={snapshot.sources}
          onOpen={onEdit}
          onAdd={onAdd}
          onDocuments={onDocuments}
          onDelete={onDelete && ((id, subject) => void onDelete(id, subject))}
          onShowAll={snapshot.truncated && !showingAll ? onShowAll : undefined}
        />
      )}
    </section>
  );
}
