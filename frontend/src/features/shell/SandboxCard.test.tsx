import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type { RowBotSandboxPage, RowBotSandboxView } from '../../api/types';
import type { ClientPlatform } from '../../platform';
import { RuntimeContext } from '../../runtime';
import { SandboxCard, SandboxReplyCard } from './SandboxCard';
import { cardOf, tracedCards } from './TranscriptCards';

function box(patch: Partial<RowBotSandboxView> = {}): RowBotSandboxView {
  return {
    sandbox_id: 'box-0a0b0c0d',
    name: 'Café demo',
    pack: 'shop',
    pack_name: 'A small shop, with its own web app',
    status: 'running',
    url: 'http://127.0.0.1:51234/app-v2/',
    problem: '',
    sign_ins: ['OpenRouter'],
    ...patch,
  };
}

function page(items: RowBotSandboxView[]): RowBotSandboxPage {
  return { items, sign_ins: [], available: true };
}

function setup(...pages: RowBotSandboxPage[]) {
  const reads = [...pages];
  const controller = {
    rowBotSandboxes: vi.fn(async () =>
      reads.length > 1 ? reads.shift() : reads[0],
    ),
    actOnRowBotSandbox: vi.fn(async () => box({ status: 'stopped' })),
    rowBotSandboxLink: vi.fn(async () => ({
      url: 'http://127.0.0.1:51234/app-v2/#sign-in=once',
    })),
    deleteRowBotSandbox: vi.fn(async () => page([])),
  } as unknown as ClientController & Record<string, ReturnType<typeof vi.fn>>;
  const platform = {
    openExternal: vi.fn(async () => null),
  } as unknown as ClientPlatform & Record<string, ReturnType<typeof vi.fn>>;
  render(
    <RuntimeContext.Provider value={{ controller, platform }}>
      <SandboxCard sandboxId="box-0a0b0c0d" />
    </RuntimeContext.Provider>,
  );
  return { controller, platform };
}

it('shows the sandbox a step made as its Settings row, with icon actions that open, stop and delete it', async () => {
  const { controller, platform } = setup(
    page([box()]),
    page([box()]),
    page([box({ status: 'stopped', url: '' })]),
    page([]),
  );
  const card = await screen.findByRole('group', {
    name: 'Sandbox Café demo',
  });
  expect(card).toHaveTextContent('Café demo');
  expect(card).toHaveTextContent('A small shop, with its own web app');
  expect(card).toHaveTextContent('Uses your sign-in: OpenRouter');
  expect(card).toHaveTextContent('Running');

  await userEvent.click(
    within(card).getByRole('button', { name: 'Open Café demo' }),
  );
  expect(platform.openExternal).toHaveBeenCalledWith(
    'http://127.0.0.1:51234/app-v2/#sign-in=once',
  );
  await userEvent.click(
    within(card).getByRole('button', { name: 'Stop Café demo' }),
  );
  expect(controller.actOnRowBotSandbox).toHaveBeenCalledWith(
    'box-0a0b0c0d',
    'stop',
  );
  expect(await within(card).findByText('Stopped')).toBeInTheDocument();
  expect(
    within(card).getByRole('button', { name: 'Start Café demo' }),
  ).toBeInTheDocument();

  await userEvent.click(
    within(card).getByRole('button', { name: 'Delete Café demo' }),
  );
  expect(controller.deleteRowBotSandbox).not.toHaveBeenCalled();
  expect(
    within(card).getByRole('group', { name: 'Confirm' }),
  ).toHaveTextContent('Delete this sandbox and everything in it?');
  await userEvent.click(within(card).getByRole('button', { name: 'Delete' }));
  expect(controller.deleteRowBotSandbox).toHaveBeenCalledWith('box-0a0b0c0d');
  expect(
    await screen.findByRole('group', { name: 'Sandbox deleted' }),
  ).toHaveTextContent('This sandbox was deleted.');
});

it('says when a running sandbox has no model yet', async () => {
  setup(page([box({ needs_model: true })]));
  const card = await screen.findByRole('group', {
    name: 'Sandbox Café demo',
  });
  expect(card).toHaveTextContent(
    'No model yet: open it and sign in to a provider there',
  );
});

it('stops saying a sandbox has no model once one was chosen in its own window', async () => {
  const { controller } = setup(
    page([box({ needs_model: true })]),
    page([box({ needs_model: false })]),
  );
  expect(await screen.findByText(/No model yet/)).toBeVisible();
  // Back from the sandbox's window.
  await act(async () => {
    fireEvent.focus(window);
  });
  expect(screen.queryByText(/No model yet/)).toBeNull();
  // With a model there is nothing left to look for.
  await act(async () => {
    fireEvent.focus(window);
  });
  expect(controller.rowBotSandboxes).toHaveBeenCalledTimes(2);
});

it('makes one card per sandbox from a sandbox step', () => {
  const card = cardOf({ kind: 'row_bot_sandbox', sandbox_id: 'box-0a0b0c0d' });
  expect(card).toEqual({ kind: 'row_bot_sandbox', sandboxId: 'box-0a0b0c0d' });
  const item = (call: string) => ({
    call_id: call,
    result_message_id: '',
    status: 'succeeded',
    specialization: { kind: 'row_bot_sandbox', sandbox_id: 'box-0a0b0c0d' },
  });
  const groups = [{ items: [item('a'), item('b')] }] as unknown as Parameters<
    typeof tracedCards
  >[0];
  expect(tracedCards(groups)).toEqual([card]);
});

it('names a sandbox called Sandbox once: the Sandbox replied, never the Sandbox sandbox', () => {
  render(<SandboxReplyCard name="Sandbox" reply="Done." />);
  const reply = screen.getByRole('figure', { name: 'Sandbox replied' });
  expect(reply.querySelector('strong')).toHaveTextContent(/^Sandbox$/);
});

it('reads a sandbox reply as Markdown: bold, and a quoted email as a quote, never raw marks', () => {
  render(
    <SandboxReplyCard
      name="Café demo"
      reply="**Reply to Maya** - subject: Re: Where is my order? / > Hi Maya, / > It ships on Friday."
    />,
  );
  const reply = screen.getByRole('figure', {
    name: 'Café demo sandbox replied',
  });
  expect(within(reply).getByText('Reply to Maya').tagName).toBe('STRONG');
  expect(reply.querySelector('blockquote blockquote')).toHaveTextContent(
    'Hi Maya,It ships on Friday.',
  );
  expect(reply).not.toHaveTextContent('**');
  expect(reply).not.toHaveTextContent('>');
});
