import { useEffect, useState } from 'react';
import type { KnowledgeSettingsSnapshot } from '../../api/types';
import { useOptionalRuntime } from '../../runtime';
import { humanizeToken } from '../../ui/format';
import { plural } from '../home/home-format';

/**
 * Knowledge › Activity's last part (D1, from Settings › Memory): how many
 * memories there are and how well they connect. Nothing shows while they are
 * read, when there are none, or when they can't be: the rest of Activity says so.
 */
export default function MemoryLinks({ refreshKey }: { refreshKey: string }) {
  const controller = useOptionalRuntime()?.controller;
  const [health, setHealth] = useState<KnowledgeSettingsSnapshot | null>(null);
  useEffect(() => {
    if (!controller) return;
    const abort = new AbortController();
    void controller.settingsSnapshot(abort.signal).then(
      ({ knowledge }) => {
        if (!abort.signal.aborted) setHealth(knowledge);
      },
      () => undefined,
    );
    return () => abort.abort();
  }, [controller, refreshKey]);
  if (health?.availability !== 'available' || !health.entities) return null;
  // The server counts a memory on its own as a group of one; people don't.
  const groups = health.connected_components - health.isolated_entities;
  const types = health.entity_types
    .map((item) => `${humanizeToken(item.kind)} ${item.count.toLocaleString()}`)
    .join(' · ');
  return (
    <section
      className="knowledge-activity-log"
      aria-label="How your memories link"
    >
      <div className="knowledge-activity-head">
        <h4>How your memories link</h4>
      </div>
      <ul className="knowledge-activity-list">
        <li>
          <strong>
            {plural(health.entities, 'memory', 'memories')} ·{' '}
            {plural(health.relations, 'link')}
          </strong>
          {types && <p>{types}</p>}
        </li>
        {groups > 0 && (
          <li>
            <strong>{plural(groups, 'group')} of linked memories</strong>
            <p>
              The largest holds{' '}
              {plural(health.largest_component, 'memory', 'memories')}.
            </p>
          </li>
        )}
        {health.isolated_entities > 0 && (
          <li>
            <strong>
              {plural(health.isolated_entities, 'memory', 'memories')} on{' '}
              {health.isolated_entities === 1 ? 'its' : 'their'} own
            </strong>
            <p>Not linked to any other memory yet.</p>
          </li>
        )}
      </ul>
    </section>
  );
}
