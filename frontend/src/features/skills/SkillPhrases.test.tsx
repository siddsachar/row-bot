import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import { networkFailure } from '../../api/network-failure';
import type { ClientPlatform } from '../../platform';
import { RuntimeContext } from '../../runtime';
import SkillPhrases from './SkillPhrases';

function show(skill: Record<string, unknown> = {}) {
  const controller = {
    skill: vi.fn(async () => ({
      schema_version: 1,
      library_revision: 'a'.repeat(64),
      skill: {
        id: 'trip',
        tool_guide: false,
        say_to_run: [] as string[],
        ...skill,
      },
    })),
    reviewSkill: vi.fn(
      async (_action: string, payload: { value: string[] }) => {
        if (payload.value[0] === 'end voice')
          throw { code: 'say_to_run_end_voice' };
        return { review_id: 'review-nonce' };
      },
    ),
    executeSkill: vi.fn(async (command: { command_id: string }) => ({
      command_id: command.command_id,
      status: 'completed',
    })),
  };
  render(
    <RuntimeContext.Provider
      value={{
        controller: controller as unknown as ClientController,
        platform: {} as ClientPlatform,
      }}
    >
      <SkillPhrases skillId="trip" />
      <button type="button">Elsewhere</button>
    </RuntimeContext.Provider>,
  );
  return controller;
}

const saved = (value: string[]) =>
  expect.objectContaining({
    type: 'skill.preference',
    payload: {
      revision: 'a'.repeat(64),
      name: 'trip',
      preference: 'say_to_run',
      value,
      review_id: 'review-nonce',
    },
  });

it('saves a phrase with Enter, and by leaving the field', async () => {
  const user = userEvent.setup();
  const controller = show();
  const field = await screen.findByLabelText('Say to run', {
    selector: 'input',
  });
  expect(screen.queryByRole('button', { name: 'Save Say to run' })).toBeNull();
  await user.type(field, 'plan my trip{Enter}');
  await waitFor(() =>
    expect(controller.executeSkill).toHaveBeenLastCalledWith(
      saved(['plan my trip']),
    ),
  );
  expect(await screen.findByText('Say to run saved.')).toBeInTheDocument();
  await user.type(field, ', pack my bag');
  await user.click(screen.getByRole('button', { name: 'Elsewhere' }));
  await waitFor(() =>
    expect(controller.executeSkill).toHaveBeenLastCalledWith(
      saved(['plan my trip', 'pack my bag']),
    ),
  );
  expect(controller.executeSkill).toHaveBeenCalledTimes(2);
});

it('says why a phrase is refused, keeps it, and saves other words with the tick', async () => {
  const controller = show();
  const field = await screen.findByLabelText('Say to run', {
    selector: 'input',
  });
  fireEvent.change(field, { target: { value: 'end voice' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save Say to run' }));
  expect(
    await screen.findByText(
      'Talk keeps that phrase for End voice. Choose other words.',
    ),
  ).toBeVisible();
  expect(field).toHaveValue('end voice');
  expect(controller.executeSkill).not.toHaveBeenCalled();
  fireEvent.change(field, { target: { value: 'plan my trip' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save Say to run' }));
  await waitFor(() =>
    expect(controller.executeSkill).toHaveBeenCalledWith(
      saved(['plan my trip']),
    ),
  );
});

it.each(['reviewSkill', 'executeSkill'] as const)(
  'keeps a phrase whose save found no Row-Bot at %s, and saves the same one at the next press',
  async (lost) => {
    const controller = show();
    controller[lost].mockRejectedValueOnce(networkFailure());
    const field = await screen.findByLabelText('Say to run', {
      selector: 'input',
    });
    fireEvent.change(field, { target: { value: 'plan my trip' } });
    const press = () =>
      fireEvent.click(screen.getByRole('button', { name: 'Save Say to run' }));
    press();
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'couldn’t confirm this was saved. Your words stay here',
    );
    expect(field).toHaveValue('plan my trip');

    press();

    expect(await screen.findByText('Say to run saved.')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(controller.executeSkill).toHaveBeenLastCalledWith(
      saved(['plan my trip']),
    );
  },
);

it('doesn’t save a phrase twice when only the answer to the first save was lost', async () => {
  const controller = show();
  controller.executeSkill.mockRejectedValueOnce(networkFailure());
  const field = await screen.findByLabelText('Say to run', {
    selector: 'input',
  });
  fireEvent.change(field, { target: { value: 'plan my trip' } });
  const press = () =>
    fireEvent.click(screen.getByRole('button', { name: 'Save Say to run' }));
  press();
  await screen.findByRole('alert');
  controller.skill.mockResolvedValue({
    schema_version: 1,
    library_revision: 'b'.repeat(64),
    skill: { id: 'trip', tool_guide: false, say_to_run: ['plan my trip'] },
  });

  press();

  expect(await screen.findByText('Say to run saved.')).toBeInTheDocument();
  expect(controller.executeSkill).toHaveBeenCalledOnce();
});

it("offers none on a tool's own guide", async () => {
  const controller = show({ tool_guide: true });
  await waitFor(() => expect(controller.skill).toHaveBeenCalled());
  expect(screen.queryByLabelText('Say to run')).toBeNull();
});
