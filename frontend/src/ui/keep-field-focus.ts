import { flushSync } from 'react-dom';

/** What a person types in: where it has focus, a phone shows its keyboard. */
const FIELD =
  'input, textarea, [contenteditable]:not([contenteditable="false"])';
/** How long a button the save itself switched off may take to come back. */
const SAVE_MS = 5000;

/** The button being pressed, and the field that keeps its focus meanwhile. */
let press: { button: HTMLButtonElement; field: HTMLElement } | null = null;
let stopWaiting = () => {};

/**
 * A press on a dialog's button while the phone's keyboard is open leaves the
 * focus in the field until the click has landed. The field losing it closed
 * the keyboard, the dialog grew back over it, and its buttons had moved from
 * under the finger before the click: Create took two taps. A menu still opens
 * on its press.
 */
function keepFieldFocus(event: Event): void {
  if (event.type === 'pointerdown') {
    press = null;
    stopWaiting();
  }
  if (!document.documentElement.hasAttribute('data-virtual-keyboard')) return;
  const button =
    event.target instanceof Element ? event.target.closest('button') : null;
  const field = document.activeElement;
  if (
    !button ||
    !(field instanceof HTMLElement) ||
    !field.matches(FIELD) ||
    !button.closest('.dialog')?.contains(field) ||
    (event.type === 'pointerdown' &&
      button.matches('[aria-haspopup], [role="combobox"]'))
  )
    return;
  press = { button, field };
  // At the button itself: before its own handlers, which focus it, and after
  // the dialog has seen the press (one cancelled before that counts as outside
  // it, and closes it).
  button.addEventListener(event.type, (held) => held.preventDefault(), {
    capture: true,
    once: true,
  });
}

/**
 * Leaves the field, and has what that saved on the page before anything else
 * runs: many fields save when they are left, and one that a button's own
 * handler takes off the page is never told that it was.
 */
function leaveField({ button, field }: NonNullable<typeof press>): void {
  if (document.activeElement !== field) return;
  flushSync(() => {
    if (!button.disabled) button.focus({ preventScroll: true });
    if (document.activeElement === field) field.blur();
  });
}

/** A button that is off until the field has saved: it is on for this click. */
function released(): void {
  if (press?.button.disabled) leaveField(press);
}

/** The click has landed, so nothing can move from under it any more. */
function clicked(event: Event): void {
  const held = press;
  press = null;
  if (
    !held ||
    !(event.target instanceof Node) ||
    !held.button.contains(event.target)
  )
    return;
  const { button } = held;
  const words = button.textContent;
  leaveField(held);
  if (button.isConnected && !button.disabled) return;
  event.preventDefault();
  event.stopImmediatePropagation();
  if (!button.isConnected) return;
  // The save switched the button off while it runs: the tap counts once it is
  // back, unless the person has gone on to something else.
  const back = new MutationObserver(() => {
    if (button.disabled) return;
    stopWaiting();
    if (button.textContent === words) button.click();
  });
  const late = setTimeout(() => stopWaiting(), SAVE_MS);
  stopWaiting = () => {
    back.disconnect();
    clearTimeout(late);
    stopWaiting = () => {};
  };
  back.observe(button, { attributes: true, attributeFilter: ['disabled'] });
}

const LISTENERS: [string, (event: Event) => void][] = [
  ['pointerdown', keepFieldFocus],
  ['mousedown', keepFieldFocus],
  ['pointerup', released],
  ['click', clicked],
  ['keydown', () => stopWaiting()],
];

export function installFieldFocus(): () => void {
  for (const [type, listener] of LISTENERS)
    document.addEventListener(type, listener, true);
  return () => {
    stopWaiting();
    for (const [type, listener] of LISTENERS)
      document.removeEventListener(type, listener, true);
  };
}
