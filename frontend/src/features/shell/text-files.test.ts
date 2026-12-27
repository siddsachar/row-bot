import { expect, it } from 'vitest';
import { opensAsText, readText } from './text-files';

it.each([
  ['plan.md', ''],
  ['notes.TXT', 'application/octet-stream'],
  ['script.py', 'text/x-python'],
  ['sales.csv', 'application/vnd.ms-excel'],
  ['Dockerfile', ''],
  ['.gitignore', ''],
])('%s opens as text', (name, mime) => {
  expect(opensAsText(name, mime)).toBe(true);
});

it.each([
  ['page.html', ''],
  ['page.htm', 'application/octet-stream'],
  ['notes.txt', 'text/html'],
  ['drawing.svg', ''],
  ['report.docx', ''],
  ['archive.zip', ''],
  ['file', ''],
  ['', ''],
])('%s (%s) keeps its download only', (name, mime) => {
  expect(opensAsText(name, mime)).toBe(false);
});

const words = 'Café – naïve';
it.each([
  ['UTF-8', [...new TextEncoder().encode(words)]],
  [
    'UTF-8 with its mark',
    [0xef, 0xbb, 0xbf, ...new TextEncoder().encode(words)],
  ],
  [
    'UTF-16 with its mark',
    [
      0xff,
      0xfe,
      ...[...words].flatMap((c) => [
        c.charCodeAt(0) & 0xff,
        c.charCodeAt(0) >> 8,
      ]),
    ],
  ],
  [
    'what Windows calls ANSI',
    [...words].map((c) => (c === '–' ? 0x96 : c.charCodeAt(0))),
  ],
])('reads %s', async (_name, bytes) => {
  expect(await readText(new Blob([new Uint8Array(bytes)]))).toBe(words);
});

it('never takes other bytes for text, whatever the file is called', async () => {
  const program = new Uint8Array([0x4d, 0x5a, 0x90, 0x00, 0x03]);
  expect(await readText(new Blob([program]))).toBeNull();
  expect(await readText(new Blob([]))).toBe('');
});
