/**
 * Keeps what the browser just put in a field when the page redraws before
 * React has heard of it.
 *
 * React hears an `input` event last, at the root. A redraw already due can run
 * between the event's first listener and that one, and it puts the text React
 * still knows back in the field: React then finds nothing changed, and what was
 * typed, pasted or dictated is gone without a word. So the text is noted when
 * the event starts and, if a redraw replaced it, put back when the event gets
 * to the field, before React looks. Install it before React's root is made.
 */
const NOT_TEXT = new Set(['checkbox', 'radio', 'file']);

type Field = HTMLInputElement | HTMLTextAreaElement;

const holdsText = (target: EventTarget | null): target is Field =>
  target instanceof HTMLTextAreaElement ||
  (target instanceof HTMLInputElement && !NOT_TEXT.has(target.type));

/** The browser's own setter: React watches the field's, and would take this for a change of its own. */
function write(field: Field, value: string): void {
  const kind =
    field instanceof HTMLTextAreaElement
      ? HTMLTextAreaElement
      : HTMLInputElement;
  Object.getOwnPropertyDescriptor(kind.prototype, 'value')!.set!.call(
    field,
    value,
  );
}

export function keepTypedText(page: Window = window): () => void {
  const typed = (event: Event) => {
    const field = event.target;
    if (!holdsText(field)) return;
    const { value, selectionStart, selectionEnd } = field;
    field.addEventListener(
      'input',
      () => {
        if (field.value === value) return;
        write(field, value);
        // A number or email field has no cursor to put back.
        if (selectionStart !== null)
          field.setSelectionRange(selectionStart, selectionEnd);
      },
      { once: true },
    );
  };
  page.addEventListener('input', typed, true);
  return () => page.removeEventListener('input', typed, true);
}
