/**
 * Markdown-aware editing for the message composer: lists continue on Enter,
 * Tab nests them, ``` opens a code block, a backtick wraps the selection, and
 * formatted text pastes as Markdown. Each rule reads the field's text and
 * selection and returns one replacement, or null to leave the key alone.
 */

export type ComposerState = { text: string; start: number; end: number };

/** Replace text[from, to) with insert, then select [caret, caretEnd]. */
export type ComposerEdit = {
  from: number;
  to: number;
  insert: string;
  caret: number;
  caretEnd?: number;
};

/** The key is used, but nothing changes (Tab on a first list item). */
export const KEEP = 'keep' as const;

const ITEM = /^(\s*)([-*+]|(\d{1,9})([.)]))([ \t]+)(\[[ xX]\][ \t]+)?/;
const FENCE = /^\s*```/;
const OPENING_FENCE = /^(\s*)```[\w+#.-]*\s*$/;
const CODE_INDENT = '  ';

type Line = { start: number; end: number; text: string; index: number };

function lineAt(text: string, position: number): Line {
  const start = text.lastIndexOf('\n', position - 1) + 1;
  const newline = text.indexOf('\n', position);
  const end = newline === -1 ? text.length : newline;
  const index = text.slice(0, start).split('\n').length - 1;
  return { start, end, text: text.slice(start, end), index };
}

function lineStarts(text: string): number[] {
  const starts = [0];
  for (let index = 0; index < text.length; index++)
    if (text[index] === '\n') starts.push(index + 1);
  return starts;
}

/** Fence lines before the given line: an odd count means it is inside a block. */
function fencesBefore(lines: string[], index: number) {
  let count = 0;
  for (let line = 0; line < index; line++) if (FENCE.test(lines[line])) count++;
  return count;
}

/** Whether a position sits inside a fenced code block (not on its fences). */
export function inCodeBlock(text: string, position: number): boolean {
  const lines = text.split('\n');
  const { index } = lineAt(text, position);
  return fencesBefore(lines, index) % 2 === 1 && !FENCE.test(lines[index]);
}

function leadingSpace(line: string) {
  return /^[ \t]*/.exec(line)![0];
}

type Item = {
  indent: string;
  bullet: string;
  number?: number;
  delimiter?: string;
  gap: string;
  task: string;
  /** Where the item's text starts, from the line's start. */
  contentStart: number;
};

function itemOf(line: string): Item | null {
  const match = ITEM.exec(line);
  if (!match) return null;
  return {
    indent: match[1],
    bullet: match[2],
    number: match[3] === undefined ? undefined : Number(match[3]),
    delimiter: match[4],
    gap: match[5],
    task: match[6] ?? '',
    contentStart: match[0].length,
  };
}

/** The marker an item puts before its text, without its task box. */
function markerWidth(item: Item) {
  return item.bullet.length + item.gap.length;
}

function marker(item: Item, number?: number) {
  return item.number === undefined
    ? item.bullet
    : `${number ?? item.number}${item.delimiter}`;
}

/** Enter: continue or end a list, open or extend a code block. */
export function enterEdit(state: ComposerState): ComposerEdit | null {
  const { text, start, end } = state;
  if (start !== end) return null;
  const line = lineAt(text, start);
  const lines = text.split('\n');
  const inside = fencesBefore(lines, line.index) % 2 === 1;

  if (inside && !FENCE.test(line.text)) {
    const next = lines[line.index + 1];
    const previous = lines[line.index - 1] ?? '';
    // An empty last line leaves the block (Enter twice), unless the block is empty.
    if (
      !line.text.trim() &&
      next !== undefined &&
      FENCE.test(next) &&
      !OPENING_FENCE.test(previous)
    ) {
      const fenceEnd = line.end + 1 + next.length;
      const after = fenceEnd < text.length;
      const insert = `\n${next}${after ? '' : '\n'}`;
      const from = line.start - 1;
      return {
        from,
        to: fenceEnd,
        insert,
        caret: from + insert.length + (after ? 1 : 0),
      };
    }
    const indent = leadingSpace(line.text.slice(0, start - line.start));
    const insert = `\n${indent}`;
    return { from: start, to: start, insert, caret: start + insert.length };
  }

  if (
    !inside &&
    start === line.end &&
    OPENING_FENCE.test(line.text) &&
    fencesBefore(lines, lines.length) % 2 === 1
  ) {
    const indent = leadingSpace(line.text);
    const insert = `\n${indent}\n${indent}\`\`\``;
    return {
      from: start,
      to: start,
      insert,
      caret: start + 1 + indent.length,
    };
  }

  if (inside) return null;
  const item = itemOf(line.text);
  if (!item || start - line.start < item.contentStart) return null;
  if (!line.text.slice(item.contentStart).trim()) {
    if (item.indent) {
      const outdent = outdentLine(lines, line.index, item);
      return {
        from: line.start,
        to: line.end,
        insert: outdent,
        caret: line.start + outdent.length,
      };
    }
    // An empty item at the top level ends the list.
    return { from: line.start, to: line.end, insert: '', caret: line.start };
  }
  const nextMarker = marker(
    item,
    item.number === undefined ? undefined : item.number + 1,
  );
  const insert = `\n${item.indent}${nextMarker}${item.gap}${item.task ? '[ ] ' : ''}`;
  // Spaces before the caret stay behind; the rest of the line moves down.
  const rest = text.slice(start, line.end);
  const trimmed = rest.length - rest.trimStart().length;
  return {
    from: start,
    to: start + trimmed,
    insert,
    caret: start + insert.length,
  };
}

/** The nearest list item above a line with exactly this indent, within the list. */
function itemAbove(lines: string[], index: number, indent: number) {
  for (let line = index - 1; line >= 0; line--) {
    const text = lines[line];
    if (!text.trim()) return null;
    const item = itemOf(text);
    if (!item) continue;
    if (item.indent.length === indent) return item;
    if (item.indent.length < indent) return null;
  }
  return null;
}

/** The parent an item would leave by outdenting: the nearest shallower item. */
function parentAbove(lines: string[], index: number, indent: number) {
  for (let line = index - 1; line >= 0; line--) {
    const text = lines[line];
    if (!text.trim()) return null;
    const item = itemOf(text);
    if (item && item.indent.length < indent) return item;
  }
  return null;
}

function withMarker(item: Item, indent: string, number?: number) {
  return `${indent}${marker(item, number)}${item.gap}${item.task}`;
}

function outdentLine(lines: string[], index: number, item: Item) {
  const parent = parentAbove(lines, index, item.indent.length);
  const indent = parent ? parent.indent : '';
  const sibling = itemAbove(lines, index, indent.length);
  const number =
    item.number === undefined
      ? undefined
      : sibling?.number !== undefined
        ? sibling.number + 1
        : item.number;
  const content = lines[index].slice(item.contentStart);
  return withMarker(item, indent, number) + content;
}

function indentLine(lines: string[], index: number, item: Item) {
  const sibling = itemAbove(lines, index, item.indent.length);
  if (!sibling) return null;
  const indent = item.indent + ' '.repeat(markerWidth(sibling));
  const nested = itemAbove(lines, index, indent.length);
  const number =
    item.number === undefined
      ? undefined
      : nested?.number !== undefined
        ? nested.number + 1
        : 1;
  return (
    withMarker(item, indent, number) + lines[index].slice(item.contentStart)
  );
}

/**
 * Tab and Shift+Tab: nest list items or indent code. Null leaves Tab to move
 * focus; KEEP uses the key without a change.
 */
export function tabEdit(
  state: ComposerState,
  outdent: boolean,
): ComposerEdit | typeof KEEP | null {
  const { text, start, end } = state;
  const lines = text.split('\n');
  const starts = lineStarts(text);
  const first = lineAt(text, start).index;
  const last = lineAt(text, Math.max(start, end - (end > start ? 1 : 0))).index;
  const from = starts[first];
  const to = starts[last] + lines[last].length;

  if (inCodeBlock(text, start)) {
    if (start === end && !outdent)
      return {
        from: start,
        to: start,
        insert: CODE_INDENT,
        caret: start + CODE_INDENT.length,
      };
    const changed = lines
      .slice(first, last + 1)
      .map((line) =>
        outdent
          ? line.replace(/^ {1,2}|^\t/, '')
          : line
            ? CODE_INDENT + line
            : line,
      );
    return linesEdit(lines, first, last, changed, from, to, state);
  }

  const items = lines.slice(first, last + 1).map(itemOf);
  if (items.some((item) => !item)) return null;
  const changed: string[] = [];
  for (let line = first; line <= last; line++) {
    const item = items[line - first]!;
    if (outdent) {
      if (!item.indent) {
        if (first === last) return null;
        changed.push(lines[line]);
        continue;
      }
      changed.push(outdentLine(lines, line, item));
    } else {
      const nested = indentLine(lines, line, item);
      if (nested === null) {
        if (first === last) return KEEP;
        changed.push(lines[line]);
        continue;
      }
      changed.push(nested);
    }
    lines[line] = changed.at(-1)!;
  }
  return linesEdit(text.split('\n'), first, last, changed, from, to, state);
}

/** One edit for changed lines; the caret moves with its line's text. */
function linesEdit(
  original: string[],
  first: number,
  last: number,
  changed: string[],
  from: number,
  to: number,
  state: ComposerState,
): ComposerEdit | null {
  const insert = changed.join('\n');
  if (insert === original.slice(first, last + 1).join('\n')) return null;
  const map = (position: number) => {
    let before = from;
    let after = from;
    for (let line = first; line <= last; line++) {
      const was = original[line].length;
      const now = changed[line - first].length;
      if (position <= before + was || line === last) {
        // A selection from a line's start takes in its new indent too.
        if (position === before && position !== state.end) return after;
        const column = position - before + (now - was);
        return after + Math.max(0, Math.min(now, column));
      }
      before += was + 1;
      after += now + 1;
    }
    return position;
  };
  return {
    from,
    to,
    insert,
    caret: map(state.start),
    caretEnd: map(state.end),
  };
}

/** A backtick typed over a selection wraps it as code. */
export function wrapCode(state: ComposerState): ComposerEdit | null {
  const { text, start, end } = state;
  if (start === end) return null;
  const selected = text.slice(start, end);
  if (!selected.includes('\n')) {
    return {
      from: start,
      to: end,
      insert: `\`${selected}\``,
      caret: start + 1,
      caretEnd: end + 1,
    };
  }
  const before = start > 0 && text[start - 1] !== '\n' ? '\n' : '';
  const after = end < text.length && text[end] !== '\n' ? '\n' : '';
  const body = selected.replace(/\n$/, '');
  const open = `${before}\`\`\`\n`;
  return {
    from: start,
    to: end,
    insert: `${open}${body}\n\`\`\`${after}`,
    caret: start + open.length,
    caretEnd: start + open.length + body.length,
  };
}

// ---------------------------------------------------------------------------
// Pasting formatted text

const FORMATTING =
  'strong, b, em, i, a[href], ul, ol, h1, h2, h3, h4, h5, h6, blockquote, pre, code, table';
const BLOCKS = new Set([
  'P',
  'DIV',
  'SECTION',
  'ARTICLE',
  'HEADER',
  'FOOTER',
  'MAIN',
  'ASIDE',
  'NAV',
  'FIGURE',
  'FIGCAPTION',
  'DL',
  'DT',
  'DD',
  'ADDRESS',
]);

function safeLink(href: string) {
  try {
    const url = new URL(href);
    return ['http:', 'https:', 'mailto:'].includes(url.protocol)
      ? url.href
      : null;
  } catch {
    return null;
  }
}

function collapse(value: string) {
  return value.replace(/[ \t\r\n\f]+/g, ' ');
}

/** Whether an element is drawn bold or italic by Google Docs-style inline styles. */
function styled(element: HTMLElement) {
  const weight = element.style.fontWeight;
  const bold = weight === 'bold' || Number(weight) >= 600;
  const italic = element.style.fontStyle === 'italic';
  return { bold, italic };
}

function inlineMarkdown(node: Node): string {
  if (node.nodeType === Node.TEXT_NODE) return collapse(node.textContent ?? '');
  if (!(node instanceof HTMLElement)) return '';
  const tag = node.tagName;
  if (tag === 'BR') return '\n';
  if (tag === 'IMG') return node.getAttribute('alt') ?? '';
  const inner = () => Array.from(node.childNodes).map(inlineMarkdown).join('');
  const wrap = (mark: string, value: string) => {
    const content = value.trim();
    if (!content) return value;
    const lead = value.slice(0, value.length - value.trimStart().length);
    const trail = value.slice(value.trimEnd().length);
    return `${lead}${mark}${content}${mark}${trail}`;
  };
  if (tag === 'CODE' || tag === 'KBD' || tag === 'SAMP') {
    const value = collapse(node.textContent ?? '');
    const ticks = value.includes('`') ? '``' : '`';
    return value.trim() ? `${ticks}${value}${ticks}` : value;
  }
  if (tag === 'STRONG' || tag === 'B') {
    // Google Docs wraps a whole copy in <b style="font-weight:normal">.
    const weight = node.style.fontWeight;
    const plain =
      weight === 'normal' || (Number(weight) > 0 && Number(weight) < 600);
    return plain ? inner() : wrap('**', inner());
  }
  if (tag === 'EM' || tag === 'I') return wrap('*', inner());
  if (tag === 'S' || tag === 'DEL' || tag === 'STRIKE')
    return wrap('~~', inner());
  if (tag === 'A') {
    const href = safeLink(node.getAttribute('href') ?? '');
    const label = inner().trim();
    if (!href || !label) return inner();
    return label === href ? href : `[${label}](${href})`;
  }
  if (tag === 'SPAN') {
    const { bold, italic } = styled(node);
    let value = inner();
    if (italic) value = wrap('*', value);
    if (bold) value = wrap('**', value);
    return value;
  }
  return inner();
}

function cleanLines(value: string) {
  return value
    .split('\n')
    .map((line) => line.replace(/[ \t]+$/, ''))
    .join('\n');
}

function preLanguage(element: Element) {
  const source = `${element.className} ${element.querySelector('code')?.className ?? ''}`;
  return /(?:language|lang)-([\w+#.-]+)/.exec(source)?.[1] ?? '';
}

function listMarkdown(list: Element, depth: number): string {
  const ordered = list.tagName === 'OL';
  let number = Number(list.getAttribute('start') ?? '1') || 1;
  const lines: string[] = [];
  for (const child of Array.from(list.children)) {
    if (child.tagName !== 'LI') continue;
    const mark = ordered ? `${number++}.` : '-';
    const indent = ' '.repeat(depth);
    const nested: string[] = [];
    const own: Node[] = [];
    for (const node of Array.from(child.childNodes)) {
      if (
        node instanceof Element &&
        (node.tagName === 'UL' || node.tagName === 'OL')
      )
        nested.push(listMarkdown(node, depth + mark.length + 1));
      else own.push(node);
    }
    const checkbox = child.querySelector(':scope > input[type="checkbox"]');
    const task = checkbox
      ? `[${(checkbox as HTMLInputElement).checked ? 'x' : ' '}] `
      : '';
    const content = own
      .map(inlineMarkdown)
      .join('')
      .replace(/\s*\n\s*/g, ' ')
      .trim();
    lines.push(`${indent}${mark} ${task}${content}`);
    lines.push(...nested.filter(Boolean));
  }
  return lines.join('\n');
}

function tableMarkdown(table: Element): string | null {
  const rows = Array.from(table.querySelectorAll('tr')).map((row) =>
    Array.from(row.querySelectorAll('th, td')).map((cell) =>
      inlineMarkdown(cell)
        .replace(/\s*\n\s*/g, ' ')
        .replace(/\|/g, '\\|')
        .trim(),
    ),
  );
  if (rows.length < 2 || rows.some((row) => row.length !== rows[0].length))
    return null;
  const line = (cells: string[]) => `| ${cells.join(' | ')} |`;
  return [
    line(rows[0]),
    line(rows[0].map(() => '---')),
    ...rows.slice(1).map(line),
  ].join('\n');
}

function blockMarkdown(node: Node, out: string[]) {
  if (node.nodeType === Node.TEXT_NODE) {
    const value = inlineMarkdown(node);
    if (value.trim()) appendInline(out, value);
    return;
  }
  if (!(node instanceof HTMLElement)) return;
  const tag = node.tagName;
  if (['SCRIPT', 'STYLE', 'TEMPLATE', 'HEAD', 'META', 'TITLE'].includes(tag))
    return;
  const heading = /^H([1-6])$/.exec(tag);
  if (heading) {
    const value = inlineMarkdown(node).replace(/\s+/g, ' ').trim();
    if (value) pushBlock(out, `${'#'.repeat(Number(heading[1]))} ${value}`);
    return;
  }
  if (tag === 'UL' || tag === 'OL') {
    const value = listMarkdown(node, 0);
    if (value) pushBlock(out, value);
    return;
  }
  if (tag === 'PRE') {
    const code = (node.textContent ?? '').replace(/\n$/, '');
    pushBlock(out, `\`\`\`${preLanguage(node)}`, code, '```');
    return;
  }
  if (tag === 'BLOCKQUOTE') {
    const inner: string[] = [];
    for (const child of Array.from(node.childNodes))
      blockMarkdown(child, inner);
    const value = cleanLines(inner.join('\n')).trim();
    if (value)
      pushBlock(
        out,
        value
          .split('\n')
          .map((line) => (line ? `> ${line}` : '>'))
          .join('\n'),
      );
    return;
  }
  if (tag === 'TABLE') {
    const value = tableMarkdown(node);
    if (value) pushBlock(out, value);
    else appendInline(out, inlineMarkdown(node));
    return;
  }
  if (tag === 'HR') {
    pushBlock(out, '---');
    return;
  }
  if (tag === 'BR') {
    out.push('');
    return;
  }
  if (BLOCKS.has(tag) || tag === 'BODY' || tag === 'HTML' || tag === 'LI') {
    const hasBlocks = Array.from(node.children).some(
      (child) =>
        BLOCKS.has(child.tagName) ||
        /^(H[1-6]|UL|OL|PRE|BLOCKQUOTE|TABLE|HR)$/.test(child.tagName),
    );
    if (!hasBlocks) {
      const value = inlineMarkdown(node).trim();
      if (value) pushBlock(out, value);
      return;
    }
    for (const child of Array.from(node.childNodes)) blockMarkdown(child, out);
    return;
  }
  appendInline(out, inlineMarkdown(node));
}

function pushBlock(out: string[], ...values: string[]) {
  if (out.length && out.at(-1) !== '') out.push('');
  out.push(...values, '');
}

function appendInline(out: string[], value: string) {
  if (!value.trim()) return;
  if (out.length && out.at(-1) !== '') out[out.length - 1] += value;
  else out.push(value.trimStart());
}

/**
 * Formatted text from a page or document as Markdown, or null when the
 * clipboard's HTML carries no formatting worth keeping (code-editor spans,
 * plain divs): the plain-text copy is then pasted as it is.
 */
export function htmlToMarkdown(html: string): string | null {
  if (!html.trim() || typeof DOMParser === 'undefined') return null;
  const document = new DOMParser().parseFromString(html, 'text/html');
  const body = document.body;
  const styledSpan = Array.from(body.querySelectorAll('span')).some((span) => {
    const { bold, italic } = styled(span);
    return bold || italic;
  });
  if (!body.querySelector(FORMATTING) && !styledSpan) return null;
  // A whole copy from a code editor is one styled block of monospace text.
  if (
    !body.querySelector(
      'pre, code, ul, ol, table, h1, h2, h3, h4, h5, h6, a[href], blockquote',
    ) &&
    /monospace|consolas|courier|menlo|monaco/i.test(body.innerHTML)
  )
    return null;
  const out: string[] = [];
  for (const node of Array.from(body.childNodes)) blockMarkdown(node, out);
  // Browsers write a copy's double and edge spaces as no-break ones; the plain-text copy has plain spaces.
  const markdown = cleanLines(out.join('\n').replace(/\u00a0/g, ' '))
    .replace(/\n{3,}/g, '\n\n')
    .trim();
  return markdown || null;
}

/** Whether a key down is a bare modifier, which never ends an Escape release. */
export function isModifierKey(key: string) {
  return ['Shift', 'Control', 'Alt', 'Meta', 'CapsLock'].includes(key);
}

/**
 * Applies an edit as typing, so the browser's undo takes it back in one step.
 * Without execCommand (a test DOM), the text is set and an input event sent.
 */
export function applyComposerEdit(
  field: HTMLTextAreaElement,
  edit: ComposerEdit,
) {
  field.focus();
  field.setSelectionRange(edit.from, edit.to);
  const typed = () => {
    try {
      return (
        typeof document.execCommand === 'function' &&
        (edit.insert
          ? document.execCommand('insertText', false, edit.insert)
          : edit.from === edit.to || document.execCommand('delete'))
      );
    } catch {
      return false;
    }
  };
  if (!typed()) {
    field.setRangeText(edit.insert, edit.from, edit.to, 'end');
    field.dispatchEvent(new Event('input', { bubbles: true }));
  }
  field.setSelectionRange(edit.caret, edit.caretEnd ?? edit.caret);
}
