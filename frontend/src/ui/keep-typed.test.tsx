import { act, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { flushSync } from 'react-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { keepTypedText } from './keep-typed';

let stop: () => void;
let redraw: () => void;
beforeEach(() => {
  stop = keepTypedText();
  // A redraw that is due runs once the event has started, before React hears of it.
  window.addEventListener('input', dueRedraw, true);
});
afterEach(() => {
  window.removeEventListener('input', dueRedraw, true);
  stop();
});
const dueRedraw = () => flushSync(() => redraw());

function Fields({ heard }: { heard: (text: string) => void }) {
  const [text, setText] = useState('');
  const [drawn, setDrawn] = useState(0);
  redraw = () => setDrawn((before) => before + 1);
  const field = {
    value: text,
    'data-drawn': drawn,
    onChange: (event: { target: { value: string } }) => {
      heard(event.target.value);
      setText(event.target.value);
    },
  };
  return (
    <>
      <textarea aria-label="Message" {...field} />
      <input aria-label="Search" {...field} />
    </>
  );
}

/** The browser puts text in the field itself, then says so. */
function insert(field: HTMLInputElement | HTMLTextAreaElement, text: string) {
  act(() => {
    field.focus();
    field.setRangeText(text, field.selectionStart!, field.selectionEnd!, 'end');
    field.dispatchEvent(new InputEvent('input', { bubbles: true }));
  });
}

it.each(['Message', 'Search'])(
  'text put in %s stays when the page redraws before React hears of it',
  (name) => {
    const heard = vi.fn();
    render(<Fields heard={heard} />);
    const field = screen.getByRole<HTMLTextAreaElement>('textbox', { name });
    insert(field, 'Half a thought');
    expect(heard.mock.calls).toEqual([['Half a thought']]);
    expect(field).toHaveValue('Half a thought');
    expect(field).toHaveAttribute('data-drawn', '1');

    // And in the middle of it, with the cursor where it was.
    field.setSelectionRange(4, 4);
    insert(field, ' of');
    expect(heard).toHaveBeenLastCalledWith('Half of a thought');
    expect(field).toHaveValue('Half of a thought');
    expect(field.selectionStart).toBe(7);
  },
);
