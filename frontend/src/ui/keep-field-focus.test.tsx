import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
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

it("a tap on a dialog's button leaves the focus in the field, and the dialog open, while the phone's keyboard is open", async () => {
  const { tap, field } = await open();
  document.documentElement.toggleAttribute('data-virtual-keyboard', true);
  await tap();
  expect(create).toHaveBeenCalledOnce();
  expect(field).toHaveFocus();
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
