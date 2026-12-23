import { describe, expect, it } from 'vitest';
import { fuzzyMatch, fuzzyScore } from './fuzzy';

describe('fuzzy matching', () => {
  it('matches characters in order and rejects missing ones', () => {
    expect(fuzzyMatch('nwc', 'New chat')?.indices).toEqual([0, 2, 4]);
    expect(fuzzyMatch('xyz', 'New chat')).toBeNull();
    expect(fuzzyMatch('tahc', 'New chat')).toBeNull();
  });

  it('ranks literal prefixes over word starts over scattered letters', () => {
    const prefix = fuzzyMatch('set', 'Settings')!.score;
    const word = fuzzyMatch('set', 'Open settings')!.score;
    const scattered = fuzzyMatch('set', 'Sample text')!.score;
    expect(prefix).toBeGreaterThan(word);
    expect(word).toBeGreaterThan(scattered);
  });

  it('counts a leading emoji or punctuation as part of the prefix', () => {
    expect(fuzzyMatch('land', '🎨 Landing Page')!.score).toBeGreaterThan(
      fuzzyMatch('land', 'Open Landing Page')!.score,
    );
  });

  it('does not find a word strung across unrelated text, but still finds it misspelt', () => {
    // "deadline" spread over a settings page's keywords is not a match.
    expect(
      fuzzyMatch(
        'deadline',
        'Documents: add files, read aloud, link pages, index them and keep everything',
      ),
    ).toBeNull();
    expect(fuzzyMatch('modles', 'Open Models settings')).not.toBeNull();
    expect(fuzzyMatch('telgram', 'Telegram')).not.toBeNull();
    // Short abbreviations may still jump between words.
    expect(fuzzyMatch('cp', 'Command palette')).not.toBeNull();
  });

  it('treats an empty query as a neutral match', () => {
    expect(fuzzyMatch('  ', 'Anything')).toEqual({ score: 0, indices: [] });
  });

  it('scores the best field, weighting later fields lower', () => {
    const label = fuzzyScore('prov', 'Providers', 'models keys')!;
    const keyword = fuzzyScore('prov', 'Models', 'providers keys')!;
    expect(label).toBeGreaterThan(keyword);
    expect(fuzzyScore('zzz', 'Models', 'keys')).toBeNull();
  });
});
