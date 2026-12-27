import SafeMarkdown from './chat-parity-markdown';

// Code spans first, so what they hold is left alone. An address may hold
// balanced brackets, one level deep, and have a title after it.
const ADDRESS =
  '\\(\\s*<?([^\\s()<>]*(?:\\([^\\s()]*\\)[^\\s()<>]*)*)>?(?:\\s+(?:"[^"\\n]*"|\'[^\'\\n]*\'))?\\s*\\)';
const PICTURE = new RegExp(
  `(\`[^\`\\n]+\`)|(\\[)?!\\[([^\\]\\n]*)\\]${ADDRESS}`,
  'g',
);
const LINK = new RegExp(
  `(\`[^\`\\n]+\`)|(?<!!)\\[([^\\]\\n]+)\\]${ADDRESS}`,
  'g',
);
const ON_THE_WEB = /^(?:https?:\/\/|mailto:)/i;

/**
 * A file's Markdown as this app can show it. A picture is never loaded: it
 * shows as its words, a link to it when it is on the web. A link to another
 * file, or to a place in the page, leads nowhere from here, and must never be
 * read as a place in Row-Bot: it shows as its words too.
 */
function forReading(text: string) {
  let fenced = false;
  return text
    .split('\n')
    .map((line) => {
      if (line.trimStart().startsWith('```')) {
        fenced = !fenced;
        return line;
      }
      if (fenced) return line;
      return line
        .replace(
          PICTURE,
          (whole, code?: string, inLink?: string, alt = '', address = '') => {
            if (code) return whole;
            const words = alt.trim() || 'Picture';
            if (inLink) return `[${words}`;
            return ON_THE_WEB.test(address) ? `[${words}](${address})` : words;
          },
        )
        .replace(LINK, (whole, code?: string, words = '', address = '') => {
          if (code) return whole;
          return ON_THE_WEB.test(address) ? `[${words}](${address})` : words;
        });
    })
    .join('\n');
}

/** A Markdown file as it reads, with the chat's own safe Markdown: no raw HTML. */
export function FileMarkdown({ text }: { text: string }) {
  return <SafeMarkdown text={forReading(text)} />;
}
