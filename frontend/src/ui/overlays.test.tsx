import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  ACTION_NOTICE_MS,
  ModalTask,
  NOTICE_MS,
  OverlayProvider,
  TONED_NOTICE_MS,
  useOverlay,
} from './overlays';
import { Button, Input, Skeleton } from './primitives';
import { useDialogFooter } from './dialog-footer';
import { noticesWait } from './notice-clearance';

function Form({ confirmed }: { confirmed: () => void }) {
  const [draft, setDraft] = useState('Saved example');
  const { open, notify } = useOverlay();
  return (
    <>
      <Input
        aria-label="Draft"
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
      />
      <Button onClick={() => notify('Example notification')}>Notify</Button>
      <Button
        onClick={() =>
          open({
            kind: 'alert',
            title: 'Reset example?',
            description: 'Confirm a local fixture reset.',
            onConfirm: confirmed,
          })
        }
      >
        Reset example
      </Button>
    </>
  );
}
function Fixture({ confirmed }: { confirmed: () => void }) {
  const { open } = useOverlay();
  return (
    <Button
      onClick={() =>
        open({
          title: 'Edit example',
          description: 'An editable local fixture.',
          content: <Form confirmed={confirmed} />,
        })
      }
    >
      Edit
    </Button>
  );
}
it('keeps the originating form mounted while confirmation cancels or confirms', async () => {
  const user = userEvent.setup();
  const confirmed = vi.fn();
  render(
    <OverlayProvider>
      <Fixture confirmed={confirmed} />
    </OverlayProvider>,
  );
  await user.click(screen.getByRole('button', { name: 'Edit' }));
  const input = screen.getByRole('textbox', { name: 'Draft' });
  await user.clear(input);
  await user.type(input, 'Unsaved idea');
  const reset = screen.getByRole('button', {
    name: 'Reset example',
  });
  await user.click(reset);
  expect(screen.getByRole('alertdialog')).toHaveAttribute('aria-modal', 'true');
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus();
  await user.keyboard('{Escape}');
  expect(confirmed).not.toHaveBeenCalled();
  expect(screen.getByRole('textbox')).toBe(input);
  expect(input).toHaveValue('Unsaved idea');
  expect(reset).toHaveFocus();
  await user.click(reset);
  await user.click(screen.getByRole('button', { name: 'Confirm' }));
  expect(confirmed).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('textbox')).toBe(input);
  await user.click(screen.getByRole('button', { name: 'Close' }));
  expect(screen.getByRole('button', { name: 'Edit' })).toHaveFocus();
});

/** The platform's Back, and the history traversal it starts, landed. */
async function pressBack() {
  await act(async () => {
    // Wait for the traversal itself: a fixed delay missed it under load.
    const landed = new Promise((resolve) =>
      window.addEventListener('popstate', resolve, { once: true }),
    );
    window.history.back();
    await landed;
  });
}

it('uses same-URL Back layers without changing the conversation task', async () => {
  const user = userEvent.setup();
  const entry = () => window.history.state?.__row_bot_overlay?.id;
  render(
    <OverlayProvider>
      <Fixture confirmed={vi.fn()} />
      <p data-testid="conversation-identity">conversation-a</p>
    </OverlayProvider>,
  );
  await user.click(screen.getByRole('button', { name: 'Edit' }));
  const task = entry();
  expect(task).toBeTruthy();
  await user.click(screen.getByRole('button', { name: 'Reset example' }));
  expect(entry()).not.toBe(task);
  const url = window.location.href;
  await pressBack();
  expect(entry()).toBe(task);
  expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
  expect(screen.getByRole('dialog')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Reset example' })).toHaveFocus();
  await pressBack();
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(screen.getByTestId('conversation-identity')).toHaveTextContent(
    'conversation-a',
  );
  expect(window.location.href).toBe(url);
});

it('does not unwind a newer route when navigation closes an overlay', async () => {
  const originalUrl = window.location.href;
  const back = vi
    .spyOn(window.history, 'back')
    .mockImplementation(() => undefined);
  const user = userEvent.setup();
  try {
    render(
      <OverlayProvider>
        <Fixture confirmed={vi.fn()} />
      </OverlayProvider>,
    );
    await user.click(screen.getByRole('button', { name: 'Edit' }));
    window.history.pushState(
      { route: 'conversation-b' },
      '',
      '/app-v2/conversations/conversation-b',
    );
    await user.click(screen.getByRole('button', { name: 'Close' }));
    expect(back).not.toHaveBeenCalled();
    expect(window.location.pathname).toBe(
      '/app-v2/conversations/conversation-b',
    );
  } finally {
    window.history.replaceState(null, '', originalUrl);
    back.mockRestore();
  }
});

function DeclarativeDialog() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button onClick={() => setOpen(true)}>Manage provider</Button>
      <ModalTask
        open={open}
        title="Manage provider"
        description="Edit one provider without leaving the conversation."
        onOpenChange={setOpen}
      >
        <Input aria-label="Provider name" data-initial-focus />
        <Button onClick={() => setOpen(false)}>Cancel</Button>
      </ModalTask>
    </>
  );
}

it('gives declarative settings tasks the shared focus, Escape and Back contract', async () => {
  const go = vi.spyOn(window.history, 'go');
  const user = userEvent.setup();
  render(<DeclarativeDialog />);
  const opener = screen.getByRole('button', { name: 'Manage provider' });
  await user.click(opener);
  expect(screen.getByTestId('shared-dialog-task')).toHaveAttribute(
    'data-overlay-kind',
    'dialog',
  );
  expect(screen.getByRole('textbox', { name: 'Provider name' })).toHaveFocus();
  await user.keyboard('{Escape}');
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(opener).toHaveFocus();
  // Escape gave its history entry back: one step, once.
  await waitFor(() => expect(go).toHaveBeenCalledWith(-1));
  expect(go).toHaveBeenCalledTimes(1);
  await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
  await user.click(opener);
  await pressBack();
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  await waitFor(() => expect(opener).toHaveFocus());
  expect(go).toHaveBeenCalledTimes(1);
  await user.click(opener);
  await user.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  await waitFor(() => expect(opener).toHaveFocus());
  go.mockRestore();
});

it('shows a stable loading announcement before delaying skeleton visuals', () => {
  vi.useFakeTimers();
  try {
    const { container, unmount } = render(<Skeleton label="Loading fixture" />);
    expect(screen.getByRole('status')).toHaveTextContent('Loading fixture');
    expect(container.querySelector('.skeleton')).toBeNull();
    // Unmounting cancels the owned delay; it cannot update a discarded surface.
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  } finally {
    vi.useRealTimers();
  }
});

it('does not confirm when Enter originates in unrelated text', async () => {
  const confirmed = vi.fn();
  const user = userEvent.setup();
  render(
    <OverlayProvider>
      <Fixture confirmed={confirmed} />
    </OverlayProvider>,
  );
  await user.click(screen.getByRole('button', { name: 'Edit' }));
  fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter' });
  expect(confirmed).not.toHaveBeenCalled();
});

it('queues notifications during a modal so Escape dismisses the active task', async () => {
  const user = userEvent.setup();
  const { container } = render(
    <OverlayProvider>
      <Fixture confirmed={vi.fn()} />
    </OverlayProvider>,
  );
  const footer = container.querySelector('.notification-layer')!;
  const viewport = container.querySelector('.toast-viewport')!;
  expect(footer).not.toBeVisible();
  const opener = screen.getByRole('button', { name: 'Edit' });
  await user.click(opener);
  const draft = screen.getByRole('textbox', { name: 'Draft' });
  await user.clear(draft);
  await user.type(draft, 'Keep the modal draft');
  await user.click(screen.getByRole('button', { name: 'Notify' }));
  expect(footer).not.toBeVisible();
  expect(screen.queryByText('Example notification')).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Reset example' }));
  await user.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(screen.getByRole('textbox', { name: 'Draft' })).toBe(draft);
  expect(draft).toHaveValue('Keep the modal draft');
  expect(footer).not.toBeVisible();
  await user.keyboard('{Escape}');
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(opener).toHaveFocus();
  expect(await screen.findByText('Example notification')).toBeVisible();
  expect(footer).toBeVisible();
  expect(container.querySelector('.toast-viewport')).toBe(viewport);
});

it('on a phone, a notice waits while a card to answer is on the screen, and comes once it goes', async () => {
  let seen!: (on: boolean) => void;
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      constructor(told: IntersectionObserverCallback) {
        seen = (isIntersecting) =>
          told(
            [{ isIntersecting } as IntersectionObserverEntry],
            this as unknown as IntersectionObserver,
          );
      }
      observe() {}
      disconnect() {}
    },
  );
  let phone = true;
  vi.stubGlobal('matchMedia', () => ({
    matches: phone,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  try {
    const page = (waiting: boolean) => (
      <OverlayProvider>
        <Form confirmed={vi.fn()} />
        <p ref={waiting ? noticesWait : undefined}>Send the notes?</p>
      </OverlayProvider>
    );
    const view = render(page(true));
    act(() => seen(true));
    fireEvent.click(screen.getByRole('button', { name: 'Notify' }));
    expect(screen.queryByText('Example notification')).not.toBeInTheDocument();
    // Scrolled away, it covers nothing; back again, it waits again.
    act(() => seen(false));
    expect(screen.getByText('Example notification')).toBeVisible();
    act(() => seen(true));
    expect(screen.queryByText('Example notification')).not.toBeInTheDocument();
    view.rerender(page(false));
    expect(screen.getByText('Example notification')).toBeVisible();
    view.unmount();
    // A computer has room beside the card.
    phone = false;
    render(page(true));
    act(() => seen(true));
    fireEvent.click(screen.getByRole('button', { name: 'Notify' }));
    expect(screen.getByText('Example notification')).toBeVisible();
    // At the top, off the card's buttons, and back at the foot once it is answered (U142).
    const layer = document.querySelector('.notification-layer');
    expect(layer).toHaveAttribute('data-top');
    act(() => seen(false));
    expect(layer).not.toHaveAttribute('data-top');
  } finally {
    vi.unstubAllGlobals();
  }
});

function NotificationFixture({ mounted }: { mounted: () => void }) {
  const [draft, setDraft] = useState('');
  const { notify } = useOverlay();
  useEffect(() => {
    mounted();
  }, [mounted]);
  return (
    <>
      <Input
        aria-label="Conversation draft"
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
      />
      <Button onClick={() => notify('Message queued')}>Queue message</Button>
      <Button
        onClick={() =>
          ['One', 'Two', 'Two', 'Three', 'Four'].forEach((text) => notify(text))
        }
      >
        Several notices
      </Button>
    </>
  );
}

it('keeps the child draft and node identity as the floating notification layer opens and empties', async () => {
  const user = userEvent.setup();
  const mounted = vi.fn();
  const { container } = render(
    <OverlayProvider>
      <NotificationFixture mounted={mounted} />
    </OverlayProvider>,
  );
  const input = screen.getByRole('textbox', { name: 'Conversation draft' });
  const content = container.querySelector('.overlay-content')!;
  const footer = container.querySelector('.notification-layer')!;
  const viewport = container.querySelector('.toast-viewport')!;
  // The layer floats over the page: it is not part of the content's flow.
  expect(content.contains(footer)).toBe(false);
  expect(content.contains(input)).toBe(true);
  expect(footer).not.toBeVisible();
  await user.type(input, 'Keep this unsent draft');
  await user.click(screen.getByRole('button', { name: 'Queue message' }));
  expect(footer).toBeVisible();
  expect(screen.getByRole('textbox', { name: 'Conversation draft' })).toBe(
    input,
  );
  expect(input).toHaveValue('Keep this unsent draft');
  expect(screen.getByRole('button', { name: 'Queue message' })).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss notification' }));
  expect(footer).not.toBeVisible();
  expect(container.querySelector('.toast-viewport')).toBe(viewport);
  expect(screen.getByRole('textbox', { name: 'Conversation draft' })).toBe(
    input,
  );
  expect(input).toHaveValue('Keep this unsent draft');
  expect(mounted).toHaveBeenCalledTimes(1);
});

it('lets notices go away by themselves: 5 s, warnings 8 s, with Undo 12 s', async () => {
  vi.useFakeTimers();
  function Notices() {
    const { notify } = useOverlay();
    return (
      <Button
        onClick={() => {
          notify('Saved');
          notify("The plugin 'rss-reader' didn't load", 'warning');
          notify('Removed the folder', undefined, {
            label: 'Undo',
            onAction: () => {},
          });
        }}
      >
        Notify all
      </Button>
    );
  }
  try {
    render(
      <OverlayProvider>
        <Notices />
      </OverlayProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Notify all' }));
    expect(screen.getByText('Saved')).toBeInTheDocument();
    await act(async () => {
      vi.advanceTimersByTime(NOTICE_MS + 100);
    });
    expect(screen.queryByText('Saved')).not.toBeInTheDocument();
    expect(screen.getByText('Removed the folder')).toBeInTheDocument();
    await act(async () => {
      vi.advanceTimersByTime(ACTION_NOTICE_MS - NOTICE_MS);
    });
    // An Undo notice goes soon after its change; a warning stays to be read.
    expect(screen.queryByText('Removed the folder')).not.toBeInTheDocument();
    expect(screen.getByText(/didn't load/)).toBeInTheDocument();
    await act(async () => {
      vi.advanceTimersByTime(TONED_NOTICE_MS - ACTION_NOTICE_MS);
    });
    expect(screen.queryByText(/didn't load/)).not.toBeInTheDocument();
  } finally {
    vi.useRealTimers();
  }
});

it('deduplicates and bounds notices while preserving F8 focus and explicit dismissal', async () => {
  const user = userEvent.setup();
  const { container } = render(
    <OverlayProvider>
      <NotificationFixture mounted={vi.fn()} />
    </OverlayProvider>,
  );
  await user.click(screen.getByRole('button', { name: 'Several notices' }));
  const viewport =
    container.querySelector<HTMLOListElement>('.toast-viewport')!;
  expect(viewport.querySelectorAll('.toast')).toHaveLength(3);
  expect(within(viewport).queryByText('One')).not.toBeInTheDocument();
  expect(within(viewport).getAllByText('Two')).toHaveLength(1);
  expect(within(viewport).getByText('Three')).toBeVisible();
  expect(within(viewport).getByText('Four')).toBeVisible();
  fireEvent.keyDown(document, { key: 'F8', code: 'F8' });
  expect(viewport).toHaveFocus();
  const dismiss = within(viewport).getAllByRole('button', {
    name: 'Dismiss notification',
  });
  fireEvent.click(dismiss[0]);
  expect(within(viewport).queryByText('Two')).not.toBeInTheDocument();
  expect(viewport.querySelectorAll('.toast')).toHaveLength(2);
});

function KeyedSheet() {
  const overlay = useOverlay();
  // The sheet's content keeps the handlers of the render that opened it,
  // like Context's rail inside its sheet.
  const content = (
    <Button onClick={() => overlay.dismiss('keyed-sheet')}>
      Open something else
    </Button>
  );
  return (
    <Button
      onClick={() =>
        overlay.open({
          kind: 'sheet',
          key: 'keyed-sheet',
          title: 'Keyed sheet',
          description: 'A sheet whose own content dismisses it.',
          content,
        })
      }
    >
      Open sheet
    </Button>
  );
}

it('dismisses a keyed sheet from a handler created before it opened', async () => {
  const user = userEvent.setup();
  render(
    <OverlayProvider>
      <KeyedSheet />
    </OverlayProvider>,
  );
  await user.click(screen.getByRole('button', { name: 'Open sheet' }));
  expect(screen.getByRole('dialog', { name: 'Keyed sheet' })).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Open something else' }));
  await waitFor(() =>
    expect(screen.queryByRole('dialog', { name: 'Keyed sheet' })).toBeNull(),
  );
});

function Chooser() {
  const [choosing, setChoosing] = useState(false);
  // Reads the overlay's context too, so every footer change re-renders it.
  useOverlay();
  const footer = useDialogFooter(choosing);
  const actions = (
    <>
      <Button onClick={() => setChoosing(false)}>Cancel</Button>
      <Button variant="primary">Use Projects</Button>
    </>
  );
  return choosing ? (
    footer ? (
      createPortal(actions, footer)
    ) : (
      actions
    )
  ) : (
    <Button onClick={() => setChoosing(true)}>Choose</Button>
  );
}

it('content puts its own actions in the dialog footer in place of Close, and gives it back', async () => {
  function Opener() {
    const { open } = useOverlay();
    return (
      <Button
        onClick={() =>
          open({
            title: 'Add resource',
            description: 'A fixture with its own actions.',
            content: <Chooser />,
          })
        }
      >
        Open
      </Button>
    );
  }
  render(
    <OverlayProvider>
      <Opener />
    </OverlayProvider>,
  );
  fireEvent.click(screen.getByRole('button', { name: 'Open' }));
  const dialog = await screen.findByRole('dialog', { name: 'Add resource' });
  expect(within(dialog).getByRole('button', { name: 'Close' })).toBeVisible();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Choose' }));
  // One way out (the header's ×), and the primary action in the footer.
  expect(within(dialog).queryByRole('button', { name: 'Close' })).toBeNull();
  expect(
    within(dialog).getByRole('button', { name: 'Use Projects' }),
  ).toBeVisible();
  expect(
    within(dialog).getByRole('button', { name: 'Close dialog' }),
  ).toBeVisible();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
  expect(within(dialog).getByRole('button', { name: 'Close' })).toBeVisible();
  expect(
    within(dialog).queryByRole('button', { name: 'Use Projects' }),
  ).toBeNull();
});

it('outside a dialog, content keeps its actions in place', () => {
  render(
    <OverlayProvider>
      <Chooser />
    </OverlayProvider>,
  );
  fireEvent.click(screen.getByRole('button', { name: 'Choose' }));
  expect(screen.getByRole('button', { name: 'Use Projects' })).toBeVisible();
});

it('an alert whose action starts with "Cancel" names its way out instead', async () => {
  const confirmed = vi.fn();
  function Opener() {
    const { open } = useOverlay();
    return (
      <Button
        onClick={() =>
          open({
            kind: 'alert',
            title: 'Cancel this run?',
            description: 'Billing stops now.',
            confirmLabel: 'Cancel the run',
            cancelLabel: 'Keep running',
            onConfirm: confirmed,
          })
        }
      >
        Cancel…
      </Button>
    );
  }
  render(
    <OverlayProvider>
      <Opener />
    </OverlayProvider>,
  );

  fireEvent.click(screen.getByRole('button', { name: 'Cancel…' }));
  const ask = await screen.findByRole('alertdialog', {
    name: 'Cancel this run?',
  });
  expect(within(ask).queryByRole('button', { name: 'Cancel' })).toBeNull();
  fireEvent.click(within(ask).getByRole('button', { name: 'Keep running' }));

  await waitFor(() =>
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument(),
  );
  expect(confirmed).not.toHaveBeenCalled();
});
