import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { afterEach, expect, it } from 'vitest';
import SayToRunList from './SayToRunList';
import SayToRunField, { phrasesOf } from './SayToRunField';

afterEach(cleanup);

function Where() {
  const location = useLocation();
  return <p data-testid="where">{location.pathname + location.search}</p>;
}

function renderList(phrases: Parameters<typeof SayToRunList>[0]['phrases']) {
  return render(
    <MemoryRouter initialEntries={['/settings/voice']}>
      <Routes>
        <Route path="*" element={<SayToRunList phrases={phrases} />} />
      </Routes>
      <Where />
    </MemoryRouter>,
  );
}

it('lists each phrase with what it runs, and a pencil to the item where it is edited', () => {
  renderList([
    {
      phrase: 'morning brief',
      kind: 'workflow',
      item_id: 'task-1',
      name: 'Morning brief',
      icon: '⚡',
      reason: '',
    },
    {
      phrase: 'plan my trip',
      kind: 'skill',
      item_id: 'trip_planner',
      name: 'Trip planner',
      icon: '🧳',
      reason: 'say_to_run_skill_off',
    },
  ]);
  expect(screen.getByText('“morning brief”')).toBeInTheDocument();
  expect(screen.getByText('Starts Morning brief')).toBeInTheDocument();
  expect(screen.getByText('Uses the Trip planner skill')).toBeInTheDocument();
  // A phrase that does nothing says why.
  expect(screen.getByText('The skill is off')).toBeInTheDocument();
  expect(
    screen.getByText(
      'Talk only: Live voice can’t, and typing has /skill and Run now.',
    ),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Edit Morning brief' }));
  expect(screen.getByTestId('where')).toHaveTextContent(
    '/?tab=workflows&workflow=task-1&fix=say_to_run',
  );
  fireEvent.click(screen.getByRole('button', { name: 'Edit Trip planner' }));
  expect(screen.getByTestId('where')).toHaveTextContent(
    '/settings/skills/trip_planner',
  );
});

it('says where to give a phrase when there are none', () => {
  renderList([]);
  expect(
    screen.getByText(
      'Give a workflow a phrase in its editor, or a skill one on its page.',
    ),
  ).toBeInTheDocument();
});

it('reads phrases from comma-separated words and says when there are too many', () => {
  expect(phrasesOf(' morning  brief, ,daily brief,')).toEqual([
    'morning brief',
    'daily brief',
  ]);
  const seen: string[][] = [];
  render(
    <SayToRunField
      kind="skill"
      value={[]}
      onChange={(next) => seen.push(next)}
    />,
  );
  fireEvent.change(screen.getByLabelText('Say to run'), {
    target: { value: 'a, b, c, d' },
  });
  expect(seen.at(-1)).toEqual(['a', 'b', 'c']);
  expect(screen.getByRole('alert')).toHaveTextContent('Not saved: d.');
  expect(screen.getByLabelText('Say to run')).toHaveAttribute(
    'aria-invalid',
    'true',
  );
});
