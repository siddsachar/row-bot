import { act, fireEvent, render, screen } from '@testing-library/react';
import { createRef } from 'react';
import { expect, it, vi } from 'vitest';
import DesignSelection, { type DesignAskHandle } from './DesignSelection';

function selection() {
  return {
    elementId: 'a'.repeat(64),
    tag: 'h1',
    text: 'Launch day',
    rect: null,
    pageId: 'page-1',
    revision: 'preview-1',
  };
}

function prompt() {
  const handle = createRef<DesignAskHandle>();
  const at = (picked: ReturnType<typeof selection>) => (
    <DesignSelection
      ref={handle}
      selection={picked}
      scale={1}
      offset={{ left: 0, top: 0 }}
      viewport={{ width: 800, height: 450 }}
      bounds={{ width: 800, height: 450 }}
      onAsk={vi.fn()}
      onClose={vi.fn()}
    />
  );
  const { rerender } = render(at(selection()));
  const field = screen.getByRole<HTMLInputElement>('textbox');
  return {
    field,
    fromPage: (letter: string) => handle.current!.take(letter),
    inField: (letter: string) =>
      fireEvent.change(field, { target: { value: field.value + letter } }),
    clickAgain: () => rerender(at(selection())),
  };
}

// Nothing is drawn by itself inside one act, as on a slow computer.
it('adds the letter from the page before the next one is typed', async () => {
  const { field, fromPage, inField } = prompt();
  await act(async () => {
    fromPage('S');
    expect(field).toHaveFocus();
    inField('h');
  });
  expect(field).toHaveValue('Sh');
});

it('puts a late letter from the page before those typed in the prompt', async () => {
  const { field, fromPage, inField, clickAgain } = prompt();
  await act(async () => {
    fromPage('S');
    inField('r');
    fromPage('h');
    inField('t');
    fromPage('o');
  });
  expect(field).toHaveValue('Short');

  // Another click on the element: the page's letters follow what is there.
  await act(async () => clickAgain());
  await act(async () => {
    fromPage('e');
    inField('r');
  });
  expect(field).toHaveValue('Shorter');
});
