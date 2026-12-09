import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type { RowBotSandboxPage, RowBotSandboxView } from '../../api/types';
import type { ClientPlatform } from '../../platform';
import { RuntimeContext } from '../../runtime';
import { TryInSandbox } from './TryInSandbox';

function sandbox(
  sandbox_id: string,
  name: string,
  status: RowBotSandboxView['status'],
): RowBotSandboxView {
  return { sandbox_id, name, status } as RowBotSandboxView;
}

function setup(
  items: RowBotSandboxView[],
  afterStart = 1,
  opens: Array<'ok' | 'unavailable'> = ['ok'],
  item: { itemRef?: string; itemName?: string } = {
    itemRef: 'workflow:Morning digest',
    itemName: 'Morning digest',
  },
  signIns = [{ provider_id: 'openai', name: 'OpenAI key' }],
) {
  let list = items;
  let reads = 0;
  const page = (): RowBotSandboxPage =>
    ({
      items: list,
      packs: [
        { pack: 'empty', name: 'Empty', about: 'Nothing yet.', try_on: '' },
        {
          pack: 'shop',
          name: 'Café shop',
          about: 'A made-up café.',
          try_on: 'a small shop',
        },
        {
          pack: 'charity',
          name: 'Charity documents',
          about: 'A made-up charity.',
          try_on: "a charity's documents",
        },
      ],
      sign_ins: signIns,
      available: true,
    }) as unknown as RowBotSandboxPage;
  const controller = {
    rowBotSandboxes: vi.fn(async () => {
      reads += 1;
      // Started: running after a read or two.
      if (reads > afterStart + 1)
        list = list.map((item) =>
          item.status === 'starting' ? { ...item, status: 'running' } : item,
        );
      return page();
    }),
    createRowBotSandbox: vi.fn(async (body: { name: string }) => {
      const made = sandbox('box-new00001', body.name, 'stopped');
      list = [made, ...list];
      return made;
    }),
    actOnRowBotSandbox: vi.fn(async (id: string) => {
      list = list.map((item) =>
        item.sandbox_id === id ? { ...item, status: 'starting' } : item,
      );
      return list.find((item) => item.sandbox_id === id);
    }),
    bringIntoRowBotSandbox: vi.fn(async () => ({
      lines: ['Brought in the workflow Morning digest.'],
    })),
    rowBotSandboxLink: vi.fn(async () => ({ url: 'http://127.0.0.1:8300/x' })),
  } as unknown as ClientController & Record<string, ReturnType<typeof vi.fn>>;
  const platform = {
    openExternal: vi.fn(async () =>
      opens.shift() === 'unavailable'
        ? { status: 'unavailable', reason: 'user_gesture_required' }
        : { status: 'ok', value: null },
    ),
  };
  const closed = vi.fn();
  render(
    <RuntimeContext.Provider
      value={{ controller, platform: platform as unknown as ClientPlatform }}
    >
      <TryInSandbox {...item} open onOpenChange={closed} />
    </RuntimeContext.Provider>,
  );
  return { controller, platform, closed };
}

it('reuses a running sandbox: brings the item in and opens it', async () => {
  const { controller, platform, closed } = setup([
    sandbox('box-old00001', 'Café demo', 'stopped'),
    sandbox('box-run00001', 'Recording', 'running'),
  ]);
  const dialog = await screen.findByRole('dialog', {
    name: 'Try Morning digest in a sandbox',
  });
  expect(within(dialog).getByRole('combobox', { name: 'Sandbox' })).toHaveValue(
    'box-run00001',
  );
  await userEvent.click(within(dialog).getByRole('button', { name: 'Try it' }));
  await vi.waitFor(() => expect(closed).toHaveBeenCalledWith(false));
  expect(controller.createRowBotSandbox).not.toHaveBeenCalled();
  expect(controller.actOnRowBotSandbox).not.toHaveBeenCalled();
  expect(controller.bringIntoRowBotSandbox).toHaveBeenCalledWith(
    'box-run00001',
    ['workflow:Morning digest'],
  );
  expect(platform.openExternal).toHaveBeenCalledWith('http://127.0.0.1:8300/x');
});

it('with none to reuse, makes one with the sign-ins left on, starts it, then brings the item in', async () => {
  const { controller, platform } = setup([]);
  const dialog = await screen.findByRole('dialog', {
    name: 'Try Morning digest in a sandbox',
  });
  expect(within(dialog).getByRole('combobox', { name: 'Sandbox' })).toHaveValue(
    'new',
  );
  await userEvent.click(
    within(dialog).getByRole('switch', { name: 'Lend OpenAI key' }),
  );
  await userEvent.click(within(dialog).getByRole('button', { name: 'Try it' }));
  await vi.waitFor(() => expect(platform.openExternal).toHaveBeenCalled(), {
    timeout: 5000,
  });
  expect(controller.createRowBotSandbox).toHaveBeenCalledWith({
    name: 'Try Morning digest',
    pack: 'shop',
    sign_ins: [],
  });
  expect(controller.actOnRowBotSandbox).toHaveBeenCalledWith(
    'box-new00001',
    'start',
  );
  expect(controller.bringIntoRowBotSandbox).toHaveBeenCalledWith(
    'box-new00001',
    ['workflow:Morning digest'],
  );
});

it('when the browser tab will not open it without a fresh click, it says it is ready and opens on Open it', async () => {
  const { platform, closed } = setup(
    [sandbox('box-run00001', 'Recording', 'running')],
    1,
    ['unavailable', 'ok'],
  );
  const dialog = await screen.findByRole('dialog', {
    name: 'Try Morning digest in a sandbox',
  });
  await userEvent.click(within(dialog).getByRole('button', { name: 'Try it' }));
  const open = await within(dialog).findByRole('button', { name: 'Open it' });
  expect(within(dialog).getByRole('status')).toHaveTextContent(
    'Brought in the workflow Morning digest.',
  );
  expect(closed).not.toHaveBeenCalled();
  await userEvent.click(open);
  await vi.waitFor(() => expect(closed).toHaveBeenCalledWith(false));
  expect(platform.openExternal).toHaveBeenCalledTimes(2);
});

it('without an item it offers the made-up packs, makes one from the pack chosen and opens it (X7)', async () => {
  const { controller, platform } = setup([], 1, ['ok'], {});
  const dialog = await screen.findByRole('dialog', {
    name: 'Try Row-Bot on sample data',
  });
  const packs = within(dialog).getAllByRole('radio');
  await vi.waitFor(() => expect(packs[0]).toHaveFocus());
  expect(packs.map((radio) => radio.closest('label')?.textContent)).toEqual([
    'Try Row-Bot on a small shopA made-up café.',
    "Try Row-Bot on a charity's documentsA made-up charity.",
  ]);
  expect(
    within(dialog).queryByRole('combobox', { name: 'Sandbox' }),
  ).toBeNull();
  await userEvent.click(
    within(dialog).getByRole('radio', { name: /a charity's documents/ }),
  );
  await userEvent.click(within(dialog).getByRole('button', { name: 'Try it' }));
  await vi.waitFor(() => expect(platform.openExternal).toHaveBeenCalled(), {
    timeout: 5000,
  });
  expect(controller.createRowBotSandbox).toHaveBeenCalledWith({
    name: 'Charity documents',
    pack: 'charity',
    sign_ins: ['openai'],
  });
  expect(controller.bringIntoRowBotSandbox).not.toHaveBeenCalled();
});

it('sample data opens the sandbox already made from that pack instead of making another (X7)', async () => {
  const shop = {
    ...sandbox('box-shop0001', 'Small shop', 'running'),
    pack: 'shop',
  } as RowBotSandboxView;
  const { controller, platform } = setup([shop], 1, ['ok'], {});
  const dialog = await screen.findByRole('dialog', {
    name: 'Try Row-Bot on sample data',
  });
  expect(dialog).toHaveTextContent('Opens your sandbox “Small shop”');
  expect(within(dialog).queryByRole('switch')).toBeNull();
  await userEvent.click(within(dialog).getByRole('button', { name: 'Try it' }));
  await vi.waitFor(() => expect(platform.openExternal).toHaveBeenCalled());
  expect(controller.createRowBotSandbox).not.toHaveBeenCalled();
  expect(controller.rowBotSandboxLink).toHaveBeenCalledWith('box-shop0001');
});

it('starts focused on the Sandbox choice, and a new sandbox with no sign-ins to lend says it needs a model', async () => {
  setup(
    [sandbox('box-run00001', 'Recording', 'running')],
    1,
    ['ok'],
    undefined,
    [],
  );
  const dialog = await screen.findByRole('dialog', {
    name: 'Try Morning digest in a sandbox',
  });
  const choice = within(dialog).getByRole('combobox', { name: 'Sandbox' });
  await vi.waitFor(() => expect(choice).toHaveFocus());
  expect(dialog).not.toHaveTextContent('It needs a model');
  await userEvent.selectOptions(choice, 'new');
  expect(dialog).toHaveTextContent(
    'It needs a model: sign in inside it once it opens.',
  );
  expect(within(dialog).queryByRole('switch')).toBeNull();
});
