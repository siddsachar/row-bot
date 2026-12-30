import { act, cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type {
  StorageAreaView,
  StorageFreeUp,
  StorageView,
} from '../../api/types';
import { RuntimeContext } from '../../runtime';
import { settingsRowHref, settingsRows } from './model';
import { StorageAreas } from './StorageSettings';

// 2027-01-23, the fixtures' deleted_on, in the person's own locale and on that calendar day wherever they are.
const DELETED_ON = new Date(2027, 0, 23).toLocaleDateString(undefined, {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
});

afterEach(() => {
  vi.useRealTimers();
});

function area(
  area_id: StorageAreaView['area_id'],
  label: string,
  action: StorageAreaView['action'],
  size_bytes: number | null,
): StorageAreaView {
  return {
    area_id,
    label,
    explanation: `What ${label.toLowerCase()} are.`,
    action,
    size_bytes,
    folder: '',
  };
}

function storage(sizes: boolean, open_available = true): StorageView {
  const size = (bytes: number) => (sizes ? bytes : null);
  return {
    areas: [
      area('chats', 'Chats and files', 'open', size(2_400_000_000)),
      area('models', 'Models and runtimes', 'move', size(9_000_000_000)),
      area('apps', 'Apps', 'apps', size(677_000_000)),
      area('learning', 'Learning', 'learning', size(0)),
      area('sandboxes', 'Sandboxes', 'sandboxes', size(0)),
      area('backups', 'Backups', 'free_up', size(120_000_000)),
    ],
    summing: !sizes,
    free_bytes: 50_000_000_000,
    drive: 'C:',
    open_available,
  };
}

function setup(views: StorageView[]) {
  const controller = {
    storage: vi.fn(async () => views.shift() ?? storage(true)),
    planStorageFreeUp: vi.fn(async () => ({
      area_id: 'backups',
      goes: [{ words: '2 backups', size_bytes: 80_000_000 }],
      size_bytes: 80_000_000,
    })),
    freeUpStorage: vi.fn(async () => ({
      area_id: 'backups',
      goes: [{ words: '2 backups', size_bytes: 80_000_000 }],
      size_bytes: 80_000_000,
    })),
    openStorageFolder: vi.fn(async () => ({ status: 'opened' })),
    dismissRestoredDamage: vi.fn(async () => storage(true)),
  } as unknown as ClientController & Record<string, ReturnType<typeof vi.fn>>;
  render(
    <RuntimeContext.Provider value={{ controller, platform: {} as never }}>
      <StorageAreas />
    </RuntimeContext.Provider>,
  );
  return controller;
}

it('shows each area with a placeholder until its size is worked out, then the size', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  setup([storage(false)]);
  const list = await screen.findByRole('list', { name: 'What Row-Bot keeps' });
  expect(within(list).getAllByRole('listitem')).toHaveLength(5);
  expect(
    within(list).getAllByRole('status', { name: 'Working out the size' }),
  ).toHaveLength(5);
  expect(list).not.toHaveTextContent('Models and runtimes');

  await act(async () => {
    vi.advanceTimersByTime(1000);
  });

  expect(await within(list).findByText('2.4 GB')).toBeInTheDocument();
  const apps = within(list).getByText('677 MB').closest('li')!;
  expect(within(apps).getByRole('link', { name: 'Open Apps' })).toHaveAttribute(
    'href',
    expect.stringMatching(/\/settings\/apps$/),
  );
  expect(within(list).queryByRole('status')).not.toBeInTheDocument();
  expect(
    screen.getByText(/50\.0 GB free on drive C\. Row-Bot/),
  ).toBeInTheDocument();
});

it('frees up an area only after showing what goes and what stays', async () => {
  const user = userEvent.setup();
  const controller = setup([storage(true)]);
  const row = (await screen.findByText('Backups')).closest('li')!;

  await user.click(
    within(row).getByRole('button', { name: 'Free up backups…' }),
  );
  const check = await within(row).findByRole('group', {
    name: 'Free up backups',
  });
  expect(check).toHaveTextContent(
    'Free up 80 MB? Row-Bot deletes 2 backups (80 MB). The newest 3 of each kind stay, and anything from the last 30 days. Copies of your memory go by themselves after 30 days.',
  );
  expect(controller.freeUpStorage).not.toHaveBeenCalled();

  await user.click(within(check).getByRole('button', { name: 'Free up' }));

  expect(controller.freeUpStorage).toHaveBeenCalledWith('backups');
  expect(await within(check).findByText('Freed')).toBeInTheDocument();
  expect(check).toHaveTextContent('Deleted 2 backups (80 MB).');
});

it('shows the area’s new size and the free space once a Free up finishes', async () => {
  const user = userEvent.setup();
  const before = storage(true);
  const after: StorageView = {
    ...before,
    free_bytes: 50_080_000_000,
    areas: before.areas.map((item) =>
      item.area_id === 'backups' ? { ...item, size_bytes: 40_000_000 } : item,
    ),
  };
  setup([before, after]);
  const row = (await screen.findByText('Backups')).closest('li')!;
  expect(within(row).getByText('120 MB')).toBeInTheDocument();

  await user.click(
    within(row).getByRole('button', { name: 'Free up backups…' }),
  );
  const check = await within(row).findByRole('group', {
    name: 'Free up backups',
  });
  await user.click(
    await within(check).findByRole('button', { name: 'Free up' }),
  );

  expect(await within(row).findByText('40 MB')).toBeInTheDocument();
  expect(within(row).queryByText('120 MB')).not.toBeInTheDocument();
  expect(
    screen.getByText(/50\.1 GB free on drive C\. Row-Bot/),
  ).toBeInTheDocument();
});

it('opens a folder only where the file manager is on this computer, and links to the pages that manage an area', async () => {
  const user = userEvent.setup();
  const controller = setup([storage(true)]);
  await user.click(
    await screen.findByRole('button', {
      name: 'Open the chats and files folder',
    }),
  );
  expect(controller.openStorageFolder).toHaveBeenCalledWith('chats');
  expect(
    screen.getByRole('link', { name: 'Open Learning settings' }),
  ).toHaveAttribute('href', '/app-v2/settings/learning');
  expect(
    screen.getByRole('link', { name: 'Manage sandboxes' }),
  ).toHaveAttribute('href', '/app-v2/settings/data#sandboxes');
});

it('has no Open folder button on another device', async () => {
  setup([storage(true, false)]);
  await screen.findByText('2.4 GB');
  expect(
    screen.queryByRole('button', { name: /^Open the / }),
  ).not.toBeInTheDocument();
});

it('offers to free up duplicate received files only while there are some, keeping the Received Files copies', async () => {
  const user = userEvent.setup();
  const withDuplicates = (size: number): StorageView => ({
    ...storage(true),
    areas: [
      ...storage(true).areas,
      area('duplicates', 'Duplicate received files', 'free_up', size),
    ],
  });
  setup([withDuplicates(0)]);
  await screen.findByText('2.4 GB');
  expect(
    screen.queryByText('Duplicate received files'),
  ).not.toBeInTheDocument();

  cleanup();
  setup([withDuplicates(80_000_000)]);
  const row = (await screen.findByText('Duplicate received files')).closest(
    'li',
  )!;
  await user.click(
    within(row).getByRole('button', {
      name: 'Free up duplicate received files…',
    }),
  );
  const check = await within(row).findByRole('group', {
    name: 'Free up duplicate received files',
  });
  expect(check).toHaveTextContent(
    'Their copies in your workspace’s Received Files stay.',
  );
  expect(check).not.toHaveTextContent('The newest 3');
});

function copiesPlan(
  held: NonNullable<StorageFreeUp['held']>,
  goes = true,
  outcome: StorageFreeUp['outcome'] = '',
): StorageFreeUp {
  return {
    area_id: 'documents',
    goes: goes
      ? [
          {
            words: '12 processing copies of finished documents',
            size_bytes: 540_000_000,
            kind: 'finished' as const,
          },
        ]
      : [],
    size_bytes: goes ? 540_000_000 : 0,
    sets_aside: true,
    deleted_on: '2027-01-23',
    held,
    held_bytes: held.reduce((sum, item) => sum + item.size_bytes, 0),
    outcome,
  };
}

const HELD = {
  hold_id: '20261224-finished-0123456789abcdef0123456789abcdef',
  words: 'Launch checklist.md · processing copy',
  size_bytes: 45_000_000,
  deleted_on: '2027-01-23',
};

function setupCopies() {
  const view = storage(true);
  view.areas.push(area('documents', 'Document copies', 'free_up', 750_000_000));
  const controller = setup([view]);
  vi.mocked(controller.storage).mockImplementation(async () => view);
  vi.mocked(controller.planStorageFreeUp).mockResolvedValue(copiesPlan([]));
  vi.mocked(controller.freeUpStorage).mockResolvedValue({
    ...copiesPlan([HELD], false),
    goes: [copiesPlan([]).goes[0]],
  });
  Object.assign(controller, {
    putBackStorageHeld: vi.fn(async () => copiesPlan([], true, 'restored')),
    deleteStorageHeld: vi.fn(async () => copiesPlan([], true, 'deleted')),
    deleteStorageRemoved: vi.fn(async () => copiesPlan([], false, 'deleted')),
  });
  return controller;
}

it('sets document processing copies aside for 30 days', async () => {
  const user = userEvent.setup();
  const controller = setupCopies();
  const row = (await screen.findByText('Document copies')).closest('li')!;

  await user.click(
    within(row).getByRole('button', {
      name: 'Free up document copies…',
    }),
  );
  const check = await within(row).findByRole('group', {
    name: 'Free up document copies',
  });
  expect(check).toHaveTextContent(
    'Row-Bot sets these aside for 30 days, then deletes them. Until then you can put each one back.',
  );
  expect(within(check).queryByRole('checkbox')).toBeNull();
  await user.click(
    within(check).getByRole('button', { name: 'Set aside 540 MB' }),
  );

  expect(controller.freeUpStorage).toHaveBeenCalledWith('documents');
  expect(
    await within(check).findByText(`Set aside until ${DELETED_ON}`),
  ).toBeInTheDocument();
  expect(check).toHaveTextContent(
    /Then they’re deleted; until then you can put each one back below\./,
  );
  const held = within(check).getByRole('group', { name: 'Set aside' });
  expect(held).toHaveTextContent(
    'Launch checklist.md · processing copy · 45 MB',
  );
  expect(held).toHaveTextContent(`Will be deleted on ${DELETED_ON}`);
});

it.each([
  ['en-US', 'Jan 23, 2027'],
  ['en-GB', '23 Jan 2027'],
])(
  'says the day set-aside copies go in the person’s own locale (%s)',
  async (locale, words) => {
    // Node on Windows ignores LANG, so the locale is pinned here; the day is the same in every time zone.
    const format = Date.prototype.toLocaleDateString;
    const pinned = vi
      .spyOn(Date.prototype, 'toLocaleDateString')
      .mockImplementation(function (
        this: Date,
        locales?: Intl.LocalesArgument,
        options?: Intl.DateTimeFormatOptions,
      ) {
        return format.call(this, locales ?? locale, options);
      });
    try {
      const user = userEvent.setup();
      setupCopies();
      const row = (await screen.findByText('Document copies')).closest('li')!;
      await user.click(
        within(row).getByRole('button', {
          name: 'Free up document copies…',
        }),
      );
      const check = await within(row).findByRole('group', {
        name: 'Free up document copies',
      });
      await user.click(
        within(check).getByRole('button', { name: 'Set aside 540 MB' }),
      );

      expect(
        await within(check).findByText(`Set aside until ${words}`),
      ).toBeInTheDocument();
      expect(
        within(check).getByRole('group', { name: 'Set aside' }),
      ).toHaveTextContent(`Will be deleted on ${words}`);
    } finally {
      pinned.mockRestore();
    }
  },
);

it('puts a set-aside copy back, and deletes them all only after asking', async () => {
  const user = userEvent.setup();
  const controller = setupCopies();
  vi.mocked(controller.planStorageFreeUp).mockResolvedValue(
    copiesPlan([HELD], false),
  );
  const row = (await screen.findByText('Document copies')).closest('li')!;
  await user.click(
    within(row).getByRole('button', {
      name: 'Free up document copies…',
    }),
  );
  const held = await within(row).findByRole('group', { name: 'Set aside' });
  expect(
    within(row).queryByRole('button', { name: /^Set aside/ }),
  ).not.toBeInTheDocument();

  await user.click(within(held).getByRole('button', { name: 'Delete now' }));
  expect(controller.deleteStorageHeld).not.toHaveBeenCalled();
  expect(held).toHaveTextContent(
    'Delete 45 MB now? It can’t be put back after this.',
  );
  await user.click(within(held).getByRole('button', { name: 'Keep it' }));
  expect(controller.deleteStorageHeld).not.toHaveBeenCalled();

  await user.click(within(held).getByRole('button', { name: 'Put back' }));
  expect(controller.putBackStorageHeld).toHaveBeenCalledWith(
    'documents',
    HELD.hold_id,
  );
  expect(
    within(row).queryByRole('group', { name: 'Set aside' }),
  ).not.toBeInTheDocument();
});

it('asks about two set-aside copies as them', async () => {
  const user = userEvent.setup();
  const controller = setupCopies();
  const other = {
    ...HELD,
    hold_id: '20261224-recovery-fedcba9876543210fedcba9876543210',
    words: 'Old budget.pdf · recovery copy',
  };
  vi.mocked(controller.planStorageFreeUp).mockResolvedValue({
    ...copiesPlan([HELD, other], false),
    held_bytes: 90_000_000,
  });
  const row = (await screen.findByText('Document copies')).closest('li')!;
  await user.click(
    within(row).getByRole('button', {
      name: 'Free up document copies…',
    }),
  );
  const held = await within(row).findByRole('group', { name: 'Set aside' });
  expect(held).toHaveTextContent('Old budget.pdf · recovery copy · 45 MB');
  await user.click(within(held).getByRole('button', { name: 'Delete now' }));
  expect(held).toHaveTextContent(
    'Delete 90 MB now? They can’t be put back after this.',
  );
  await user.click(within(held).getByRole('button', { name: 'Keep them' }));
  expect(controller.deleteStorageHeld).not.toHaveBeenCalled();
});

const LEASE = {
  copy_id: '0123456789abcdef0123456789abcdef',
  words: 'Lease.pdf',
  size_bytes: 4_000_000,
  deleted_on: '2027-01-23',
};
const BUDGET = {
  ...LEASE,
  copy_id: 'fedcba9876543210fedcba9876543210',
  words: 'Old budget.xlsx',
  size_bytes: 6_000_000,
};

async function openRemoved(
  controller: ReturnType<typeof setupCopies>,
  removed: NonNullable<StorageFreeUp['removed']>,
  beforeUpdate = false,
  count = removed.length,
) {
  vi.mocked(controller.planStorageFreeUp).mockResolvedValue({
    ...copiesPlan([], false),
    removed,
    removed_count: count,
    removed_bytes: removed.reduce((sum, item) => sum + item.size_bytes, 0),
    removed_before_update: beforeUpdate,
  });
  const row = (await screen.findByText('Document copies')).closest('li')!;
  await userEvent.click(
    within(row).getByRole('button', { name: 'Free up document copies…' }),
  );
  return within(row).findByRole('group', { name: 'Removed documents' });
}

it.each([false, true])(
  'lists what is kept of removed documents, each with the day it goes (kept before the update: %s)',
  async (beforeUpdate) => {
    const removed = await openRemoved(
      setupCopies(),
      [LEASE, { ...BUDGET, deleted_on: '' }],
      beforeUpdate,
    );
    expect(removed).toHaveTextContent('Removed documents · 10 MB');
    expect(removed).toHaveTextContent(
      'Row-Bot keeps a copy for 30 days, then deletes it.',
    );
    const words = /the 30 days started with the update/;
    if (beforeUpdate) expect(removed).toHaveTextContent(words);
    else expect(removed).not.toHaveTextContent(words);
    const [lease, budget] = within(removed).getAllByRole('listitem');
    expect(lease).toHaveTextContent(
      `Lease.pdf · 4 MBWill be deleted on ${DELETED_ON}`,
    );
    expect(budget).not.toHaveTextContent('deleted on');
    expect(screen.queryByText(/Nothing else to set aside/)).toBeNull();
  },
);

it('deletes one removed document’s copy only after asking in its row', async () => {
  const user = userEvent.setup();
  const controller = setupCopies();
  const removed = await openRemoved(controller, [LEASE, BUDGET]);
  const row = within(removed).getAllByRole('listitem')[0];

  await user.click(
    within(row).getByRole('button', { name: 'Delete the copy now' }),
  );
  expect(row).toHaveTextContent(
    'Delete this copy (4 MB) now? You can’t get it back after this.',
  );
  await user.click(within(row).getByRole('button', { name: 'Keep it' }));
  expect(controller.deleteStorageRemoved).not.toHaveBeenCalled();

  await user.click(
    within(row).getByRole('button', { name: 'Delete the copy now' }),
  );
  await user.click(
    within(row).getByRole('button', { name: 'Delete the copy' }),
  );
  expect(controller.deleteStorageRemoved).toHaveBeenCalledWith(
    'documents',
    LEASE.copy_id,
    false,
  );
  expect(removed).not.toBeInTheDocument();
});

const EARLIER = {
  copy_id: 'vector_store.legacy-backup-20260301T101010',
  words:
    'Earlier search index: has the text of 3 documents that are no longer in search',
  size_bytes: 3_000_000,
  deleted_on: '',
  last_text: true,
};

it('leaves an earlier index with a last text out of Delete all, and says so before deleting it', async () => {
  const user = userEvent.setup();
  const controller = setupCopies();
  const removed = await openRemoved(controller, [EARLIER, LEASE, BUDGET]);
  const row = within(removed).getAllByRole('listitem')[0];
  expect(row).toHaveTextContent('Stays until you delete it.');
  expect(row).not.toHaveTextContent('Will be deleted on');

  await user.click(
    within(removed).getByRole('button', { name: 'Delete all copies now' }),
  );
  expect(removed).toHaveTextContent('Delete all 2 copies (10 MB) now?');
  await user.click(within(removed).getByRole('button', { name: 'Keep them' }));

  vi.mocked(controller.deleteStorageRemoved).mockResolvedValue({
    ...copiesPlan([], false, 'last_text'),
    removed: [EARLIER],
    removed_count: 1,
    removed_bytes: EARLIER.size_bytes,
  });
  await user.click(
    within(row).getByRole('button', { name: 'Delete the copy now' }),
  );
  expect(row).toHaveTextContent(
    'Delete this earlier search index (3 MB) now? It may be the only place that has this text. It can also have text of documents you removed. You can’t get it back after this.',
  );
  await user.click(
    within(row).getByRole('button', { name: 'Delete the copy' }),
  );
  expect(controller.deleteStorageRemoved).toHaveBeenCalledWith(
    'documents',
    EARLIER.copy_id,
    true,
  );
  expect(await screen.findByRole('status')).toHaveTextContent(
    'It stays: Row-Bot found text in it that may be nowhere else.',
  );
  expect(
    within(removed).queryByRole('button', { name: 'Delete all copies now' }),
  ).toBeNull();
});

it('says how many more there are than it lists, and that all of them go', async () => {
  const user = userEvent.setup();
  const removed = await openRemoved(setupCopies(), [LEASE, BUDGET], false, 502);
  expect(removed).toHaveTextContent('And 500 more.');
  await user.click(
    within(removed).getByRole('button', { name: 'Delete all copies now' }),
  );
  expect(removed).toHaveTextContent('Delete all 502 copies');
});

it('deletes all of them after asking once, and says when one is still in use', async () => {
  const user = userEvent.setup();
  const controller = setupCopies();
  const removed = await openRemoved(controller, [LEASE, BUDGET]);
  vi.mocked(controller.deleteStorageRemoved).mockResolvedValue({
    ...copiesPlan([], false, 'in_use'),
    removed: [BUDGET],
    removed_count: 1,
    removed_bytes: BUDGET.size_bytes,
  });

  await user.click(
    within(removed).getByRole('button', { name: 'Delete all copies now' }),
  );
  expect(removed).toHaveTextContent(
    'Delete all 2 copies (10 MB) now? You can’t get them back after this.',
  );
  await user.click(
    within(removed).getByRole('button', { name: 'Delete the copies' }),
  );
  expect(controller.deleteStorageRemoved).toHaveBeenCalledWith(
    'documents',
    null,
    false,
  );
  expect(await screen.findByRole('status')).toHaveTextContent(
    'Not everything could be deleted: something is using it.',
  );
  expect(within(removed).getAllByRole('listitem')).toHaveLength(1);
  expect(
    within(removed).queryByRole('button', { name: 'Delete all copies now' }),
  ).toBeNull();
});

it.each([
  [
    { outcome: 'vault_away' as const },
    'The copy in your wiki vault goes as soon as Row-Bot finds the vault’s folder again.',
  ],
  [
    { edited_in_vault: ['raw/.row-bot-retired/0a1b/Lease-0123456789.pdf'] },
    'You edited a copy in your wiki vault, so it stays there: raw/.row-bot-retired/0a1b/Lease-0123456789.pdf',
  ],
])('says what stays in the wiki vault, and why (%#)', async (after, words) => {
  const user = userEvent.setup();
  const controller = setupCopies();
  const removed = await openRemoved(controller, [LEASE]);
  vi.mocked(controller.deleteStorageRemoved).mockResolvedValue({
    ...copiesPlan([], false, 'deleted'),
    ...after,
  });
  await user.click(
    within(removed).getByRole('button', { name: 'Delete the copy now' }),
  );
  await user.click(
    within(removed).getByRole('button', { name: 'Delete the copy' }),
  );
  expect(await screen.findByRole('status')).toHaveTextContent(words);
});

const DAMAGE = {
  holds: ['workflows'],
  source_name: 'Row-Bot backup 2026-12-28 1709.zip',
  restored_at: '2026-12-28T17:15:00',
  in_the_backup: false,
};

it('says what to do first about data an earlier restore damaged, until it is dismissed', async () => {
  const controller = setup([{ ...storage(true), restored_damage: DAMAGE }]);
  const notice = await screen.findByRole('region', { name: 'Restored data' });
  expect(notice).toHaveTextContent(
    /^Some restored data is damaged\.To repair it, restore that same backup again in Settings › Data\./,
  );
  expect(notice).toHaveTextContent(
    'What you did since that restore isn’t in it, so first copy anything you need.',
  );
  expect(notice).toHaveTextContent(
    /Damaged: your workflows, when an earlier Row-Bot restored Row-Bot backup 2026-12-28 1709\.zip on .*2026\. Chats and workflows made after the backup may be in it as well\./,
  );
  expect(
    within(notice).getByRole('link', { name: 'Open Settings › Data' }),
  ).toHaveAttribute('href', expect.stringMatching(/settings\/data$/));

  await userEvent.click(
    within(notice).getByRole('button', { name: 'Dismiss' }),
  );
  expect(controller.dismissRestoredDamage).toHaveBeenCalledOnce();
  expect(screen.queryByText('Some restored data is damaged.')).toBeNull();
});

it('has one Restored data row for search and Monitor to open, with damage or without', async () => {
  const wanted = settingsRows.find((row) => row.anchor === 'restored-data');
  expect(wanted && settingsRowHref(wanted)).toBe(
    '/settings/storage#restored-data',
  );
  const rows = () =>
    document.querySelectorAll('[data-setting-anchor="restored-data"]');

  setup([{ ...storage(true), restored_damage: DAMAGE }]);
  await screen.findByText('Some restored data is damaged.');
  expect(rows()).toHaveLength(1);
  await userEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
  // Without damage it says what it is for, and claims nothing about the data.
  expect(rows()).toHaveLength(1);
  expect(rows()[0]).toHaveTextContent(
    'After you restore a backup, Row-Bot checks your data. If some of it is damaged, this page says so, with what to do first.',
  );
});

it('never sends the person back to the same backup when its name is unknown or it has the damage', async () => {
  setup([
    { ...storage(true), restored_damage: { ...DAMAGE, source_name: '' } },
  ]);
  expect(
    await screen.findByText(/restore a backup made before that restore/),
  ).toBeVisible();
  cleanup();
  setup([
    { ...storage(true), restored_damage: { ...DAMAGE, in_the_backup: true } },
  ]);
  expect(await screen.findByText(/restore an older backup/)).toBeVisible();
  expect(screen.queryByText(/that same backup/)).toBeNull();
});
