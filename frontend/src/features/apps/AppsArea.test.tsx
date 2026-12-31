import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type { ClientPlatform } from '../../platform/types';
import { RuntimeContext } from '../../runtime';
import { WorkspaceActionsContext } from '../shell/workspace-actions';
import AppsArea from './AppsArea';

beforeEach(() => {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: query === '(max-width: 767px)',
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    addListener: vi.fn(),
    removeListener: vi.fn(),
  }));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const app = (id: string, name: string) => ({ id, name });
// The page keeps the app list it read, so every test here reads the same one.
const integrationApps = vi.fn(async () => ({
  schema_version: 1,
  items: [app('whatsapp', 'WhatsApp'), app('outlook', 'Outlook')],
}));

it('the skills waiting for review come with the switch above them, never before it', async () => {
  const skillProposals = vi.fn(async () => ({
    schema_version: 1,
    items: [
      {
        id: 'draft',
        type: 'create_skill',
        status: 'pending',
        title: 'Download a statement',
        preview: {
          origin: 'skill_offer',
          source: { conversation_id: 'c', message_id: 'm', title: 'Bank' },
        },
      },
    ],
  }));
  const controller = {
    skillProposals,
    integrationApps,
    integrationItems: vi.fn(async () => ({
      schema_version: 1,
      items: [],
      sources: [],
      total: 0,
      next_cursor: null,
    })),
  } as unknown as ClientController;
  const page = (settingPending: boolean, setting?: string) => (
    <RuntimeContext.Provider
      value={{ controller, platform: {} as ClientPlatform }}
    >
      <WorkspaceActionsContext.Provider value={{ resetLayout: vi.fn() }}>
        <MemoryRouter initialEntries={['/settings/skills']}>
          <AppsArea
            kind="skill"
            item=""
            editor={() => null}
            setting={setting && <p>{setting}</p>}
            settingPending={settingPending}
          />
        </MemoryRouter>
      </WorkspaceActionsContext.Provider>
    </RuntimeContext.Provider>
  );
  const review = () =>
    screen.queryByRole('button', { name: 'Review Download a statement' });

  const view = render(page(true));
  await waitFor(() => expect(skillProposals).toHaveBeenCalled());
  await act(async () => undefined);
  expect(review()).toBeNull();

  view.rerender(page(false, 'The switch'));
  expect(review()).toBeVisible();
  expect(
    screen.getByText('The switch').compareDocumentPosition(review()!) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();

  // The settings read again after a failure: what is shown stays.
  view.rerender(page(true));
  expect(review()).toBeVisible();
  view.unmount();

  // Settings that can't be read bring no switch: the reviews show without it.
  const failed = render(page(true));
  await waitFor(() => expect(skillProposals).toHaveBeenCalledTimes(2));
  await act(async () => undefined);
  expect(review()).toBeNull();
  failed.rerender(page(false));
  expect(review()).toBeVisible();
});

it.each([
  ['builtin:channel:whatsapp', 'WhatsApp'],
  ['builtin:account:microsoft', 'Outlook'],
  ['mcp:notes', 'Advanced settings'],
])('on a phone, the own settings of %s go by "%s"', async (id, title) => {
  const header = document.body.appendChild(document.createElement('header'));
  const controller = {
    integrationApps,
  } as unknown as ClientController;
  render(
    <RuntimeContext.Provider
      value={{ controller, platform: {} as ClientPlatform }}
    >
      <WorkspaceActionsContext.Provider
        value={{ resetLayout: vi.fn(), phoneTitleSlot: header }}
      >
        <MemoryRouter
          initialEntries={[
            `/settings/apps/item?id=${encodeURIComponent(id)}&edit=1`,
          ]}
        >
          <AppsArea kind="app" item="item" editor={() => <p>Its settings</p>} />
        </MemoryRouter>
      </WorkspaceActionsContext.Provider>
    </RuntimeContext.Provider>,
  );
  expect(
    await screen.findByRole('heading', { level: 1, name: title }),
  ).toBeVisible();
  expect(screen.getByRole('region', { name: title })).toHaveTextContent(
    'Its settings',
  );
  header.remove();
});
