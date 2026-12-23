import { useEffect, useId, useState } from 'react';
import { Field, Input } from '../../ui/primitives';

/** At most this many phrases on one workflow or skill (the server checks it too). */
export const MAX_PHRASES = 3;

/** The phrases typed into the field: comma-separated, trimmed, empty ones left out. */
export function phrasesOf(text: string): string[] {
  return text
    .split(',')
    .map((phrase) => phrase.split(/\s+/).filter(Boolean).join(' '))
    .filter(Boolean);
}

const same = (a: readonly string[], b: readonly string[]) =>
  a.length === b.length && a.every((value, index) => value === b[index]);

/**
 * Say to run (5.6): short phrases that, said on their own in Talk, start
 * this workflow or use this skill. Up to three, separated by commas. The
 * server refuses a phrase Talk already listens for (End voice, a yes or
 * no, Stop) or one another item uses, and the save shows why.
 */
export default function SayToRunField({
  value,
  onChange,
  kind,
  disabled,
  error,
}: {
  value: readonly string[];
  onChange: (phrases: string[]) => void;
  kind: 'workflow' | 'skill';
  disabled?: boolean;
  /** Why the last save refused these phrases; the owner clears it once they change. */
  error?: string;
}) {
  const errorId = useId();
  // The words as typed (a trailing comma stays while the next phrase is written).
  const [text, setText] = useState(() => value.join(', '));
  useEffect(() => {
    setText((current) =>
      same(phrasesOf(current), value) ? current : value.join(', '),
    );
  }, [value]);
  const tooMany = phrasesOf(text).length > MAX_PHRASES;
  return (
    <div className="say-to-run-field">
      <Field
        label="Say to run"
        hint={
          tooMany
            ? `Up to ${MAX_PHRASES} phrases.`
            : kind === 'workflow'
              ? 'Say it on its own in Talk to start this workflow. Two or three distinct words work best; separate phrases with commas.'
              : 'Say it on its own in Talk to use this skill. Two or three distinct words work best; separate phrases with commas.'
        }
      >
        <Input
          aria-label="Say to run"
          value={text}
          placeholder={kind === 'workflow' ? 'morning brief' : 'plan my trip'}
          maxLength={200}
          autoComplete="off"
          spellCheck={false}
          disabled={disabled}
          aria-invalid={tooMany || Boolean(error) || undefined}
          aria-describedby={error ? errorId : undefined}
          onChange={(event) => {
            setText(event.target.value);
            onChange(phrasesOf(event.target.value).slice(0, MAX_PHRASES));
          }}
        />
      </Field>
      {error && (
        <p className="say-to-run-error" id={errorId} role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
