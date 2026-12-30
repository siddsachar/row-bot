import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { watchSignIn } from '../../api/behind-page';
import type { PlanInput } from '../../api/types';
import { InputsForm } from './SetupFlow';

const KEY: PlanInput = {
  key: 'token',
  label: 'API key',
  secret: true,
  required: true,
  target: 'header',
  name: 'Authorization',
  template: '',
  default: '',
  choices: [],
  help_url: '',
};
const REGION: PlanInput = {
  ...KEY,
  key: 'region',
  label: 'Region',
  secret: false,
};
const WARNING = /your key travels unencrypted/i;

function show(inputs: PlanInput[], plainHttp?: boolean) {
  render(
    <InputsForm
      step={{ inputs, plain_http: plainHttp }}
      busy={false}
      onSubmit={vi.fn()}
    />,
  );
}

it('says a key for a plain http:// address travels unencrypted', () => {
  show([KEY], true);

  expect(screen.getByRole('note')).toHaveTextContent(WARNING);
  expect(screen.getByRole('note')).toHaveTextContent(/https:\/\//);
});

it('says nothing for an https address, or when nothing typed is a key', () => {
  show([KEY], false);
  expect(screen.queryByText(WARNING)).not.toBeInTheDocument();

  show([REGION], true);
  expect(screen.queryByText(WARNING)).not.toBeInTheDocument();
});

it('names each choice in words and sends the value behind it', () => {
  const submit = vi.fn();
  render(
    <InputsForm
      step={{
        inputs: [
          {
            ...REGION,
            label: 'Where your workspace is',
            default: 'api',
            choices: ['api', 'api.eu.residency'],
            choice_labels: ['US / global', 'EU'],
          },
        ],
      }}
      busy={false}
      onSubmit={submit}
    />,
  );
  const select = screen.getByLabelText('Where your workspace is');
  expect(
    within(select)
      .getAllByRole('option')
      .map((option) => option.textContent),
  ).toEqual(['US / global', 'EU']);
  fireEvent.change(select, { target: { value: 'api.eu.residency' } });
  fireEvent.submit(select.closest('form')!);
  expect(submit).toHaveBeenCalledWith({ region: 'api.eu.residency' });
});

it('drops a typed key once Row-Bot refuses the page, and keeps the rest', () => {
  let state = { handshake: { client_session_id: 'first' } as never };
  let notify = () => {};
  const stop = watchSignIn({
    getSnapshot: () => state,
    subscribe: (listener) => {
      notify = listener;
      return () => {};
    },
  });
  show([KEY, REGION]);
  const key = screen.getByLabelText(/API key/);
  const region = screen.getByLabelText(/Region/);
  fireEvent.change(key, { target: { value: 'private-key' } });
  fireEvent.change(region, { target: { value: 'eu' } });
  state = { handshake: null as never };
  act(() => notify());
  expect(key).toHaveValue('');
  expect(region).toHaveValue('eu');
  stop();
});
