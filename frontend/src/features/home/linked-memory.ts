import { useEffect, useRef } from 'react';
import type { KnowledgeHomeProps, MemorySummary } from './KnowledgeHome';

/**
 * A link to one memory (`?tab=knowledge&memory=<id>`, For you's Open memory)
 * opens it once the memories are read, and only once: closing it leaves
 * Knowledge as it is. One the map doesn't hold is read on its own; one that is
 * gone opens too, and says so.
 */
export function useLinkedMemory(
  {
    initialMemory,
    onMemoryOpened,
    snapshot,
    loadDetail,
  }: Pick<
    KnowledgeHomeProps,
    'initialMemory' | 'onMemoryOpened' | 'snapshot' | 'loadDetail'
  >,
  open: (memory: MemorySummary) => void,
) {
  const latest = useRef(open);
  useEffect(() => {
    latest.current = open;
  });
  const read = Boolean(snapshot);
  useEffect(() => {
    if (!initialMemory || !snapshot) return;
    const node = snapshot.nodes.find((item) => item.id === initialMemory);
    if (node) latest.current(node);
    else {
      const found = (value?: Awaited<ReturnType<typeof loadDetail>>) =>
        latest.current({
          id: initialMemory,
          subject: value?.subject ?? 'Memory',
          entity_type: value?.entity_type ?? '',
          description: value?.description ?? '',
          updated_at: value?.updated_at ?? '',
        });
      void loadDetail(initialMemory).then(found, () => found());
    }
    onMemoryOpened?.();
    // Only a link's new memory opens, never a later read of the memories.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialMemory, read]);
}
