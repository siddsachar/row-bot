import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, onTestFinished, vi } from 'vitest';
import type { EntitySummary, EntitySummaryPage } from '../../api/types';
import KnowledgeHome, {
  type KnowledgeGraphEdge,
  type KnowledgeGraphNode,
  type KnowledgeGraphSnapshot,
  type KnowledgeMemoryQuery,
  type KnowledgeNodeDetail,
} from './KnowledgeHome';
import type { KnowledgeGraphHandle } from './KnowledgeGraphCanvas';
import type { KnowledgeDreamRun } from './activity-words';
import {
  detail,
  empty,
  idleDream,
  chooseFrom,
  openMenu,
  openView,
  listedMemories,
  openFilters,
  openMemory,
  phoneRows,
  populated,
  props,
  savedMemories,
  revision,
  stats,
  windowWidth,
} from './knowledge-test-data';

vi.mock('./KnowledgeDocuments', () => import('./knowledge-documents-standin'));

type CanvasProps = {
  nodes: KnowledgeGraphNode[];
  edges: KnowledgeGraphEdge[];
  visible: ReadonlySet<string>;
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  onStatus?: (status: 'loading' | 'ready' | 'failed') => void;
};

// jsdom has no WebGL, so the real canvas always reports "failed" and Knowledge
// falls back to its list. Tests that need a working graph opt into a stand-in
// renderer that reports "ready" and records what Knowledge asks of it.
const fakeGraph = vi.hoisted(() => ({
  enabled: false,
  props: null as CanvasProps | null,
  handle: { fit: vi.fn(), zoom: vi.fn(), focus: vi.fn() },
}));

vi.mock('./KnowledgeGraphCanvas', async (importOriginal) => {
  const actual =
    await importOriginal<typeof import('./KnowledgeGraphCanvas')>();
  const { createElement, forwardRef, useEffect, useImperativeHandle } =
    await import('react');
  const ReadyGraph = forwardRef<KnowledgeGraphHandle, CanvasProps>(
    function ReadyGraph(props, ref) {
      fakeGraph.props = props;
      useImperativeHandle(ref, () => fakeGraph.handle);
      const { onStatus } = props;
      useEffect(() => onStatus?.('ready'), [onStatus]);
      return createElement('div', { 'data-testid': 'ready-graph' });
    },
  );
  const Canvas = forwardRef<KnowledgeGraphHandle, CanvasProps>(
    function Canvas(props, ref) {
      return createElement(fakeGraph.enabled ? ReadyGraph : actual.default, {
        ...props,
        ref,
      });
    },
  );
  return { ...actual, default: Canvas };
});

afterEach(() => {
  localStorage.clear();
  fakeGraph.enabled = false;
  fakeGraph.props = null;
  vi.unstubAllGlobals();
});

describe('knowledge states', () => {
  it('renders the zero-entity memory-map empty state', async () => {
    const user = userEvent.setup();
    const reload = vi.fn();
    render(<KnowledgeHome {...props({ snapshot: empty, reload })} />);
    expect(screen.getByRole('region', { name: 'Knowledge' })).toBeVisible();
    expect(screen.getByText('No memories yet')).toBeVisible();
    expect(
      screen.queryByRole('combobox', { name: 'Search memories and documents' }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('radiogroup', { name: 'Show memories as' }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('group', { name: 'Memory types' }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(
      screen.queryByLabelText('Knowledge statistics'),
    ).not.toBeInTheDocument();
    // Refresh and the other views stay reachable while the map is empty.
    await chooseFrom(user, 'More Knowledge actions', 'Refresh');
    expect(reload).toHaveBeenCalledOnce();
    await openView(user, 'Activity');
    expect(
      screen.getByRole('button', { name: 'Run Dream Cycle' }),
    ).toBeEnabled();
  });

  it('shows loading, refresh errors, and unavailable graphs honestly', async () => {
    const user = userEvent.setup();
    const reload = vi.fn();
    const { rerender } = render(
      <KnowledgeHome {...props({ snapshot: null, loading: true, reload })} />,
    );
    expect(screen.getByRole('status')).toHaveTextContent(
      'Loading knowledge graph…',
    );
    expect(screen.queryByRole('radiogroup')).not.toBeInTheDocument();

    rerender(
      <KnowledgeHome
        {...props({ snapshot: null, error: 'The server is busy.', reload })}
      />,
    );
    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('Knowledge could not be refreshed');
    expect(alert).toHaveTextContent('The server is busy.');
    await user.click(within(alert).getByRole('button', { name: 'Try again' }));
    expect(reload).toHaveBeenCalledOnce();

    rerender(
      <KnowledgeHome
        {...props({
          snapshot: { ...empty, availability: 'missing' },
          reload,
        })}
      />,
    );
    expect(screen.getByText('Knowledge unavailable')).toBeVisible();
    expect(
      screen.getByText('Row-Bot hasn’t saved any memories yet.'),
    ).toBeVisible();
    expect(screen.queryByText('No memories yet')).not.toBeInTheDocument();

    rerender(
      <KnowledgeHome
        {...props({
          snapshot: { ...empty, availability: 'corrupt' },
          loading: true,
          reload,
        })}
      />,
    );
    expect(
      screen.getByText(/couldn’t read your memories safely/),
    ).toBeVisible();
    const more = await openMenu(user, 'More Knowledge actions');
    expect(
      within(more).getByRole('menuitem', { name: 'Refresh' }),
    ).toHaveAttribute('aria-disabled', 'true');
  });
});

describe('knowledge exploration', () => {
  it('falls back to the memory list with a note when WebGL is unavailable', async () => {
    const user = userEvent.setup();
    render(<KnowledgeHome {...props()} />);
    expect(
      screen.getByText(/The interactive graph needs WebGL/),
    ).toHaveAttribute('role', 'status');
    // Most connected first; ties keep a stable order.
    expect(listedMemories()).toEqual([
      'Alpha project',
      'User',
      'Quiet preference',
    ]);
    expect(screen.getByRole('radio', { name: 'Graph' })).toBeChecked();
    expect(
      screen.queryByRole('toolbar', { name: 'Graph navigation' }),
    ).not.toBeInTheDocument();
    expect(stats()).toHaveTextContent('3 memories');
    expect(stats()).toHaveTextContent('1 link');
    expect(stats()).not.toHaveTextContent('Showing');

    await user.click(screen.getByRole('radio', { name: 'List' }));
    expect(screen.getByRole('radio', { name: 'List' })).toBeChecked();
    expect(
      screen.queryByText(/The interactive graph needs WebGL/),
    ).not.toBeInTheDocument();
    expect(listedMemories()).toHaveLength(3);
  });

  it('filters populated topology by type, source, User hub, and orphan state', async () => {
    const user = userEvent.setup();
    render(<KnowledgeHome {...props()} />);
    const legend = screen.getByRole('group', { name: 'Memory types' });
    expect(
      within(legend)
        .getAllByRole('button')
        .map((button) => button.getAttribute('aria-label')),
    ).toEqual(['Preference, 1 memory', 'Person, 1 memory', 'Fact, 1 memory']);
    expect(screen.getByRole('button', { name: 'Filters' })).toHaveAttribute(
      'aria-pressed',
      'false',
    );

    // Type: the legend hides and restores one type at a time.
    const fact = within(legend).getByRole('button', { name: 'Fact, 1 memory' });
    await user.click(fact);
    expect(fact).toHaveAttribute('aria-pressed', 'false');
    expect(listedMemories()).toEqual(['User', 'Quiet preference']);
    expect(stats()).toHaveTextContent('Showing 2 of 3 memories');
    expect(screen.getByRole('button', { name: 'Filters' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await user.click(
      within(legend).getByRole('button', { name: 'Show all types' }),
    );
    expect(fact).toHaveAttribute('aria-pressed', 'true');
    expect(listedMemories()).toHaveLength(3);
    expect(
      within(legend).queryByRole('button', { name: 'Show all types' }),
    ).not.toBeInTheDocument();

    // Source: only memories from the chosen source bucket stay listed.
    let filters = await openFilters(user);
    const source = within(filters).getByRole('combobox', { name: 'Source' });
    expect(
      within(source)
        .getAllByRole('option')
        .map((option) => option.textContent),
    ).toEqual([
      'All sources',
      'From documents',
      'From conversations',
      'Saved by you or by Row-Bot',
    ]);
    await user.selectOptions(source, 'extraction');
    expect(listedMemories()).toEqual(['Alpha project']);
    await user.selectOptions(source, '');
    expect(listedMemories()).toHaveLength(3);

    // User hub, then orphans.
    await user.click(within(filters).getByRole('switch', { name: 'User hub' }));
    expect(listedMemories()).toEqual(['Alpha project', 'Quiet preference']);
    await user.click(
      within(filters).getByRole('switch', { name: 'Hide orphans' }),
    );
    expect(listedMemories()).toEqual(['Alpha project']);
    expect(stats()).toHaveTextContent('Showing 1 of 3 memories');

    // Nothing left: say so and offer the way back.
    await user.click(
      within(legend).getByRole('button', { name: 'Fact, 1 memory' }),
    );
    expect(listedMemories()).toEqual([]);
    expect(screen.getByText('No memories match these filters')).toBeVisible();
    filters = await openFilters(user);
    expect(
      within(filters).getByRole('switch', { name: 'User hub' }),
    ).not.toBeChecked();
    expect(
      within(filters).getByRole('switch', { name: 'Hide orphans' }),
    ).toBeChecked();
  });

  it('a narrow list takes the legend’s room, and Filters shows and hides types there', async () => {
    let resize = (_width: number) => {};
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(private readonly callback: ResizeObserverCallback) {}
        observe(target: Element) {
          if (target.className !== 'knowledge-stage') return;
          resize = (width) =>
            this.callback(
              [{ contentRect: { width } } as ResizeObserverEntry],
              this as unknown as ResizeObserver,
            );
        }
        unobserve() {}
        disconnect() {}
      },
    );
    onTestFinished(() => void vi.unstubAllGlobals());
    const user = userEvent.setup();
    render(<KnowledgeHome {...props()} />);
    const types = () => screen.queryByRole('group', { name: 'Memory types' });
    act(() => resize(712));
    expect(types()).toBeInTheDocument(); // The map keeps its legend.

    await user.click(screen.getByRole('radio', { name: 'List' }));
    expect(types()).toBeNull();
    const filters = await openFilters(user);
    const fact = within(filters).getByRole('button', {
      name: 'Fact, 1 memory',
    });
    await user.click(fact);
    expect(fact).toHaveAttribute('aria-pressed', 'false');
    expect(listedMemories()).toEqual(['User', 'Quiet preference']);
    await user.click(
      within(filters).getByRole('button', { name: 'Show all types' }),
    );
    expect(listedMemories()).toHaveLength(3);
    await user.click(fact);
    await user.keyboard('{Escape}');

    // Room again: the legend is back, with the same type still hidden.
    act(() => resize(1100));
    expect(
      within(types()!).getByRole('button', { name: 'Fact, 1 memory' }),
    ).toHaveAttribute('aria-pressed', 'false');
    expect(
      within(await openFilters(user)).queryByRole('group', {
        name: 'Memory types',
      }),
    ).toBeNull();
  });

  it('search suggests memories by name, then description, and Enter opens the best match', async () => {
    const user = userEvent.setup();
    const loadDetail = vi.fn(async (id: string) => detail(id));
    render(
      <KnowledgeHome
        {...props({
          loadDetail,
          snapshot: {
            ...populated,
            nodes: [
              ...populated.nodes,
              {
                ...populated.nodes[2],
                id: 'atlas',
                subject: 'Project Atlas',
                description: 'Roadmap for the atlas project',
                entity_type: 'project',
                orphan: true,
              },
            ],
            total_entities: 4,
          },
        })}
      />,
    );
    const search = screen.getByRole('combobox', {
      name: 'Search memories and documents',
    });
    const results = document.getElementById(
      search.getAttribute('aria-controls') ?? '',
    ) as HTMLElement;
    expect(results).toHaveAttribute('role', 'listbox');
    expect(results).not.toBeVisible();
    expect(search).toHaveAttribute('aria-expanded', 'false');

    await user.type(search, 'project');
    expect(search).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('listbox', { name: 'Matches' })).toBe(results);
    // A name that starts with the query ranks above one that contains it.
    const options = within(results).getAllByRole('option');
    expect(options.map((option) => option.textContent)).toEqual([
      'Project AtlasProject · 0',
      'Alpha projectFact · 1',
    ]);
    expect(options[0]).toHaveAttribute('aria-selected', 'true');

    await user.keyboard('{ArrowDown}');
    expect(options[1]).toHaveAttribute('aria-selected', 'true');
    expect(search).toHaveAttribute('aria-activedescendant', options[1].id);
    await user.keyboard('{Enter}');
    expect(
      await screen.findByRole('dialog', { name: 'Alpha project' }),
    ).toBeInTheDocument();
    expect(loadDetail).toHaveBeenCalledWith('alpha');
    expect(search).toHaveValue('Alpha project');
    expect(search).toHaveAttribute('aria-expanded', 'false');
    expect(
      screen.getByText('Alpha project and its connections are highlighted.'),
    ).toBeInTheDocument();

    // Descriptions match too; Enter takes the first suggestion.
    await user.clear(search);
    await user.type(search, 'isolated');
    expect(
      within(results)
        .getAllByRole('option')
        .map((option) => option.textContent),
    ).toEqual(['Quiet preferencePreference · 0']);
    await user.keyboard('{Enter}');
    expect(
      await screen.findByRole('dialog', { name: 'Quiet preference' }),
    ).toBeInTheDocument();
    expect(loadDetail).toHaveBeenLastCalledWith('quiet');
  });

  it('suggestions typed soon after leaving the search stay open when its delayed close comes due', () => {
    vi.useFakeTimers();
    onTestFinished(() => {
      vi.useRealTimers();
    });
    render(<KnowledgeHome {...props()} />);
    const search = screen.getByRole('combobox', {
      name: 'Search memories and documents',
    });
    // Leaving the search closes its suggestions a moment later; coming back and typing first keeps them open.
    act(() => search.focus());
    act(() => search.blur());
    act(() => search.focus());
    fireEvent.change(search, { target: { value: 'alpha' } });
    act(() => {
      vi.advanceTimersByTime(500);
    });
    expect(search).toHaveAttribute('aria-expanded', 'true');
    expect(
      screen.getByRole('option', { name: /Alpha project/ }),
    ).toBeInTheDocument();
  });

  it('search says when nothing matches and reveals memories hidden by filters', async () => {
    const user = userEvent.setup();
    render(<KnowledgeHome {...props()} />);
    const search = screen.getByRole('combobox', {
      name: 'Search memories and documents',
    });
    await user.type(search, 'zebra');
    expect(screen.getByText('No memory matches “zebra”.')).toHaveAttribute(
      'role',
      'status',
    );
    await user.keyboard('{Enter}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    // Escape closes the suggestions first, then clears the query.
    await user.keyboard('{Escape}');
    expect(search).toHaveValue('zebra');
    await user.keyboard('{Escape}');
    expect(search).toHaveValue('');

    const legend = screen.getByRole('group', { name: 'Memory types' });
    await user.click(
      within(legend).getByRole('button', { name: 'Fact, 1 memory' }),
    );
    expect(listedMemories()).not.toContain('Alpha project');
    await user.type(search, 'alpha{Enter}');
    expect(
      await screen.findByRole('dialog', { name: 'Alpha project' }),
    ).toBeInTheDocument();
    expect(
      within(legend).getByRole('button', { name: 'Fact, 1 memory' }),
    ).toHaveAttribute('aria-pressed', 'true');
    expect(listedMemories()).toContain('Alpha project');
  });

  it('search offers every memory when nothing matches the part that is loaded', async () => {
    const user = userEvent.setup();
    const onShowAll = vi.fn();
    const truncated = { ...populated, truncated: true, total_entities: 400 };
    const { rerender } = render(
      <KnowledgeHome {...props({ snapshot: truncated, onShowAll })} />,
    );
    const search = screen.getByRole('combobox', {
      name: 'Search memories and documents',
    });
    await user.type(search, 'zebra');
    const status = screen.getByText('No match in the 3 shown.');
    expect(status).toHaveAttribute('role', 'status');
    expect(screen.queryByText(/No memory matches/)).not.toBeInTheDocument();
    await user.click(
      within(status).getByRole('button', { name: 'Search all 400 memories' }),
    );
    expect(onShowAll).toHaveBeenCalledOnce();
    // The query and suggestions stay put while every memory loads.
    expect(search).toHaveValue('zebra');
    expect(search).toHaveFocus();

    // Once every memory is loaded, or when none can be, it is a plain miss.
    rerender(
      <KnowledgeHome
        {...props({ snapshot: truncated, onShowAll, showingAll: true })}
      />,
    );
    expect(screen.getByText('No memory matches “zebra”.')).toHaveAttribute(
      'role',
      'status',
    );
    expect(
      screen.queryByRole('button', { name: /^Search all/ }),
    ).not.toBeInTheDocument();
    rerender(<KnowledgeHome {...props({ snapshot: truncated })} />);
    expect(screen.getByText('No memory matches “zebra”.')).toBeInTheDocument();
    rerender(<KnowledgeHome {...props({ onShowAll })} />);
    expect(screen.getByText('No memory matches “zebra”.')).toBeInTheDocument();
    expect(onShowAll).toHaveBeenCalledOnce();
  });

  it('supports keyboard node selection and the semantic list/detail fallback', async () => {
    const user = userEvent.setup();
    const loadDetail = vi.fn(async (id: string) => detail(id));
    render(<KnowledgeHome {...props({ loadDetail })} />);
    const alpha = screen.getByRole('button', { name: 'Alpha project' });
    alpha.focus();
    await user.keyboard('{Enter}');
    const inspector = await screen.findByRole('dialog', {
      name: 'Alpha project',
    });
    expect(
      await within(inspector).findByText('<img src=x onerror=sentinel()>'),
    ).toBeVisible();
    expect(loadDetail).toHaveBeenCalledWith('alpha');
    expect(alpha).toHaveAttribute('aria-current', 'true');

    // Arrow keys move the view switch like a radio group.
    const graph = screen.getByRole('radio', { name: 'Graph' });
    graph.focus();
    await user.keyboard('{ArrowRight}');
    expect(screen.getByRole('radio', { name: 'List' })).toBeChecked();
    expect(screen.getByRole('radio', { name: 'List' })).toHaveFocus();
    expect(
      screen.queryByText(/The interactive graph needs WebGL/),
    ).not.toBeInTheDocument();

    const list = screen.getByRole('table', { name: 'Knowledge entities' });
    within(list).getByRole('button', { name: 'Quiet preference' }).focus();
    await user.keyboard('{Enter}');
    expect(loadDetail).toHaveBeenLastCalledWith('quiet');
    expect(
      await screen.findByRole('dialog', { name: 'Quiet preference' }),
    ).toBeInTheDocument();

    // Reopening a memory whose detail is loaded does not read it again.
    within(list).getByRole('button', { name: 'Alpha project' }).focus();
    await user.keyboard('{Enter}');
    expect(
      await screen.findByRole('dialog', { name: 'Alpha project' }),
    ).toBeInTheDocument();
    expect(loadDetail.mock.calls.filter(([id]) => id === 'alpha')).toHaveLength(
      1,
    );

    await user.click(
      screen.getByRole('button', { name: 'Close memory detail' }),
    );
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(
      within(list).getByRole('button', { name: 'Alpha project' }),
    ).not.toHaveAttribute('aria-current');
  });

  it('Clear filters and Show everything restore every filter and toggle', async () => {
    // 24 user actions: the default delay waits a setTimeout(0) in and after
    // each one, which Windows rounds up to about 15 ms, and this test overran
    // 5 s under load. delay: null sends the same events without the waits.
    const user = userEvent.setup({ delay: null });
    render(<KnowledgeHome {...props()} />);
    const legend = screen.getByRole('group', { name: 'Memory types' });
    const restoredEverything = async () => {
      expect(listedMemories()).toHaveLength(3);
      expect(
        screen.getByText('All memories and connections are shown.'),
      ).toBeInTheDocument();
      for (const button of within(legend).getAllByRole('button'))
        expect(button).toHaveAttribute('aria-pressed', 'true');
      expect(screen.getByRole('button', { name: 'Filters' })).toHaveAttribute(
        'aria-pressed',
        'false',
      );
      expect(stats()).not.toHaveTextContent('Showing');
      expect(
        within(stats()).queryByRole('button', { name: 'Clear filters' }),
      ).not.toBeInTheDocument();
      const filters = await openFilters(user);
      expect(
        within(filters).getByRole('switch', { name: 'User hub' }),
      ).toBeChecked();
      expect(
        within(filters).getByRole('switch', { name: 'Hide orphans' }),
      ).not.toBeChecked();
      expect(
        within(filters).getByRole('combobox', { name: 'Source' }),
      ).toHaveValue('');
      expect(
        within(filters).queryByRole('button', { name: 'Show everything' }),
      ).not.toBeInTheDocument();
      await user.keyboard('{Escape}');
    };
    const filterEverything = async () => {
      await user.click(
        within(legend).getByRole('button', { name: 'Preference, 1 memory' }),
      );
      const filters = await openFilters(user);
      await user.selectOptions(
        within(filters).getByRole('combobox', { name: 'Source' }),
        'extraction',
      );
      await user.click(
        within(filters).getByRole('switch', { name: 'User hub' }),
      );
      await user.click(
        within(filters).getByRole('switch', { name: 'Hide orphans' }),
      );
      expect(listedMemories()).toEqual(['Alpha project']);
      return filters;
    };

    await filterEverything();
    await user.keyboard('{Escape}');
    await user.click(
      within(stats()).getByRole('button', { name: 'Clear filters' }),
    );
    await restoredEverything();

    const filters = await filterEverything();
    await user.click(
      within(filters).getByRole('button', { name: 'Show everything' }),
    );
    await user.keyboard('{Escape}');
    await restoredEverything();

    // The empty-result message offers the same way back.
    await user.click(
      within(legend).getByRole('button', { name: 'Fact, 1 memory' }),
    );
    await user.click(
      within(legend).getByRole('button', { name: 'Person, 1 memory' }),
    );
    await user.click(
      within(legend).getByRole('button', { name: 'Preference, 1 memory' }),
    );
    expect(listedMemories()).toEqual([]);
    await user.click(screen.getByRole('button', { name: 'Show everything' }));
    await restoredEverything();
  });

  it('offers Show all only for a truncated snapshot and asks for every memory', async () => {
    const user = userEvent.setup();
    const onShowAll = vi.fn();
    const truncated = { ...populated, truncated: true, total_entities: 400 };
    const { rerender } = render(
      <KnowledgeHome {...props({ snapshot: truncated, onShowAll })} />,
    );
    expect(stats()).toHaveTextContent('Showing 3 of 400 memories');
    await user.click(
      within(stats()).getByRole('button', { name: 'Show all memories' }),
    );
    expect(onShowAll).toHaveBeenCalledOnce();

    // Once the shell has raised the limit, the offer goes away.
    rerender(
      <KnowledgeHome
        {...props({ snapshot: truncated, onShowAll, showingAll: true })}
      />,
    );
    expect(
      screen.queryByRole('button', { name: 'Show all memories' }),
    ).not.toBeInTheDocument();
    // What doesn't fit even then is found by the search.
    expect(stats()).toHaveTextContent('Showing 3 of 400 memories');
    expect(stats()).toHaveTextContent('Search finds the rest');

    rerender(<KnowledgeHome {...props({ onShowAll })} />);
    expect(
      screen.queryByRole('button', { name: 'Show all memories' }),
    ).not.toBeInTheDocument();
    rerender(<KnowledgeHome {...props({ snapshot: truncated })} />);
    expect(
      screen.queryByRole('button', { name: 'Show all memories' }),
    ).not.toBeInTheDocument();
  });

  it('drives graph navigation, focus, and selection through the renderer', async () => {
    fakeGraph.enabled = true;
    const user = userEvent.setup();
    const loadDetail = vi.fn(async (id: string) => detail(id));
    render(<KnowledgeHome {...props({ loadDetail })} />);
    expect(screen.getByTestId('ready-graph')).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    const navigation = screen.getByRole('toolbar', {
      name: 'Graph navigation',
    });
    await user.click(
      within(navigation).getByRole('button', { name: 'Zoom in' }),
    );
    expect(fakeGraph.handle.zoom).toHaveBeenLastCalledWith(0.25);
    await user.click(
      within(navigation).getByRole('button', { name: 'Zoom out' }),
    );
    expect(fakeGraph.handle.zoom).toHaveBeenLastCalledWith(-0.2);

    // Clicking a memory or the empty stage selects and clears.
    act(() => fakeGraph.props?.onSelect('quiet'));
    expect(
      await screen.findByRole('dialog', { name: 'Quiet preference' }),
    ).toBeInTheDocument();
    expect(loadDetail).toHaveBeenLastCalledWith('quiet');
    expect(fakeGraph.props?.selectedId).toBe('quiet');
    act(() => fakeGraph.props?.onSelect(null));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(fakeGraph.props?.selectedId).toBeNull();

    // Filters hide memories in place: the graph keeps every memory.
    await user.click(
      within(screen.getByRole('group', { name: 'Memory types' })).getByRole(
        'button',
        { name: 'Preference, 1 memory' },
      ),
    );
    const filters = await openFilters(user);
    await user.click(within(filters).getByRole('switch', { name: 'User hub' }));
    await user.keyboard('{Escape}');
    expect(fakeGraph.props?.nodes).toHaveLength(3);
    expect([...(fakeGraph.props?.visible ?? [])]).toEqual(['alpha']);
    expect(screen.getByText('0 links visible.')).toBeInTheDocument();
    await user.click(within(navigation).getByRole('button', { name: 'Fit' }));
    expect(fakeGraph.handle.fit).toHaveBeenCalledOnce();
    expect(screen.getByText('Graph fitted to 1 memory.')).toBeInTheDocument();

    // Search moves the camera to the chosen memory.
    await user.type(
      screen.getByRole('combobox', { name: 'Search memories and documents' }),
      'alpha{Enter}',
    );
    await waitFor(() =>
      expect(fakeGraph.handle.focus).toHaveBeenCalledWith('alpha'),
    );
    expect(
      await screen.findByRole('dialog', { name: 'Alpha project' }),
    ).toBeInTheDocument();
    expect(fakeGraph.props?.selectedId).toBe('alpha');
    expect(loadDetail).toHaveBeenLastCalledWith('alpha');

    // The list view replaces the graph and its navigation.
    await user.click(screen.getByRole('radio', { name: 'List' }));
    expect(screen.queryByTestId('ready-graph')).not.toBeInTheDocument();
    expect(
      screen.queryByRole('toolbar', { name: 'Graph navigation' }),
    ).not.toBeInTheDocument();
    expect(listedMemories()).toEqual(['Alpha project']);
  });
});

describe('Dream Cycle', () => {
  // Dream Cycle lives in Activity, with its runs.
  const activity = (overrides: Parameters<typeof props>[0] = {}) =>
    props({ initialView: 'activity', ...overrides });

  it('renders honest disabled, running, and error Dream states', () => {
    const onDream = vi.fn();
    const { rerender } = render(
      <KnowledgeHome
        {...activity({
          dream: {
            available: true,
            enabled: false,
            state: 'idle',
            message: 'Enable Dream Cycle in Settings.',
          },
          onDream,
        })}
      />,
    );
    expect(
      screen.getByRole('button', { name: 'Dream disabled' }),
    ).toBeDisabled();
    expect(screen.getByText('Enable Dream Cycle in Settings.')).toBeVisible();

    rerender(
      <KnowledgeHome
        {...activity({
          dream: {
            available: true,
            enabled: true,
            state: 'running',
            message: 'Dream Cycle is running.',
          },
          onDream,
        })}
      />,
    );
    expect(screen.getByRole('button', { name: 'Dreaming…' })).toBeDisabled();
    expect(screen.getByText('Dream Cycle is running.')).toHaveAttribute(
      'role',
      'status',
    );

    rerender(
      <KnowledgeHome
        {...activity({
          dream: {
            available: true,
            enabled: true,
            state: 'error',
            message: 'Dream Cycle failed safely.',
          },
          onDream,
        })}
      />,
    );
    expect(screen.getByRole('button', { name: 'Retry Dream' })).toBeEnabled();
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Dream Cycle failed safely.',
    );
  });

  it('says how the run started here ended, in the words of its row', async () => {
    const user = userEvent.setup();
    const summary = '1 merge(s), 0 enrichment(s), 0 inference(s), in 42s';
    const dream = {
      available: true,
      enabled: true,
      state: 'success' as const,
      message: 'Dream Cycle completed.',
      summary,
    };
    const { rerender } = render(
      <KnowledgeHome {...activity({ dream, dreamRuns: [] })} />,
    );
    // Its row hasn't been read yet.
    expect(screen.getByText('Dream Cycle completed.')).toBeVisible();
    rerender(
      <KnowledgeHome
        {...activity({
          dream,
          dreamRuns: [
            {
              timestamp: '2026-12-24T02:00:00Z',
              summary,
              merges: [
                {
                  survivor_subject: 'User',
                  duplicate_subject: 'Me',
                  score: 0.9,
                },
              ],
              enrichments: [],
              inferred_relations: [],
              errors: [],
            },
          ],
        })}
      />,
    );
    // In Activity the row shows it, so it is only announced.
    expect(screen.getByText('Tidied up: 1 merge.')).toHaveClass(
      'visually-hidden',
    );
    expect(screen.queryByText(summary)).toBeNull();
    await user.click(screen.getByRole('radio', { name: 'Memories' }));
    expect(screen.getByText('Tidied up: 1 merge.')).not.toHaveClass(
      'visually-hidden',
    );
  });

  it('names every Dream state and explains when it last ran', () => {
    const { rerender } = render(
      <KnowledgeHome
        {...activity({
          dream: { ...idleDream, available: false, enabled: false },
        })}
      />,
    );
    const button = (name: string) => screen.getByRole('button', { name });
    expect(button('Dream unavailable')).toBeDisabled();
    expect(button('Dream unavailable')).toHaveAccessibleDescription(
      /^Dream Cycle is unavailable\. Overnight/,
    );

    rerender(
      <KnowledgeHome
        {...activity({ dream: { ...idleDream, enabled: false } })}
      />,
    );
    expect(button('Dream disabled')).toHaveAccessibleDescription(
      /^Dream Cycle is off in Settings\. Overnight/,
    );

    rerender(<KnowledgeHome {...activity()} />);
    expect(button('Run Dream Cycle')).toBeEnabled();
    expect(button('Run Dream Cycle')).toHaveAccessibleDescription(
      /^Dream Cycle has not run yet\. Overnight/,
    );

    rerender(
      <KnowledgeHome
        {...activity({
          dreamLastRun: new Date(Date.now() - 7_200_000).toISOString(),
        })}
      />,
    );
    expect(button('Run Dream Cycle')).toHaveAccessibleDescription(
      /^Dream Cycle last ran .+\. Overnight it merges/,
    );

    rerender(
      <KnowledgeHome
        {...activity({
          dream: { ...idleDream, state: 'reviewing', message: '' },
        })}
      />,
    );
    expect(button('Checking Dream Cycle…')).toBeDisabled();

    rerender(
      <KnowledgeHome
        {...activity({
          dream: {
            ...idleDream,
            state: 'success',
            message: 'Dream Cycle merged 2 memories.',
          },
        })}
      />,
    );
    expect(button('Dream again')).toBeEnabled();
    expect(screen.getByText('Dream Cycle merged 2 memories.')).toHaveAttribute(
      'role',
      'status',
    );
  });

  it('runs Dream Cycle on request and reports a failure to start', async () => {
    const user = userEvent.setup();
    const onDream = vi
      .fn<() => Promise<void>>()
      .mockResolvedValueOnce(undefined)
      .mockRejectedValueOnce(new Error('Dream Cycle is already running.'));
    render(<KnowledgeHome {...activity({ onDream })} />);
    await user.click(screen.getByRole('button', { name: 'Run Dream Cycle' }));
    expect(onDream).toHaveBeenCalledOnce();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Run Dream Cycle' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Dream Cycle is already running.',
    );
    expect(onDream).toHaveBeenCalledTimes(2);
  });
});

function saved(
  id: string,
  subject: string,
  entity_type = 'fact',
): EntitySummary {
  return {
    id,
    entity_type,
    subject,
    description: '',
    updated_at: '2026-09-19T10:00:00Z',
    truncated: false,
    saved_state: 'saved',
    semantic_state: 'unknown',
  };
}

function savedPage(items: EntitySummary[]): EntitySummaryPage {
  return {
    schema_version: 1,
    revision: 'r'.repeat(64),
    items,
    total: items.length,
    next_cursor: null,
    availability: 'available',
  };
}

function optionTexts(select: HTMLElement) {
  return within(select)
    .getAllByRole('option')
    .map((option) => option.textContent);
}

// Everything Settings › Memory used to hold, now in Knowledge (B264).
describe('the saved library in Knowledge', () => {
  it('filters by status and how a memory is kept, with counts, and Show everything clears them', async () => {
    const user = userEvent.setup();
    render(<KnowledgeHome {...props()} />);
    const filters = await openFilters(user);
    const status = within(filters).getByRole('combobox', { name: 'Status' });
    expect(optionTexts(status)).toEqual([
      'All statuses',
      'Active · 1',
      'Needs review · 1',
      'Superseded · 0',
      'Archived · 1',
    ]);
    await user.selectOptions(status, 'needs_review');
    expect(listedMemories()).toEqual(['Alpha project']);
    await user.selectOptions(status, 'archived');
    expect(listedMemories()).toEqual(['Quiet preference']);
    await user.selectOptions(status, '');

    const tier = within(filters).getByRole('combobox', { name: 'Kept as' });
    expect(optionTexts(tier)).toEqual([
      'Any',
      'Core · always recalled · 1',
      'Long-term knowledge · 0',
      'From a conversation · 1',
      'From a document or media · 1',
    ]);
    await user.selectOptions(tier, 'core');
    expect(listedMemories()).toEqual(['User']);
    expect(stats()).toHaveTextContent('Showing 1 of 3 memories');
    await user.click(
      within(filters).getByRole('button', { name: 'Show everything' }),
    );
    expect(listedMemories()).toHaveLength(3);
    expect(tier).toHaveValue('');
    expect(status).toHaveValue('');
  });

  it('reviews every memory that waits for a check: mark reviewed, edit, archive or open', async () => {
    const user = userEvent.setup();
    const onEdit = vi.fn();
    const onLifecycle = vi.fn(async () => true);
    const listMemories = vi.fn(async (query: KnowledgeMemoryQuery) =>
      savedPage(
        query.status === 'needs_review'
          ? [saved('alpha', 'Alpha project'), saved('far', 'Far memory')]
          : [],
      ),
    );
    const loadDetail = vi.fn(async (id: string) => ({
      ...detail(id),
      id,
      subject: id === 'far' ? 'Far memory' : detail(id).subject,
      revision: `${id}-revision`,
    }));
    render(
      <KnowledgeHome
        {...props({ onEdit, onLifecycle, listMemories, loadDetail })}
      />,
    );
    // The whole library's count, from the snapshot, leads to the queue.
    await user.click(
      within(stats()).getByRole('button', { name: '1 needs review' }),
    );
    expect(screen.getByRole('radio', { name: 'Review' })).toBeChecked();
    const review = screen.getByRole('region', { name: 'Needs review' });
    expect(listMemories).toHaveBeenCalledWith(
      { status: 'needs_review' },
      undefined,
      expect.any(AbortSignal),
    );
    const far = await within(review).findByRole('group', {
      name: 'Far memory',
    });
    expect(review).toHaveTextContent('2 memories wait for you to check.');

    // Each change is reviewed at the memory's current revision.
    await user.click(
      within(far).getByRole('button', { name: 'Mark as reviewed' }),
    );
    expect(onLifecycle).toHaveBeenLastCalledWith(
      'far',
      'far-revision',
      'knowledge.resolve',
      'Far memory',
    );
    await waitFor(() => expect(listMemories).toHaveBeenCalledTimes(2));
    const alpha = within(review).getByRole('group', { name: 'Alpha project' });
    await user.click(
      within(alpha).getByRole('button', { name: 'Archive memory' }),
    );
    expect(onLifecycle).toHaveBeenLastCalledWith(
      'alpha',
      'alpha-revision',
      'knowledge.archive',
      'Alpha project',
    );
    await user.click(
      within(alpha).getByRole('button', { name: 'Edit memory' }),
    );
    expect(onEdit).toHaveBeenCalledWith('alpha');

    // A memory the map does not include still opens.
    await user.click(within(far).getByRole('button', { name: /^Far memory/ }));
    expect(
      await screen.findByRole('dialog', { name: 'Far memory' }),
    ).toBeInTheDocument();
    expect(loadDetail).toHaveBeenLastCalledWith('far');
  });

  it('says when nothing needs review', async () => {
    const user = userEvent.setup();
    render(
      <KnowledgeHome
        {...props({
          onLifecycle: vi.fn(),
          listMemories: vi.fn(async () => savedPage([])),
        })}
      />,
    );
    await user.click(screen.getByRole('radio', { name: 'Review' }));
    expect(await screen.findByText('Nothing needs review')).toBeVisible();
    // The map's legend and caption belong to Graph and List.
    expect(screen.queryByRole('group', { name: 'Memory types' })).toBeNull();
    expect(screen.queryByLabelText('Knowledge statistics')).toBeNull();
  });

  it('ticks memories in the list and deletes them together', async () => {
    const user = userEvent.setup();
    const onDeleteMany = vi
      .fn<(memories: { id: string; subject: string }[]) => Promise<boolean>>()
      .mockResolvedValueOnce(false)
      .mockResolvedValueOnce(true);
    render(<KnowledgeHome {...props({ onDeleteMany })} />);
    // Only the List view offers tick boxes.
    expect(screen.queryByRole('checkbox')).toBeNull();
    await user.click(screen.getByRole('radio', { name: 'List' }));
    await user.click(
      screen.getByRole('checkbox', { name: 'Select Alpha project' }),
    );
    await user.click(
      screen.getByRole('checkbox', { name: 'Select Quiet preference' }),
    );
    // Ticking a row does not open it.
    expect(screen.queryByRole('dialog')).toBeNull();
    const bar = screen.getByRole('toolbar', { name: 'Selected memories' });
    expect(bar).toHaveTextContent('2 selected');
    expect(screen.queryByLabelText('Knowledge statistics')).toBeNull();

    await user.click(
      within(bar).getByRole('button', { name: 'Delete selected memories' }),
    );
    expect(onDeleteMany).toHaveBeenLastCalledWith([
      { id: 'alpha', subject: 'Alpha project' },
      { id: 'quiet', subject: 'Quiet preference' },
    ]);
    // Declined: the ticks stay. Done: they clear.
    expect(
      screen.getByRole('checkbox', { name: 'Select Alpha project' }),
    ).toBeChecked();
    await user.click(
      within(bar).getByRole('button', { name: 'Delete selected memories' }),
    );
    await waitFor(() =>
      expect(
        screen.queryByRole('toolbar', { name: 'Selected memories' }),
      ).toBeNull(),
    );
    expect(
      screen.getByRole('checkbox', { name: 'Select Alpha project' }),
    ).not.toBeChecked();

    await user.click(screen.getByRole('checkbox', { name: 'Select User' }));
    await user.click(
      within(
        screen.getByRole('toolbar', { name: 'Selected memories' }),
      ).getByRole('button', { name: 'Clear selection' }),
    );
    expect(
      screen.getByRole('checkbox', { name: 'Select User' }),
    ).not.toBeChecked();
    expect(onDeleteMany).toHaveBeenCalledTimes(2);
  });

  it('searches the whole saved library, including memories the map does not show', async () => {
    const user = userEvent.setup();
    const listMemories = vi.fn(async () =>
      savedPage([
        saved('quiet', 'Quiet preference', 'preference'),
        saved('far', 'Far memory', 'project'),
      ]),
    );
    const loadDetail = vi.fn(async (id: string) =>
      id === 'far'
        ? { ...detail('quiet'), id, subject: 'Far memory' }
        : detail(id),
    );
    render(
      <KnowledgeHome
        {...props({ listMemories, loadDetail, onLifecycle: vi.fn() })}
      />,
    );
    const search = screen.getByRole('combobox', {
      name: 'Search memories and documents',
    });
    // An alias or tag: nothing loaded matches it by name or description.
    await user.type(search, 'nickname');
    expect(screen.getByText('Searching every memory…')).toBeInTheDocument();
    const results = await screen.findByRole('listbox', {
      name: 'Matches',
    });
    expect(optionTexts(results)).toEqual([
      'Quiet preferencePreference · 0',
      'Far memoryProject · not in the map',
    ]);
    // One read after typing stops, not one per key.
    expect(listMemories).toHaveBeenCalledExactlyOnceWith(
      { query: 'nickname', project: '' },
      undefined,
      expect.any(AbortSignal),
    );
    await user.keyboard('{ArrowDown}{Enter}');
    expect(
      await screen.findByRole('dialog', { name: 'Far memory' }),
    ).toBeInTheDocument();
    expect(loadDetail).toHaveBeenLastCalledWith('far');
  });

  it('shows the full record, the review reason and archive, restore and review actions', async () => {
    const user = userEvent.setup();
    const onLifecycle = vi.fn(async () => true);
    const loadDetail = vi.fn(
      async (id: string): Promise<KnowledgeNodeDetail> =>
        id === 'alpha'
          ? {
              ...detail(id),
              status: 'needs_review',
              review_reason: 'Two sources disagree',
              can_archive: true,
              can_resolve: true,
              created_at: '2026-09-10T10:00:00Z',
              last_user_modified_at: '2026-09-12T10:00:00Z',
              last_evolved_at: '2026-09-13T10:00:00Z',
              last_recalled_at: '2026-09-14T10:00:00Z',
              source_context: ['actor: extraction', 'thread name: Planning'],
              evidence: ['Said on Monday'],
              evidence_count: 3,
            }
          : id === 'quiet'
            ? {
                ...detail(id),
                status: 'superseded',
                superseded_by: 'user',
                can_archive: true,
              }
            : { ...detail(id), status: 'archived', can_restore: true },
    );
    render(<KnowledgeHome {...props({ loadDetail, onLifecycle })} />);
    let inspector = await openMemory(user, 'Alpha project');
    const note = await within(inspector).findByRole('note', {
      name: 'Needs review',
    });
    expect(note).toHaveTextContent('Two sources disagree');
    await user.click(
      within(note).getByRole('button', { name: 'Mark as reviewed' }),
    );
    expect(onLifecycle).toHaveBeenLastCalledWith(
      'alpha',
      revision,
      'knowledge.resolve',
      'Alpha project',
    );
    // The memory is read again once it changed.
    await waitFor(() =>
      expect(
        loadDetail.mock.calls.filter(([id]) => id === 'alpha'),
      ).toHaveLength(2),
    );
    await user.click(
      await within(inspector).findByRole('button', { name: 'Archive memory' }),
    );
    expect(onLifecycle).toHaveBeenLastCalledWith(
      'alpha',
      revision,
      'knowledge.archive',
      'Alpha project',
    );

    // The record waits behind Details.
    const fact = (term: string) =>
      within(inspector).getByText(term, { selector: 'dt' }).nextElementSibling;
    expect(fact('ID')).not.toBeVisible();
    await user.click(within(inspector).getByText('Details'));
    expect(fact('ID')).toHaveTextContent('alpha');
    for (const term of [
      'Created',
      'Edited by you',
      'Refined by Row-Bot',
      'Last recalled',
    ])
      expect(fact(term)?.querySelector('time')).toBeVisible();
    expect(within(inspector).getByText('thread name: Planning')).toBeVisible();
    expect(within(inspector).getByText('Said on Monday')).toBeVisible();
    expect(
      within(inspector).getByText('2 more pieces of evidence'),
    ).toBeVisible();

    // A replaced memory leads to the one that replaced it.
    inspector = await openMemory(user, 'Quiet preference');
    await user.click(
      await within(inspector).findByRole('button', {
        name: 'Open the newer memory',
      }),
    );
    inspector = await screen.findByRole('dialog', { name: 'User' });
    await user.click(
      await within(inspector).findByRole('button', { name: 'Restore memory' }),
    );
    expect(onLifecycle).toHaveBeenLastCalledWith(
      'user',
      revision,
      'knowledge.restore',
      'User',
    );
    expect(
      within(inspector).queryByRole('button', { name: 'Archive memory' }),
    ).toBeNull();
  });

  it('reads the change and recall logs only when Activity opens', async () => {
    const user = userEvent.setup();
    const loadChangeLog = vi.fn(async () => ({
      schema_version: 1 as const,
      availability: 'available' as const,
      items: [
        {
          timestamp: '2026-09-19T11:00:00Z',
          action: 'user_modified',
          actor: 'manual',
          old_status: 'needs_review',
          new_status: 'active',
          subjects: ['Alpha project'],
          additional_subjects: 2,
          reason: 'resolve_review',
        },
      ],
    }));
    const loadRecalls = vi.fn(async () => ({
      schema_version: 1 as const,
      availability: 'available' as const,
      items: [
        {
          timestamp: '2026-09-19T10:00:00Z',
          outcome: 'used' as const,
          reason: 'Relevant to the question',
          candidate_count: 2,
          selected_count: 1,
          context_characters: 120,
          candidates: [{ subject: 'Alpha project', score: 0.91 }],
          rejection_reasons: [],
        },
        {
          timestamp: '2026-09-19T09:00:00Z',
          outcome: 'skipped' as const,
          reason: 'no_valid_candidates',
          candidate_count: 1,
          selected_count: 0,
          context_characters: 0,
          candidates: [],
          rejection_reasons: ['below_threshold'],
        },
      ],
    }));
    render(<KnowledgeHome {...props({ loadChangeLog, loadRecalls })} />);
    expect(loadChangeLog).not.toHaveBeenCalled();
    expect(loadRecalls).not.toHaveBeenCalled();
    await user.click(screen.getByRole('radio', { name: 'Activity' }));

    const changes = screen.getByRole('region', { name: 'Memory changes' });
    expect(
      await within(changes).findByText('You added or changed this'),
    ).toBeVisible();
    expect(within(changes).getByText('Alpha project +2 more')).toBeVisible();
    // What happened, not the codes it is stored as.
    expect(changes).not.toHaveTextContent(/status|resolve/i);

    const recalls = screen.getByRole('region', { name: 'Recall decisions' });
    expect(await within(recalls).findByText('Memory used')).toBeVisible();
    expect(
      within(recalls).getByText('Candidates: Alpha project (0.91)'),
    ).toBeVisible();
    expect(within(recalls).getByText(/1 of 2 used/)).toBeVisible();
    // Why nothing was used, in plain words (U83).
    expect(
      within(recalls).getByText('no memory was close enough'),
    ).toBeVisible();
    expect(
      within(recalls).getByText('Skipped because: not close enough'),
    ).toBeVisible();
    // Times read in words, with the full date on hover (U59).
    expect(document.body.textContent).not.toMatch(/\d{4}-\d{2}-\d{2}T\d{2}:/);
    expect(loadChangeLog).toHaveBeenCalledOnce();
    expect(loadRecalls).toHaveBeenCalledOnce();
  });
});

describe('memories learned in a project (5.6 P5)', () => {
  const inWriting: KnowledgeGraphSnapshot = savedMemories(
    populated.nodes.map((node) =>
      node.id === 'alpha' ? { ...node, project_ids: ['p-writing'] } : node,
    ),
  );
  const names = { 'p-writing': 'Writing' };

  it('scopes Knowledge to the project that taught a memory, or to general memory', async () => {
    const user = userEvent.setup();
    render(
      <KnowledgeHome
        {...props({ snapshot: inWriting, projectNames: names })}
      />,
    );
    const scope = screen.getByRole('combobox', { name: 'Scope' });
    expect(
      within(scope)
        .getAllByRole('option')
        .map((option) => option.textContent),
    ).toEqual(['Everything', 'General, no project', 'Writing · 1 memory']);

    await user.selectOptions(scope, 'p-writing');
    expect(listedMemories()).toEqual(['Alpha project']);
    expect(stats()).toHaveTextContent('1 memory learned in Writing');
    // The type legend counts what the scope shows, not every memory.
    const legend = screen.getByRole('group', { name: 'Memory types' });
    expect(
      within(legend)
        .getAllByRole('button')
        .map((button) => button.getAttribute('aria-label')),
    ).toEqual(['Fact, 1 memory']);
    // A scope is not a filter: Filters stays off and keeps it.
    expect(screen.getByRole('button', { name: 'Filters' })).toHaveAttribute(
      'aria-pressed',
      'false',
    );
    // Search looks only inside the scope.
    await user.type(
      screen.getByRole('combobox', { name: 'Search memories and documents' }),
      'quiet',
    );
    expect(
      screen.queryByRole('option', { name: /Quiet preference/ }),
    ).not.toBeInTheDocument();
    await user.clear(
      screen.getByRole('combobox', { name: 'Search memories and documents' }),
    );

    await user.selectOptions(scope, 'general');
    expect(listedMemories()).toEqual(['User', 'Quiet preference']);
    await user.selectOptions(scope, '');
    expect(listedMemories()).toHaveLength(3);
  });

  it('a phone opened on a project that taught nothing yet says so, and keeps its filter (P11)', async () => {
    windowWidth(390);
    const user = userEvent.setup();
    render(
      <KnowledgeHome
        {...props({
          snapshot: inWriting,
          projectNames: { ...names, 'p-garden': 'Garden' },
          initialProject: 'p-garden',
        })}
      />,
    );
    // Other memories exist: not "No memories yet", and another choice is a tap away.
    expect(screen.getByText('Nothing learned in Garden yet.')).toBeVisible();
    expect(screen.queryByText('No memories yet')).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Scope: Garden' }));
    expect(
      screen.getAllByRole('menuitem').map((item) => item.textContent),
    ).toEqual([
      'Everything',
      'General, no project',
      'Garden',
      'Writing · 1 memory',
    ]);
    await user.click(
      screen.getByRole('menuitem', { name: 'Writing · 1 memory' }),
    );
    expect(phoneRows()).toEqual(['Alpha project']);
  });

  it('a phone filters by project from a button beside its views, and a line names the choice and clears it (P11)', async () => {
    windowWidth(390);
    const user = userEvent.setup();
    const { rerender } = render(
      <KnowledgeHome
        {...props({ snapshot: inWriting, projectNames: names })}
      />,
    );
    expect(phoneRows()).toHaveLength(3);
    await user.click(screen.getByRole('button', { name: 'Scope: Everything' }));
    expect(
      screen.getAllByRole('menuitem').map((item) => item.textContent),
    ).toEqual(['Everything', 'General, no project', 'Writing · 1 memory']);
    await user.click(
      screen.getByRole('menuitem', { name: 'Writing · 1 memory' }),
    );
    expect(phoneRows()).toEqual(['Alpha project']);

    const chosen = screen.getByRole('button', { name: 'Scope: Writing' });
    expect(screen.getByText('In Writing')).toBeVisible();
    await user.click(chosen);
    await user.click(
      screen.getByRole('menuitem', { name: 'General, no project' }),
    );
    expect(phoneRows()).toEqual(['User', 'Quiet preference']);
    expect(
      screen.getByRole('button', { name: 'Scope: General, no project' }),
    ).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Show everything' }));
    expect(phoneRows()).toHaveLength(3);
    expect(
      screen.queryByRole('button', { name: 'Show everything' }),
    ).toBeNull();

    // Without projects there is nothing to choose between.
    rerender(<KnowledgeHome {...props()} />);
    expect(screen.queryByRole('button', { name: /^Scope:/ })).toBeNull();
  });

  it('exports the memories of the scope chosen, and says which', async () => {
    const user = userEvent.setup();
    const onExportMemories = vi.fn();
    render(
      <KnowledgeHome
        {...props({
          onExportMemories,
          projectNames: { 'p-writing': 'Writing' },
        })}
      />,
    );
    for (const [scope, words] of [
      ['p-writing', 'Only memories learned in Writing'],
      ['general', 'Only general memory'],
    ]) {
      await user.selectOptions(
        screen.getByRole('combobox', { name: 'Scope' }),
        scope,
      );
      const menu = await openMenu(user, 'More Knowledge actions');
      expect(menu).toHaveTextContent(words);
      await user.click(
        within(menu).getByRole('menuitem', { name: /^Export memories/ }),
      );
      expect(onExportMemories).toHaveBeenLastCalledWith(scope);
    }
  });

  it('has no Scope while every memory is general and there are no projects', () => {
    render(<KnowledgeHome {...props()} />);
    expect(
      screen.queryByRole('combobox', { name: 'Scope' }),
    ).not.toBeInTheDocument();
  });

  it('says when a scope holds nothing and offers every memory', async () => {
    const user = userEvent.setup();
    render(
      <KnowledgeHome
        {...props({ projectNames: { ...names, 'p-empty': 'Garden' } })}
      />,
    );
    await user.selectOptions(
      screen.getByRole('combobox', { name: 'Scope' }),
      'p-empty',
    );
    expect(screen.getByText('Nothing learned in Garden yet.')).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Show all' }));
    expect(screen.getByRole('combobox', { name: 'Scope' })).toHaveValue('');
    expect(listedMemories()).toHaveLength(3);
  });

  it('lists a memory from a document in two projects under both', async () => {
    const user = userEvent.setup();
    const shared = savedMemories(
      populated.nodes.map((node) =>
        node.id === 'alpha'
          ? { ...node, project_ids: ['p-writing', 'p-trip'] }
          : node,
      ),
    );
    render(
      <KnowledgeHome
        {...props({
          snapshot: shared,
          projectNames: { ...names, 'p-trip': 'Trip' },
        })}
      />,
    );
    const scope = screen.getByRole('combobox', { name: 'Scope' });
    for (const name of ['Writing · 1 memory', 'Trip · 1 memory']) {
      await user.selectOptions(scope, name);
      expect(listedMemories()).toEqual(['Alpha project']);
    }
    await user.selectOptions(scope, 'general');
    expect(listedMemories()).toHaveLength(2);
  });

  it('leaves a memory whose projects can’t be read out of every scope, and says so', async () => {
    const user = userEvent.setup();
    const unread: KnowledgeGraphSnapshot = savedMemories(
      populated.nodes.map((node) => ({
        ...node,
        project_ids:
          node.id === 'alpha' ? null : node.is_user ? [] : ['p-writing'],
      })),
    );
    const words =
      '1 memory left out: Row-Bot can’t read which projects it belongs to right now.';
    render(
      <KnowledgeHome
        {...props({
          snapshot: unread,
          projectNames: { ...names, 'p-trip': 'Trip' },
          loadDetail: vi.fn(async (id: string) => ({
            ...detail(id),
            project_ids: null,
          })),
        })}
      />,
    );
    const scope = screen.getByRole('combobox', { name: 'Scope' });
    expect(listedMemories()).toHaveLength(3);
    expect(stats()).not.toHaveTextContent('left out');

    await user.selectOptions(scope, 'general');
    expect(listedMemories()).toEqual(['User']);
    expect(stats()).toHaveTextContent(words);
    await user.selectOptions(scope, 'p-writing');
    expect(listedMemories()).toEqual(['Quiet preference']);
    // Nothing learned in Trip is certain: the scope doesn't claim it.
    await user.selectOptions(scope, 'p-trip');
    expect(screen.getByText(words)).toBeInTheDocument();
    expect(screen.queryByText('Nothing learned in Trip yet.')).toBeNull();

    await user.selectOptions(scope, '');
    const inspector = await openMemory(user, 'Alpha project');
    const learned = await within(inspector).findByText('Learned in');
    expect(learned.parentElement).toHaveTextContent('Can’t be read right now');
    expect(
      within(inspector).queryByRole('button', {
        name: 'Move to general memory',
      }),
    ).toBeNull();
  });

  it('says nothing of a scope until its memories were looked for, then counts all of them', async () => {
    const user = userEvent.setup();
    const onScopeChange = vi.fn();
    const onShowAll = vi.fn();
    // The first 3 of 400: any project's own may be past them.
    const cut = {
      ...inWriting,
      total_entities: 400,
      saved_entities: 400,
      truncated: true,
      project_counts: { 'p-writing': 12, 'p-garden': 0 },
    };
    const shown = (snapshot: KnowledgeGraphSnapshot, loading = false) => (
      <KnowledgeHome
        {...props({
          snapshot,
          loading,
          projectNames: { ...names, 'p-garden': 'Garden' },
          onScopeChange,
          onShowAll,
        })}
      />
    );
    const { rerender } = render(shown(cut));
    const scope = screen.getByRole('combobox', { name: 'Scope' });
    // The count is every memory's, not the loaded ones'.
    await user.selectOptions(scope, 'Writing · 12 memories');
    expect(onScopeChange).toHaveBeenLastCalledWith('p-writing');
    rerender(shown(cut, true));
    // What is loaded shows at once.
    expect(listedMemories()).toEqual(['Alpha project']);

    await user.selectOptions(scope, 'p-garden');
    expect(screen.getByText('Loading memories…')).toBeVisible();
    expect(screen.queryByText('Nothing learned in Garden yet.')).toBeNull();
    // Read, and it is true.
    const none = {
      ...empty,
      project: 'p-garden',
      saved_entities: 400,
      project_counts: cut.project_counts,
    };
    rerender(shown(none));
    expect(screen.getByText('Nothing learned in Garden yet.')).toBeVisible();
    expect(screen.queryByText('No memories yet')).toBeNull();

    // A project past the limit says how many it has.
    await user.selectOptions(scope, 'p-writing');
    rerender(
      shown({
        ...inWriting,
        nodes: inWriting.nodes.filter((node) => node.id === 'alpha'),
        edges: [],
        project: 'p-writing',
        total_entities: 12,
        total_relations: 7,
        saved_entities: 400,
        project_counts: cut.project_counts,
        truncated: true,
      }),
    );
    expect(stats()).toHaveTextContent(
      'Showing 1 of 12 memories learned in Writing',
    );
    expect(stats()).toHaveTextContent('7 links');
    await user.click(
      within(stats()).getByRole('button', { name: 'Show all memories' }),
    );
    expect(onShowAll).toHaveBeenCalledOnce();
  });

  it('a search inside a project finds its memories that are not loaded', async () => {
    const user = userEvent.setup();
    const listMemories = vi.fn(async () => ({
      schema_version: 1 as const,
      availability: 'available' as const,
      revision,
      total: 1,
      next_cursor: null,
      items: [
        {
          id: 'far',
          subject: 'Far chapter',
          entity_type: 'fact',
          description: '',
          updated_at: '',
          truncated: false,
          saved_state: 'saved' as const,
          semantic_state: 'unknown' as const,
        },
      ],
    }));
    render(
      <KnowledgeHome
        {...props({
          snapshot: { ...inWriting, total_entities: 400, truncated: true },
          projectNames: names,
          initialProject: 'p-writing',
          listMemories,
          onLifecycle: vi.fn(),
        })}
      />,
    );
    await user.type(
      screen.getByRole('combobox', { name: 'Search memories and documents' }),
      'chapter',
    );
    expect(
      await screen.findByRole('option', { name: /Far chapter/ }),
    ).toBeVisible();
    expect(listMemories).toHaveBeenLastCalledWith(
      { query: 'chapter', project: 'p-writing' },
      undefined,
      expect.any(AbortSignal),
    );
    // Another scope's search is another question: its answer isn't kept.
    listMemories.mockReturnValue(new Promise(() => {}));
    await user.selectOptions(
      screen.getByRole('combobox', { name: 'Scope' }),
      'general',
    );
    expect(screen.queryByRole('option', { name: /Far chapter/ })).toBeNull();
  });

  it('never says no memory matches when the search of the rest failed', async () => {
    const user = userEvent.setup();
    render(
      <KnowledgeHome
        {...props({
          snapshot: { ...inWriting, total_entities: 400, truncated: true },
          projectNames: names,
          listMemories: vi.fn(async () => {
            throw new Error('offline');
          }),
          onLifecycle: vi.fn(),
        })}
      />,
    );
    await user.type(
      screen.getByRole('combobox', { name: 'Search memories and documents' }),
      'zebra',
    );
    expect(
      await screen.findByText(/couldn’t search every memory just now/),
    ).toBeVisible();
    expect(screen.queryByText(/No memory matches/)).toBeNull();
  });

  it('says so when no memory is general', async () => {
    const user = userEvent.setup();
    const taught = savedMemories(
      populated.nodes.map((node) => ({
        ...node,
        project_ids: ['p-writing'],
      })),
    );
    render(
      <KnowledgeHome {...props({ snapshot: taught, projectNames: names })} />,
    );
    await user.selectOptions(
      screen.getByRole('combobox', { name: 'Scope' }),
      'general',
    );
    expect(screen.getByText('No general memories yet.')).toBeVisible();
  });

  it("opens on one project's memories from its project page", () => {
    render(
      <KnowledgeHome
        {...props({
          snapshot: inWriting,
          projectNames: names,
          initialProject: 'p-writing',
        })}
      />,
    );
    expect(listedMemories()).toEqual(['Alpha project']);
    expect(stats()).toHaveTextContent('1 memory learned in Writing');
    expect(screen.getByRole('combobox', { name: 'Scope' })).toHaveValue(
      'p-writing',
    );
  });

  it("a memory's page names the project it was learned in and moves it to general memory", async () => {
    const user = userEvent.setup();
    const onLifecycle = vi.fn(async () => true);
    const loadDetail = vi.fn(async (id: string) => ({
      ...detail(id),
      revision: `${id}-revision`,
      project_ids: id === 'alpha' ? ['p-writing', 'p-trip'] : [],
    }));
    render(
      <KnowledgeHome
        {...props({
          snapshot: inWriting,
          projectNames: { ...names, 'p-trip': 'Trip' },
          loadDetail,
          onLifecycle,
        })}
      />,
    );
    const inspector = await openMemory(user, 'Alpha project');
    const learned = await within(inspector).findByText('Learned in');
    const fact = learned.parentElement as HTMLElement;
    // A document in two projects teaches both.
    expect(fact).toHaveTextContent('Writing, Trip');
    await user.click(
      within(fact).getByRole('button', { name: 'Move to general memory' }),
    );
    expect(onLifecycle).toHaveBeenCalledWith(
      'alpha',
      'alpha-revision',
      'knowledge.make_general',
      'Alpha project',
    );

    // General memory has no project line.
    const quiet = await openMemory(user, 'Quiet preference');
    await within(quiet).findByText('Updated');
    expect(within(quiet).queryByText('Learned in')).toBeNull();
  });
});

// The header and views of 5.6 (plan 3.1 and 3.3).
describe('the Knowledge header and views', () => {
  it('+ Add offers a memory, documents and an import, each saying what it is', async () => {
    const user = userEvent.setup();
    const onAdd = vi.fn();
    const onImport = vi.fn();
    const onDocuments = vi.fn();
    render(<KnowledgeHome {...props({ onAdd, onImport, onDocuments })} />);
    const menu = await openMenu(user, 'Add');
    expect(within(menu).getAllByRole('menuitem')).toHaveLength(3);
    expect(
      within(menu).getByRole('menuitem', { name: 'Memory' }),
    ).toHaveAccessibleDescription(
      'Write down something for Row-Bot to remember',
    );
    expect(
      within(menu).getByRole('menuitem', { name: 'Documents' }),
    ).toHaveAccessibleDescription(
      'Files Row-Bot reads, searches and learns from',
    );
    await user.click(within(menu).getByRole('menuitem', { name: 'Memory' }));
    expect(onAdd).toHaveBeenCalledOnce();
    await chooseFrom(user, 'Add', 'Import from another assistant');
    expect(onImport).toHaveBeenCalledOnce();
    await chooseFrom(user, 'Add', 'Documents');
    expect(screen.getByText('The document list')).toBeVisible();
    expect(onDocuments).not.toHaveBeenCalled();
  });

  it('⋯ holds refresh, export and the two settings pages', async () => {
    const user = userEvent.setup();
    const reload = vi.fn();
    const onExportMemories = vi.fn();
    const onMemorySettings = vi.fn();
    const onSearchSettings = vi.fn();
    const { rerender } = render(
      <KnowledgeHome
        {...props({
          reload,
          onExportMemories,
          onMemorySettings,
          onSearchSettings,
        })}
      />,
    );
    const menu = await openMenu(user, 'More Knowledge actions');
    expect(within(menu).getAllByRole('menuitem')).toHaveLength(4);
    await user.click(
      within(menu).getByRole('menuitem', { name: 'Export memories' }),
    );
    expect(onExportMemories).toHaveBeenCalledExactlyOnceWith('');
    await chooseFrom(
      user,
      'More Knowledge actions',
      'Memory & documents settings',
    );
    expect(onMemorySettings).toHaveBeenCalledOnce();
    await chooseFrom(user, 'More Knowledge actions', 'Search model settings');
    expect(onSearchSettings).toHaveBeenCalledOnce();
    await chooseFrom(user, 'More Knowledge actions', 'Refresh');
    expect(reload).toHaveBeenCalledOnce();

    // What isn't wired here isn't offered.
    rerender(<KnowledgeHome {...props({ reload })} />);
    const only = await openMenu(user, 'More Knowledge actions');
    expect(within(only).getAllByRole('menuitem')).toHaveLength(1);
  });

  it('labels its controls and shows the search status beside them', () => {
    render(
      <KnowledgeHome
        {...props({ searchStatus: <span role="status">Search ready</span> })}
      />,
    );
    const header = screen.getByRole('banner');
    expect(within(header).getByRole('status')).toHaveTextContent(
      'Search ready',
    );
    for (const name of ['Memories', 'Activity', 'Graph', 'List'])
      expect(within(header).getByRole('radio', { name })).toBeVisible();
    // Every button in the header names itself in words.
    for (const button of within(header).getAllByRole('button'))
      expect(button).toHaveAccessibleName(/\w{3}/);
    expect(
      within(header).getByRole('button', { name: 'Filters' }),
    ).toHaveTextContent('Filters');
  });

  it('counts the filters that are on and keeps the scope apart from them', async () => {
    const user = userEvent.setup();
    render(<KnowledgeHome {...props()} />);
    const trigger = screen.getByRole('button', { name: 'Filters' });
    expect(trigger).not.toHaveAccessibleDescription();
    const filters = await openFilters(user);
    await user.click(within(filters).getByRole('switch', { name: 'User hub' }));
    expect(trigger).toHaveAccessibleDescription('1 filter on');
    expect(
      within(filters).queryByRole('combobox', { name: 'Project' }),
    ).not.toBeInTheDocument();
  });

  it('reopens the view chosen last, unless a link asks for another', async () => {
    const user = userEvent.setup();
    const first = render(<KnowledgeHome {...props()} />);
    expect(screen.getByRole('radio', { name: 'Memories' })).toBeChecked();
    expect(screen.getByRole('radio', { name: 'Graph' })).toBeChecked();
    await openView(user, 'Activity');
    expect(screen.getByRole('radio', { name: 'Activity' })).toBeChecked();
    expect(
      screen.queryByRole('radiogroup', { name: 'Show memories as' }),
    ).not.toBeInTheDocument();
    first.unmount();

    const second = render(<KnowledgeHome {...props()} />);
    expect(screen.getByRole('radio', { name: 'Activity' })).toBeChecked();
    second.unmount();

    render(<KnowledgeHome {...props({ initialView: 'list' })} />);
    expect(screen.getByRole('radio', { name: 'List' })).toBeChecked();
    expect(screen.getByRole('table')).toBeInTheDocument();
  });

  it('Memories comes back as the graph or the list, whichever was shown last', async () => {
    const user = userEvent.setup();
    render(<KnowledgeHome {...props()} />);
    await user.click(screen.getByRole('radio', { name: 'List' }));
    await openView(user, 'Activity');
    await openView(user, 'Memories');
    expect(screen.getByRole('radio', { name: 'List' })).toBeChecked();
    expect(screen.getByRole('table')).toBeInTheDocument();
  });

  it('opens Memories when the view asked for is not offered here', () => {
    localStorage.setItem('row-bot.knowledge-view.v1', 'review');
    render(<KnowledgeHome {...props()} />);
    expect(
      screen.queryByRole('radio', { name: 'Review' }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole('radio', { name: 'Memories' })).toBeChecked();
  });

  it('Review counts what needs you and holds the clean-up suggestions', async () => {
    const user = userEvent.setup();
    render(
      <KnowledgeHome
        {...props({
          cleanUp: (
            <section aria-label="Clean-up suggestions">
              Two memories look alike
            </section>
          ),
        })}
      />,
    );
    const review = screen.getByRole('radio', { name: 'Review' });
    expect(review).toHaveAccessibleDescription('1 memory needs review');
    await openView(user, 'Review');
    expect(
      screen.getByRole('region', { name: 'Clean-up suggestions' }),
    ).toHaveTextContent('Two memories look alike');
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it('Activity lists Dream Cycle runs, newest first, with what each changed', () => {
    const run = (
      timestamp: string,
      summary: string,
      changes: Partial<KnowledgeDreamRun> = {},
    ): KnowledgeDreamRun => ({
      timestamp,
      summary,
      merges: [],
      enrichments: [],
      inferred_relations: [],
      errors: [],
      ...changes,
    });
    const merge = (survivor: string, duplicate: string) => ({
      survivor_subject: survivor,
      duplicate_subject: duplicate,
      score: 0.9,
    });
    const { rerender } = render(
      <KnowledgeHome
        {...props({
          initialView: 'activity',
          dreamRuns: [
            run('2026-12-20T03:00:00Z', 'Quiet night'),
            run('2026-12-22T03:00:00Z', 'Tidied memories', {
              merges: [merge('User', 'Me'), merge('Alpha', 'Alpha project')],
              inferred_relations: [
                {
                  source_subject: 'User',
                  target_subject: 'Alpha project',
                  relation_type: 'works_on',
                  confidence: 0.8,
                  evidence: 'Said so in chat',
                },
              ],
              errors: ['Enrich error: one memory could not be read'],
            }),
          ],
        })}
      />,
    );
    const runs = screen.getByRole('list', { name: 'Dream Cycle runs' });
    const items = within(runs).getAllByRole('listitem');
    expect(
      items.map((item) => item.querySelector('strong')?.textContent),
    ).toEqual(['Tidied up', 'Nothing to tidy']);
    expect(items[0]).toHaveTextContent('2 merges · 1 new link · 1 problem');
    expect(items[0]).toHaveTextContent("Some memories couldn't be filled in.");

    rerender(
      <KnowledgeHome {...props({ initialView: 'activity', dreamRuns: [] })} />,
    );
    expect(
      screen.queryByRole('list', { name: 'Dream Cycle runs' }),
    ).not.toBeInTheDocument();
    expect(screen.getByText(/^Dream Cycle has not run yet\./)).toBeVisible();
  });

  it('opening a memory from search leaves Review or Activity for the map', async () => {
    const user = userEvent.setup();
    render(<KnowledgeHome {...props({ initialView: 'activity' })} />);
    expect(
      screen.queryByRole('table', { name: 'Knowledge entities' }),
    ).not.toBeInTheDocument();
    await user.type(
      screen.getByRole('combobox', { name: 'Search memories and documents' }),
      'alpha{Enter}',
    );
    expect(
      await screen.findByRole('dialog', { name: 'Alpha project' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('radio', { name: 'Memories' })).toBeChecked();
  });
});

describe('a link to one memory (U99)', () => {
  it('opens that memory once the map is read, and only once', async () => {
    const onMemoryOpened = vi.fn();
    const link = { initialMemory: 'alpha', onMemoryOpened };
    const { rerender } = render(
      <KnowledgeHome {...props({ ...link, snapshot: null, loading: true })} />,
    );
    expect(onMemoryOpened).not.toHaveBeenCalled();
    rerender(<KnowledgeHome {...props(link)} />);
    expect(
      await screen.findByRole('dialog', { name: 'Alpha project' }),
    ).toBeVisible();
    expect(onMemoryOpened).toHaveBeenCalledTimes(1);
  });

  it('opens from the view shown last, also a memory the map does not hold', async () => {
    const loadDetail = vi.fn(async (id: string) => ({
      ...detail(id),
      subject: 'Tom',
    }));
    render(
      <KnowledgeHome
        {...props({
          initialMemory: 'far-away',
          initialView: 'activity',
          loadDetail,
        })}
      />,
    );
    expect(await screen.findByRole('dialog', { name: 'Tom' })).toBeVisible();
    expect(screen.getByRole('radio', { name: 'Memories' })).toBeChecked();
    expect(loadDetail).toHaveBeenCalledWith('far-away');
  });

  it('says so when the memory is gone', async () => {
    const loadDetail = vi.fn(async () => {
      throw new Error('That memory is gone.');
    });
    render(<KnowledgeHome {...props({ initialMemory: 'gone', loadDetail })} />);
    expect(await screen.findByText('That memory is gone.')).toBeVisible();
  });
});
