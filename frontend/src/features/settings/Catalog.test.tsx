import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type { CachedModelPage, ModelCatalogSummary } from '../../api/types';
import ModelCatalog from './ModelCatalog';

const row: CachedModelPage['items'][number] = {
  provider_id: 'codex',
  model_id: 'gpt-6-astra',
  selection_ref: 'model:codex:gpt-6-astra',
  display_name: 'GPT-6-Astra',
  provider_display_name: 'ChatGPT / Codex',
  categories: ['chat', 'vision'],
  input_modalities: ['text', 'image'],
  output_modalities: ['text'],
  tool_calling: true,
  reasoning: null,
  context_window: 272000,
  installed: true,
  configured: true,
  runtime_ready: true,
  status_reason: '',
  runtime_mode: 'agent',
  source: 'saved_catalog',
  runtime_state: 'unknown',
  favourite_rank: 1,
};
const summary: ModelCatalogSummary = {
  schema_version: 1,
  revision: 'one',
  surface: 'chat',
  providers: [
    {
      provider_id: 'codex',
      display_name: 'ChatGPT / Codex',
      total: 81,
      ready: 80,
      pinned: 1,
    },
  ],
};
function page(
  items: CachedModelPage['items'],
  next: string | null = null,
): CachedModelPage {
  return {
    schema_version: 1,
    revision: 'one',
    generated_at: 1000,
    freshness: 'fresh',
    total: 81,
    next_cursor: next,
    items,
  };
}
function fixture(
  first = page([row], 'next'),
  second = page([
    {
      ...row,
      model_id: 'gpt-5.5',
      selection_ref: 'model:codex:gpt-5.5',
      display_name: 'GPT-5.5',
    },
  ]),
) {
  const controller = {
    modelCatalogSummary: vi.fn(async (surface: string) => ({
      ...summary,
      surface,
    })),
    updateModelVisibility: vi.fn(
      async (body: { action: string; model_ref: string | null }) => ({
        schema_version: 2 as const,
        favourites: body.action === 'favourite' ? [body.model_ref!] : [],
      }),
    ),
    modelCatalogPage: vi.fn(
      async (
        _surface: string,
        _provider?: string,
        _query?: string,
        cursor?: string,
      ) => (cursor ? second : first),
    ),
  } as unknown as ClientController;
  const onDefault = vi.fn(async () => {});
  const onChanged = vi.fn(async () => {});
  return { controller, onDefault, onChanged };
}
function show(props = fixture()) {
  render(<ModelCatalog {...props} defaults={{ chat: '' }} />);
  return props;
}

const unchecked: CachedModelPage['items'][number] = {
  ...row,
  provider_id: 'custom_openai_lab',
  model_id: 'second',
  selection_ref: 'model:custom_openai_lab:second',
  display_name: 'second',
  provider_display_name: 'Lab server',
  runtime_ready: false,
  runtime_mode: '',
  favourite_rank: null,
  check: 'waiting',
};

it("says a server's model is not checked yet, and checks only it", async () => {
  const props = fixture(page([unchecked]));
  const checkModel = vi.fn(async (ref: string) => ({
    schema_version: 1 as const,
    model_ref: ref,
    check: 'running' as const,
  }));
  Object.assign(props.controller, { checkModel });
  const view = render(
    <ModelCatalog {...props} provider="custom_openai_lab" defaults={{}} />,
  );
  expect(await screen.findByText(/Not checked yet/)).toBeVisible();
  expect(screen.queryByText(/Unavailable/)).toBeNull();
  // It can be starred and made the main model before its check.
  expect(
    screen.getByRole('button', { name: 'Add second to your models' }),
  ).toBeEnabled();
  expect(
    screen.getByRole('button', { name: 'Make second the main model' }),
  ).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: 'Check second' }));
  expect(await screen.findByText(/Checking…/)).toBeVisible();
  expect(checkModel.mock.calls).toEqual([['model:custom_openai_lab:second']]);

  // The check ended: the list is read again, and stays on screen meanwhile.
  vi.mocked(props.controller.modelCatalogPage).mockResolvedValue(
    page([
      { ...unchecked, check: '', runtime_ready: true, runtime_mode: 'agent' },
    ]),
  );
  view.rerender(
    <ModelCatalog
      {...props}
      provider="custom_openai_lab"
      defaults={{}}
      refreshSignal={1}
    />,
  );
  expect(screen.getByText('second')).toBeVisible();
  expect(await screen.findByText(/Agent-ready/)).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Check second' })).toBeNull();
});

it('says so when the server did not answer the check', async () => {
  const props = fixture(page([unchecked]));
  Object.assign(props.controller, { checkModel: vi.fn(async () => ({})) });
  const view = render(
    <ModelCatalog {...props} provider="custom_openai_lab" defaults={{}} />,
  );
  fireEvent.click(await screen.findByRole('button', { name: 'Check second' }));
  await screen.findByText(/Checking…/);
  view.rerender(
    <ModelCatalog
      {...props}
      provider="custom_openai_lab"
      defaults={{}}
      refreshSignal={1}
    />,
  );
  expect(await screen.findByRole('alert')).toHaveTextContent(
    "Row-Bot couldn't check second: its server didn't answer in time.",
  );
  expect(screen.getByRole('button', { name: 'Check second' })).toBeEnabled();
});

it('offers a failed model its check again, and no other choice', async () => {
  render(
    <ModelCatalog
      {...fixture(page([{ ...unchecked, check: 'failed' }]))}
      provider="custom_openai_lab"
      defaults={{}}
    />,
  );
  expect(await screen.findByText(/Didn't pass Row-Bot's check/)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Check second' })).toBeEnabled();
  expect(
    screen.getByRole('button', { name: 'Make second the main model' }),
  ).toBeDisabled();
});

it('shows provider counts first and loads 80-row pages only after a provider opens', async () => {
  const eighty = Array.from({ length: 80 }, (_, index) => ({
    ...row,
    model_id: `model-${index}`,
    selection_ref: `model:codex:model-${index}`,
    display_name: `Model ${index}`,
  }));
  const props = show(fixture(page(eighty, 'next')));
  // 80 rows of two labelled icon buttons make whole-page queries costly in
  // jsdom, and findBy repeats them on each poll; this overran 5 s under load.
  // The fake reads resolve at once, so one act() flush settles each step;
  // pressed: true leaves only the star buttons for the costly name check.
  const name = (text: string) => screen.getByText(text, { selector: 'strong' });
  await act(async () => {});
  expect(
    screen.getByText('80 of 81 chat models ready · 1 starred'),
  ).toBeVisible();
  expect(props.controller.modelCatalogPage).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Open ChatGPT / Codex' }));
  await act(async () => {});
  expect(name('Model 79')).toBeVisible();
  expect(
    screen.getAllByRole('button', {
      name: /Remove Model \d+ from your models/,
      pressed: true,
    }),
  ).toHaveLength(80);
  fireEvent.click(screen.getByText('Show more models', { selector: 'button' }));
  await act(async () => {});
  expect(name('GPT-5.5')).toBeVisible();
  expect(props.controller.modelCatalogPage).toHaveBeenCalledTimes(2);
});

it('filters by job with chips and searches before mounting rows (B229)', async () => {
  const props = show();
  const chips = await screen.findByRole('group', { name: 'Model category' });
  expect(within(chips).getByRole('button', { name: 'Chat' })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  fireEvent.click(within(chips).getByRole('button', { name: 'Vision' }));
  expect(within(chips).getByRole('button', { name: 'Vision' })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  await waitFor(() =>
    expect(props.controller.modelCatalogSummary).toHaveBeenCalledWith(
      'vision',
      expect.anything(),
    ),
  );
  expect(props.controller.modelCatalogPage).not.toHaveBeenCalled();
  const search = screen.getByRole('searchbox', { name: 'Search models' });
  fireEvent.change(search, { target: { value: 'astra' } });
  fireEvent.submit(search);
  await screen.findByText('GPT-6-Astra');
  expect(props.controller.modelCatalogPage).toHaveBeenCalledWith(
    'vision',
    undefined,
    'astra',
    undefined,
    expect.anything(),
  );
});

it('stars and applies actual defaults through compact icons; unavailable rows are disabled', async () => {
  const listed = { ...row, favourite_rank: null };
  const props = show(
    fixture(
      page(
        [
          listed,
          {
            ...listed,
            model_id: 'offline',
            selection_ref: 'model:codex:offline',
            display_name: 'Offline',
            runtime_ready: false,
            status_reason: 'Connect the provider.',
          },
        ],
        null,
      ),
    ),
  );
  fireEvent.click(
    await screen.findByRole('button', { name: 'Open ChatGPT / Codex' }),
  );
  await screen.findByText('GPT-6-Astra');
  expect(screen.queryByRole('button', { name: /^(Un)?[Pp]in / })).toBeNull();
  expect(screen.queryByRole('button', { name: /^Hide / })).toBeNull();
  fireEvent.click(
    screen.getByRole('button', { name: 'Add GPT-6-Astra to your models' }),
  );
  await waitFor(() =>
    expect(props.controller.updateModelVisibility).toHaveBeenCalledWith({
      action: 'favourite',
      model_ref: 'model:codex:gpt-6-astra',
    }),
  );
  expect(
    await screen.findByRole('button', {
      name: 'Remove GPT-6-Astra from your models',
      pressed: true,
    }),
  ).toBeVisible();
  // A starred model says so, in the words On this computer uses.
  expect(screen.getByText(/^In your models · /)).toBeVisible();
  expect(props.onChanged).toHaveBeenCalledTimes(1);
  fireEvent.click(
    screen.getByRole('button', { name: 'Make GPT-6-Astra the main model' }),
  );
  await waitFor(() => expect(props.onDefault).toHaveBeenCalledOnce());
  // An unavailable model can't be starred or chosen.
  expect(
    screen.getByRole('button', { name: 'Add Offline to your models' }),
  ).toBeDisabled();
  expect(
    screen.getByRole('button', { name: 'Make Offline the main model' }),
  ).toBeDisabled();
  expect(screen.queryByText(/Brain draft/)).not.toBeInTheDocument();
});

it('keeps loaded rows in place after starring one reached through Show more', async () => {
  const props = show();
  fireEvent.click(
    await screen.findByRole('button', { name: 'Open ChatGPT / Codex' }),
  );
  await screen.findByText('GPT-6-Astra');
  fireEvent.click(screen.getByRole('button', { name: 'Show more models' }));
  fireEvent.click(
    await screen.findByRole('button', {
      name: 'Remove GPT-5.5 from your models',
    }),
  );
  expect(
    await screen.findByRole('button', { name: 'Add GPT-5.5 to your models' }),
  ).toBeEnabled();
  expect(props.onChanged).toHaveBeenCalledTimes(1);
  expect(screen.getByText('GPT-6-Astra')).toBeVisible();
  expect(screen.getByText('Showing 2 of 81 models')).toBeVisible();
  expect(props.controller.modelCatalogPage).toHaveBeenCalledTimes(2);
  // Provider counts refresh without dropping the reader's place.
  await waitFor(() =>
    expect(props.controller.modelCatalogSummary).toHaveBeenCalledTimes(2),
  );
});

it('offers a reload only after the bounded catalog cursor expires', async () => {
  const props = fixture();
  vi.spyOn(props.controller, 'modelCatalogPage').mockImplementation(
    async (_surface, _provider, _query, cursor) => {
      if (cursor) throw { code: 'cursor_expired' };
      return page([row], 'next');
    },
  );
  show(props);
  fireEvent.click(
    await screen.findByRole('button', { name: 'Open ChatGPT / Codex' }),
  );
  await screen.findByText('GPT-6-Astra');
  expect(
    screen.queryByRole('button', { name: 'Reload catalog results' }),
  ).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Show more models' }));
  expect(
    await screen.findByRole('button', { name: 'Reload catalog results' }),
  ).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Show more models' }),
  ).toBeDisabled();
  fireEvent.click(
    screen.getByRole('button', { name: 'Reload catalog results' }),
  );
  await waitFor(() =>
    expect(props.controller.modelCatalogPage).toHaveBeenCalledTimes(3),
  );
  expect(
    screen.queryByRole('button', { name: 'Reload catalog results' }),
  ).not.toBeInTheDocument();
});

it('shows more only from the new list while the old one is read again', async () => {
  const props = fixture();
  let answer: (value: CachedModelPage) => void = () => undefined;
  const second = { ...row, selection_ref: 'model:codex:b', display_name: 'B' };
  const read = vi
    .spyOn(props.controller, 'modelCatalogPage')
    .mockResolvedValueOnce(page([row], 'old'))
    .mockRejectedValueOnce({ code: 'cursor_expired' })
    .mockImplementationOnce(() => new Promise((done) => (answer = done)))
    .mockResolvedValueOnce(page([second]));
  render(<ModelCatalog {...props} provider="codex" defaults={{}} />);
  const more = () => screen.getByRole('button', { name: 'Show more models' });
  await screen.findByText('GPT-6-Astra');
  fireEvent.click(more());
  fireEvent.click(
    await screen.findByRole('button', { name: 'Reload catalog results' }),
  );
  // The old rows stay on screen, but their cursor is gone.
  expect(screen.getByText('GPT-6-Astra')).toBeVisible();
  expect(more()).toBeDisabled();
  await act(async () => answer(page([row], 'new')));
  expect(more()).toBeEnabled();
  expect(
    screen.queryByRole('button', { name: 'Reload catalog results' }),
  ).toBeNull();
  fireEvent.click(more());
  expect(await screen.findByText('B')).toBeVisible();
  expect(read.mock.calls.map((call) => call[3])).toEqual([
    undefined,
    'old',
    undefined,
    'new',
  ]);
});

it("keeps the reader's place when a check ends while more models load", async () => {
  const second = { ...unchecked, check: 'running' as const };
  const third = {
    ...unchecked,
    selection_ref: 'model:custom_openai_lab:third',
    display_name: 'third',
  };
  const props = fixture();
  const read = vi
    .spyOn(props.controller, 'modelCatalogPage')
    .mockResolvedValueOnce(page([row], 'two'))
    .mockResolvedValueOnce(page([second], 'three'))
    .mockImplementationOnce(() => new Promise(() => undefined));
  const catalog = (signal: number) => (
    <ModelCatalog
      {...props}
      provider="custom_openai_lab"
      defaults={{}}
      refreshSignal={signal}
    />
  );
  const view = render(catalog(0));
  await screen.findByText('GPT-6-Astra');
  fireEvent.click(screen.getByRole('button', { name: 'Show more models' }));
  await screen.findByText('second');
  fireEvent.click(screen.getByRole('button', { name: 'Show more models' }));
  expect(await screen.findByText('Loading more models…')).toBeVisible();

  const checked = { ...second, check: '' as const, runtime_ready: true };
  read
    .mockResolvedValueOnce(page([row], 'two again'))
    .mockResolvedValueOnce(page([checked], 'three again'))
    .mockResolvedValueOnce(page([third]));
  view.rerender(catalog(1));
  await waitFor(() => expect(screen.queryByText(/Checking…/)).toBeNull());
  expect(screen.getByText('second')).toBeVisible();
  const more = screen.getByRole('button', { name: 'Show more models' });
  expect(more).toBeEnabled();
  fireEvent.click(more);
  expect(await screen.findByText('third')).toBeVisible();
  expect(read.mock.lastCall?.[3]).toBe('three again');
});

it("says what an empty list means: one provider's sheet or a search", async () => {
  const empty = { ...page([]), total: 0 };
  const props = fixture(empty);
  const { unmount } = render(
    <ModelCatalog {...props} provider="codex" defaults={{ chat: '' }} />,
  );
  // A provider's chat list that hasn't been loaded yet says how to load it.
  expect(
    await screen.findByText(
      'No models listed yet. Refresh the list to load them.',
    ),
  ).toBeVisible();
  // Another job it simply has none of says so, without a refresh to try.
  const chips = screen.getByRole('group', { name: 'Model category' });
  fireEvent.click(within(chips).getByRole('button', { name: 'Image' }));
  expect(
    await screen.findByText('ChatGPT / Codex lists no image models.'),
  ).toBeVisible();
  unmount();
  // Across providers, a search with no result suggests another.
  show(fixture(empty));
  const search = await screen.findByRole('searchbox', {
    name: 'Search models',
  });
  fireEvent.change(search, { target: { value: 'nothing' } });
  fireEvent.submit(search);
  expect(
    await screen.findByText(
      'No matching models. Try another provider or search.',
    ),
  ).toBeVisible();
});
