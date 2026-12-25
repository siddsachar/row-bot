import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import type { KnowledgeMemoryProvenance } from '../../api/types';
import KnowledgeHome, { type KnowledgeNodeDetail } from './KnowledgeHome';
import {
  blockVisuallyHidden,
  detail,
  listedMemories,
  openMemory,
  populated,
  props,
} from './knowledge-test-data';

vi.mock('./KnowledgeDocuments', () => import('./knowledge-documents-standin'));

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
    expect(fact('Kept as')).toHaveTextContent('From a conversation');
    expect(fact('Source')).toHaveTextContent('From conversations');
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
    ).toHaveTextContent('From documents');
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

describe('where a memory came from and where it was used (5.6 F1)', () => {
  const chat = (
    state: 'present' | 'deleted' | 'private' | 'unknown',
    id = 'chat-1',
  ) => ({ id: state === 'present' ? id : '', name: 'Budget planning', state });
  function provenance(
    overrides: Partial<KnowledgeMemoryProvenance> = {},
  ): KnowledgeMemoryProvenance {
    return {
      schema_version: 1,
      availability: 'available',
      entity_id: 'alpha',
      revision: 'r1',
      origin: 'chat',
      conversation: chat('present'),
      message_index: 4,
      document: null,
      app_label: '',
      project_ids: [],
      learned_at: '2026-09-01T10:00:00Z',
      changed_at: '2026-09-19T10:00:00Z',
      // The server counts no recalls; it keeps when the last one was.
      recall_count: null,
      last_recalled_at: '2026-09-20T10:00:00Z',
      uses_availability: 'available',
      uses: [
        {
          timestamp: '2026-09-20T10:00:00Z',
          surface: 'normal_chat',
          conversation: chat('present', 'chat-2'),
        },
        {
          timestamp: '2026-09-19T10:00:00Z',
          surface: 'live_voice',
          conversation: null,
        },
        {
          timestamp: '2026-09-18T10:00:00Z',
          surface: 'normal_chat',
          conversation: chat('private'),
        },
      ],
      ...overrides,
    };
  }

  it('says which chat taught it, links to it, and lists its last uses', async () => {
    const user = userEvent.setup();
    const onOpenConversation = vi.fn();
    const loadProvenance = vi.fn(async () => provenance());
    render(
      <KnowledgeHome {...props({ loadProvenance, onOpenConversation })} />,
    );
    const inspector = await openMemory(user, 'Alpha project');
    const origin = await within(inspector).findByRole('region', {
      name: 'Where it came from',
    });
    expect(loadProvenance).toHaveBeenCalledWith(
      'alpha',
      expect.any(AbortSignal),
    );
    expect(origin).toHaveTextContent(
      /^Where it came fromLearned in “Budget planning”, .+ ago\.$/,
    );
    await user.click(
      within(origin).getByRole('button', {
        name: 'Open the chat “Budget planning”',
      }),
    );
    expect(onOpenConversation).toHaveBeenCalledWith('chat-1');
    // The provenance replaces the older source link.
    expect(
      within(inspector).queryByRole('button', {
        name: /Open source conversation/,
      }),
    ).toBeNull();

    const used = within(inspector).getByRole('region', {
      name: 'Where it was used',
    });
    expect(used).toHaveTextContent('Last recalled');
    const uses = within(used).getAllByRole('listitem');
    expect(uses.map((item) => item.querySelector('span')?.textContent)).toEqual(
      ['“Budget planning”', 'A voice chat', 'An incognito chat'],
    );
    await user.click(
      within(uses[0]).getByRole('button', {
        name: 'Open the chat “Budget planning”',
      }),
    );
    expect(onOpenConversation).toHaveBeenLastCalledWith('chat-2');
  });

  it.each([
    [
      { conversation: chat('deleted') },
      'Learned in “Budget planning”, a chat since deleted, ',
    ],
    [{ conversation: chat('private') }, 'Learned in an incognito chat, '],
    [
      {
        origin: 'document' as const,
        conversation: null,
        document: { id: 'd1', name: 'notes.pdf', state: 'removed' as const },
      },
      'Learned from “notes.pdf”, since removed from your documents, ',
    ],
    [
      { origin: 'import' as const, conversation: null, app_label: 'ChatGPT' },
      'Imported from ChatGPT, ',
    ],
    [
      { origin: 'dream_cycle' as const, conversation: null },
      'Made by Dream Cycle from other memories, ',
    ],
    [
      { origin: 'manual' as const, conversation: null },
      'Saved by you or by Row-Bot, ',
    ],
  ])(
    'names its source plainly, without a link it can’t keep: %#',
    async (overrides, words) => {
      const user = userEvent.setup();
      render(
        <KnowledgeHome
          {...props({
            loadProvenance: vi.fn(async () => provenance(overrides)),
            onOpenConversation: vi.fn(),
          })}
        />,
      );
      const inspector = await openMemory(user, 'Alpha project');
      const origin = await within(inspector).findByRole('region', {
        name: 'Where it came from',
      });
      expect(origin).toHaveTextContent(words);
      expect(within(origin).queryByRole('button')).toBeNull();
    },
  );

  it('the header and the origin say who saved it in the same words', async () => {
    const user = userEvent.setup();
    render(
      <KnowledgeHome
        {...props({
          loadDetail: vi.fn(async (id: string) => ({
            ...detail(id),
            source: 'live',
            source_bucket: 'manual' as const,
          })),
          loadProvenance: vi.fn(async () =>
            provenance({ origin: 'manual', conversation: null }),
          ),
        })}
      />,
    );
    const inspector = await openMemory(user, 'Alpha project');
    expect(
      await within(inspector).findByRole('region', {
        name: 'Where it came from',
      }),
    ).toHaveTextContent('Saved by you or by Row-Bot, ');
    expect(inspector).toHaveAccessibleDescription(
      'Fact · Saved by you or by Row-Bot',
    );
  });

  it('a memory never recalled says so, and a failed read leaves the panel be', async () => {
    const user = userEvent.setup();
    let fail = false;
    const loadProvenance = vi.fn(async () => {
      if (fail) throw new Error('offline');
      return provenance({ last_recalled_at: '', uses: [] });
    });
    render(<KnowledgeHome {...props({ loadProvenance })} />);
    const inspector = await openMemory(user, 'Alpha project');
    const used = await within(inspector).findByRole('region', {
      name: 'Where it was used',
    });
    expect(used).toHaveTextContent('Not recalled yet.');
    expect(within(used).queryByRole('list')).toBeNull();

    fail = true;
    const quiet = await openMemory(user, 'Quiet preference');
    expect(
      await within(quiet).findByText(
        'Where this memory came from can’t be read right now.',
      ),
    ).toBeVisible();
    expect(
      within(quiet).getByRole('region', { name: 'Connections' }),
    ).toBeVisible();
  });

  it('says where a memory came from once: the Source fact shows only without an origin', async () => {
    const user = userEvent.setup();
    const loadProvenance = vi.fn(async (id: string) =>
      id === 'alpha'
        ? provenance()
        : provenance({ origin: 'other' as const, conversation: null }),
    );
    render(<KnowledgeHome {...props({ loadProvenance })} />);
    const inspector = await openMemory(user, 'Alpha project');
    await within(inspector).findByRole('region', {
      name: 'Where it came from',
    });
    const source = (panel: HTMLElement) =>
      within(panel).queryByText('Source', { selector: 'dt' });
    expect(source(inspector)).toBeNull();

    // No origin to show: the fact stays, in the header's words.
    const quiet = await openMemory(user, 'Quiet preference');
    await within(quiet).findByRole('region', { name: 'Where it was used' });
    expect(
      within(quiet).queryByRole('region', { name: 'Where it came from' }),
    ).toBeNull();
    // The panel is told there is no origin just after the section shows.
    const fact = await within(quiet).findByText('Source', { selector: 'dt' });
    const words = fact.nextElementSibling?.textContent ?? '';
    expect(words).toMatch(/^From /);
    expect(quiet).toHaveAccessibleDescription(
      expect.stringContaining(` · ${words}`),
    );
  });

  it('keeps the chat link and the Source fact when the provenance can’t be read', async () => {
    const user = userEvent.setup();
    const onOpenConversation = vi.fn();
    render(
      <KnowledgeHome
        {...props({
          onOpenConversation,
          loadProvenance: vi.fn(async () => {
            throw new Error('offline');
          }),
          loadDetail: vi.fn(async (id: string) => ({
            ...detail(id),
            source_context: ['thread id: thread-42', 'thread name: Planning'],
          })),
        })}
      />,
    );
    const inspector = await openMemory(user, 'Alpha project');
    expect(
      await within(inspector).findByText(
        'Where this memory came from can’t be read right now.',
      ),
    ).toBeVisible();
    await user.click(
      within(inspector).getByRole('button', {
        name: 'Open source conversation: Planning',
      }),
    );
    expect(onOpenConversation).toHaveBeenCalledWith('thread-42');
    expect(
      within(inspector).getByText('Source', { selector: 'dt' })
        .nextElementSibling,
    ).toHaveTextContent('From conversations');
  });
});
