import { act, cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type { StorageAreaView, StorageView } from '../../api/types';
import { RuntimeContext } from '../../runtime';
import { StorageAreas } from './StorageSettings';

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
  expect(within(list).getAllByRole('listitem')).toHaveLength(4);
  expect(
    within(list).getAllByRole('status', { name: 'Working out the size' }),
  ).toHaveLength(4);
  expect(list).not.toHaveTextContent('Models and runtimes');

  await act(async () => {
    vi.advanceTimersByTime(1000);
  });

  expect(await within(list).findByText('2.4 GB')).toBeInTheDocument();
  expect(within(list).queryByRole('status')).not.toBeInTheDocument();
  expect(screen.getByText(/50\.0 GB free on C:/)).toBeInTheDocument();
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
    'Free up 80 MB? Row-Bot deletes 2 backups (80 MB). The newest 3 of each kind stay, and anything from the last 30 days.',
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
  expect(screen.getByText(/50\.1 GB free on C:/)).toBeInTheDocument();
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
