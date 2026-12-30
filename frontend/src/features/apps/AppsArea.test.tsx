import { cleanup, render, screen } from '@testing-library/react';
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

it.each([
  ['builtin:channel:whatsapp', 'WhatsApp'],
  ['builtin:account:microsoft', 'Outlook'],
  ['mcp:notes', 'Advanced settings'],
])('on a phone, the own settings of %s go by "%s"', async (id, title) => {
  const header = document.body.appendChild(document.createElement('header'));
  const controller = {
    integrationApps: vi.fn(async () => ({
      schema_version: 1,
      items: [app('whatsapp', 'WhatsApp'), app('outlook', 'Outlook')],
    })),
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
