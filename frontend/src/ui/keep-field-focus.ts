/** What a person types in: where it has focus, a phone shows its keyboard. */
const FIELD =
  'input, textarea, [contenteditable]:not([contenteditable="false"])';

/**
 * A press on a dialog's button while the phone's keyboard is open leaves the
 * focus in the field. The field losing it closed the keyboard, the dialog grew
 * back over it, and its buttons had moved from under the finger before the
 * tap's click landed: Create took two taps. A menu still opens on its press.
 */
function keepFieldFocus(event: Event): void {
  if (!document.documentElement.hasAttribute('data-virtual-keyboard')) return;
  const button =
    event.target instanceof Element ? event.target.closest('button') : null;
  const field = document.activeElement;
  if (
    !button ||
    !field?.matches(FIELD) ||
    !button.closest('.dialog')?.contains(field) ||
    (event.type === 'pointerdown' &&
      button.matches('[aria-haspopup], [role="combobox"]'))
  )
    return;
  // At the button itself: before its own handlers, which focus it, and after
  // the dialog has seen the press (one cancelled before that counts as outside
  // it, and closes it).
  button.addEventListener(event.type, (press) => press.preventDefault(), {
    capture: true,
    once: true,
  });
}

export function installFieldFocus(): () => void {
  document.addEventListener('pointerdown', keepFieldFocus, true);
  document.addEventListener('mousedown', keepFieldFocus, true);
  return () => {
    document.removeEventListener('pointerdown', keepFieldFocus, true);
    document.removeEventListener('mousedown', keepFieldFocus, true);
  };
}
