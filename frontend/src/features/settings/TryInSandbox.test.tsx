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
  signIns = [{ provider_id: 'openai', name: 'OpenAI key' }],
) {
  let list = items;
  let reads = 0;
  const page = (): RowBotSandboxPage =>
    ({
      items: list,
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
      <TryInSandbox
        itemRef="workflow:Morning digest"
        itemName="Morning digest"
        open
        onOpenChange={closed}
      />
    </RuntimeContext.Provider>,
  );
  return { controller, platform, closed };
}

it('reuses a running sandbox: says it opens in a new tab, brings the item in, opens it and stays open to show what it said', async () => {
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
  expect(dialog).toHaveTextContent('It opens in a new browser tab, signed in.');
  await userEvent.click(within(dialog).getByRole('button', { name: 'Try it' }));
  const done = await within(dialog).findByRole('button', { name: 'Done' });
  // Focus moves to its next step, never resting on the dialog itself.
  await vi.waitFor(() => expect(done).toHaveFocus());
  // R3: it stays open, so what Bring in said can be read.
  expect(closed).not.toHaveBeenCalled();
  expect(dialog).toHaveTextContent('Brought in the workflow Morning digest.');
  expect(dialog).toHaveTextContent('Opened in a new browser tab.');
  expect(dialog).not.toHaveTextContent('It opens in a new browser tab');
  expect(
    within(dialog).getByRole('combobox', { name: 'Sandbox' }),
  ).toBeDisabled();
  await userEvent.click(
    within(dialog).getByRole('button', { name: 'Open it again' }),
  );
  expect(platform.openExternal).toHaveBeenCalledTimes(2);
  await userEvent.click(done);
  expect(closed).toHaveBeenCalledWith(false);
  expect(controller.createRowBotSandbox).not.toHaveBeenCalled();
  expect(controller.actOnRowBotSandbox).not.toHaveBeenCalled();
  expect(controller.bringIntoRowBotSandbox).toHaveBeenCalledWith(
    'box-run00001',
    ['workflow:Morning digest'],
  );
  expect(platform.openExternal).toHaveBeenCalledWith('http://127.0.0.1:8300/x');
});

it('with none to reuse, makes one lending only what the person switches on, starts it, then brings the item in', async () => {
  const { controller, platform } = setup([]);
  const dialog = await screen.findByRole('dialog', {
    name: 'Try Morning digest in a sandbox',
  });
  expect(within(dialog).getByRole('combobox', { name: 'Sandbox' })).toHaveValue(
    'new',
  );
  expect(
    within(dialog).queryByRole('combobox', { name: 'Starts with' }),
  ).toBeNull();
  expect(
    within(dialog).getByRole('group', { name: 'Sign-ins it may use' }),
  ).toHaveTextContent('Models on this computer work without a sign-in.');
  expect(
    within(dialog).getByRole('switch', { name: 'Lend OpenAI key' }),
  ).not.toBeChecked();
  await userEvent.click(within(dialog).getByRole('button', { name: 'Try it' }));
  await vi.waitFor(() => expect(platform.openExternal).toHaveBeenCalled(), {
    timeout: 5000,
  });
  expect(controller.createRowBotSandbox).toHaveBeenCalledWith({
    name: 'Try Morning digest',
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

it('when the browser tab will not open it without a fresh click, it says it is ready and opens on Open it, still open after', async () => {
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
  await vi.waitFor(() => expect(open).toHaveFocus());
  expect(within(dialog).getByRole('status')).toHaveTextContent(
    'Brought in the workflow Morning digest.',
  );
  expect(closed).not.toHaveBeenCalled();
  expect(dialog).not.toHaveTextContent('Opened in a new browser tab.');
  await userEvent.click(open);
  await within(dialog).findByText('Opened in a new browser tab.');
  await vi.waitFor(() =>
    expect(within(dialog).getByRole('button', { name: 'Done' })).toHaveFocus(),
  );
  expect(platform.openExternal).toHaveBeenCalledTimes(2);
  expect(closed).not.toHaveBeenCalled();
  await userEvent.click(within(dialog).getByRole('button', { name: 'Done' }));
  expect(closed).toHaveBeenCalledWith(false);
});

it('starts focused on the Sandbox choice, and a new sandbox with no sign-ins to lend says it needs a model', async () => {
  setup([sandbox('box-run00001', 'Recording', 'running')], 1, ['ok'], []);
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
