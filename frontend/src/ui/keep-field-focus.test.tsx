import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { OverlayProvider, useOverlay } from './overlays';
import { Button } from './primitives';

const create = vi.fn();
function Opener() {
  const overlay = useOverlay();
  return (
    <Button
      onClick={() =>
        overlay.open({
          title: 'Add resource',
          description: 'A form',
          content: (
            <>
              <input aria-label="Name" />
              <Button onClick={create}>Create</Button>
            </>
          ),
        })
      }
    >
      Open
    </Button>
  );
}
async function open() {
  const user = userEvent.setup();
  render(
    <OverlayProvider>
      <Opener />
    </OverlayProvider>,
  );
  await user.click(screen.getByRole('button', { name: 'Open' }));
  await user.click(screen.getByRole('textbox', { name: 'Name' }));
  const tap = () =>
    user.pointer({
      keys: '[TouchA]',
      target: screen.getByRole('button', { name: 'Create' }),
    });
  return { user, tap, field: screen.getByRole('textbox', { name: 'Name' }) };
}
afterEach(() => {
  create.mockClear();
  document.documentElement.removeAttribute('data-virtual-keyboard');
});

it("a tap on a dialog's button leaves the focus in the field until the click has landed, and the dialog open", async () => {
  const { user, tap, field } = await open();
  document.documentElement.toggleAttribute('data-virtual-keyboard', true);
  await user.pointer({
    keys: '[TouchA>]',
    target: screen.getByRole('button', { name: 'Create' }),
  });
  expect(field).toHaveFocus();
  await user.pointer('[/TouchA]');
  await tap();
  expect(create).toHaveBeenCalledTimes(2);
  expect(field).not.toHaveFocus();
  expect(
    screen.getByRole('dialog', { name: 'Add resource' }),
  ).toBeInTheDocument();
});

it('without the keyboard a press moves the focus as usual', async () => {
  const { user, field } = await open();
  await user.click(screen.getByRole('button', { name: 'Create' }));
  expect(create).toHaveBeenCalledOnce();
  expect(field).not.toHaveFocus();
});

/** A field that saves when it is left, as the settings' do; `later` has the save's end wait for `finish`. */
const saved = vi.fn();
const seen = vi.fn();
function Limit({ later }: { later: boolean }) {
  const overlay = useOverlay();
  const [text, setText] = useState('');
  const [limit, setLimit] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  return (
    <>
      <input
        aria-label="Limit"
        value={text}
        onChange={(event) => setText(event.target.value)}
        onBlur={() => {
          if (!Number(text)) return setError('Enter a number.');
          if (text === limit) return;
          saved(text);
          setLimit(text);
          if (!later) return;
          setBusy(true);
          setTimeout(() => setBusy(false), 50);
        }}
      />
      {error && <p role="alert">{error}</p>}
      <Button disabled={busy} onClick={() => seen(limit)}>
        Use it
      </Button>
      <Button disabled={!limit} onClick={() => seen(`next ${limit}`)}>
        Next
      </Button>
      <Button disabled={busy} onClick={() => overlay.close()}>
        Done
      </Button>
    </>
  );
}
async function type(value: string, later = false) {
  saved.mockClear();
  seen.mockClear();
  const user = userEvent.setup();
  function LimitOpener() {
    const overlay = useOverlay();
    return (
      <Button
        onClick={() =>
          overlay.open({
            title: 'Limits',
            description: 'A form',
            content: <Limit later={later} />,
          })
        }
      >
        Open
      </Button>
    );
  }
  render(
    <OverlayProvider>
      <LimitOpener />
    </OverlayProvider>,
  );
  await user.click(screen.getByRole('button', { name: 'Open' }));
  await user.type(screen.getByRole('textbox', { name: 'Limit' }), value);
  document.documentElement.toggleAttribute('data-virtual-keyboard', true);
  return (name: string) =>
    user.pointer({
      keys: '[TouchA]',
      target: screen.getByRole('button', { name }),
    });
}

it.each(['Done', 'Close'])(
  'one tap on %s saves what was typed, once, and closes',
  async (name) => {
    const tap = await type('75');
    await tap(name);
    expect(saved.mock.calls).toEqual([['75']]);
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  },
);

it('another button acts on what the field has just saved', async () => {
  const tap = await type('75');
  await tap('Use it');
  expect(saved.mock.calls).toEqual([['75']]);
  expect(seen.mock.calls).toEqual([['75']]);
});

it('a button the save switches off while it runs acts once it is back, in one tap', async () => {
  const tap = await type('75', true);
  await tap('Use it');
  expect(seen).not.toHaveBeenCalled();
  await waitFor(() => expect(seen.mock.calls).toEqual([['75']]));
  expect(saved.mock.calls).toEqual([['75']]);
});

it('a tap that waits for the save is dropped when the person presses something else', async () => {
  const tap = await type('75', true);
  await tap('Done');
  await tap('Next');
  await new Promise((resolve) => setTimeout(resolve, 120));
  expect(seen.mock.calls).toEqual([['next 75']]);
  expect(screen.getByRole('dialog', { name: 'Limits' })).toBeInTheDocument();
});

it('a button that is off until the field has saved is on for that same tap', async () => {
  const tap = await type('75');
  await tap('Next');
  expect(saved.mock.calls).toEqual([['75']]);
  // The browser sends the click after this; a test's pointer doesn't, having found the button off.
  expect(screen.getByRole('button', { name: 'Next' })).toBeEnabled();
});

it('a value the field refuses is not saved, and the button still acts', async () => {
  const tap = await type('lots');
  await tap('Use it');
  expect(saved).not.toHaveBeenCalled();
  expect(screen.getByRole('alert')).toHaveTextContent('Enter a number.');
  expect(seen.mock.calls).toEqual([['']]);
});
