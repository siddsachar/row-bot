import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import type { KnowledgeMemoryProvenance } from '../../api/types';
import MemoryProvenance from './MemoryProvenance';
import { windowWidth } from './knowledge-test-data';

const LONG =
  'Planning the kitchen renovation budget with quotes from three builders';

function provenance(): KnowledgeMemoryProvenance {
  const chat = { id: 'chat-1', name: LONG, state: 'present' as const };
  return {
    schema_version: 1,
    availability: 'available',
    entity_id: 'alpha',
    revision: 'r1',
    origin: 'chat',
    conversation: chat,
    message_index: 2,
    document: null,
    app_label: '',
    project_ids: [],
    learned_at: '2026-09-01T10:00:00Z',
    changed_at: '2026-09-01T10:00:00Z',
    recall_count: 2,
    last_recalled_at: '2026-09-20T10:00:00Z',
    uses_availability: 'available',
    uses: [
      {
        timestamp: '2026-09-20T10:00:00Z',
        surface: 'normal_chat',
        conversation: chat,
      },
      {
        timestamp: '2026-09-19T10:00:00Z',
        surface: 'channel',
        conversation: null,
      },
    ],
  };
}

it('stands alone in a phone’s memory sheet: it reads, links and keeps long chat names whole', async () => {
  windowWidth(375);
  const user = userEvent.setup();
  const onOpenConversation = vi.fn();
  const load = vi.fn(async () => provenance());
  const { container } = render(
    <div style={{ width: 375 }}>
      <MemoryProvenance
        id="alpha"
        revision="r1"
        load={load}
        onOpenConversation={onOpenConversation}
      />
    </div>,
  );
  const origin = await screen.findByRole('region', {
    name: 'Where it came from',
  });
  expect(load).toHaveBeenCalledWith('alpha', expect.any(AbortSignal));
  expect(origin).toHaveTextContent(`Learned in “${LONG}”,`);

  const used = screen.getByRole('region', { name: 'Where it was used' });
  const [first, second] = within(used).getAllByRole('listitem');
  // The row may be cut short on a narrow sheet; its title and the link's name keep the name whole.
  expect(first.querySelector('span')).toHaveAttribute('title', LONG);
  expect(second).toHaveTextContent('A message from a channel');
  await user.click(
    within(first).getByRole('button', { name: `Open the chat “${LONG}”` }),
  );
  expect(onOpenConversation).toHaveBeenCalledWith('chat-1');

  // Layout-neutral: nothing inside sets a width, so the sheet decides.
  const sized = [...container.querySelectorAll('section *')].filter(
    (element) => (element as HTMLElement).style.width,
  );
  expect(sized).toEqual([]);
});
