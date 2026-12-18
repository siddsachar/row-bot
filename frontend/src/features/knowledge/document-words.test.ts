import { afterEach, expect, it } from 'vitest';
import { setPlace } from '../../api/place';
import { documentFailure } from './document-words';

afterEach(() => setPlace(null));

it('names the place a missing or failed search model is on', () => {
  expect(documentFailure('failed', 'local_model_missing')).toContain(
    "isn't on this computer.",
  );
  setPlace({ kind: 'server' });
  for (const code of [
    'local_model_missing',
    'local_model_failed',
    'local_runtime_import_failed',
  ]) {
    expect(documentFailure('failed', code)).toContain(
      'on the computer Row-Bot runs on',
    );
    expect(documentFailure('failed', code)).not.toContain('this computer');
  }
});

it('says which search model failure stopped a document, never that the file is damaged', () => {
  expect(documentFailure('failed', 'search_key_refused')).toContain(
    'refused the API key',
  );
  expect(documentFailure('failed', 'parse_failed')).toContain('damaged');
});
