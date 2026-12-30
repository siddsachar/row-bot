import { useEffect, useState, type ReactNode } from 'react';
import { Code, Download, WrapText } from 'lucide-react';
import { CopyGlyph, IconButton } from '../../ui/primitives';
import type { Token } from './syntax';
import { languageLabel, resolveLanguage } from './syntax-languages';
import { copyUnavailableMessage } from '../../platform/clipboard';
import { saveProblem, textBase64, useSaveFile } from './save-file';

export { languageForFile } from './syntax-languages';

/** Highlighting is skipped for very large blocks; they stay plain text. */
const HIGHLIGHT_LIMIT = 200_000;

function fontStyle(value = 0) {
  return {
    fontStyle: value & 1 ? 'italic' : undefined,
    fontWeight: value & 2 ? 600 : undefined,
    textDecoration: value & 4 ? 'underline' : undefined,
  } as const;
}

/**
 * A fenced code block: language label, wrap, download and copy, with lazily
 * loaded syntax colours. Until the grammar arrives (or when the language is
 * not bundled) the exact source shows as plain text, so nothing shifts.
 */
export function CodeBlock({
  language,
  text,
  copyText,
  title,
  download: fileDownload,
  rendered,
}: {
  language: string;
  text: string;
  copyText?: (value: string) => Promise<boolean>;
  /** A visible name for the block, such as an attached file's name. */
  title?: string;
  /** A file's own save, in place of saving this text: a file shown here has one download, its own bytes. */
  download?: { label: string; save: () => void };
  /** The text as it reads (a Markdown file), shown first; "Show as text" turns to its source. */
  rendered?: ReactNode;
}) {
  const [status, setStatus] = useState('');
  const [asText, setAsText] = useState(false);
  const showRendered = rendered !== undefined && !asText;
  const saveFile = useSaveFile();
  const [copied, setCopied] = useState(false);
  const [wrap, setWrap] = useState(false);
  const [highlighted, setHighlighted] = useState<{
    source: string;
    language: string;
    lines: Token[][];
  } | null>(null);
  const known = resolveLanguage(language);
  useEffect(() => {
    if (!known || text.length > HIGHLIGHT_LIMIT || showRendered) return;
    let active = true;
    // Streaming text changes often; highlight once it pauses briefly.
    const timer = window.setTimeout(() => {
      void import('./syntax')
        .then((module) => module.highlight(text, language))
        .then((lines) => {
          if (active && lines)
            setHighlighted({ source: text, language, lines });
        })
        .catch(() => undefined);
    }, 120);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [known, language, text, showRendered]);
  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(false), 1600);
    return () => window.clearTimeout(timer);
  }, [copied]);
  const lines =
    highlighted?.source === text && highlighted.language === language
      ? highlighted.lines
      : null;
  const extension = /^[A-Za-z0-9_+-]{1,20}$/.test(language)
    ? language.toLowerCase()
    : 'txt';
  async function copy() {
    try {
      const ok = await (copyText ?? (async () => false))(text);
      setCopied(ok);
      setStatus(ok ? 'Code copied.' : copyUnavailableMessage());
    } catch {
      setStatus('Code could not be copied.');
    }
  }
  async function download() {
    if (!saveFile) return;
    const name =
      title && /^[\w .-]{1,80}$/.test(title) ? title : `code.${extension}`;
    const result = await saveFile({
      kind: 'content',
      name,
      content_base64: textBase64(text),
    });
    setStatus(saveProblem(result, 'the code'));
  }

  return (
    <figure
      className="code-block"
      data-wrap={wrap ? 'true' : undefined}
      data-highlighted={lines ? 'true' : undefined}
      data-rendered={showRendered ? 'true' : undefined}
    >
      <figcaption className="code-block-header">
        <span className="code-block-language">
          {title ?? languageLabel(language)}
        </span>
        <span className="code-block-actions">
          {rendered !== undefined && (
            <IconButton
              size="sm"
              label="Show as text"
              pressed={asText}
              onClick={() => setAsText((value) => !value)}
            >
              <Code size={15} aria-hidden />
            </IconButton>
          )}
          {!showRendered && (
            <IconButton
              size="sm"
              label="Wrap lines"
              pressed={wrap}
              onClick={() => setWrap((value) => !value)}
            >
              <WrapText size={15} aria-hidden />
            </IconButton>
          )}
          {fileDownload ? (
            <IconButton
              size="sm"
              label={fileDownload.label}
              onClick={fileDownload.save}
            >
              <Download size={15} aria-hidden />
            </IconButton>
          ) : (
            saveFile && (
              <IconButton
                size="sm"
                label="Download code"
                onClick={() => void download()}
              >
                <Download size={15} aria-hidden />
              </IconButton>
            )
          )}
          <IconButton size="sm" label="Copy code" onClick={() => void copy()}>
            <CopyGlyph copied={copied} />
          </IconButton>
        </span>
      </figcaption>
      {showRendered ? (
        <div className="code-block-rendered message-text" tabIndex={0}>
          {rendered}
        </div>
      ) : (
        <pre className="code-sample" tabIndex={0}>
          <code data-language={language || undefined}>
            {lines
              ? lines.map((line, index) => (
                  <span className="code-line" key={index}>
                    {line.map((token, part) => (
                      <span
                        key={part}
                        style={{
                          color: token.color,
                          ...fontStyle(token.fontStyle),
                        }}
                      >
                        {token.content}
                      </span>
                    ))}
                    {index < lines.length - 1 ? '\n' : ''}
                  </span>
                ))
              : text}
          </code>
        </pre>
      )}
      {status && (
        <small role="status" className="code-block-status">
          {status}
        </small>
      )}
    </figure>
  );
}
