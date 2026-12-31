import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import EarlierVersion, { type EarlierVersionService } from './EarlierVersion';

afterEach(cleanup);

const BEANS = { sentence_id: 'a'.repeat(32), text: 'Grows beans.' };
const CELLO = { sentence_id: 'b'.repeat(32), text: 'Plays the cello.' };

function memory(sentences = [BEANS, CELLO]) {
  let missing = sentences;
  let taken = sentences.slice(0, 0);
  let hidden = false;
  const change = vi.fn<EarlierVersionService['change']>(async (_id, body) => {
    if (body.action === 'add') {
      taken = missing.filter((item) =>
        body.sentence_ids?.includes(item.sentence_id),
      );
      missing = missing.filter((item) => !taken.includes(item));
      return { status: 'added', message: 'Added back.' };
    }
    if (body.action === 'undo') {
      missing = [...taken, ...missing];
      return { status: 'undone', message: 'Taken out again.' };
    }
    hidden = body.action === 'hide';
    return { status: hidden ? 'hidden' : 'shown', message: '' };
  });
  const service: EarlierVersionService = {
    read: vi.fn(async (id: string) => ({
      schema_version: 1 as const,
      entity_id: id,
      written_at: '2024-12-03T09:00:00',
      sentences: hidden ? [] : missing,
    })),
    change,
  };
  return { service, change, read: service.read };
}

function show(service: EarlierVersionService, onChanged = vi.fn()) {
  render(
    <EarlierVersion
      id="user"
      revision="1"
      service={service}
      onChanged={onChanged}
    />,
  );
  return onChanged;
}

describe('An earlier version of a memory', () => {
  it('is one line until it is pressed, and adds only what is picked', async () => {
    const { service, change } = memory();
    const onChanged = show(service);
    const user = userEvent.setup();

    await screen.findByText(/An earlier version from .*2024.* says more\./);
    expect(screen.queryByText('Grows beans.')).toBeNull();
    await user.click(screen.getByRole('button', { name: 'See it' }));
    expect(
      screen.getByText(/It may include things you removed yourself/),
    ).toBeTruthy();
    const add = screen.getByRole('button', { name: 'Add to this memory' });
    expect(add).toHaveProperty('disabled', true);
    await user.click(
      screen.getByRole('checkbox', { name: 'Plays the cello.' }),
    );
    await user.click(add);

    await screen.findByText('Added 1 sentence back.');
    expect(change).toHaveBeenCalledWith('user', {
      action: 'add',
      sentence_ids: [CELLO.sentence_id],
    });
    expect(onChanged).toHaveBeenCalledWith('user');
    expect(screen.queryByText('Plays the cello.')).toBeNull();

    await user.click(screen.getByRole('button', { name: 'Undo' }));
    await screen.findByText('Taken out again.');
    expect(await screen.findByText('Plays the cello.')).toBeTruthy();
  });

  it('stays open with its Undo while the memory is read again', async () => {
    const { service } = memory();
    const at = (revision: string | undefined) => (
      <EarlierVersion
        id="user"
        revision={revision}
        service={service}
        onChanged={() => {}}
      />
    );
    const { rerender } = render(at('1'));
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'See it' }));
    await user.click(screen.getByRole('checkbox', { name: 'Grows beans.' }));
    await user.click(
      screen.getByRole('button', { name: 'Add to this memory' }),
    );
    for (const revision of [undefined, '2']) {
      rerender(at(revision));
      expect(
        await screen.findByRole('checkbox', { name: 'Plays the cello.' }),
      ).toBeTruthy();
      expect(screen.getByRole('button', { name: 'Undo' })).toBeTruthy();
    }
  });

  it('says "Taken out again" only until the memory changes in another way', async () => {
    const { service } = memory();
    const at = (revision: string | undefined) => (
      <EarlierVersion
        id="user"
        revision={revision}
        service={service}
        onChanged={() => {}}
      />
    );
    const { rerender } = render(at('1'));
    const read = (revision: string) => {
      rerender(at(undefined));
      rerender(at(revision));
    };
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'See it' }));
    await user.click(screen.getByRole('checkbox', { name: 'Grows beans.' }));
    await user.click(
      screen.getByRole('button', { name: 'Add to this memory' }),
    );
    read('2');
    // Edited meanwhile: what was added can still be taken out.
    read('3');
    await user.click(screen.getByRole('button', { name: 'Undo' }));
    await screen.findByText('Taken out again.');
    read('4');
    expect(screen.getByText('Taken out again.')).toBeTruthy();

    read('5');
    await waitFor(() =>
      expect(screen.queryByText('Taken out again.')).toBeNull(),
    );
  });

  it('drops the added sentences at once, before it is compared again', async () => {
    const { service, read } = memory();
    show(service);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'See it' }));
    vi.mocked(read).mockReturnValue(new Promise(() => {}));
    await user.click(screen.getByRole('checkbox', { name: 'Grows beans.' }));
    await user.click(
      screen.getByRole('button', { name: 'Add to this memory' }),
    );
    await screen.findByText('Added 1 sentence back.');
    expect(screen.queryByRole('checkbox', { name: 'Grows beans.' })).toBeNull();
    expect(
      screen.getByRole('checkbox', { name: 'Plays the cello.' }),
    ).toBeTruthy();
  });

  it('goes away with "Don’t show this again", which can be undone', async () => {
    const { service } = memory();
    show(service);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'See it' }));
    await user.click(
      screen.getByRole('button', { name: 'Don’t show this again' }),
    );
    await waitFor(() =>
      expect(screen.queryByText(/An earlier version/)).toBeNull(),
    );
    await user.click(await screen.findByRole('button', { name: 'Undo' }));
    await screen.findByText(/An earlier version/);
  });

  it('says so and compares again when the memory changed meanwhile', async () => {
    const { service, change, read } = memory();
    change.mockResolvedValueOnce({
      status: 'changed',
      message: 'This memory changed just now, so nothing was added.',
    });
    show(service);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'See it' }));
    await user.click(screen.getByRole('checkbox', { name: 'Grows beans.' }));
    await user.click(
      screen.getByRole('button', { name: 'Add to this memory' }),
    );
    await screen.findByText(/nothing was added/);
    expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
    expect(read).toHaveBeenCalledTimes(2);
  });

  it('shows nothing when nothing is missing or it can’t be read', async () => {
    const { service, read } = memory([]);
    show(service);
    await waitFor(() => expect(read).toHaveBeenCalled());
    expect(screen.queryByText(/An earlier version/)).toBeNull();
    cleanup();
    const failing = {
      ...service,
      read: vi.fn().mockRejectedValue(new Error()),
    };
    show(failing);
    await waitFor(() => expect(failing.read).toHaveBeenCalled());
    expect(screen.queryByText(/An earlier version/)).toBeNull();
  });
});
