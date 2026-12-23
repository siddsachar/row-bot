import { expect, it } from 'vitest';
import { keyArgument, readableValue, stepVerb } from './tool-activity';

it('shows an empty nested value, which is still sent, and keeps list items apart', () => {
  expect(readableValue([{ title: 'Done', status: null }])).toBe(
    'title Done, status empty',
  );
  expect(readableValue(['a, b', 'c'])).toBe('"a, b", c');
  expect(readableValue(['a', 'b'])).toBe('a, b');
});

it('names the chat a message went to, never the message itself', () => {
  const sent = (conversation: string) =>
    keyArgument(JSON.stringify({ conversation, message: 'A long report.' }));
  expect(sent('Release checks')).toBe('Release checks');
  expect(sent('3f2a9c0d1e4b')).toBe('');
});

it('titles a prepare or import that had nothing to do from its result (X9)', () => {
  const local =
    'This code folder runs commands on this computer, not in a container, so there is no container to prepare.';
  const before =
    'This code folder runs commands on this computer, not in the Docker sandbox, so there is no sandbox to prepare.';
  expect(stepVerb('developer_prepare_sandbox', 'succeeded', null, local)).toBe(
    'No container to prepare',
  );
  // An older chat's wording reads the same.
  expect(stepVerb('Developer Prepare Sandbox', 'succeeded', null, before)).toBe(
    'No container to prepare',
  );
  expect(
    stepVerb(
      'developer_import_sandbox_changes',
      'succeeded',
      null,
      'There are no container changes waiting to import.',
    ),
  ).toBe('No container changes to import');
  // A container that was prepared, or no result, still reads as done.
  expect(
    stepVerb(
      'developer_prepare_sandbox',
      'succeeded',
      null,
      'Container job prep-1: installed the test tools.',
    ),
  ).toBe('Prepared the container');
  expect(stepVerb('developer_prepare_sandbox', 'succeeded')).toBe(
    'Prepared the container',
  );
  expect(stepVerb('developer_prepare_sandbox', 'failed', null, local)).toBe(
    "Couldn't prepare the container",
  );
});
