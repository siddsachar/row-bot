import { render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import type { KnowledgeSettingsSnapshot } from '../../api/types';
import { RuntimeContext } from '../../runtime';
import MemoryLinks from './MemoryLinks';

const health: KnowledgeSettingsSnapshot = {
  availability: 'available',
  memory_available: true,
  memory_enabled: true,
  entities: 599,
  relations: 956,
  entity_types: [
    { kind: 'fact', count: 411 },
    { kind: 'person', count: 23 },
  ],
  connected_components: 60,
  largest_component: 538,
  isolated_entities: 1,
  status_counts: { active: 597, needs_review: 0, superseded: 0, archived: 2 },
};

function show(knowledge: KnowledgeSettingsSnapshot) {
  const settingsSnapshot = vi.fn(async () => ({ knowledge }));
  render(
    <RuntimeContext.Provider
      value={{ controller: { settingsSnapshot } } as never}
    >
      <MemoryLinks refreshKey="1" />
    </RuntimeContext.Provider>,
  );
  return settingsSnapshot;
}

it('says how many memories there are and how well they connect', async () => {
  show(health);
  const links = await screen.findByRole('region', {
    name: 'How your memories link',
  });
  expect(links).toHaveTextContent('599 memories · 956 links');
  expect(links).toHaveTextContent('Fact 411 · Person 23');
  expect(links).toHaveTextContent('60 groups of linked memories');
  expect(links).toHaveTextContent('The largest holds 538 memories.');
  expect(links).toHaveTextContent('1 memory on its own');
});

it.each([
  ['there are no memories', { ...health, entities: 0 }],
  ['they can’t be read', { ...health, availability: 'unavailable' as const }],
])('shows nothing when %s', async (_when, knowledge) => {
  const read = show(knowledge);
  await waitFor(() => expect(read).toHaveBeenCalled());
  await Promise.resolve();
  expect(screen.queryByRole('region')).toBeNull();
});
