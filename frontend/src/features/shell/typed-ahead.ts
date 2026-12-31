import { useEffect, useLayoutEffect, useRef, type RefObject } from 'react';
import type { ClientController } from '../../api/controller';

/**
 * What somebody types after opening a chat and before its message field is
 * there: a slow line takes a second or more over a new one, and the first
 * letters went to the button they had pressed (U23). A field of its own takes
 * them meanwhile, so an input method, a paste and the system's dictation work
 * in it too. The chat's own field then takes over, text and focus. One at a
 * time: a later chat's takes the place of an earlier one's.
 */
type Catch = {
  field: HTMLTextAreaElement;
  /** Where the focus was: it goes back there when no chat comes. */
  origin: HTMLElement | null;
  /** They pressed something else, or moved on with Tab: nothing more is taken from the page. */
  away: boolean;
  /** Enter was pressed in it. */
  pressed: Press | null;
  chat: { id: string; keep(text: string, pressed?: Press): void } | null;
  focus(): void;
  stop(): void;
};
let current: Catch | null = null;

/** Enter or Send before the chat was there: what was in the box, and when. */
export type Press = { text: string; at: number; keepsGoing?: boolean };
/** Pressed in the open chat's box or in Home's while New chat is on its way (F17, U170). */
let early: Press | null = null;
export const pressEarly = (press: Press): void => void (early = press);
export function takeEarlyPress(): Press | null {
  const press = early;
  early = null;
  return press;
}
/** The chat a press goes with, until that chat shows. `over` is the one that showed before it. */
let handed: (Press & { id: string; over: string | null }) | null = null;
let shown: string | null = null;
/**
 * The press goes with its text to this chat, which sends it as one made while
 * it was opening. Not when the text there isn't what was pressed; `at` 0 says
 * at once that it wasn't sent.
 */
export function handPress(id: string, press: Press): void {
  handed = { ...press, id, over: shown };
}

const EDITABLE =
  'input, textarea, select, [contenteditable]:not([contenteditable="false"])';
const PRESSABLE = 'button, a[href], summary, [role]';
const LAYER =
  '[role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"]';
/** Home's box: what is in it goes to the new chat anyway, so its text stays in one piece there. */
const HOME_BOX = '.overview-ask-input, .phone-ask-input';
const CHAT_IN_LIST = '.nav-conversation-link';

/** A key that writes, or pastes. Not Space: that presses the button in focus. */
function writes(event: KeyboardEvent): boolean {
  if (event.defaultPrevented || event.isComposing) return false;
  if (event.getModifierState('AltGraph')) return event.key.length === 1;
  if (event.altKey) return false;
  if (event.ctrlKey || event.metaKey)
    return !event.shiftKey && event.key.toLowerCase() === 'v';
  return (
    (event.key.length === 1 && event.key !== ' ') ||
    event.key === 'Dead' ||
    event.key === 'Process'
  );
}

/** Ends it; the text goes to its chat, and what no chat has is returned. */
function finish(): string {
  const caught = current;
  if (!caught) return '';
  current = null;
  caught.stop();
  if (document.activeElement === caught.field && !caught.chat)
    caught.origin?.focus({ preventScroll: true });
  // Removed first: that ends a composition, whose letters are then in the value.
  caught.field.remove();
  const text = caught.field.value;
  if (!caught.chat) return text;
  const { pressed } = caught;
  if (text)
    caught.chat.keep(
      text,
      // Changed since: it is the person's again.
      pressed && text.startsWith(pressed.text) ? pressed : undefined,
    );
  return '';
}

function start(pressed: Element | null, chat: Catch['chat'] = null): Catch {
  finish();
  const field = document.createElement('textarea');
  field.className = 'visually-hidden';
  // Its spaces must not collapse, as the class has it: Safari then writes a space at the end, or a
  // second one, as a no-break space, and the message kept it.
  field.style.cssText = 'position:fixed;top:0;left:0;white-space:pre-wrap';
  field.tabIndex = -1;
  // Read out as it takes the focus, once: coming back to it is only a message field.
  field.setAttribute('aria-label', 'The chat is opening');
  field.addEventListener(
    'blur',
    () => field.setAttribute('aria-label', 'Message'),
    { once: true },
  );
  const active = document.activeElement;
  const caught: Catch = {
    field,
    origin:
      active instanceof HTMLElement && active !== document.body ? active : null,
    away: false,
    pressed: null,
    chat,
    // On the page only while it is of use: a screen reader never comes across it otherwise.
    focus() {
      if (!field.isConnected) document.body.append(field);
      field.focus({ preventScroll: true });
    },
    stop() {
      window.removeEventListener('popstate', back);
      document.removeEventListener('keydown', keydown, true);
      document.removeEventListener('pointerdown', pointerdown, true);
    },
  };
  const page = window.location.href;
  const leave = () => {
    caught.away = true;
    field.remove();
    // Its chat is there and they went on: nothing waits for the field any more.
    if (caught.chat) finish();
  };
  /** The browser's Back. A drawer or menu that closes with the press steps back too, on the same page. */
  const back = () => {
    const { href, pathname } = window.location;
    const id = caught.chat?.id;
    if (id ? !pathname.endsWith(`/${id}`) : href !== page) leave();
  };
  const keydown = (event: KeyboardEvent) => {
    const at = document.activeElement;
    if (event.key === 'Tab') {
      if (at === field) caught.origin?.focus({ preventScroll: true });
      leave();
    } else if (
      event.target === field &&
      event.key === 'Escape' &&
      !event.isComposing
    ) {
      // It does what it would have done where the focus was.
      const was = caught.origin?.isConnected ? caught.origin : document.body;
      event.stopPropagation();
      const { key, code, altKey, ctrlKey, metaKey, shiftKey } = event;
      const copy = new KeyboardEvent('keydown', {
        ...{ key, code, altKey, ctrlKey, metaKey, shiftKey },
        bubbles: true,
        cancelable: true,
      });
      if (!was.dispatchEvent(copy)) event.preventDefault();
    } else if (at === field) {
      // It goes once the chat is there, like Enter in a chat that is opening (U170).
      if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        if (field.value.trim())
          caught.pressed = { text: field.value, at: Date.now() };
      }
    } else if (
      !caught.away &&
      (writes(event) || (event.key === ' ' && !at?.closest(PRESSABLE))) &&
      !at?.closest(EDITABLE) &&
      !document.querySelector(LAYER)
    ) {
      // A closing menu gave the focus back to its button. Focused now, the field gets this very key.
      if (at instanceof HTMLElement && at !== document.body) caught.origin = at;
      caught.focus();
    }
  };
  const pointerdown = (event: Event) => {
    // The second click of a double click on New chat isn't moving on.
    if (!pressed?.contains(event.target as Node)) leave();
  };
  document.addEventListener('keydown', keydown, true);
  document.addEventListener('pointerdown', pointerdown, true);
  window.addEventListener('popstate', back);
  current = caught;
  return caught;
}

/**
 * From this press on New chat on, what is typed waits for the chat it makes.
 * True while Home's box has the focus: it keeps it, and what comes after it is the same text.
 * Not for an incognito chat: Home's box is stored, and can go out in an ordinary one.
 */
export function catchTyping(incognito = false): boolean {
  const inHome = Boolean(document.activeElement?.closest(HOME_BOX));
  const caught = start(
    (window.event?.target as Element | null)?.closest?.('button, a[href]') ??
      null,
  );
  // A phone would bring its keyboard up over the page before there is anything to write in.
  const touch =
    typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches;
  if (inHome ? incognito : !touch) caught.focus();
  return inHome && !incognito;
}

/** The chat it was for is made and opens now. */
export function typedAheadFor(
  id: string,
  keep: (text: string, pressed?: Press) => void,
): void {
  if (!current) return;
  current.chat = { id, keep };
  if (current.away) finish();
}

/** No chat opens for it here: what was typed, for the caller to keep. */
export const typedAhead = (): string => (current?.chat ? '' : finish());

/** Whether what is typed now waits for this chat's field, which then takes the focus itself. */
export const typingAheadFor = (id: string | null): boolean =>
  Boolean(current) &&
  current!.chat?.id === id &&
  document.activeElement === current!.field;

/**
 * The open chat's message field takes over what was typed ahead as soon as it
 * shows. A press on a chat in the list leaves the focus on that list: what is
 * typed right after it goes to that chat's field too.
 */
export function useTypedAhead(
  id: string | null,
  composer: RefObject<HTMLTextAreaElement | null>,
  controller: ClientController,
  onFocused?: () => void,
  onPressed?: (press: Press) => void,
): void {
  // Every drawing: the field may show later than its chat is chosen, as when Home still covers it.
  useLayoutEffect(() => {
    const field = composer.current;
    if (!id || current?.chat?.id !== id) return;
    if (!field || field.closest('[hidden]')) return;
    const takes = typingAheadFor(id);
    // The focus first: leaving the old field ends a composition in it.
    if (takes) field.focus({ preventScroll: true });
    if (takes && document.activeElement !== field) return;
    finish();
    if (!takes) return;
    const { text } = controller.getDraft(id);
    field.value = text;
    field.setSelectionRange(text.length, text.length);
    onFocused?.();
  });
  // After the text above, which it is about.
  useLayoutEffect(() => {
    shown = id;
    if (!handed) return;
    if (handed.id === id) {
      const press = handed;
      handed = null;
      onPressed?.(press);
    } // They went on to another chat instead: nothing goes later.
    else if (handed.over !== id) handed.at = 0;
  });
  // The chat pressed last, while nothing else was: it stays through the change of chats.
  const pressed = useRef<Element | null>(null);
  useEffect(() => {
    const click = (event: Event) => {
      pressed.current = (event.target as Element).closest(CHAT_IN_LIST);
    };
    const pointerdown = () => (pressed.current = null);
    const keydown = (event: KeyboardEvent) => {
      if (event.key === 'Tab') pressed.current = null;
      if (!pressed.current || current || !writes(event)) return;
      const at = document.activeElement;
      // Safari gives a pressed button no focus.
      if (at && at !== document.body && at !== pressed.current) return;
      if (document.querySelector(LAYER)) return;
      // The address follows a press at once, the page once the chat is drawn.
      const target = /\/conversations\/([^/]+)$/.exec(
        window.location.pathname,
      )?.[1];
      if (!target) return;
      pressed.current = null;
      const field = composer.current;
      if (target === id && field && !field.closest('[hidden]')) {
        field.focus({ preventScroll: true });
        return;
      }
      start(null, {
        id: target,
        keep: (typed, press) => {
          const draft = controller.getDraft(target);
          const text = draft.text + typed;
          controller.setDraft(target, { ...draft, text });
          // With a draft before it that they didn't see, it is theirs to send.
          if (press) handPress(target, draft.text ? { text, at: 0 } : press);
        },
      }).focus();
    };
    document.addEventListener('click', click, true);
    document.addEventListener('pointerdown', pointerdown, true);
    window.addEventListener('keydown', keydown);
    return () => {
      document.removeEventListener('click', click, true);
      document.removeEventListener('pointerdown', pointerdown, true);
      window.removeEventListener('keydown', keydown);
    };
  }, [id, composer, controller]);
}
