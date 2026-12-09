import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type { DownloadsLocationView } from '../../api/types';
import type { ClientPlatform } from '../../platform';
import { RuntimeContext } from '../../runtime';
import { DownloadsLocation } from './StorageSettings';

function location(
  patch: Partial<DownloadsLocationView> = {},
): DownloadsLocationView {
  return {
    path: '~/Row-Bot',
    drive: 'D:',
    in_data_folder: true,
    shared_from_host: false,
    chosen: false,
    size_bytes: 2_000_000_000,
    free_bytes: 400_000_000_000,
    move: {
      state: 'idle',
      target: '',
      done_bytes: 0,
      total_bytes: 0,
      problem: '',
      leftovers: [],
    },
    move_available: true,
    projects_python: { version: '3.13.9', size_bytes: 67_000_000 },
    ...patch,
  };
}

function setup(view: DownloadsLocationView) {
  const controller = {
    downloadsLocation: vi.fn(async () => view),
    removeProjectsPython: vi.fn(async () =>
      location({ projects_python: null }),
    ),
  } as unknown as ClientController & Record<string, ReturnType<typeof vi.fn>>;
  render(
    <RuntimeContext.Provider
      value={{ controller, platform: {} as ClientPlatform }}
    >
      <DownloadsLocation />
    </RuntimeContext.Provider>,
  );
  return controller;
}

it('shows the Python for projects and removes it only after asking', async () => {
  const controller = setup(location());
  expect(await screen.findByText('Python for your projects')).toBeVisible();
  expect(
    screen.getByText(/Python 3\.13\.9 · 67 MB\. Installed when a command/),
  ).toBeVisible();

  await userEvent.click(
    screen.getByRole('button', { name: 'Remove Python for your projects' }),
  );
  const ask = screen.getByRole('group', {
    name: 'Remove Python for your projects',
  });
  expect(ask).toHaveTextContent(
    'Remove Python 3.13.9 and the packages installed in it? Your projects stay.',
  );
  expect(controller.removeProjectsPython).not.toHaveBeenCalled();

  await userEvent.click(within(ask).getByRole('button', { name: 'Remove' }));
  expect(controller.removeProjectsPython).toHaveBeenCalledOnce();
  expect(await screen.findByText('Models and runtimes')).toBeVisible();
  expect(screen.queryByText('Python for your projects')).toBeNull();
});

it('a sandbox shows its host’s Python but cannot remove it', async () => {
  setup(location({ shared_from_host: true }));
  expect(await screen.findByText('Python for your projects')).toBeVisible();
  expect(
    screen.queryByRole('button', { name: 'Remove Python for your projects' }),
  ).toBeNull();
});
