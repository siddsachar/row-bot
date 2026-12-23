import { render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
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
