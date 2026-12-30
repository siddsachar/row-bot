import { useEffect, useState } from 'react';
import type { ClientController } from '../../api/controller';
import type { KnowledgeMaintenanceReview } from '../../api/types';
import { useRuntime } from '../../runtime';
import { MemoryLinks } from './forget-by-source';

/**
 * What removing a document deletes of its memories, and which stay: the same
 * ones as when it is forgotten (U122). Null when that can't be read now, and
 * the question then says it without names.
 */
export async function readRemovedMemories(
  controller: ClientController,
  id: string,
): Promise<KnowledgeMaintenanceReview | null> {
  try {
    return await controller.reviewKnowledgeMaintenance({
      action: 'knowledge.forget_source',
      catalog_revision: '0'.repeat(64),
      targets: [],
      source: { kind: 'document', id },
    });
  } catch {
    return null;
  }
}

/** The question's words on memories: removing is for good, for them too. */
export function removedMemoriesWords(
  review: KnowledgeMaintenanceReview | null,
  documents = 1,
) {
  const [it, leaves] =
    documents === 1 ? ['it', 'It leaves'] : ['them', 'They leave'];
  if (review?.entity_count === 0)
    return `${leaves} search. No memory was learned only from ${it}, so none is deleted.`;
  if (review?.entity_count === 1)
    return `${leaves} search, and 1 memory learned only from ${it} is deleted. That memory can’t be brought back.`;
  if (review)
    return `${leaves} search, and ${review.entity_count} memories learned only from ${it} are deleted. Those can’t be brought back.`;
  return `${leaves} search, and the memories learned only from ${it} are deleted. Those can’t be brought back. Memories that hold something else too stay.`;
}

/** The memories a removed document left, by the names they have now. */
export function StayedMemories({
  ids,
  count,
  onOpen,
}: {
  ids: readonly string[];
  count: number;
  onOpen: () => void;
}) {
  const { controller } = useRuntime();
  const [names, setNames] = useState<ReadonlyMap<string, string>>(
    () => new Map(),
  );
  useEffect(() => {
    let live = true;
    ids.forEach(
      (id) =>
        void controller.knowledgeEntityDetail(id).then(
          (memory) => {
            if (live && memory?.subject)
              setNames((known) => new Map(known).set(id, memory.subject));
          },
          () => undefined, // Its link opens it all the same.
        ),
    );
    return () => {
      live = false;
    };
  }, [controller, ids]);
  return (
    <div className="forget-review">
      <div className="forget-kept">
        <MemoryLinks
          label="Memories that stay"
          items={ids.map((id) => ({
            entity_id: id,
            subject: names.get(id) ?? '',
            called_before: '',
            put_back: false,
          }))}
          count={count}
          onOpen={onOpen}
        />
      </div>
    </div>
  );
}
