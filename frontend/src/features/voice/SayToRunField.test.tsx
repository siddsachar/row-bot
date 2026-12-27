import { fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { expect, it } from 'vitest';
import SayToRunField from './SayToRunField';

function Owner() {
  const [phrases, setPhrases] = useState<string[]>([]);
  return (
    <>
      <SayToRunField kind="skill" value={phrases} onChange={setPhrases} />
      <output>{phrases.join('|')}</output>
    </>
  );
}

it('keeps a fourth phrase in sight and says it is not saved', () => {
  render(<Owner />);
  const field = screen.getByRole('textbox', { name: 'Say to run' });
  fireEvent.change(field, {
    target: { value: 'one two, three four, five six' },
  });
  expect(screen.queryByRole('alert')).toBeNull();
  const four = 'one two, three four, five six, seven eight';
  fireEvent.change(field, { target: { value: four } });
  expect(field).toHaveValue(four);
  expect(field).toBeInvalid();
  expect(screen.getByRole('alert')).toHaveTextContent(
    'Three phrases is the most. Not saved: seven eight.',
  );
  expect(screen.getByRole('status')).toHaveTextContent(
    'one two|three four|five six',
  );
});
