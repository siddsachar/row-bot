import { resolveLanguage } from './syntax-languages';

/*
 * A person's own file, or one a tool made, comes without a type of its own:
 * Row-Bot never takes a file's word for what it is. Its name says that it may
 * be text, and its bytes, read here, that it is.
 */

/** Text previews stay bounded; larger files keep the download card. */
export const TEXT_LIMIT = 256 * 1024;

/** Text that no bundled grammar colours. */
const PLAIN = new Set(
  (
    'txt text log csv tsv rst adoc org tex bib srt vtt ics cfg conf cnf ' +
    'properties env gitignore gitattributes editorconfig dockerignore lock ' +
    'bat cmd fish pl vue svelte mdx proto tf hcl gradle cmake makefile ' +
    'readme license licence changelog notice authors'
  ).split(' '),
);
/** Pages and drawings a browser would run: they stay download-only, never shown even as source. */
const ACTIVE = new Set(['html', 'htm', 'xhtml', 'svg']);

/** Whether a file opens in the viewer as text, by its name; its media type only ever says no. */
export function opensAsText(name: string, mime = ''): boolean {
  if (/^(?:text\/html|application\/xhtml\+xml|image\/)/i.test(mime))
    return false;
  const base = name.trim().toLowerCase();
  const kind = base.slice(base.lastIndexOf('.') + 1);
  return !ACTIVE.has(kind) && (PLAIN.has(kind) || !!resolveLanguage(kind));
}

/**
 * A file's words, or null when it isn't text: UTF-8, UTF-16 with its mark,
 * and what Windows programs save as "ANSI" (a CSV from a spreadsheet).
 */
export async function readText(file: Blob): Promise<string | null> {
  const bytes = await file.arrayBuffer();
  const [first, second] = new Uint8Array(bytes, 0, Math.min(2, file.size));
  const wide =
    first === 0xff && second === 0xfe
      ? 'utf-16le'
      : first === 0xfe && second === 0xff
        ? 'utf-16be'
        : '';
  let text: string;
  try {
    text = new TextDecoder(wide || 'utf-8', { fatal: true }).decode(bytes);
  } catch {
    if (wide) return null;
    text = new TextDecoder('windows-1252').decode(bytes);
  }
  return text.includes('\0') ? null : text;
}
