import { act, fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { Button, CompactAction, CopyGlyph, Hint, Menu } from './primitives';

it('gives a compact icon action a stable accessible name and keyboard tooltip', async () => {
  const user = userEvent.setup();
  const activate = vi.fn();
  render(
    <CompactAction label="Refresh workflows" onClick={activate}>
      <span aria-hidden>R</span>
    </CompactAction>,
  );
  const button = screen.getByRole('button', { name: 'Refresh workflows' });
  expect(button).toHaveClass('icon-button', 'compact-action');
  await user.tab();
  expect(await screen.findByRole('tooltip')).toHaveTextContent(
    'Refresh workflows',
  );
  await user.keyboard('{Enter}');
  expect(activate).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole('tooltip')).toBeNull();
});

it('keeps a focused full-title hint through ancestor scrolling and dismisses on Escape or blur', async () => {
  const user = userEvent.setup();
  render(
    <div data-testid="scrolling-drawer">
      <Hint label="The complete conversation title">
        <Button>Truncated title</Button>
      </Hint>
      <Button>Next control</Button>
    </div>,
  );
  await user.tab();
  expect(await screen.findByRole('tooltip')).toHaveTextContent(
    'The complete conversation title',
  );
  fireEvent.scroll(screen.getByTestId('scrolling-drawer'));
  expect(screen.getByRole('button', { name: 'Truncated title' })).toHaveFocus();
  expect(screen.getByRole('tooltip')).toBeVisible();
  await user.keyboard('{Escape}');
  expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
  await user.tab();
  await user.tab({ shift: true });
  expect(await screen.findByRole('tooltip')).toBeVisible();
  await user.tab();
  expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
});

it('dismisses a focused hint when its action is activated without swallowing the action', async () => {
  const user = userEvent.setup();
  const activate = vi.fn();
  render(
    <Hint label="The complete conversation title">
      <Button onClick={activate}>Open conversation</Button>
    </Hint>,
  );
  await user.tab();
  expect(await screen.findByRole('tooltip')).toBeVisible();
  await user.keyboard('{Enter}');
  expect(activate).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
});

it('opens no hint when focus comes back to its button after a finger press, but does after a key', async () => {
  render(
    <Hint label="Add files and more">
      <Button>+</Button>
    </Hint>,
  );
  const button = screen.getByRole('button', { name: '+' });
  // A tap closed a sheet elsewhere and the app hands focus back.
  const press = new Event('pointerdown', { bubbles: true });
  Object.defineProperty(press, 'pointerType', { value: 'touch' });
  act(() => void document.body.dispatchEvent(press));
  act(() => button.focus());
  expect(screen.queryByRole('tooltip')).toBeNull();
  act(() => button.blur());
  fireEvent.keyDown(document.body, { key: 'Tab' });
  act(() => button.focus());
  expect(await screen.findByRole('tooltip')).toHaveTextContent(
    'Add files and more',
  );
});

it('forwards compact menu styling and disabled state to its actual trigger', () => {
  const view = render(
    <Menu
      label="Thinking"
      actions={[]}
      disabled
      variant="ghost"
      className="composer-control"
      iconOnly
    >
      <svg data-testid="menu-symbol" />
    </Menu>,
  );
  const trigger = screen.getByRole('button', { name: 'Thinking' });
  expect(trigger).toBeDisabled();
  expect(trigger).toHaveClass('ghost', 'composer-control');
  expect(view.container.querySelectorAll('svg')).toHaveLength(1);
});

it('reveals the full current value on keyboard focus and marks the selected menu item', async () => {
  const user = userEvent.setup();
  const select = vi.fn();
  render(
    <Menu
      label="Model"
      hint="Model: Complete model name"
      actions={[
        { label: 'Complete model name', selected: true, onSelect: select },
        { label: 'Another model', onSelect: select },
      ]}
    >
      Short label
    </Menu>,
  );
  await user.tab();
  expect(await screen.findByRole('tooltip')).toHaveTextContent(
    'Model: Complete model name',
  );
  expect(
    screen.getByRole('button', { name: 'Model' }),
  ).toHaveAccessibleDescription('Model: Complete model name');
  await user.keyboard('{Enter}');
  expect(
    await screen.findByRole('menuitem', { name: 'Complete model name' }),
  ).toHaveAttribute('aria-current', 'true');
  expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
  await user.keyboard('{Escape}');
  expect(screen.getByRole('button', { name: 'Model' })).toHaveFocus();
});

it('draws a check in place of the copy glyph after a copy', () => {
  const { container, rerender } = render(<CopyGlyph copied={false} />);
  expect(container.querySelector('svg')).not.toHaveClass('icon-draw');
  rerender(<CopyGlyph copied />);
  expect(container.querySelector('svg')).toHaveClass('icon-draw');
});
