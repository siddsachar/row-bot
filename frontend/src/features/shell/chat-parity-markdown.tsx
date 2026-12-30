import {
  createContext,
  Fragment,
  useContext,
  useState,
  type JSX,
  type ReactNode,
} from 'react';
import { KeyRound, Settings } from 'lucide-react';
import { AppLink } from '../../ui/app-link';
import { Hint } from '../../ui/primitives';
import { settingsLink, type SettingsLink } from '../settings/model';
import { ChatLink } from './ChatLink';
import { chatLinkId } from './chat-links';
import { CodeBlock } from './CodeBlock';
import { GuideLink } from './GuideSheet';
import MathTex from './MathTex';
import { SortableTable } from './SortableTable';
import { useOptionalRuntime } from '../../runtime';
import { useNotify } from '../../ui/overlays';
import {
  changeAnswerState,
  useAnswerState,
} from './answer-components/answer-state';

// Underscore emphasis never starts or ends inside a word, so snake_case
// names such as workspace_file_delete stay literal (as in CommonMark).
// Maths (KaTeX), after code spans so `$x$` stays code: $$ … $$, \( … \),
// \[ … \] and $…$. A single $ is maths only where it can't be a price: no
// digit right after the opening $, no space just inside either $, and its
// closing $ on the same line ("$5 and $10" stays text).
// An address may hold balanced brackets, one level deep (…/ISBN_(identifier)).
const INLINE =
  /(`[^`\n]+`|\$\$[^\n]+?\$\$|\\\([^\n]+?\\\)|\\\[[^\n]+?\\\]|(?<![\\$\p{L}\p{N}])\$(?![\s\d$])[^$\n]*?[^\s\\$]\$(?![\p{L}\p{N}$])|\[[^\]\n]+\]\((?!\))[^\s()]*(?:\([^\s()]*\)[^\s()]*)*\)|\*\*[^*\n]+\*\*|(?<![\p{L}\p{N}_])__[^_\n]+__(?![\p{L}\p{N}_])|~~[^~\n]+~~|\*[^*\n]+\*|(?<![\p{L}\p{N}_])_[^_\n]+_(?![\p{L}\p{N}_])|https?:\/\/[^\s<>()]+(?:\([^\s<>()]*\)[^\s<>()]*)*(?<![.,;:!?'"\]]))/gu;
const CITATION = /^\[?\^?(\d{1,3})\]?$/;
/** Where a kept-out key's short note points, so it shows as a chip (V17). */
export const KEPT_OUT_TARGET = '#kept-out';

function safeHref(value: string) {
  try {
    const url = new URL(value, 'https://row-bot.invalid');
    return ['http:', 'https:', 'mailto:'].includes(url.protocol) ? value : null;
  } catch {
    return null;
  }
}

function domain(href: string) {
  try {
    const url = new URL(href);
    return url.protocol === 'mailto:'
      ? url.pathname
      : url.hostname.replace(/^www\./, '');
  } catch {
    return href;
  }
}

/** Domain and path without the scheme or "www.", e.g. example.test/docs. */
function compactHref(href: string) {
  try {
    const url = new URL(href);
    const path = url.pathname === '/' ? '' : url.pathname.replace(/\/$/, '');
    return `${url.hostname.replace(/^www\./, '')}${path}${url.search}`;
  } catch {
    return href;
  }
}

/** A numbered source chip: the number and the domain, full URL on hover. */
function Citation({ number, href }: { number: string; href: string }) {
  return (
    <Hint label={href}>
      <a
        className="citation-chip"
        href={href}
        target="_blank"
        rel="noreferrer noopener"
        aria-label={`Source ${number}: ${domain(href)}`}
      >
        <span className="citation-number" aria-hidden>
          {number}
        </span>
        <span className="citation-domain" aria-hidden>
          {domain(href)}
        </span>
      </a>
    </Hint>
  );
}

/**
 * A Settings row or page Row-Bot linked: a chip with the row's own name that
 * opens it in place, highlighted (the Settings jump).
 */
function SettingsChip({ to, label }: SettingsLink) {
  return (
    <Hint label="Open in Settings">
      <AppLink className="settings-link-chip" to={to}>
        <Settings size={12} aria-hidden />
        <span>{label}</span>
      </AppLink>
    </Hint>
  );
}

/**
 * A link to a place in Row-Bot: a Settings chip, a guide, a Home tab or
 * another chat, all opened in place. A Settings link to a page or row that isn't there reads
 * as its words. Null for any other link.
 */
function inAppLink(words: string, target: string, key: number): ReactNode {
  // A chip has its own look: its words without their bold, code or strike marks.
  const label = words.replace(/(\*\*|__|~~|`)(.+?)\1/g, '$2');
  // A key Row-Bot kept out of the person's message (V17): a quiet chip in its
  // place. It names nothing and opens nothing.
  if (target === KEPT_OUT_TARGET)
    return (
      <span
        key={key}
        className="kept-out-inline"
        title="Row-Bot kept it out of this chat"
      >
        <KeyRound size={12} aria-hidden />
        {label.charAt(0).toUpperCase() + label.slice(1)}
      </span>
    );
  if (/^\/(app-v2\/)?settings\//.test(target)) {
    const place = settingsLink(target);
    return place ? (
      <SettingsChip key={key} {...place} />
    ) : (
      <Fragment key={key}>{label}</Fragment>
    );
  }
  const chat = chatLinkId(target);
  if (chat) return <ChatLink key={key} id={chat} label={label} />;
  if (chat === null) return <Fragment key={key}>{label}</Fragment>;
  if (/^\/docs\/[A-Za-z0-9/_#-]*$/.test(target))
    return <GuideLink key={key} route={target} label={label} />;
  // A model leaves the first slash out at times.
  const home = /^(?:\/app-v2)?\/?(\?tab=[a-z-]+(?:&[A-Za-z0-9=&_-]*)?)$/.exec(
    target,
  );
  if (home)
    return (
      <AppLink key={key} className="settings-link-chip" to={`/${home[1]}`}>
        <span>{label}</span>
      </AppLink>
    );
  return null;
}

/** A maths token's formula and whether it is display maths; null for anything else. */
function mathToken(part: string): { tex: string; display: boolean } | null {
  if (part.length > 4 && part.startsWith('$$') && part.endsWith('$$'))
    return { tex: part.slice(2, -2).trim(), display: true };
  if (part.startsWith('\\(') && part.endsWith('\\)'))
    return { tex: part.slice(2, -2).trim(), display: false };
  if (part.startsWith('\\[') && part.endsWith('\\]'))
    return { tex: part.slice(2, -2).trim(), display: true };
  if (part.length > 2 && part.startsWith('$') && part.endsWith('$'))
    return { tex: part.slice(1, -1), display: false };
  return null;
}

/** Set while the text is a file's, not a message's (`FileMarkdown`). */
export const ReadingFile = createContext(false);

/**
 * A link that isn't to the web: to a place in Row-Bot, or relative to the
 * page. A file never leads there, so in one it is only its words.
 */
function InMessage({
  words,
  children,
}: {
  words: ReactNode;
  children: ReactNode;
}) {
  return <>{useContext(ReadingFile) ? words : children}</>;
}

function inline(text: string, links = true): ReactNode[] {
  return text.split(INLINE).map((part, index) => {
    if (!part) return null;
    if (part.startsWith('`') && part.endsWith('`'))
      return <code key={index}>{part.slice(1, -1)}</code>;
    const math = mathToken(part);
    if (math?.tex) return <MathTex key={index} {...math} />;
    const link =
      /^\[([^\]]+)\]\(((?!\))[^\s()]*(?:\([^\s()]*\)[^\s()]*)*)\)$/.exec(part);
    if (link && !links)
      return <Fragment key={index}>{inline(link[1], false)}</Fragment>;
    if (link) {
      const place = inAppLink(link[1], link[2], index);
      if (place)
        return (
          <InMessage key={index} words={inline(link[1], false)}>
            {place}
          </InMessage>
        );
      const href = safeHref(link[2]);
      const citation = CITATION.exec(link[1].trim());
      if (href && citation && /^https?:/i.test(href))
        return <Citation key={index} number={citation[1]} href={href} />;
      if (!href) return <Fragment key={index}>{part}</Fragment>;
      const anchor = (
        <a
          key={index}
          href={href}
          target="_blank"
          rel="noreferrer noopener"
          title={domain(href)}
        >
          {inline(link[1], false)}
        </a>
      );
      return /^(?:https?:\/\/|mailto:)/i.test(href) ? (
        anchor
      ) : (
        <InMessage key={index} words={inline(link[1], false)}>
          {anchor}
        </InMessage>
      );
    }
    if (links && /^https?:\/\//i.test(part)) {
      // A bare URL is a source: a compact chip, the full address on hover.
      const href = safeHref(part);
      return href ? (
        <Hint key={index} label={href}>
          <a
            className="citation-chip"
            data-kind="link"
            href={href}
            target="_blank"
            rel="noreferrer noopener"
          >
            <span className="citation-domain">{compactHref(href)}</span>
          </a>
        </Hint>
      ) : (
        <Fragment key={index}>{part}</Fragment>
      );
    }
    if (
      (part.startsWith('**') && part.endsWith('**')) ||
      (part.startsWith('__') && part.endsWith('__'))
    )
      return <strong key={index}>{inline(part.slice(2, -2), links)}</strong>;
    if (part.startsWith('~~') && part.endsWith('~~'))
      return <del key={index}>{inline(part.slice(2, -2), links)}</del>;
    if (
      (part.startsWith('*') && part.endsWith('*')) ||
      (part.startsWith('_') && part.endsWith('_'))
    )
      return <em key={index}>{inline(part.slice(1, -1), links)}</em>;
    return <Fragment key={index}>{part}</Fragment>;
  });
}

function cells(line: string) {
  const source = line
    .trim()
    .replace(/^\|/, '')
    .replace(/(?<!\\)\|$/, '');
  const result: string[] = [];
  let value = '';
  for (let index = 0; index < source.length; index++) {
    if (source[index] === '\\' && source[index + 1] === '|') {
      value += '|';
      index++;
    } else if (source[index] === '|') {
      result.push(value.trim());
      value = '';
    } else {
      value += source[index];
    }
  }
  result.push(value.trim());
  return result;
}

function tableColumns(lines: string[], index: number) {
  if (index + 1 >= lines.length || !lines[index].includes('|')) return 0;
  const header = cells(lines[index]);
  const divider = cells(lines[index + 1]);
  return header.length >= 2 &&
    header.length === divider.length &&
    divider.every((cell) => /^:?-{3,}:?$/.test(cell))
    ? header.length
    : 0;
}

// What an answer component's placeholder says while its reply streams in.
const PENDING: Record<string, string> = {
  'rowbot-table': 'Preparing a table…',
  'rowbot-chart': 'Preparing a chart…',
  'rowbot-checklist': 'Preparing a checklist…',
  'rowbot-figures': 'Preparing figures…',
  'rowbot-progress': 'Preparing progress…',
  'rowbot-choices': 'Preparing choices…',
  'rowbot-visual': 'Drawing a visual…',
  'rowbot-ui': 'Drawing an interface…',
};

type TaskOwner = { conversationId?: string; blockId: string };

// A task list item: "- [ ] open" or "- [x] done".
const TASK = /^\[([ xX])\]\s+(.+)$/;

/**
 * A task from a Markdown task list, as a real checkbox the person can tick.
 * The tick is theirs: it changes what they see, never the answer's text.
 */
function TaskItem({
  done,
  text,
  id,
  tasks,
  children,
}: {
  done: boolean;
  text: string;
  /** Items nested under this one. */
  children?: ReactNode;
  /** The item's place in its block: "task-<line>". */
  id: string;
  tasks?: TaskOwner;
}) {
  const controller = useOptionalRuntime()?.controller;
  const notify = useNotify();
  const state = useAnswerState(controller, tasks?.conversationId);
  const [local, setLocal] = useState<boolean | null>(null);
  const kept = tasks ? state.ticks[tasks.blockId]?.[id] : undefined;
  // One ticked before its reply was saved shows as saved from then on.
  const checked = (tasks ? kept : local) ?? done;
  async function tick(value: boolean) {
    if (!tasks) return setLocal(value);
    const saved = await changeAnswerState(controller, tasks.conversationId, {
      block_id: tasks.blockId,
      item_id: id,
      done: value,
    });
    if (!saved) notify('Couldn’t save that tick. Try again.', 'warning');
  }
  return (
    <li className="task-item" data-done={checked ? 'true' : undefined}>
      <label>
        <input
          type="checkbox"
          checked={checked}
          onChange={(event) => void tick(event.currentTarget.checked)}
        />
        <span>{inline(text)}</span>
      </label>
      {children}
    </li>
  );
}

const DISPLAY_FENCES: [string, string][] = [
  ['$$', '$$'],
  ['\\[', '\\]'],
];

/**
 * Display maths that starts this line: "$$ … $$" or "\[ … \]" alone on one
 * line, or opened on this line and closed at the end of a later one. Null
 * until it is closed, so a formula still streaming in reads as text.
 */
function displayMath(
  lines: string[],
  index: number,
): { tex: string; next: number } | null {
  const first = lines[index].trim();
  for (const [open, close] of DISPLAY_FENCES) {
    if (!first.startsWith(open)) continue;
    const rest = first.slice(open.length);
    if (rest.length >= close.length && rest.endsWith(close)) {
      const tex = rest.slice(0, -close.length).trim();
      // "$$a$$ and $$b$$" is text with maths in it, not one display block.
      return tex && !tex.includes(open) ? { tex, next: index + 1 } : null;
    }
    const body = [rest];
    for (let end = index + 1; end < lines.length; end++) {
      const line = lines[end].trim();
      if (line.endsWith(close)) {
        body.push(line.slice(0, -close.length));
        const tex = body.join('\n').trim();
        return tex ? { tex, next: end + 1 } : null;
      }
      // Display maths has no blank lines or code in it: this was text.
      if (!line || line.startsWith('```')) return null;
      body.push(lines[end]);
    }
    return null;
  }
  return null;
}

// A line that shows nothing: blank, a lone hard break ("\"), or quote
// markers with nothing in them (">", "> >").
const SHOWS_NOTHING = /^[\s>]*\\?\s*$/;
// The most of those in a row that are kept (U4).
const MOST_EMPTY_LINES = 2;

/**
 * The lines as they render: a run of more than two lines that show nothing
 * keeps two, so a reply of hundreds of blank hard breaks can't fill the
 * screen with empty space. Code keeps every line; the stored text is
 * unchanged.
 */
function withoutBlankRuns(lines: string[]) {
  const kept: string[] = [];
  let fenced = false;
  let run = 0;
  for (const line of lines) {
    if (line.trimStart().startsWith('```')) fenced = !fenced;
    run = !fenced && SHOWS_NOTHING.test(line) ? run + 1 : 0;
    if (run <= MOST_EMPTY_LINES) kept.push(line);
  }
  return kept;
}

/** A quote's lines without the empty ones it starts or ends with. */
function quoteLines(lines: string[]) {
  const shown = lines.map((line) => (SHOWS_NOTHING.test(line) ? '' : line));
  let start = 0;
  let end = shown.length;
  while (start < end && !shown[start]) start++;
  while (end > start && !shown[end - 1]) end--;
  return shown.slice(start, end);
}

/**
 * One line's inline Markdown (bold, italics, code, maths) and nothing else:
 * no blocks, and a link shows as its words, so the line stays in its card.
 */
const LIST_ITEM = /^(\s*)(?:([-*+])|(\d+)[.)])\s+(.+)$/;

type ListNode = {
  ordered: boolean;
  start: number;
  indent: number;
  line: number;
  items: ListEntry[];
};
type ListEntry = { line: number; text: string[]; lists: ListNode[] };

function indentWidth(line: string) {
  return /^\s*/.exec(line.replaceAll('\t', '    '))![0].length;
}

/**
 * A list from its first line: deeper items nest under the item above, an
 * indented line that is no item goes on with the item it follows, and a
 * blank or less-indented line ends it.
 */
function parseList(lines: string[], index: number) {
  const first = LIST_ITEM.exec(lines[index])!;
  const list = (match: RegExpExecArray, line: number): ListNode => ({
    ordered: Boolean(match[3]),
    start: Number(match[3] ?? 1),
    indent: indentWidth(match[1]),
    line,
    items: [],
  });
  const root = list(first, index);
  const stack = [root];
  while (index < lines.length) {
    const line = lines[index];
    const match = LIST_ITEM.exec(line);
    if (!match) {
      const top = stack.at(-1)!;
      const item = top.items.at(-1);
      if (item && line.trim() && indentWidth(line) > top.indent) {
        item.text.push(line.trim());
        index++;
        continue;
      }
      break;
    }
    const indent = indentWidth(match[1]);
    const ordered = Boolean(match[3]);
    while (stack.length > 1 && indent < stack.at(-1)!.indent) stack.pop();
    let top = stack.at(-1)!;
    if (stack.length === 1 && indent <= root.indent && ordered !== root.ordered)
      break;
    if (indent > top.indent && top.items.length) {
      const child = list(match, index);
      top.items.at(-1)!.lists.push(child);
      stack.push(child);
      top = child;
    } else if (ordered !== top.ordered && stack.length > 1) {
      // The other kind of list at the same depth: a new list under the same item.
      stack.pop();
      const child = list(match, index);
      stack.at(-1)!.items.at(-1)!.lists.push(child);
      stack.push(child);
      top = child;
    }
    top.items.push({ line: index, text: [match[4]], lists: [] });
    index++;
  }
  return { root, next: index };
}

function ListBlock({ list, tasks }: { list: ListNode; tasks?: TaskOwner }) {
  let hasTasks = false;
  const items = list.items.map((item) => {
    const task = TASK.exec(item.text[0]);
    hasTasks ||= Boolean(task);
    const nested = item.lists.map((child) => (
      <ListBlock list={child} tasks={tasks} key={`list-${child.line}`} />
    ));
    const content = item.text.map((text, textIndex) => (
      <Fragment key={textIndex}>
        {textIndex > 0 && <br />}
        {(textIndex > 0 || !task) && inline(text)}
      </Fragment>
    ));
    return task ? (
      <TaskItem
        key={item.line}
        id={`task-${item.line}`}
        done={task[1] !== ' '}
        text={task[2]}
        tasks={tasks}
      >
        {item.text.length > 1 && content.slice(1)}
        {nested}
      </TaskItem>
    ) : (
      <li key={item.line}>
        {content}
        {nested}
      </li>
    );
  });
  const className = hasTasks ? 'task-list' : undefined;
  // A list split by a paragraph goes on from its own first number.
  return list.ordered ? (
    <ol start={list.start} className={className}>
      {items}
    </ol>
  ) : (
    <ul className={className}>{items}</ul>
  );
}

export function SafeInlineMarkdown({ text }: { text: string }) {
  return <>{inline(text, false)}</>;
}

/**
 * A deliberately small, text-only Markdown projection. React owns escaping;
 * raw HTML is never parsed and only allow-listed link protocols become links.
 */
export default function SafeMarkdown({
  text,
  copyText,
  streaming = false,
  tasks,
}: {
  /** Where this block's task-list ticks are kept; without it they stay on screen only. */
  tasks?: { conversationId?: string; blockId: string };
  text: string;
  copyText?: (value: string) => Promise<boolean>;
  /** The reply is still arriving: an answer component's fence shows as a placeholder. */
  streaming?: boolean;
}) {
  const lines = withoutBlankRuns(text.replaceAll('\r\n', '\n').split('\n'));
  const blocks: ReactNode[] = [];
  let index = 0;
  while (index < lines.length) {
    const line = lines[index];
    // Keys use the start line so a streaming block keeps its identity.
    const start = index;
    if (!line.trim()) {
      index++;
      continue;
    }
    if (line.trimStart().startsWith('```')) {
      const language = line.trim().slice(3).trim();
      const content: string[] = [];
      index++;
      while (
        index < lines.length &&
        !lines[index].trimStart().startsWith('```')
      )
        content.push(lines[index++]);
      if (index < lines.length) index++;
      if (streaming && language === 'rowbot-ui') {
        // An interface still being written: the card it will fill, drawn quietly.
        blocks.push(
          <div className="genui-pending" role="status" key={`code-${start}`}>
            <span>{PENDING[language]}</span>
            <i aria-hidden />
            <i aria-hidden />
            <i aria-hidden />
          </div>,
        );
        continue;
      }
      if (streaming && language.startsWith('rowbot-')) {
        // A component still being written: its block shows once the reply is saved.
        blocks.push(
          <p className="answer-pending" role="status" key={`code-${start}`}>
            {PENDING[language] ?? 'Preparing…'}
          </p>,
        );
        continue;
      }
      blocks.push(
        <CodeBlock
          copyText={copyText}
          language={language}
          text={content.join('\n')}
          key={`code-${start}`}
        />,
      );
      continue;
    }
    const math = displayMath(lines, index);
    if (math) {
      blocks.push(
        <div className="math-block" key={`math-${start}`}>
          <MathTex tex={math.tex} display />
        </div>,
      );
      index = math.next;
      continue;
    }
    const heading = /^(#{1,6})\s+(.+)$/.exec(line);
    if (heading) {
      const level = heading[1].length;
      const Heading = `h${level}` as keyof JSX.IntrinsicElements;
      blocks.push(
        <Heading key={`heading-${start}`}>{inline(heading[2])}</Heading>,
      );
      index++;
      continue;
    }
    if (/^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)) {
      blocks.push(<hr key={`rule-${start}`} />);
      index++;
      continue;
    }
    if (line.trimStart().startsWith('>')) {
      const raw: string[] = [];
      while (index < lines.length && lines[index].trimStart().startsWith('>'))
        raw.push(lines[index++].trimStart().replace(/^>\s?/, ''));
      // A quote of nothing but empty lines shows nothing, not an empty bar.
      const quote = quoteLines(raw);
      if (!quote.length) continue;
      blocks.push(
        <blockquote key={`quote-${start}`}>
          {quote.map((item, quoteIndex) => (
            <Fragment key={quoteIndex}>
              {quoteIndex > 0 && <br />}
              {inline(item)}
            </Fragment>
          ))}
        </blockquote>,
      );
      continue;
    }
    if (LIST_ITEM.test(line)) {
      const { root, next } = parseList(lines, index);
      blocks.push(
        <ListBlock
          list={root}
          tasks={tasks?.blockId ? tasks : undefined}
          key={`list-${start}`}
        />,
      );
      index = next;
      continue;
    }
    if (tableColumns(lines, index)) {
      const headers = cells(line);
      index += 2;
      const rows: string[][] = [];
      while (
        index < lines.length &&
        lines[index].trim() &&
        lines[index].includes('|') &&
        cells(lines[index]).length === headers.length
      )
        rows.push(cells(lines[index++]));
      blocks.push(
        <SortableTable
          headers={headers}
          rows={rows}
          renderCell={inline}
          copyText={copyText}
          key={`table-${start}`}
        />,
      );
      continue;
    }
    const paragraph = [line];
    index++;
    while (
      index < lines.length &&
      lines[index].trim() &&
      !lines[index].trimStart().startsWith('```') &&
      !displayMath(lines, index) &&
      !/^(#{1,6})\s+/.test(lines[index]) &&
      !/^\s*(?:[-*+]\s+|\d+[.)]\s+|>)/.test(lines[index]) &&
      !tableColumns(lines, index)
    )
      paragraph.push(lines[index++]);
    blocks.push(
      <p key={`paragraph-${start}`}>
        {paragraph.map((item, paragraphIndex) => (
          <Fragment key={paragraphIndex}>
            {paragraphIndex > 0 && <br />}
            {inline(item)}
          </Fragment>
        ))}
      </p>,
    );
  }
  return <>{blocks}</>;
}
