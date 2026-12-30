/**
 * Keeps a person's place in a scrolling panel when its width changes. Beside
 * the chat the panel is one element and full screen another (a phone turned, a
 * window made narrower): a new one starts at its top with nothing focused, and
 * grows to its width as it opens.
 */
export type PanelPlace = {
  /** What stays where it is: a field by its name, else the first thing in view. */
  anchor: { selector: string; index: number };
  /** How far below the panel's top it is. */
  top: number;
  field: { name: string; from: number | null; to: number | null } | null;
};

const FIELDS = 'input, textarea, select';
const named = (name: string) => `[aria-label=${JSON.stringify(name)}]`;
const topOf = (element: Element) => element.getBoundingClientRect().top;

function focusedField(panel: HTMLElement): PanelPlace['field'] {
  const active = document.activeElement;
  if (!active || !panel.contains(active) || !active.matches(FIELDS))
    return null;
  const name = active.getAttribute('aria-label');
  if (!name) return null;
  const { selectionStart = null, selectionEnd = null } = active as Partial<
    Pick<HTMLInputElement, 'selectionStart' | 'selectionEnd'>
  >;
  return { name, from: selectionStart, to: selectionEnd };
}

/** Where the person is in *panel*; nothing at its top with no field focused. */
function placeIn(panel: HTMLElement): PanelPlace | null {
  const edge = topOf(panel);
  const field = focusedField(panel);
  if (field)
    return {
      anchor: { selector: named(field.name), index: 0 },
      top: topOf(document.activeElement!) - edge,
      field,
    };
  if (panel.scrollTop <= 0) return null;
  // The list of scenes is found by its cards.
  const parts = [
    ...panel.querySelectorAll<HTMLElement>(':scope > *, .video-scene'),
  ].filter(
    (part) =>
      part.classList.length > 0 &&
      part.offsetHeight > 0 &&
      !part.querySelector('.video-scene'),
  );
  // The first that starts in view: one scrolled partly out has another height
  // at another width. Where one fills the panel, that one.
  const inView = (part: HTMLElement) => {
    const top = topOf(part) - edge;
    return top >= -1 && top < panel.clientHeight;
  };
  const anchor =
    parts.find(inView) ?? parts.filter((part) => topOf(part) < edge).at(-1);
  if (!anchor) return null;
  const selector = `.${anchor.classList[0]}`;
  return {
    anchor: {
      selector,
      index: [...panel.querySelectorAll(selector)].indexOf(anchor),
    },
    top: topOf(anchor) - edge,
    field: null,
  };
}

const anchorOf = (panel: HTMLElement, { anchor }: PanelPlace) =>
  panel.querySelectorAll<HTMLElement>(anchor.selector)[anchor.index];

/** Scrolls *panel* so the anchor is where it was. */
function scrollBack(panel: HTMLElement, place: PanelPlace) {
  const anchor = anchorOf(panel, place);
  if (!anchor) return;
  let wanted = place.top;
  if (place.field) {
    // A field stays in sight, above Save, also in a panel with less room.
    const save = panel.querySelector('.video-panel-save');
    const foot = save ? topOf(save) - topOf(panel) : panel.clientHeight;
    wanted = Math.max(0, Math.min(wanted, foot - anchor.offsetHeight - 8));
  }
  panel.scrollTop += topOf(anchor) - topOf(panel) - wanted;
}

/** The field typed in goes on being typed in, at its cursor. */
function focusBack(panel: HTMLElement, place: PanelPlace) {
  const active = document.activeElement;
  if (!place.field || (active && active !== document.body)) return;
  const field = anchorOf(panel, place);
  if (!field) return;
  field.focus({ preventScroll: true });
  const { from, to } = place.field;
  if (
    from !== null &&
    (field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement)
  )
    field.setSelectionRange(from, to);
}

/**
 * Starts *panel* at *place*, tells *onPlace* where the person is as they
 * scroll and type, and holds that place while the panel's width changes.
 */
export function keepPlace(
  panel: HTMLElement,
  start: PanelPlace | null,
  onPlace: (place: PanelPlace | null) => void,
): () => void {
  let place = start;
  let width = panel.clientWidth;
  if (place) {
    focusBack(panel, place);
    scrollBack(panel, place);
  }
  const note = () => {
    const field = focusedField(panel);
    // Squeezed or still opening, what moved is the layout, not the person:
    // the place stays, unless they went to a field.
    if (
      panel.clientWidth === width ||
      (field && field.name !== place?.field?.name)
    )
      place = placeIn(panel);
    else if (field && place) place = { ...place, field };
    onPlace(place);
  };
  const observer =
    typeof ResizeObserver === 'function'
      ? new ResizeObserver(() => {
          if (panel.clientWidth === width) return;
          width = panel.clientWidth;
          if (place) scrollBack(panel, place);
        })
      : undefined;
  observer?.observe(panel);
  // As the person scrolls, types and moves the cursor.
  const events = [
    'scroll',
    'focusin',
    'focusout',
    'input',
    'keyup',
    'pointerup',
  ];
  for (const name of events)
    panel.addEventListener(name, note, { passive: true });
  return () => {
    observer?.disconnect();
    for (const name of events) panel.removeEventListener(name, note);
  };
}
