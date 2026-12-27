import { afterEach, expect, it } from 'vitest';
import { setPlace } from '../../api/place';
import { usesModelWords } from './reading-place';

afterEach(() => setPlace(null));

const uses = (provider: string, execution_location: string) =>
  usesModelWords(
    { name: 'qwen3.8:27b', provider, execution_location },
    'Your memories are',
  );

it('says "on this computer" only for a model that runs here', () => {
  expect(uses('Ollama Local', 'local')).toBe(
    'Uses qwen3.8:27b on this computer.',
  );
  setPlace({ kind: 'hosted' });
  expect(uses('Ollama Local', 'local')).toBe(
    'Uses qwen3.8:27b on your Row-Bot server.',
  );
});

it.each([
  ['Home rack', 'remote'],
  ['OpenAI API', 'cloud'],
  ['some-provider', 'unknown'],
])('names %s, which gets the words (%s)', (provider, where) => {
  expect(uses(provider, where)).toBe(
    `Uses qwen3.8:27b through ${provider}. Your memories are sent there.`,
  );
});
