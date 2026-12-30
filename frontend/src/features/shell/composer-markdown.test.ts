import { describe, expect, it } from 'vitest';
import {
  enterEdit,
  htmlToMarkdown,
  KEEP,
  tabEdit,
  wrapCode,
  type ComposerEdit,
  type ComposerState,
} from './composer-markdown';

/** "|" marks the caret; "«" and "»" mark a selection. */
function state(marked: string): ComposerState {
  if (marked.includes('«')) {
    const start = marked.indexOf('«');
    const end = marked.indexOf('»') - 1;
    return { text: marked.replace('«', '').replace('»', ''), start, end };
  }
  const caret = marked.indexOf('|');
  return { text: marked.replace('|', ''), start: caret, end: caret };
}

function apply(
  marked: string,
  rule: (value: ComposerState) => ComposerEdit | typeof KEEP | null,
) {
  const before = state(marked);
  const edit = rule(before);
  if (edit === null || edit === KEEP) return edit;
  const text =
    before.text.slice(0, edit.from) + edit.insert + before.text.slice(edit.to);
  const end = edit.caretEnd ?? edit.caret;
  return end === edit.caret
    ? text.slice(0, edit.caret) + '|' + text.slice(edit.caret)
    : text.slice(0, edit.caret) +
        '«' +
        text.slice(edit.caret, end) +
        '»' +
        text.slice(end);
}

const enter = (marked: string) => apply(marked, enterEdit);
const tab = (marked: string) => apply(marked, (value) => tabEdit(value, false));
const shiftTab = (marked: string) =>
  apply(marked, (value) => tabEdit(value, true));

describe('Enter in a list', () => {
  it('continues bullets, numbers and task boxes', () => {
    expect(enter('- milk|')).toBe('- milk\n- |');
    expect(enter('* milk|')).toBe('* milk\n* |');
    expect(enter('1. one|')).toBe('1. one\n2. |');
    expect(enter('9) nine|')).toBe('9) nine\n10) |');
    expect(enter('- [x] done|')).toBe('- [x] done\n- [ ] |');
    expect(enter('  - nested|')).toBe('  - nested\n  - |');
  });

  it('moves the text after the caret into the new item', () => {
    expect(enter('- milk| eggs')).toBe('- milk\n- |eggs');
  });

  it('ends the list on an empty item, or outdents a nested one', () => {
    expect(enter('- milk\n- |')).toBe('- milk\n|');
    expect(enter('1. one\n   - |')).toBe('1. one\n- |');
    expect(enter('1. one\n   1. a\n      1. |')).toBe(
      '1. one\n   1. a\n   2. |',
    );
  });

  it('leaves a plain line, a caret inside the marker or a selection alone', () => {
    expect(enter('hello|')).toBeNull();
    expect(enter('-| milk')).toBeNull();
    expect(enter('- «mi»lk')).toBeNull();
  });
});

describe('Enter and code blocks', () => {
  it('opens a block with its closing fence', () => {
    expect(enter('```|')).toBe('```\n|\n```');
    expect(enter('Look:\n```ts|')).toBe('Look:\n```ts\n|\n```');
  });

  it('adds lines inside a block, keeping their indent', () => {
    expect(enter('```\nif x:|\n```')).toBe('```\nif x:\n|\n```');
    expect(enter('```\n    return 1|\n```')).toBe(
      '```\n    return 1\n    |\n```',
    );
    expect(enter('```\n- not a list|\n```')).toBe('```\n- not a list\n|\n```');
  });

  it('leaves the block from its empty last line', () => {
    expect(enter('```\ncode\n|\n```')).toBe('```\ncode\n```\n|');
    expect(enter('```\ncode\n|\n```\nafter')).toBe('```\ncode\n```\n|after');
    // A block with nothing in it yet keeps the line.
    expect(enter('```\n|\n```')).toBe('```\n\n|\n```');
  });

  it('does not reopen a closed fence', () => {
    expect(enter('```\ncode\n```|')).toBeNull();
  });
});

describe('Tab and Shift+Tab', () => {
  it('nests an item under the one above and restarts its numbers', () => {
    expect(tab('- milk\n- eggs|')).toBe('- milk\n  - eggs|');
    expect(tab('1. one\n2. two|')).toBe('1. one\n   1. two|');
    expect(tab('1. one\n   1. a\n2. b|')).toBe('1. one\n   1. a\n   2. b|');
  });

  it('keeps Tab on a first item, without a change', () => {
    expect(tab('- milk|')).toBe(KEEP);
  });

  it('outdents, continuing the outer numbers', () => {
    expect(shiftTab('1. one\n   1. a|')).toBe('1. one\n2. a|');
    expect(shiftTab('- milk\n  - eggs|')).toBe('- milk\n- eggs|');
  });

  it('lets Tab move focus away from plain text and top-level items', () => {
    expect(tab('hello|')).toBeNull();
    expect(shiftTab('- milk|')).toBeNull();
  });

  it('nests every selected item', () => {
    expect(tab('- a\n«- b\n- c»')).toBe('- a\n«  - b\n  - c»');
  });

  it('indents code by two spaces', () => {
    expect(tab('```\nx = 1|\n```')).toBe('```\nx = 1  |\n```');
    expect(shiftTab('```\n  x = 1|\n```')).toBe('```\nx = 1|\n```');
    expect(tab('```\n«a\nb»\n```')).toBe('```\n«  a\n  b»\n```');
  });
});

describe('A backtick over a selection', () => {
  it('wraps it as inline code or a fenced block', () => {
    expect(apply('run «npm test» now', wrapCode)).toBe('run `«npm test»` now');
    expect(apply('see «a\nb»', wrapCode)).toBe('see \n```\n«a\nb»\n```');
    expect(apply('caret|', wrapCode)).toBeNull();
  });
});

describe('Pasting formatted text', () => {
  it('keeps headings, emphasis, links and nested lists as Markdown', () => {
    expect(
      htmlToMarkdown(
        '<h2>Plan</h2><p>Ship <strong>today</strong>, <em>not</em> later. See <a href="https://example.com/notes">the notes</a>.</p>' +
          '<ul><li>One<ul><li>Inner</li></ul></li><li>Two</li></ul><ol start="3"><li>Three</li><li>Four</li></ol>',
      ),
    ).toBe(
      '## Plan\n\nShip **today**, *not* later. See [the notes](https://example.com/notes).\n\n' +
        '- One\n  - Inner\n- Two\n\n3. Three\n4. Four',
    );
  });

  it('keeps code, quotes and tables', () => {
    expect(
      htmlToMarkdown(
        '<p>Run <code>npm test</code></p><pre class="language-ts"><code>const a = 1;\n  return a;</code></pre>' +
          '<blockquote><p>Quoted</p></blockquote>' +
          '<table><tr><th>Name</th><th>Size</th></tr><tr><td>a</td><td>1</td></tr></table>',
      ),
    ).toBe(
      'Run `npm test`\n\n```ts\nconst a = 1;\n  return a;\n```\n\n> Quoted\n\n' +
        '| Name | Size |\n| --- | --- |\n| a | 1 |',
    );
  });

  it('gives plain spaces where a browser wrote no-break ones', () => {
    expect(
      htmlToMarkdown(
        '<p>&nbsp;Two&nbsp; spaces,<span class="Apple-converted-space">&nbsp;</span><strong>&nbsp;bold</strong>&nbsp;</p>' +
          '<p>Run <code>npm&nbsp;test</code><br>&nbsp;then</p><pre>if a:\n&nbsp;&nbsp;b</pre>',
      ),
    ).toBe(
      'Two  spaces,  **bold**\n\nRun `npm test`\n then\n\n```\nif a:\n  b\n```',
    );
  });

  it('reads Google Docs bold and italic spans, not its normal-weight wrapper', () => {
    expect(
      htmlToMarkdown(
        '<b style="font-weight:normal" id="docs-internal-guid"><p><span>Plain </span><span style="font-weight:700">bold</span><span style="font-style:italic"> slanted</span></p></b>',
      ),
    ).toBe('Plain **bold** *slanted*');
  });

  it('drops unsafe links and scripts', () => {
    expect(
      htmlToMarkdown(
        '<p><strong>Hi</strong> <a href="javascript:alert(1)">there</a></p><script>bad()</script>',
      ),
    ).toBe('**Hi** there');
  });

  it('leaves unformatted HTML and code-editor copies to the plain text', () => {
    expect(htmlToMarkdown('<div><span>just text</span></div>')).toBeNull();
    expect(
      htmlToMarkdown(
        '<div style="font-family: Consolas, monospace"><div><span style="color:#569cd6">const</span> <b>x</b></div></div>',
      ),
    ).toBeNull();
    expect(htmlToMarkdown('')).toBeNull();
  });
});
