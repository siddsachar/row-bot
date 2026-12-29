import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, onTestFinished, vi } from 'vitest';
import type { EntitySummaryPage } from '../../api/types';
import KnowledgeHome from './KnowledgeHome';
import type { KnowledgeGraphNode } from './KnowledgeHome';
import {
  detail,
  empty,
  imported,
  listedMemories,
  phoneRows,
  populated,
  props,
  savedMemories,
  windowWidth,
} from './knowledge-test-data';

vi.mock('./KnowledgeDocuments', () => import('./knowledge-documents-standin'));
const canvas = vi.hoisted(() => ({ fails: false }));

// The canvas needs WebGL; what it draws and a tap on a memory are what count here.
vi.mock('./KnowledgeGraphCanvas', async () => {
  const { forwardRef, useEffect } = await import('react');
  return {
    default: forwardRef<
      unknown,
      {
        nodes: KnowledgeGraphNode[];
        onSelect: (id: string | null) => void;
        onStatus?: (status: 'ready' | 'failed') => void;
      }
    >(function Canvas({ nodes, onSelect, onStatus }, _ref) {
      useEffect(() => {
        onStatus?.(canvas.fails ? 'failed' : 'ready');
        // Once, as the canvas reports it.
        // eslint-disable-next-line react-hooks/exhaustive-deps
      }, []);
      return (
        <ul aria-label="Drawn">
          {nodes.map((node) => (
            <li key={node.id}>
              <button type="button" onClick={() => onSelect(node.id)}>
                {node.subject}
              </button>
            </li>
          ))}
        </ul>
      );
    }),
  };
});

/** The memories the graph draws. */
const drawn = () =>
  within(screen.getByRole('list', { name: 'Drawn' }))
    .getAllByRole('button')
    .map((button) => button.textContent);

describe('the graph on a phone', () => {
  // User - Alpha - Beta; Quiet preference has no links.
  const chained = {
    ...populated,
    nodes: [
      ...populated.nodes,
      { ...populated.nodes[1], id: 'beta', subject: 'Beta release' },
    ],
    edges: [
      ...populated.edges,
      {
        ...populated.edges[0],
        id: 'e9',
        source_id: 'alpha',
        target_id: 'beta',
      },
    ],
    total_entities: 4,
  };

  it('starts at the person’s links; a tap opens a memory and brings its links in; Show more takes the rest', async () => {
    windowWidth(390);
    const user = userEvent.setup();
    render(<KnowledgeHome {...props({ snapshot: chained })} />);
    // The list comes first.
    expect(phoneRows()).toHaveLength(4);
    await user.click(screen.getByRole('button', { name: 'Show as a graph' }));
    await screen.findByRole('list', { name: 'Drawn' });
    expect(drawn()).toEqual(['User', 'Alpha project']);
    expect(screen.getByText('Showing 2 of 4 memories')).toBeVisible();

    await user.click(screen.getByRole('button', { name: 'Alpha project' }));
    await screen.findByRole('dialog', { name: 'Alpha project' });
    await user.click(screen.getByRole('button', { name: 'Close dialog' }));
    expect(drawn()).toEqual(['User', 'Alpha project', 'Beta release']);

    await user.click(screen.getByRole('button', { name: 'Show more' }));
    await user.click(screen.getByRole('button', { name: 'Show more' }));
    expect(drawn()).toHaveLength(4);
    expect(screen.getByText('All 4 memories')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Show more' })).toBeNull();

    await user.click(screen.getByRole('button', { name: 'Show as a list' }));
    expect(phoneRows()).toHaveLength(4);
  });

  it('counts the memories that aren’t loaded too, and Show more goes on into them', async () => {
    windowWidth(390);
    const user = userEvent.setup();
    const onShowAll = vi.fn();
    render(
      <KnowledgeHome
        {...props({
          snapshot: { ...chained, total_entities: 6500, truncated: true },
          onShowAll,
        })}
      />,
    );
    await user.click(screen.getByRole('button', { name: 'Show as a graph' }));
    await screen.findByRole('list', { name: 'Drawn' });
    expect(screen.getByText('Showing 2 of 6,500 memories')).toBeVisible();
    const more = screen.getByRole('button', { name: 'Show more' });
    for (let ring = 0; drawn().length < 4 && ring < 4; ring += 1)
      await user.click(more);
    expect(screen.getByText('Showing 4 of 6,500 memories')).toBeVisible();
    expect(onShowAll).not.toHaveBeenCalled();
    await user.click(more);
    expect(onShowAll).toHaveBeenCalledOnce();
  });

  it('offers the list when the phone can’t draw it', async () => {
    windowWidth(390);
    canvas.fails = true;
    onTestFinished(() => {
      canvas.fails = false;
    });
    const user = userEvent.setup();
    render(<KnowledgeHome {...props({ snapshot: chained })} />);
    await user.click(screen.getByRole('button', { name: 'Show as a graph' }));
    await user.click(
      await screen.findByRole('button', { name: 'Show the list' }),
    );
    expect(phoneRows()).toHaveLength(4);
  });
});

describe('on a phone', () => {
  it('opens Documents beside Memories, and from its empty state with the file picker', async () => {
    windowWidth(390);
    const user = userEvent.setup();
    const { rerender } = render(
      <KnowledgeHome {...props({ snapshot: imported })} />,
    );
    await user.click(screen.getByRole('radio', { name: 'Documents' }));
    expect(screen.getByText('The document list')).toBeVisible();
    await user.click(screen.getByRole('radio', { name: 'Memories' }));
    expect(screen.queryByText('The document list')).toBeNull();

    rerender(<KnowledgeHome {...props({ snapshot: empty })} />);
    expect(screen.getByText('No memories yet')).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Add documents' }));
    expect(screen.getByText('The document list')).toBeVisible();
    expect(screen.getByText('The file picker, asked 1')).toBeVisible();
    // Coming back later only shows them.
    await user.click(screen.getByRole('radio', { name: 'Memories' }));
    await user.click(screen.getByRole('radio', { name: 'Documents' }));
    expect(screen.queryByText(/The file picker/)).toBeNull();
  });

  it('shows Documents while memories load or can’t be read, with the way back', async () => {
    windowWidth(390);
    const user = userEvent.setup();
    const { rerender } = render(
      <KnowledgeHome
        {...props({ snapshot: null, loading: true, initialView: 'documents' })}
      />,
    );
    expect(screen.getByText('The document list')).toBeVisible();
    expect(screen.queryByText('Loading memories…')).toBeNull();

    rerender(
      <KnowledgeHome
        {...props({
          snapshot: { ...populated, availability: 'corrupt' },
          initialView: 'documents',
        })}
      />,
    );
    expect(screen.getByText('The document list')).toBeVisible();
    expect(screen.queryByText('Memories unavailable')).toBeNull();
    await user.click(screen.getByRole('radio', { name: 'Memories' }));
    expect(screen.getByText('Memories unavailable')).toBeVisible();
    await user.click(screen.getByRole('radio', { name: 'Documents' }));
    expect(screen.getByText('The document list')).toBeVisible();
  });

  it('lists memories to search, filter by type and delete; the graph, filters and Dream Cycle are not there', async () => {
    windowWidth(390);
    const user = userEvent.setup();
    const onAdd = vi.fn();
    const onDelete = vi.fn(async () => true);
    render(
      <KnowledgeHome
        {...props({
          snapshot: imported,
          onAdd,
          onDelete,
          onDeleteMany: vi.fn(),
        })}
      />,
    );
    const search = screen.getByRole('searchbox', { name: 'Search memories' });
    expect(search).toHaveAttribute('placeholder', 'Search 4 memories');
    // Newest first; each row says its kind, any status, an import's app.
    expect(phoneRows()).toEqual([
      'Prefers metric units',
      'User',
      'Alpha project',
      'Quiet preference',
    ]);
    expect(
      screen.getByRole('button', { name: /^Prefers metric units/ }),
    ).toHaveTextContent(
      'Preference · Imported from ChatGPT · Kilometres and Celsius',
    );
    expect(
      screen.getByRole('button', { name: /^Alpha project/ }),
    ).toHaveTextContent('Fact · Needs review · A saved project fact');
    // An icon chip per kind, the most common first, and Imported.
    const chips = screen.getByRole('radiogroup', { name: 'Memory type' });
    expect(
      within(chips)
        .getAllByRole('radio')
        .map((chip) => chip.textContent),
    ).toEqual(['All', 'Preferences', 'Facts', 'People', 'Imported']);
    for (const chip of within(chips).getAllByRole('radio'))
      expect(chip.querySelector('svg')).not.toBeNull();
    for (const name of ['Filters', 'Run Dream Cycle', 'Refresh knowledge'])
      expect(screen.queryByRole('button', { name })).toBeNull();
    // Its views are Memories and Documents: no graph.
    const views = screen.getByRole('radiogroup', { name: 'Knowledge view' });
    expect(
      within(views)
        .getAllByRole('radio')
        .map((view) => view.textContent),
    ).toEqual(['Memories', 'Documents']);
    expect(screen.queryByRole('group', { name: 'Memory types' })).toBeNull();
    expect(screen.queryByRole('table')).toBeNull();
    expect(screen.queryByLabelText('Knowledge statistics')).toBeNull();
    await user.click(within(chips).getByRole('radio', { name: 'Preferences' }));
    expect(phoneRows()).toEqual(['Prefers metric units', 'Quiet preference']);
    await user.click(within(chips).getByRole('radio', { name: 'Imported' }));
    expect(phoneRows()).toEqual(['Prefers metric units']);
    await user.click(within(chips).getByRole('radio', { name: 'All' }));

    // Search reads names, descriptions, kinds and an import's app.
    await user.type(search, 'chatgpt');
    expect(phoneRows()).toEqual(['Prefers metric units']);
    expect(screen.getByRole('status')).toHaveTextContent('1 memory');
    await user.clear(search);
    await user.type(search, 'project');
    expect(phoneRows()).toEqual(['Alpha project']);
    await user.clear(search);
    await user.type(search, 'nothing like it');
    expect(screen.queryByRole('list', { name: 'Memories' })).toBeNull();
    expect(
      screen.getByText('No memory matches “nothing like it”.'),
    ).toBeVisible();
    await user.clear(search);

    // The bin asks the usual reviewed deletion.
    await user.click(
      screen.getByRole('button', { name: 'Delete Alpha project' }),
    );
    expect(onDelete).toHaveBeenCalledWith('alpha', 'Alpha project');
    await user.click(screen.getByRole('button', { name: 'Add memory' }));
    expect(onAdd).toHaveBeenCalledOnce();
  });

  it('keeps the desktop view chosen, and its chip falls back to All when its last memory goes', async () => {
    const setWidth = windowWidth(1280);
    const user = userEvent.setup();
    const { rerender } = render(<KnowledgeHome {...props()} />);
    await user.click(screen.getByRole('radio', { name: 'List' }));
    expect(listedMemories()).toHaveLength(3);

    setWidth(390);
    expect(screen.queryByRole('table')).toBeNull();
    await user.click(screen.getByRole('radio', { name: 'Facts' }));
    expect(phoneRows()).toEqual(['Alpha project']);
    rerender(
      <KnowledgeHome
        {...props({
          snapshot: {
            ...populated,
            nodes: populated.nodes.filter((node) => node.id !== 'alpha'),
            total_entities: 2,
          },
        })}
      />,
    );
    expect(screen.getByRole('radio', { name: 'All' })).toBeChecked();
    expect(screen.queryByRole('radio', { name: 'Facts' })).toBeNull();
    expect(phoneRows()).toEqual(['User', 'Quiet preference']);

    // Wider again: the List chosen there is back, not reset to the graph.
    setWidth(1280);
    expect(screen.getByRole('radio', { name: 'List' })).toBeChecked();
    expect(listedMemories()).toHaveLength(2);
  });

  it('says when there are no memories yet, or they cannot be read, and shows only some with a way to all', async () => {
    windowWidth(375);
    const user = userEvent.setup();
    const onAdd = vi.fn();
    const reload = vi.fn();
    const onShowAll = vi.fn();
    const { rerender } = render(
      <KnowledgeHome {...props({ snapshot: empty, onAdd })} />,
    );
    expect(screen.getByText('No memories yet')).toBeVisible();
    expect(screen.queryByRole('searchbox')).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Add memory' }));
    expect(onAdd).toHaveBeenCalledOnce();

    rerender(
      <KnowledgeHome
        {...props({
          snapshot: { ...populated, availability: 'corrupt' },
          reload,
        })}
      />,
    );
    expect(screen.getByText('Memories unavailable')).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(reload).toHaveBeenCalledOnce();

    rerender(
      <KnowledgeHome
        {...props({
          snapshot: { ...populated, truncated: true, total_entities: 2500 },
          onShowAll,
        })}
      />,
    );
    expect(screen.getByText(/^Showing 3 of 2,500\./)).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Show all' }));
    expect(onShowAll).toHaveBeenCalledOnce();
  });
});

describe('a memory’s sheet on a phone', () => {
  it('says what it is, where it came from and what can be done, and Edit opens the editor in its place', async () => {
    windowWidth(375);
    const user = userEvent.setup();
    const onEdit = vi.fn();
    const onLifecycle = vi.fn(async () => true);
    const loadDetail = vi.fn(async () => ({
      ...detail('alpha'),
      revision: 'r1',
      project_ids: ['p1', 'p2'],
      can_archive: true,
    }));
    const loadProvenance = vi.fn(async () => ({
      schema_version: 1 as const,
      entity_id: 'alpha',
      revision: 'r1',
      project_ids: ['p1', 'p2'],
      message_index: null,
      changed_at: '',
      availability: 'available' as const,
      origin: 'chat' as const,
      app_label: '',
      learned_at: '2026-09-18T10:00:00Z',
      conversation: {
        id: 'chat-1',
        name: 'Planning Alpha',
        state: 'present' as const,
      },
      document: null,
      recall_count: 0,
      last_recalled_at: '',
      uses: [],
      uses_availability: 'available' as const,
    }));
    render(
      <KnowledgeHome
        {...props({
          loadDetail,
          loadProvenance,
          onEdit,
          onLifecycle,
          onOpenConversation: vi.fn(),
          projectNames: { p1: 'Launch', p2: 'Garden' },
        })}
      />,
    );
    await user.click(screen.getByRole('button', { name: /^Alpha project/ }));
    const sheet = await screen.findByRole('dialog', { name: 'Alpha project' });
    expect(onEdit).not.toHaveBeenCalled();
    expect(
      await within(sheet).findByText(/^Learned in Launch and Garden/),
    ).toBeVisible();
    expect(
      await within(sheet).findByRole('button', {
        name: 'Open the chat “Planning Alpha”',
      }),
    ).toBeVisible();

    await user.click(
      within(sheet).getByRole('button', { name: 'Move to general memory' }),
    );
    expect(onLifecycle).toHaveBeenCalledWith(
      'alpha',
      'r1',
      'knowledge.make_general',
      'Alpha project',
    );
    // Read again as it is now.
    expect(loadDetail).toHaveBeenCalledTimes(2);

    await user.click(within(sheet).getByRole('button', { name: 'Edit' }));
    expect(onEdit).toHaveBeenCalledWith('alpha');
    expect(screen.queryByRole('dialog', { name: 'Alpha project' })).toBeNull();
  });

  it('stays open when a delete is called off, and closes once the memory is gone', async () => {
    windowWidth(390);
    const user = userEvent.setup();
    const onDelete = vi
      .fn()
      .mockResolvedValueOnce(false)
      .mockResolvedValueOnce(true);
    render(<KnowledgeHome {...props({ onDelete })} />);
    await user.click(screen.getByRole('button', { name: /^Alpha project/ }));
    const sheet = await screen.findByRole('dialog', { name: 'Alpha project' });
    const remove = within(sheet).getByRole('button', { name: 'Delete' });
    await user.click(remove);
    expect(sheet).toBeInTheDocument();
    await user.click(remove);
    expect(screen.queryByRole('dialog', { name: 'Alpha project' })).toBeNull();
  });

  it('says when it could not be read, with another try', async () => {
    windowWidth(390);
    const user = userEvent.setup();
    const loadDetail = vi
      .fn()
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValue(detail('alpha'));
    render(<KnowledgeHome {...props({ loadDetail })} />);
    await user.click(screen.getByRole('button', { name: /^Alpha project/ }));
    expect(
      await screen.findByText('This memory could not be read'),
    ).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(screen.queryByText('This memory could not be read')).toBeNull();
  });

  it('still opens the chat it came from when where it came from can’t be read', async () => {
    windowWidth(375);
    const user = userEvent.setup();
    const onOpenConversation = vi.fn();
    render(
      <KnowledgeHome
        {...props({
          onOpenConversation,
          loadProvenance: vi.fn(async () => {
            throw new Error('offline');
          }),
          loadDetail: vi.fn(async () => ({
            ...detail('alpha'),
            source_context: ['thread id: thread-42', 'thread name: Planning'],
          })),
        })}
      />,
    );
    await user.click(screen.getByRole('button', { name: /^Alpha project/ }));
    const sheet = await screen.findByRole('dialog', { name: 'Alpha project' });
    expect(
      await within(sheet).findByText(
        'Where this memory came from can’t be read right now.',
      ),
    ).toBeVisible();
    await user.click(
      within(sheet).getByRole('button', {
        name: 'Open source conversation: Planning',
      }),
    );
    expect(onOpenConversation).toHaveBeenCalledWith('thread-42');
  });
});

describe('Knowledge’s other parts on a phone', () => {
  it('imports, shows Activity and opens the settings from the ⋯ menu', async () => {
    windowWidth(390);
    const user = userEvent.setup();
    const onImport = vi.fn();
    const onMemorySettings = vi.fn();
    const onDream = vi.fn(async () => {
      throw new Error('Dream Cycle is already running.');
    });
    render(
      <KnowledgeHome
        {...props({
          onImport,
          onMemorySettings,
          onDream,
          dream: { ...props().dream, available: true },
          loadRecalls: vi.fn(() => new Promise<never>(() => undefined)),
        })}
      />,
    );
    const choose = async (name: string) => {
      await user.click(screen.getByRole('button', { name: 'More' }));
      await user.click(screen.getByRole('menuitem', { name }));
    };
    await choose('Import memories');
    expect(onImport).toHaveBeenCalledOnce();
    await choose('Memory & documents settings');
    expect(onMemorySettings).toHaveBeenCalledOnce();
    await choose('Activity');
    expect(screen.queryByRole('list', { name: 'Memories' })).toBeNull();
    // Dream Cycle is here, as on the computer, and says when it can't start.
    await user.click(screen.getByRole('button', { name: /Dream Cycle/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Dream Cycle is already running.',
    );
    // Activity isn't one of the tabs, and Memories is the way back.
    await user.click(screen.getByRole('radio', { name: 'Memories' }));
    expect(screen.getByRole('list', { name: 'Memories' })).toBeVisible();
  });

  it('says how a Dream Cycle run went', async () => {
    windowWidth(390);
    const user = userEvent.setup();
    render(
      <KnowledgeHome
        {...props({
          dream: {
            available: true,
            enabled: true,
            state: 'error',
            message: 'Dream Cycle completed with errors.',
          },
        })}
      />,
    );
    await user.click(screen.getByRole('button', { name: 'More' }));
    await user.click(screen.getByRole('menuitem', { name: 'Activity' }));
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Dream Cycle completed with errors.',
    );
    expect(screen.getByRole('alert')).not.toHaveClass('visually-hidden');
  });

  it('shows a run that ended once, in its list, and still announces it', async () => {
    windowWidth(390);
    const user = userEvent.setup();
    const summary = '1 merge(s), in 42s';
    render(
      <KnowledgeHome
        {...props({
          dream: {
            available: true,
            enabled: true,
            state: 'success',
            message: 'Dream Cycle completed.',
            summary,
          },
          dreamRuns: [
            {
              timestamp: '2026-12-24T02:00:00Z',
              summary,
              merges: [],
              enrichments: [],
              inferred_relations: [],
              errors: [],
            },
          ],
        })}
      />,
    );
    await user.click(screen.getByRole('button', { name: 'More' }));
    await user.click(screen.getByRole('menuitem', { name: 'Activity' }));
    const runs = screen.getByRole('list', { name: 'Dream Cycle runs' });
    expect(within(runs).getByText('Nothing to tidy')).toBeVisible();
    const said = screen
      .getAllByRole('status')
      .find((status) => status.textContent === 'Nothing to tidy.');
    expect(said).toHaveClass('visually-hidden');
  });

  it('holds the clean-up suggestions in Review, and opens on the view a link names', async () => {
    windowWidth(390);
    const cleanUp = <section aria-label="Clean-up suggestions">Tidy</section>;
    const { rerender } = render(
      <KnowledgeHome {...props({ cleanUp, initialView: 'review' })} />,
    );
    expect(
      screen.getByRole('region', { name: 'Clean-up suggestions' }),
    ).toBeVisible();
    // Another link, while it is open.
    rerender(
      <KnowledgeHome {...props({ cleanUp, initialView: 'activity' })} />,
    );
    expect(screen.getByRole('heading', { name: 'Activity' })).toBeVisible();
    rerender(<KnowledgeHome {...props({ cleanUp, initialView: 'list' })} />);
    expect(screen.getByRole('list', { name: 'Memories' })).toBeVisible();
  });

  it('counts what waits in Review and opens it there', async () => {
    windowWidth(390);
    const user = userEvent.setup();
    const listMemories = vi.fn(
      async () =>
        ({
          schema_version: 1,
          availability: 'available',
          revision: 'q1',
          total: 1,
          next_cursor: null,
          items: [
            {
              id: 'alpha',
              subject: 'Alpha project',
              entity_type: 'fact',
              description: 'A saved project fact',
              updated_at: '2026-09-18T10:00:00Z',
            },
          ],
        }) as unknown as EntitySummaryPage,
    );
    render(
      <KnowledgeHome
        {...props({
          snapshot: { ...populated, status_counts: { needs_review: 1 } },
          listMemories,
          onLifecycle: vi.fn(async () => true),
        })}
      />,
    );
    await user.click(screen.getByRole('radio', { name: 'Review (1)' }));
    expect(
      await screen.findByRole('group', { name: 'Alpha project' }),
    ).toBeVisible();
    expect(listMemories).toHaveBeenCalledWith(
      { status: 'needs_review' },
      undefined,
      expect.any(AbortSignal),
    );
  });

  it('shows and exports one project’s memories, or general memory', async () => {
    windowWidth(390);
    const user = userEvent.setup();
    const onExportMemories = vi.fn();
    render(
      <KnowledgeHome
        {...props({
          onExportMemories,
          projectNames: { p1: 'Launch' },
          snapshot: savedMemories(
            populated.nodes.map((node) =>
              node.id === 'alpha' ? { ...node, project_ids: ['p1'] } : node,
            ),
          ),
        })}
      />,
    );
    // Export takes the memories of the scope chosen, and says which.
    const exports = async (words: string, scope: string) => {
      await user.click(screen.getByRole('button', { name: 'More' }));
      const item = screen.getByRole('menuitem', { name: /^Export memories/ });
      expect(item).toHaveTextContent(words);
      await user.click(item);
      expect(onExportMemories).toHaveBeenLastCalledWith(scope);
    };
    await exports('Markdown files, one per memory', '');
    await user.click(screen.getByRole('button', { name: 'Scope: Everything' }));
    // The same choices as on a computer, with each project's count.
    expect(
      screen.getAllByRole('menuitem').map((item) => item.textContent),
    ).toEqual(['Everything', 'General, no project', 'Launch · 1 memory']);
    await user.click(
      screen.getByRole('menuitem', { name: 'Launch · 1 memory' }),
    );
    expect(phoneRows()).toEqual(['Alpha project']);
    await exports('Only memories learned in Launch', 'p1');
    await user.click(screen.getByRole('button', { name: 'Scope: Launch' }));
    await user.click(
      screen.getByRole('menuitem', { name: 'General, no project' }),
    );
    expect(phoneRows()).toEqual(['User', 'Quiet preference']);
    await exports('Only general memory', 'general');
  });

  it('offers no project in Review or Activity, which always show everything, and keeps the one chosen', async () => {
    windowWidth(390);
    const user = userEvent.setup();
    const listMemories = vi.fn(
      async () =>
        ({
          schema_version: 1,
          availability: 'available',
          revision: 'q1',
          total: 1,
          next_cursor: null,
          items: [
            {
              id: 'alpha',
              subject: 'Alpha project',
              entity_type: 'fact',
              description: 'A saved project fact',
              updated_at: '2026-09-18T10:00:00Z',
            },
          ],
        }) as unknown as EntitySummaryPage,
    );
    render(
      <KnowledgeHome
        {...props({
          initialProject: 'p2',
          projectNames: { p2: 'Garden' },
          snapshot: { ...populated, status_counts: { needs_review: 1 } },
          listMemories,
          onLifecycle: vi.fn(async () => true),
          loadRecalls: vi.fn(async () => ({
            items: [],
            next_cursor: null,
          })) as never,
        })}
      />,
    );
    const picker = () => screen.queryByRole('button', { name: /^Scope:/ });
    expect(picker()).toHaveAccessibleName('Scope: Garden');
    await user.click(screen.getByRole('radio', { name: 'Review (1)' }));
    // Learned outside Garden, and still waiting here.
    expect(
      await screen.findByRole('group', { name: 'Alpha project' }),
    ).toBeVisible();
    expect(picker()).toBeNull();
    await user.click(screen.getByRole('button', { name: 'More' }));
    await user.click(screen.getByRole('menuitem', { name: 'Activity' }));
    expect(picker()).toBeNull();
    await user.click(screen.getByRole('radio', { name: 'Memories' }));
    expect(picker()).toHaveAccessibleName('Scope: Garden');
  });

  it('opens on Memories whatever a computer showed last, and leaves that remembered', async () => {
    localStorage.setItem('row-bot.knowledge-view.v1', 'activity');
    onTestFinished(() => localStorage.removeItem('row-bot.knowledge-view.v1'));
    windowWidth(390);
    const user = userEvent.setup();
    render(<KnowledgeHome {...props({ cleanUp: <p>Clean-up</p> })} />);
    expect(phoneRows()).toHaveLength(3);
    await user.click(screen.getByRole('radio', { name: /^Review/ }));
    expect(screen.getByText('Clean-up')).toBeVisible();
    expect(localStorage.getItem('row-bot.knowledge-view.v1')).toBe('activity');
  });

  it('says when it can’t read which projects some memories belong to', async () => {
    windowWidth(390);
    const user = userEvent.setup();
    render(
      <KnowledgeHome
        {...props({
          initialProject: 'p1',
          projectNames: { p1: 'Launch', p2: 'Garden' },
          loadDetail: vi.fn(async (id: string) => ({
            ...detail(id),
            project_ids: null,
          })),
          onLifecycle: vi.fn(async () => true),
          snapshot: savedMemories(
            populated.nodes.map((node) => ({
              ...node,
              project_ids:
                node.id === 'alpha' ? null : node.is_user ? [] : ['p1'],
            })),
          ),
        })}
      />,
    );
    const words =
      '1 memory left out: Row-Bot can’t read which projects it belongs to right now.';
    expect(phoneRows()).toEqual(['Quiet preference']);
    expect(screen.getByText(words)).toBeVisible();
    // Garden may have one: "nothing yet" would be wrong.
    await user.click(screen.getByRole('button', { name: 'Scope: Launch' }));
    await user.click(screen.getByRole('menuitem', { name: 'Garden' }));
    expect(screen.getByText(words)).toBeVisible();
    expect(screen.queryByText('Nothing learned in Garden yet.')).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Show all' }));
    expect(phoneRows()).toHaveLength(3);
    expect(screen.queryByText(words)).toBeNull();
    // Its own page says so too, and offers no move it couldn't make.
    await user.click(screen.getByRole('button', { name: /^Alpha project/ }));
    const sheet = await screen.findByRole('dialog', { name: 'Alpha project' });
    expect(
      await within(sheet).findByText(
        /can’t read which projects this belongs to right now/,
      ),
    ).toBeVisible();
    expect(
      within(sheet).queryByRole('button', { name: 'Move to general memory' }),
    ).toBeNull();
  });

  it('searches a project’s memories that are not loaded, and says how many there are', async () => {
    windowWidth(390);
    const user = userEvent.setup();
    const onDelete = vi.fn();
    const onShowAll = vi.fn();
    const listMemories = vi.fn(
      async () =>
        ({
          availability: 'available',
          total: 30,
          items: [
            {
              id: 'alpha',
              subject: 'Alpha project',
              entity_type: 'fact',
              description: '',
              updated_at: '',
            },
            {
              id: 'far',
              subject: 'Far chapter',
              entity_type: 'fact',
              description: 'About Alpha',
              updated_at: '',
            },
          ],
        }) as unknown as EntitySummaryPage,
    );
    const snapshot = {
      ...savedMemories(
        populated.nodes
          .filter((node) => node.id === 'alpha')
          .map((node) => ({ ...node, project_ids: ['p1'] })),
      ),
      project: 'p1',
      total_entities: 6000,
      saved_entities: 9000,
      truncated: true,
    };
    const shown = (extra: object) => (
      <KnowledgeHome
        {...props({
          initialProject: 'p1',
          projectNames: { p1: 'Launch' },
          snapshot,
          listMemories,
          loadDetail: vi.fn(async (id: string) => ({
            ...detail(id),
            subject: 'Far chapter',
          })),
          onDelete,
          onShowAll,
          ...extra,
        })}
      />
    );
    const { rerender } = render(shown({}));
    expect(screen.getByText(/^Showing 1 of 6,000\./)).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Show all' }));
    expect(onShowAll).toHaveBeenCalledOnce();
    rerender(shown({ showingAll: true }));
    expect(screen.getByText(/Search finds the rest/)).toBeVisible();

    await user.click(screen.getByRole('radio', { name: 'Facts' }));
    await user.type(
      screen.getByRole('searchbox', { name: 'Search memories' }),
      'alpha',
    );
    await waitFor(() =>
      expect(phoneRows()).toEqual(['Alpha project', 'Far chapter']),
    );
    expect(listMemories).toHaveBeenCalledExactlyOnceWith(
      {
        query: 'alpha',
        entityType: 'fact',
        source: undefined,
        project: 'p1',
      },
      undefined,
      expect.any(AbortSignal),
    );
    // More match than one answer holds.
    expect(screen.getByText(/^30 memories match\./)).toBeVisible();
    await user.click(
      screen.getByRole('button', { name: 'Delete Far chapter' }),
    );
    expect(onDelete).toHaveBeenCalledWith('far', 'Far chapter');
    await user.click(screen.getByRole('button', { name: /^Far chapter/ }));
    expect(
      await screen.findByRole('dialog', { name: 'Far chapter' }),
    ).toBeVisible();
  });

  it('never says no memory matches when the search failed', async () => {
    windowWidth(390);
    const user = userEvent.setup();
    const listMemories = vi.fn(async () => {
      throw new Error('offline');
    });
    render(
      <KnowledgeHome
        {...props({
          listMemories,
          snapshot: { ...populated, truncated: true, total_entities: 2500 },
        })}
      />,
    );
    const search = screen.getByRole('searchbox', { name: 'Search memories' });
    await user.type(search, 'zebra');
    expect(
      await screen.findByText(/couldn’t search every memory just now/),
    ).toBeVisible();
    expect(screen.queryByText(/No memory matches/)).toBeNull();
    // What is loaded is still found, and the rest isn't claimed.
    await user.clear(search);
    await user.type(search, 'alpha');
    expect(phoneRows()).toContain('Alpha project');
    expect(
      await screen.findByText(/couldn’t search every memory just now/),
    ).toBeVisible();
  });

  it('asks the server nothing when every memory is loaded, and claims nothing while a project is read', async () => {
    windowWidth(390);
    const user = userEvent.setup();
    const listMemories = vi.fn();
    const { rerender } = render(<KnowledgeHome {...props({ listMemories })} />);
    await user.type(
      screen.getByRole('searchbox', { name: 'Search memories' }),
      'zebra',
    );
    expect(screen.getByText('No memory matches “zebra”.')).toBeVisible();
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(listMemories).not.toHaveBeenCalled();
    await user.clear(
      screen.getByRole('searchbox', { name: 'Search memories' }),
    );

    rerender(
      <KnowledgeHome
        {...props({
          initialProject: 'p2',
          projectNames: { p2: 'Garden' },
          snapshot: { ...populated, truncated: true, total_entities: 2500 },
          loading: true,
        })}
      />,
    );
    expect(screen.getByText('Loading memories…')).toBeVisible();
    expect(screen.queryByText('Nothing learned in Garden yet.')).toBeNull();
    expect(screen.queryByText('No memories yet')).toBeNull();
  });

  it('says a project a link asked for has no memories yet, with one tap to all of them', async () => {
    windowWidth(390);
    const user = userEvent.setup();
    render(
      <KnowledgeHome
        {...props({ initialProject: 'p2', projectNames: { p2: 'Garden' } })}
      />,
    );
    expect(screen.getByRole('button', { name: 'Scope: Garden' })).toBeVisible();
    expect(screen.getByText('Nothing learned in Garden yet.')).toBeVisible();
    // The way out is beside it.
    await user.click(screen.getByRole('button', { name: 'Show all' }));
    expect(phoneRows()).toHaveLength(3);
  });
});

describe('a link to one memory on a phone (U99)', () => {
  it('opens its sheet over Memories, and closing it leaves the list', async () => {
    windowWidth(390);
    const user = userEvent.setup();
    const onMemoryOpened = vi.fn();
    const { rerender } = render(
      <KnowledgeHome {...props({ initialView: 'activity' })} />,
    );
    rerender(
      <KnowledgeHome {...props({ initialMemory: 'alpha', onMemoryOpened })} />,
    );
    expect(
      await screen.findByRole('dialog', { name: 'Alpha project' }),
    ).toBeVisible();
    expect(onMemoryOpened).toHaveBeenCalledTimes(1);
    rerender(<KnowledgeHome {...props()} />);
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(phoneRows()).toHaveLength(3);
  });
});
