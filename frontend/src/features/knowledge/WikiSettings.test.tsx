import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { expect, it, onTestFinished, vi } from 'vitest';
import { clientError } from '../../api/errors';
import type { ClientController } from '../../api';
import type { WikiCopies, WikiSettingsSnapshot } from '../../api/types';
import type { ClientPlatform } from '../../platform';
import { OverlayProvider } from '../../ui/overlays';
import WikiSettings, {
  createWikiSettingsSession,
  WikiSettingsSession,
  type WikiReview,
  type WikiSettingsIO,
  type WikiStatus,
} from './WikiSettings';

const revision = 'a'.repeat(64);
const articleId = 'b'.repeat(64);

function setup(available = true) {
  const scope = { selected: available };
  const review: WikiReview = {
    schema_version: 1,
    action: 'wiki.sync',
    scope_id: 'scope',
    revision,
    source_revision: null,
    vault_revision: 'c'.repeat(64),
    articles: [
      {
        article_id: articleId,
        entity_id: 'entity',
        title: 'Reviewed article',
        vault_text: 'Vault version',
        vault_hash: 'd'.repeat(64),
        database_text: 'Database version',
        db_revision: 'e'.repeat(64),
      },
    ],
    enabled: null,
    action_digest: 'f'.repeat(64),
    review_id: 'review-proof',
  };
  const io: WikiSettingsIO = {
    status: vi.fn(async () => ({
      schema_version: 1,
      revision,
      enabled: true,
      availability: scope.selected
        ? ('available' as const)
        : ('scope_required' as const),
      scope_id: scope.selected ? 'scope' : null,
      articles: scope.selected ? 1 : null,
      edited: scope.selected ? 1 : null,
      conflicts: scope.selected ? 0 : null,
    })),
    articles: vi.fn(async () => ({
      schema_version: 1,
      revision: '1'.repeat(64),
      scope_id: 'scope',
      items: [
        {
          article_id: articleId,
          entity_id: 'entity',
          title: 'Reviewed article',
          status: 'edited' as const,
          vault_hash: 'd'.repeat(64),
          db_revision: 'e'.repeat(64),
        },
      ],
      total: 1,
      next_cursor: null,
    })),
    article: vi.fn(async () => review.articles[0]),
    review: vi.fn(async (action) => ({ ...review, action })),
    execute: vi.fn(async (action, _payload, _review, commandId) => ({
      command_id: commandId,
      status: 'completed' as const,
      action,
      count: 1,
      conflicts: 0,
      code: null,
    })),
    receipt: vi.fn(async () => null),
    chooseVault: vi.fn(async () => {
      scope.selected = true;
      return 'Authorized vault';
    }),
  };
  return { io, session: new WikiSettingsSession(io), review };
}

it('loads status and articles passively, then opens without importing', async () => {
  const { io, session } = setup();
  render(<WikiSettings session={session} />);
  await screen.findByText('Reviewed article');
  expect(io.status).toHaveBeenCalledTimes(1);
  expect(io.articles).toHaveBeenCalledTimes(1);
  expect(io.review).not.toHaveBeenCalled();
  expect(io.execute).not.toHaveBeenCalled();
  fireEvent.click(
    screen.getByRole('button', { name: 'Open Reviewed article' }),
  );
  await screen.findByDisplayValue('Vault version');
  expect(io.article).toHaveBeenCalledWith(articleId, expect.any(AbortSignal));
  expect(io.execute).not.toHaveBeenCalled();
});

it('selects an authorized vault explicitly before exposing article controls', async () => {
  const { io, session } = setup(false);
  render(<WikiSettings session={session} />);
  await screen.findByText(/Choose the vault folder with Browse first/);
  expect(io.articles).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Browse' }));
  await screen.findByText('Reviewed article');
  expect(io.chooseVault).toHaveBeenCalledTimes(1);
  expect(io.articles).toHaveBeenCalledTimes(1);
});

it('says why Browse opened no folder instead of failing silently (B280)', async () => {
  const { io, session } = setup(false);
  vi.mocked(io.chooseVault!).mockRejectedValueOnce(
    clientError({ code: 'folder_picker_requires_desktop' }),
  );
  render(<WikiSettings session={session} />);
  await screen.findByText(/Choose the vault folder with Browse first/);
  fireEvent.click(screen.getByRole('button', { name: 'Browse' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Choose the folder in the Row-Bot desktop app.',
  );
  expect(io.articles).not.toHaveBeenCalled();
});

/** Check sync and Rebuild sit in the folder's ⋯ in Settings. */
async function openVaultMenu() {
  const more = await screen.findByRole('button', {
    name: 'More vault actions',
  });
  await waitFor(() => expect(more).toBeEnabled());
  await act(async () => fireEvent.keyDown(more, { key: 'Enter' }));
}

it('in Settings shows the vault folder’s name only, and offers Use selected vault only once one is chosen with Change…', async () => {
  const { io, session } = setup();
  const snapshot: WikiSettingsSnapshot = {
    availability: 'available',
    enabled: true,
    vault_path: 'C:/Synthetic/Vault',
    path_state: 'available',
    articles: 1,
    conversations: 2,
  };
  render(<WikiSettings compact session={session} snapshot={snapshot} />);
  await screen.findByText('Reviewed article');
  // No path to type: a folder is chosen on the computer.
  expect(screen.queryByRole('textbox', { name: 'Vault path' })).toBeNull();
  // The folder's name only, as Workspace folder shows it: never the path.
  expect(screen.getByText('Vault')).toBeVisible();
  expect(screen.queryByText(/Synthetic/)).toBeNull();
  expect(
    screen.queryByRole('button', { name: 'Use selected vault' }),
  ).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Change…' }));
  expect(await screen.findByText('Authorized vault')).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Use selected vault' }),
  ).toBeEnabled();
  expect(io.review).not.toHaveBeenCalled();
});

const savedVault: WikiSettingsSnapshot = {
  availability: 'available',
  enabled: true,
  vault_path: 'C:/Synthetic/Vault',
  path_state: 'available',
  articles: 12,
  conversations: 2,
};

/** Settings opened afresh: a saved vault, and no folder chosen in this window. */
function openedAfresh(
  status: Partial<WikiStatus>,
  snapshot: Partial<WikiSettingsSnapshot> = {},
  inBrowser = false,
) {
  const made = setup(false);
  made.io.inBrowser = async () => inBrowser;
  vi.mocked(made.io.status).mockResolvedValue({
    schema_version: 1,
    revision: 'a'.repeat(64),
    enabled: true,
    availability: 'available',
    scope_id: null,
    articles: 12,
    edited: 0,
    conflicts: 0,
    ...status,
  });
  render(
    <WikiSettings
      compact
      session={made.session}
      snapshot={{ ...savedVault, ...snapshot }}
    />,
  );
  return made;
}
const statusLine = () =>
  screen.getByRole('status').closest<HTMLElement>('[data-tone]')!;

it.each([
  ['nothing is wrong', {}, {}, 'No edits waiting.', 'success'],
  [
    'there is something to go through',
    { edited: 2, conflicts: 1 },
    {},
    '2 edits, 1 needs review. To go through them, choose this folder again with Change….',
    'warning',
  ],
  [
    'one article was edited',
    { edited: 1 },
    {},
    '1 edit. To go through it, choose this folder again with Change….',
    'success',
  ],
  [
    'the copy is off',
    { enabled: false, articles: null, edited: null, conflicts: null },
    { enabled: false },
    'Off. Row-Bot writes nothing here.',
    'neutral',
  ],
  [
    'the folder is gone',
    {
      availability: 'unavailable' as const,
      articles: null,
      edited: null,
      conflicts: null,
    },
    { path_state: 'missing' as const },
    'Row-Bot can’t find this folder, so it writes nothing there. If it’s on a drive, connect it. If it moved, choose it with Change….',
    'warning',
  ],
  [
    'the page is open on another device',
    {
      availability: 'scope_required' as const,
      articles: null,
      edited: null,
      conflicts: null,
    },
    {},
    'Row-Bot checks this folder on the computer it runs on.',
    'neutral',
  ],
])(
  'when Settings opens afresh and %s, the folder’s line says so',
  async (_case, status, snapshot, words, tone) => {
    const { io } = openedAfresh(status, snapshot);
    expect(await screen.findByText(words)).toBeVisible();
    expect(statusLine()).toHaveAttribute('data-tone', tone);
    // Checked only: no article is read, and nothing to act on one is shown.
    expect(io.articles).not.toHaveBeenCalled();
    expect(screen.queryByLabelText('Saved entity ID')).toBeNull();
  },
);

it('asks for the folder only once the person changes something, and calmly', async () => {
  const { io } = openedAfresh({});
  const ask =
    'To change this, choose the folder with Change… first. That way Row-Bot writes only where you say.';
  vi.mocked(io.review).mockRejectedValue({ code: 'folder_selection_required' });
  const keep = await screen.findByRole('switch', {
    name: 'Keep a Markdown copy',
  });
  await waitFor(() => expect(keep).toBeEnabled());
  expect(screen.queryByText(ask)).toBeNull();
  fireEvent.click(keep);
  expect(await screen.findByText(ask)).toBeVisible();
  expect(screen.queryByRole('alert')).toBeNull();
  // The switch still says what is saved, and nothing waits to be confirmed.
  expect(keep).toBeChecked();
  expect(io.execute).not.toHaveBeenCalled();
  // Choosing the folder answers it.
  fireEvent.click(screen.getByRole('button', { name: 'Change…' }));
  await waitFor(() => expect(screen.queryByText(ask)).toBeNull());
});

it('checks the saved folder again when the one chosen has been let go', async () => {
  const wikiStatus = vi.fn(async (grant?: string) => {
    if (grant) throw clientError({ code: 'capability_revoked' });
    return { scope_id: null, availability: 'available' } as WikiStatus;
  });
  const session = createWikiSettingsSession(
    {
      wikiStatus,
      claimFolder: async () => ({
        status: 'selected',
        grant_id: 'grant',
        name: 'Vault',
      }),
    } as unknown as ClientController,
    () =>
      ({
        selectFolder: async () => ({
          status: 'ok',
          value: { kind: 'folder', reference: 'reference' },
        }),
      }) as unknown as ClientPlatform,
  );
  await session.chooseVault();
  expect(wikiStatus.mock.calls.map(([grant]) => grant)).toEqual([
    'grant',
    undefined,
  ]);
  expect(session.getSnapshot().error).toBeNull();
  // The folder shown is the saved one again.
  expect(session.getSnapshot().authorizedFolder).toBe('');
});

it('in Settings keeps Open, Check sync and Rebuild in the folder’s menu', async () => {
  openedAfresh({ enabled: false }, { enabled: false });
  await openVaultMenu();
  expect(
    screen.getByRole('menuitem', { name: /Open vault folder/ }),
  ).toBeVisible();
  expect(
    screen.getByRole('menuitem', { name: /Check vault sync/ }),
  ).toBeVisible();
  expect(
    screen.getByRole('menuitem', { name: /Rebuild vault files/ }),
  ).toHaveAttribute('aria-disabled', 'true');
});

it('saves the enabled switch in one click without rebuilding the vault', async () => {
  const { io, session } = setup();
  render(<WikiSettings session={session} />);
  const enabled = await screen.findByRole('switch', {
    name: 'Keep a Markdown copy',
  });
  // The saved status reflects the completed command.
  const saved = await io.status(new AbortController().signal);
  vi.mocked(io.status).mockResolvedValue({ ...saved, enabled: false });
  vi.mocked(io.status).mockClear();
  fireEvent.click(enabled);
  await waitFor(() => expect(io.execute).toHaveBeenCalledOnce());
  expect(vi.mocked(io.execute).mock.calls[0][0]).toBe('wiki.configure');
  expect(vi.mocked(io.execute).mock.calls[0][1]).toEqual({
    revision,
    enabled: false,
  });
  // The completed command's new revision is read back for the next action.
  await waitFor(() => expect(io.status).toHaveBeenCalledOnce());
  await waitFor(() =>
    expect(session.getSnapshot().status?.enabled).toBe(false),
  );
  expect(enabled).not.toBeChecked();
});

it('shows both versions and confirms an explicit conflict import', async () => {
  const { io, session } = setup();
  vi.mocked(io.articles).mockImplementation(async () => ({
    schema_version: 1,
    revision: '1'.repeat(64),
    scope_id: 'scope',
    items: [
      {
        article_id: articleId,
        entity_id: 'entity',
        title: 'Reviewed article',
        status: 'conflict',
        vault_hash: 'd'.repeat(64),
        db_revision: 'e'.repeat(64),
      },
    ],
    total: 1,
    next_cursor: null,
  }));
  render(<WikiSettings session={session} />);
  fireEvent.click(
    await screen.findByRole('button', {
      name: 'Resolve versions: Reviewed article',
    }),
  );
  await screen.findByRole('region', { name: 'Confirm vault version' });
  expect(screen.getByDisplayValue('Vault version')).toBeVisible();
  expect(screen.getByDisplayValue('Database version')).toBeVisible();
  expect(io.execute).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Accept vault version' }));
  await waitFor(() => expect(io.execute).toHaveBeenCalledOnce());
});

it('syncs selected edits in one click with the exact reviewed versions', async () => {
  const { io, session, review } = setup();
  const first = render(<WikiSettings session={session} />);
  await screen.findByText('Reviewed article');
  fireEvent.click(screen.getByLabelText('Select edit: Reviewed article'));
  fireEvent.click(
    screen.getByRole('button', { name: 'Sync 1 selected edits' }),
  );
  await screen.findByText(/Finished: 1 completed/);
  first.unmount();
  render(<WikiSettings session={session} />);
  expect(io.execute).toHaveBeenCalledTimes(1);
  expect(vi.mocked(io.execute).mock.calls[0][2]).toEqual(review);
  expect(session.hasRetained()).toBe(false);
});

it('never retries an uncertain command and reconciles only its receipt', async () => {
  const { io, session } = setup();
  vi.mocked(io.execute).mockRejectedValueOnce(new Error('lost response'));
  vi.mocked(io.receipt).mockImplementationOnce(async (commandId) => ({
    command_id: commandId,
    status: 'completed',
    action: 'wiki.rebuild',
    count: 2,
    conflicts: 0,
    code: null,
  }));
  render(<WikiSettings session={session} />);
  await screen.findByText('Reviewed article');
  fireEvent.click(screen.getByRole('button', { name: 'Rebuild vault files' }));
  await screen.findByText(/couldn't confirm that change/);
  const commandId = session.getSnapshot().pending?.commandId;
  fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
  await screen.findByText(/Finished: 2 completed/);
  expect(io.execute).toHaveBeenCalledTimes(1);
  expect(io.receipt).toHaveBeenCalledWith(commandId, expect.any(AbortSignal));
});

it('purges retained content and ignores late passive reads after disposal', async () => {
  let finish!: (value: Awaited<ReturnType<WikiSettingsIO['status']>>) => void;
  const { io, session } = setup();
  vi.mocked(io.status).mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const pending = session.load();
  await waitFor(() => expect(session.getSnapshot().busy).toBe(true));
  session.dispose();
  finish({
    schema_version: 1,
    revision,
    enabled: true,
    availability: 'available',
    scope_id: 'scope',
    articles: 0,
    edited: 0,
    conflicts: 0,
  });
  await pending;
  expect(session.getSnapshot().status).toBeNull();
  expect(session.hasRetained()).toBe(false);
});

it('shows the saved wiki vault and counts without authorizing or mutating it', async () => {
  const io: WikiSettingsIO = {
    status: vi.fn(async () => ({
      schema_version: 1,
      revision,
      enabled: true,
      availability: 'scope_required' as const,
      scope_id: null,
      articles: null,
      edited: null,
      conflicts: null,
    })),
    articles: vi.fn(async () => {
      throw new Error('an unauthorized vault must not be read');
    }),
    article: vi.fn(async () => {
      throw new Error('not called');
    }),
    review: vi.fn(async () => {
      throw new Error('not called');
    }),
    execute: vi.fn(async () => {
      throw new Error('not called');
    }),
    receipt: vi.fn(async () => null),
  };
  const snapshot: WikiSettingsSnapshot = {
    availability: 'available',
    enabled: true,
    vault_path: 'C:\\Synthetic\\wiki-vault',
    path_state: 'available',
    articles: 601,
    conversations: 14,
  };
  render(
    <WikiSettings session={new WikiSettingsSession(io)} snapshot={snapshot} />,
  );

  expect(screen.getByText('C:\\Synthetic\\wiki-vault')).toBeVisible();
  expect(screen.getByText('601')).toBeVisible();
  expect(screen.getByText('14')).toBeVisible();
  // No Browse here (no desktop picker): say where the folder can be chosen.
  expect(
    await screen.findByText(
      'Sync status: Checking the vault needs the Row-Bot desktop app, where you choose its folder.',
    ),
  ).toBeVisible();
  expect(io.status).toHaveBeenCalledTimes(1);
  expect(io.articles).not.toHaveBeenCalled();
  expect(io.review).not.toHaveBeenCalled();
  expect(io.execute).not.toHaveBeenCalled();
  expect(
    screen.getByRole('button', { name: 'Check vault sync' }),
  ).toBeEnabled();
  expect(
    screen.getByRole('button', { name: 'Rebuild vault files' }),
  ).toBeDisabled();
  expect(
    screen.getByRole('button', { name: 'Open vault folder' }),
  ).toBeDisabled();
  expect(
    screen.getByRole('link', { name: 'Browse or create knowledge' }),
  ).toHaveAttribute('href', '/app-v2/?tab=knowledge');
});

it('reports the one-time vault tidy until it is dismissed', async () => {
  localStorage.clear();
  const snapshot: WikiSettingsSnapshot = {
    availability: 'available',
    enabled: true,
    vault_path: 'C:/Synthetic/Vault',
    path_state: 'available',
    articles: 660,
    conversations: 0,
    tidy: {
      date: '2026-09-30',
      tidied: 660,
      moved: 660,
      folder: 'raw/.row-bot-retired/hashed-names-2026-09-30',
      review: ['wiki/person/Erin.md'],
    },
  };
  const first = render(
    <WikiSettings compact session={setup().session} snapshot={snapshot} />,
  );
  fireEvent.click(await screen.findByText(/Tidied 660 articles/));
  expect(
    screen.getByText('raw/.row-bot-retired/hashed-names-2026-09-30'),
  ).toBeVisible();
  expect(screen.getByText(/Nothing was deleted/)).toBeVisible();
  expect(screen.getByText('wiki/person/Erin.md')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
  expect(screen.queryByText(/Tidied 660 articles/)).toBeNull();
  first.unmount();

  render(
    <WikiSettings compact session={setup().session} snapshot={snapshot} />,
  );
  await screen.findByText('Reviewed article');
  expect(screen.queryByText(/Tidied 660 articles/)).toBeNull();
});

it('names each article a sync left as it is, and why', async () => {
  const { io, session } = setup();
  vi.mocked(io.execute).mockImplementation(
    async (action, _payload, _review, commandId) => ({
      command_id: commandId,
      status: 'completed',
      action,
      count: 1,
      conflicts: 1,
      code: 'wiki_conflict',
      left: [{ title: 'Garden plan', reason: 'connection' }],
    }),
  );
  render(<WikiSettings session={session} />);
  await screen.findByText('Reviewed article');
  act(() => session.select(articleId, true));
  await act(() => session.start('wiki.sync'));
  const left = await screen.findByRole('group', {
    name: 'Articles left as they are',
  });
  expect(left).toHaveTextContent('Left exactly as you wrote them');
  expect(left).toHaveTextContent(/Garden plan: a line in Connections/);
});

it('says where older copies with the person’s own notes are', async () => {
  const { io, session } = setup();
  let answer = (_copies: WikiCopies) => {};
  io.copies = vi.fn(
    () => new Promise<WikiCopies>((resolve) => (answer = resolve)),
  );
  render(<WikiSettings compact session={session} />);
  // The page doesn't wait for them: an old vault can have thousands.
  await screen.findByText(/1 saved article;/);
  await act(async () =>
    answer({
      schema_version: 1,
      older: {
        folder: 'wiki/.row-bot-recovery',
        count: 1,
        items: [{ article: 'person/Ada.md', file: 'notes.retained' }],
      },
    }),
  );
  fireEvent.click(await screen.findByText(/1 older copy has notes of yours/));
  expect(screen.getByText('wiki/.row-bot-recovery')).toBeVisible();
  expect(screen.getByText('person/Ada.md')).toBeVisible();
  expect(screen.getByText('notes.retained')).toBeVisible();
});

it('lists the notes kept from deleted memories and deletes one only once confirmed', async () => {
  const { io, session } = setup();
  const note = { folder: 'Kept notes', whole: false };
  io.copies = vi.fn(async () => ({
    schema_version: 1 as const,
    notes: {
      count: 2,
      items: [
        { ...note, id: '1'.repeat(64), name: 'Ada', file: 'Ada.md' },
        {
          id: '2'.repeat(64),
          name: 'Bob',
          folder: 'wiki/.row-bot-recovery',
          file: 'bob.retained',
          whole: true,
        },
      ],
    },
  }));
  io.deleteNotes = vi
    .fn()
    .mockRejectedValueOnce(clientError({ code: 'wiki_note_not_deleted' }))
    .mockResolvedValue({});
  render(
    <OverlayProvider>
      <WikiSettings compact session={session} />
    </OverlayProvider>,
  );
  fireEvent.click(await screen.findByText(/2 files keep notes of yours/));
  const list = screen.getByRole('list', { name: 'Kept notes' });
  expect(list).toHaveTextContent('Kept notes/Ada.md');
  expect(list).toHaveTextContent(
    /Bob.*couldn’t tell your notes from the memory’s text/,
  );
  const remove = async () => {
    fireEvent.click(
      screen.getByRole('button', { name: 'Delete the notes from Ada' }),
    );
    return screen.findByRole('alertdialog', {
      name: 'Delete your notes from “Ada”?',
    });
  };
  const confirm = await remove();
  expect(confirm).toHaveTextContent('can’t be undone');
  fireEvent.click(within(confirm).getByRole('button', { name: 'Cancel' }));
  expect(io.deleteNotes).not.toHaveBeenCalled();

  // Still there: it says so and stays listed.
  fireEvent.click(
    within(await remove()).getByRole('button', { name: 'Delete notes' }),
  );
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'still in your vault',
  );
  expect(list).toHaveTextContent('Ada.md');

  fireEvent.click(
    within(await remove()).getByRole('button', { name: 'Delete notes' }),
  );
  await waitFor(() => expect(list).not.toHaveTextContent('Ada.md'));
  expect(io.deleteNotes).toHaveBeenLastCalledWith('1'.repeat(64));
  expect(list).toHaveTextContent('bob.retained');
});

it('shows when Check vault sync last read the vault, even when nothing changed', async () => {
  const { io, session } = setup(false);
  render(<WikiSettings session={session} />);
  await screen.findByText(/Choose the vault folder with Browse first/);
  expect(screen.queryByText(/^Checked at/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Check vault sync' }));
  expect(await screen.findByText(/^Checked at/)).toBeVisible();
  expect(io.status).toHaveBeenCalledTimes(2);
  expect(io.review).not.toHaveBeenCalled();
});

it('on a phone says the vault is a folder chosen on the computer, and keeps sync and the switch (C3)', async () => {
  vi.mocked(window.matchMedia).mockImplementation(
    (query: string) =>
      ({
        matches: query === '(max-width: 767px)',
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      }) as unknown as MediaQueryList,
  );
  onTestFinished(() => {
    vi.mocked(window.matchMedia).mockImplementation(
      (query: string) =>
        ({
          matches: false,
          media: query,
          addEventListener: vi.fn(),
          removeEventListener: vi.fn(),
        }) as unknown as MediaQueryList,
    );
  });
  const { session } = setup();
  render(
    <WikiSettings
      compact
      session={session}
      snapshot={{
        availability: 'available',
        enabled: true,
        vault_path: '/srv/synthetic/wiki-vault',
        path_state: 'available',
        articles: 601,
        conversations: 14,
      }}
    />,
  );
  expect(
    screen.getByText('The vault is a folder on your computer (wiki-vault).'),
  ).toBeVisible();
  expect(screen.queryByRole('textbox', { name: 'Vault path' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Browse' })).toBeNull();
  expect(
    screen.queryByRole('button', { name: 'Open vault folder' }),
  ).toBeNull();
  expect(
    await screen.findByRole('switch', { name: 'Keep a Markdown copy' }),
  ).toBeVisible();
  await openVaultMenu();
  expect(
    screen.getByRole('menuitem', { name: /Check vault sync/ }),
  ).toBeVisible();
  // A phone can't open a folder on the computer.
  expect(
    screen.queryByRole('menuitem', { name: /Open vault folder/ }),
  ).toBeNull();
});

it.each([
  [
    'in a browser',
    {},
    {},
    true,
    'Rebuild in the Row-Bot desktop app, on the computer it runs on.',
  ],
  [
    'while the copy is off',
    { enabled: false },
    { enabled: false },
    false,
    'Turn on Keep a Markdown copy first.',
  ],
  [
    'while the folder is missing',
    { availability: 'unavailable' as const },
    { path_state: 'missing' as const },
    false,
    'Row-Bot can’t find the vault folder.',
  ],
])(
  'Rebuild %s says why it can’t be chosen (U83)',
  async (_case, status, snapshot, inBrowser, why) => {
    openedAfresh(status, snapshot, inBrowser);
    await openVaultMenu();
    const rebuild = screen.getByRole('menuitem', {
      name: /Rebuild vault files/,
    });
    expect(rebuild).toHaveAttribute('aria-disabled', 'true');
    expect(rebuild).toHaveTextContent(why);
  },
);

it('in a browser says where the folder is chosen, before anything is tried', async () => {
  openedAfresh(
    { availability: 'unavailable', articles: null },
    { path_state: 'missing', articles: 1, conversations: 1 },
    true,
  );
  expect(
    await screen.findByText(
      'Where Row-Bot writes the articles. You choose it in the Row-Bot desktop app.',
    ),
  ).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Change…' })).toBeNull();
  expect(statusLine()).toHaveTextContent(
    'If it moved, choose it in the Row-Bot desktop app.',
  );
  expect(screen.getByText('1 article · 1 conversation')).toBeVisible();
});
