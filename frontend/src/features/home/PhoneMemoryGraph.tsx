import { Suspense, lazy, useMemo, useRef, useState } from 'react';
import { Maximize } from 'lucide-react';
import { Button, IconButton } from '../../ui/primitives';
import type { KnowledgeGraphHandle } from './KnowledgeGraphCanvas';
import type { KnowledgeGraphEdge, KnowledgeGraphNode } from './KnowledgeHome';
import { focusedMemories } from './knowledge-focus';
import { plural } from './home-format';

const KnowledgeGraphCanvas = lazy(() => import('./KnowledgeGraphCanvas'));

/**
 * The memory graph on a phone: the desktop's canvas, on the person's own
 * memory and what it links to. Pinch and drag move it; a tap opens a memory
 * and brings its links in; Show more takes in the next ring.
 */
export default function PhoneMemoryGraph({
  nodes,
  edges,
  selectedId,
  onOpen,
  onList,
}: {
  nodes: readonly KnowledgeGraphNode[];
  edges: readonly KnowledgeGraphEdge[];
  selectedId: string | null;
  onOpen: (id: string) => void;
  /** Back to the list: this phone can't draw the graph. */
  onList: () => void;
}) {
  const [steps, setSteps] = useState(1);
  const [opened, setOpened] = useState<readonly string[]>([]);
  const [failed, setFailed] = useState(false);
  const graph = useRef<KnowledgeGraphHandle>(null);
  const focused = useMemo(
    () => focusedMemories(nodes, edges, { steps, opened }),
    [edges, nodes, opened, steps],
  );
  // The canvas draws afresh when its memories change, so opening one whose
  // links are all here already leaves the picture alone.
  const key = [...focused].join(' ');
  const drawn = useMemo(() => {
    const ids = new Set(key ? key.split(' ') : []);
    return {
      ids,
      nodes: nodes.filter((node) => ids.has(node.id)),
      edges: edges.filter(
        (edge) => ids.has(edge.source_id) && ids.has(edge.target_id),
      ),
    };
  }, [edges, key, nodes]);
  if (failed)
    return (
      <div className="phone-memory-empty" role="alert">
        <strong>This phone can’t draw the graph</strong>
        <p>The list has every memory.</p>
        <Button onClick={onList}>Show the list</Button>
      </div>
    );
  return (
    <div className="phone-memory-graph">
      <div className="knowledge-stage">
        <Suspense
          fallback={
            <p className="knowledge-graph-status" role="status">
              Drawing the graph…
            </p>
          }
        >
          <KnowledgeGraphCanvas
            ref={graph}
            nodes={drawn.nodes}
            edges={drawn.edges}
            visible={drawn.ids}
            selectedId={selectedId}
            onSelect={(id) => {
              if (!id) return;
              setOpened((ids) => (ids.includes(id) ? ids : [...ids, id]));
              onOpen(id);
            }}
            onStatus={(status) => setFailed(status === 'failed')}
          />
        </Suspense>
        <IconButton
          label="Fit the graph"
          variant="secondary"
          className="phone-memory-fit"
          onClick={() => graph.current?.fit()}
        >
          <Maximize size={18} aria-hidden />
        </IconButton>
      </div>
      <p className="phone-memory-graph-count">
        <span role="status">
          {drawn.nodes.length < nodes.length
            ? `Showing ${drawn.nodes.length.toLocaleString()} of ${plural(nodes.length, 'memory', 'memories')}`
            : `All ${plural(nodes.length, 'memory', 'memories')}`}
        </span>
        {drawn.nodes.length < nodes.length && (
          <Button
            className="small"
            variant="secondary"
            onClick={() => setSteps((value) => value + 1)}
          >
            Show more
          </Button>
        )}
      </p>
    </div>
  );
}
