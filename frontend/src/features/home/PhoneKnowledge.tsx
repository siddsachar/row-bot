import { Folder, FolderMinus, Layers, ListFilter } from 'lucide-react';
import { Button, Menu } from '../../ui/primitives';
import { PhoneMemoryList } from './KnowledgeList';
import type { KnowledgeGraphNode, KnowledgeHomeProps } from './KnowledgeHome';
import {
  GENERAL,
  availabilityCopy,
  inProject,
  useProjectChoices,
} from './MemoriesView';

const NO_NAMES: Readonly<Record<string, string>> = {};
const NO_NODES: readonly KnowledgeGraphNode[] = [];

/**
 * Knowledge on a phone: memories to search, open, edit and delete (D12 A),
 * filtered by project (P11).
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
  const projects = useProjectChoices(
    snapshot?.nodes ?? NO_NODES,
    project,
    projectNames,
  );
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
          // Memories elsewhere but none here: say so, and keep the filter.
          none={
            project && snapshot.total_entities > 0
              ? project === GENERAL
                ? 'No general memories yet.'
                : `Nothing learned in ${projectNames[project] ?? 'this project'} yet.`
              : undefined
          }
          filter={
            // Filters › Project on a phone (P11): the same choices, from a
            // button beside the search; the line above says what it shows.
            projects.offered && (
              <Menu
                label={`Project: ${
                  project === GENERAL
                    ? 'General memory'
                    : project
                      ? (projectNames[project] ?? 'This project')
                      : 'All memories'
                }`}
                hint="Show the memories one project taught"
                iconOnly
                variant="secondary"
                className="icon-action icon-action-md phone-memory-add"
                actions={projects.choices.map((choice, index) => ({
                  label: choice.label,
                  icon:
                    choice.value === '' ? (
                      <Layers size={16} />
                    ) : choice.value === GENERAL ? (
                      <FolderMinus size={16} />
                    ) : (
                      <Folder size={16} />
                    ),
                  selected: choice.value === project,
                  separatorBefore: index === 2,
                  onSelect: () => onProjectChange(choice.value),
                }))}
              >
                <ListFilter size={20} aria-hidden />
              </Menu>
            )
          }
        />
      )}
    </section>
  );
}
