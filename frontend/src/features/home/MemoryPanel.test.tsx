import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import KnowledgeHome, { type KnowledgeNodeDetail } from './KnowledgeHome';
import {
  blockVisuallyHidden,
  detail,
  listedMemories,
  openMemory,
  populated,
  props,
} from './knowledge-test-data';

describe('memory inspector', () => {
  it('loads escaped rich detail, exposes edit, and recovers from detail errors', async () => {
    const user = userEvent.setup();
    const onEdit = vi.fn();
    let quietFailures = 1;
    const loadDetail = vi.fn(async (id: string) => {
      if (id === 'quiet' && quietFailures-- > 0)
        throw new Error('Detail service is unavailable');
      return detail(id);
    });
    render(<KnowledgeHome {...props({ loadDetail, onEdit })} />);
    const inspector = await openMemory(user, 'Alpha project');
    expect(inspector).toHaveAccessibleDescription('Fact · From conversations');
    const body = within(inspector).getByRole('region', {
      name: 'Selected memory detail',
    });
    expect(
      await within(body).findByText('<img src=x onerror=sentinel()>'),
    ).toBeVisible();
    expect(document.querySelector('img')).toBeNull();
    expect(within(body).getByText('82%')).toBeVisible();
    expect(within(body).getByText('Project A')).toBeVisible();
    expect(within(body).getByText('#important')).toBeVisible();

    const connections = within(body).getByRole('region', {
      name: 'Connections',
    });
    expect(
      within(connections).getByRole('heading', { level: 4, name: 'Owned by' }),
    ).toBeVisible();
    expect(
      within(connections).getByRole('button', { name: /User$/ }),
    ).toBeEnabled();

    // B8: human words and relative time, never raw ISO values or tier ids.
    const fact = (term: string) =>
      within(body).getByText(term, { selector: 'dt' }).nextElementSibling;
    const updated = fact('Updated')?.querySelector('time');
    expect(updated).toHaveAttribute('datetime', '2026-09-19T10:00:00.000Z');
    expect(updated?.textContent).not.toMatch(/\d{4}-\d{2}-\d{2}T/);
    expect(updated).toHaveAttribute('title', expect.stringMatching(/2026/));
    expect(within(body).queryByText('Tier')).toBeNull();
    expect(fact('Memory type')).toHaveTextContent('From a conversation');
    expect(fact('Source')).toHaveTextContent('Chat');
    expect(fact('Confidence')).toHaveTextContent('82%');
    // Active is the normal state, so it is not called out.
    expect(within(body).queryByText('Status', { selector: 'dt' })).toBeNull();

    expect(
      within(inspector).queryByRole('button', { name: 'Merge or replace' }),
    ).not.toBeInTheDocument();
    expect(
      within(inspector).queryByRole('button', { name: 'Delete memory' }),
    ).not.toBeInTheDocument();
    await user.click(
      within(inspector).getByRole('button', { name: 'Edit memory' }),
    );
    expect(onEdit).toHaveBeenCalledWith('alpha');

    const quiet = await openMemory(user, 'Quiet preference');
    const alert = await within(quiet).findByRole('alert');
    expect(alert).toHaveTextContent('Memory detail unavailable');
    expect(alert).toHaveTextContent('Detail service is unavailable');
    // The snapshot summary still shows while the detail is unavailable.
    expect(
      within(quiet).getByText('An isolated document memory'),
    ).toBeVisible();

    await user.click(within(alert).getByRole('button', { name: 'Try again' }));
    expect(
      await within(quiet).findByText('<img src=x onerror=sentinel()>'),
    ).toBeVisible();
    expect(within(quiet).queryByRole('alert')).not.toBeInTheDocument();
    expect(
      within(quiet).getByText('Source', { selector: 'dt' }).nextElementSibling,
    ).toHaveTextContent('Document · notes.txt');
    expect(loadDetail.mock.calls.filter(([id]) => id === 'quiet')).toHaveLength(
      2,
    );
  });

  it('offers merge, delete, the source conversation, and connected memories', async () => {
    const user = userEvent.setup();
    const onMerge = vi.fn();
    const onOpenConversation = vi.fn();
    const onDelete = vi
      .fn<(id: string, subject: string) => Promise<boolean>>()
      .mockResolvedValueOnce(false)
      .mockResolvedValueOnce(true);
    const loadDetail = vi.fn(async (id: string) =>
      id === 'alpha'
        ? {
            ...detail(id),
            status: 'needs_review',
            relation_count: 4,
            relations: [
              {
                relation_type: 'owned_by',
                direction: 'incoming',
                peer_id: 'user',
                peer_subject: 'User',
              },
              { relation_type: 'mentions', peer_subject: 'Archived memory' },
            ],
            source_context: ['thread id: thread-42', 'thread name: Planning'],
          }
        : id === 'quiet'
          ? {
              ...detail(id),
              relation_count: 0,
              relations: [],
              source_context: ['document title: Notes'],
            }
          : detail(id),
    );
    render(
      <KnowledgeHome
        {...props({ loadDetail, onMerge, onDelete, onOpenConversation })}
      />,
    );
    let inspector = await openMemory(user, 'Alpha project');
    const body = within(inspector).getByRole('region', {
      name: 'Selected memory detail',
    });
    expect(
      within(body).getByText('Status', { selector: 'dt' }).nextElementSibling,
    ).toHaveTextContent('Needs review');
    const connections = within(body).getByRole('region', {
      name: 'Connections',
    });
    expect(
      within(connections).getByRole('button', { name: /Archived memory$/ }),
    ).toBeDisabled();
    // The rest are listed in the editor's relations (B264).
    expect(
      within(connections).getByText(/^2 more connections\./),
    ).toBeVisible();
    await user.click(
      within(connections).getByRole('button', { name: 'Show all connections' }),
    );
    expect(onMerge).toHaveBeenLastCalledWith('alpha');
    onMerge.mockClear();

    await user.click(
      within(inspector).getByRole('button', { name: 'Merge or replace' }),
    );
    expect(onMerge).toHaveBeenCalledWith('alpha');
    await user.click(
      within(body).getByRole('button', {
        name: 'Open source conversation: Planning',
      }),
    );
    expect(onOpenConversation).toHaveBeenCalledWith('thread-42');

    // A declined delete keeps the inspector; a completed one closes it.
    await user.click(
      within(inspector).getByRole('button', { name: 'Delete memory' }),
    );
    expect(onDelete).toHaveBeenLastCalledWith('alpha', 'Alpha project');
    expect(
      screen.getByRole('dialog', { name: 'Alpha project' }),
    ).toBeInTheDocument();
    await user.click(
      within(inspector).getByRole('button', { name: 'Delete memory' }),
    );
    await waitFor(() =>
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument(),
    );

    // Following a connection opens the connected memory.
    inspector = await openMemory(user, 'Alpha project');
    await user.click(within(inspector).getByRole('button', { name: /User$/ }));
    inspector = await screen.findByRole('dialog', { name: 'User' });
    expect(loadDetail).toHaveBeenLastCalledWith('user');
    expect(
      screen.getByText('User and its connections are highlighted.'),
    ).toBeInTheDocument();
    expect(
      await within(inspector).findByText('Core · always recalled'),
    ).toBeVisible();

    inspector = await openMemory(user, 'Quiet preference');
    expect(
      await within(inspector).findByText('From document “Notes”'),
    ).toBeVisible();
    expect(within(inspector).getByText('No connections yet.')).toBeVisible();
    expect(
      within(inspector).queryByRole('button', {
        name: /Open source conversation/,
      }),
    ).not.toBeInTheDocument();
  });

  it('names each connection by its direction and the connected memory', async () => {
    blockVisuallyHidden();
    const user = userEvent.setup();
    const loadDetail = vi.fn(async (id: string) =>
      id === 'alpha'
        ? {
            ...detail(id),
            relation_count: 3,
            relations: [
              {
                relation_type: 'works_with',
                direction: 'outgoing',
                peer_id: 'user',
                peer_subject: 'Partner',
              },
              {
                relation_type: 'works_with',
                direction: 'incoming',
                peer_id: 'quiet',
                peer_subject: 'Mentor',
              },
              { relation_type: 'mentions', peer_subject: 'Archived memory' },
            ],
          }
        : detail(id),
    );
    render(<KnowledgeHome {...props({ loadDetail })} />);
    const inspector = await openMemory(user, 'Alpha project');
    const connections = within(inspector).getByRole('region', {
      name: 'Connections',
    });
    // The arrow is decoration: the name reads the direction, then the memory.
    expect(
      await within(connections).findByRole('button', { name: 'to Partner' }),
    ).toBeEnabled();
    expect(
      within(connections).getByRole('button', { name: 'from Mentor' }),
    ).toBeEnabled();
    // Without a direction a connection reads as outgoing.
    expect(
      within(connections).getByRole('button', { name: 'to Archived memory' }),
    ).toBeDisabled();

    await user.click(
      within(connections).getByRole('button', { name: 'from Mentor' }),
    );
    expect(
      await screen.findByRole('dialog', { name: 'Quiet preference' }),
    ).toBeInTheDocument();
    expect(loadDetail).toHaveBeenLastCalledWith('quiet');
  });

  it('clamps long summaries behind Show more', async () => {
    const user = userEvent.setup();
    const long = 'Long memory. '.repeat(40);
    render(
      <KnowledgeHome
        {...props({
          loadDetail: vi.fn(async (id: string) => ({
            ...detail(id),
            description: long,
          })),
        })}
      />,
    );
    const inspector = await openMemory(user, 'Alpha project');
    const more = await within(inspector).findByRole('button', {
      name: 'Show more',
    });
    const summary = within(inspector).getByText(long.trim());
    expect(summary).toHaveAttribute('data-clamped', 'true');
    expect(more).toHaveAttribute('aria-expanded', 'false');
    await user.click(more);
    expect(summary).not.toHaveAttribute('data-clamped');
    expect(
      within(inspector).getByRole('button', { name: 'Show less' }),
    ).toHaveAttribute('aria-expanded', 'true');
  });

  it('ignores detail reads that finish after the selection moved on', async () => {
    const user = userEvent.setup();
    const pending: {
      resolve: (value: KnowledgeNodeDetail) => void;
      reject: (cause: Error) => void;
    }[] = [];
    const loadDetail = vi.fn((id: string) =>
      id === 'alpha'
        ? new Promise<KnowledgeNodeDetail>((resolve, reject) =>
            pending.push({ resolve, reject }),
          )
        : Promise.resolve(detail(id)),
    );
    render(<KnowledgeHome {...props({ loadDetail })} />);
    const alpha = await openMemory(user, 'Alpha project');
    expect(within(alpha).getByRole('status')).toHaveTextContent(
      'Loading memory detail…',
    );
    const quiet = await openMemory(user, 'Quiet preference');
    expect(
      await within(quiet).findByText('<img src=x onerror=sentinel()>'),
    ).toBeVisible();

    await act(async () =>
      pending[0].resolve({ ...detail('alpha'), subject: 'Stale alpha' }),
    );
    expect(
      screen.getByRole('dialog', { name: 'Quiet preference' }),
    ).toBeInTheDocument();
    expect(screen.queryByText('Stale alpha')).not.toBeInTheDocument();

    // The stale answer was not kept, so reopening reads the memory again.
    await openMemory(user, 'Alpha project');
    expect(loadDetail.mock.calls.filter(([id]) => id === 'alpha')).toHaveLength(
      2,
    );
    await openMemory(user, 'User');
    await act(async () =>
      pending[1].reject(new Error('Late failure for Alpha')),
    );
    expect(screen.getByRole('dialog', { name: 'User' })).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(
      screen.queryByText('Late failure for Alpha'),
    ).not.toBeInTheDocument();
  });

  // Known product bug (reported, not yet fixed): the refresh effect in
  // KnowledgeHome.tsx keeps the selection but discards its detail without
  // reading it again, so the inspector silently drops to snapshot-only facts
  // and "1 more connection in Settings › Memory." with no connection list.
  // Flip to `it` once the detail is read again after a refresh.
  it('keeps an open memory across a refresh with its full detail', async () => {
    const user = userEvent.setup();
    const loadDetail = vi.fn(async (id: string) => detail(id));
    const { rerender } = render(<KnowledgeHome {...props({ loadDetail })} />);
    let inspector = await openMemory(user, 'Alpha project');
    expect(await within(inspector).findByText('82%')).toBeVisible();
    expect(loadDetail).toHaveBeenCalledTimes(1);

    // A refresh (Refresh knowledge, Show all, or after Dream Cycle) delivers
    // a new snapshot that still contains the open memory, at a new revision.
    const refreshed = 'd'.repeat(64);
    rerender(
      <KnowledgeHome
        {...props({
          loadDetail,
          snapshot: {
            ...populated,
            revision: refreshed,
            nodes: populated.nodes.map((node) => ({
              ...node,
              revision: refreshed,
            })),
          },
        })}
      />,
    );
    inspector = screen.getByRole('dialog', { name: 'Alpha project' });
    expect(await within(inspector).findByText('82%')).toBeVisible();
    expect(
      within(inspector).getByRole('button', { name: /User$/ }),
    ).toBeVisible();
    // The memory changed revision, so its detail is read again.
    expect(loadDetail).toHaveBeenCalledTimes(2);
  });

  it('closes the inspector when a refresh no longer has the memory', async () => {
    const user = userEvent.setup();
    const { rerender } = render(<KnowledgeHome {...props()} />);
    await openMemory(user, 'Alpha project');
    rerender(
      <KnowledgeHome
        {...props({
          snapshot: {
            ...populated,
            revision: 'e'.repeat(64),
            nodes: populated.nodes.filter((node) => node.id !== 'alpha'),
            edges: [],
          },
        })}
      />,
    );
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(listedMemories()).toEqual(['User', 'Quiet preference']);
  });
});
