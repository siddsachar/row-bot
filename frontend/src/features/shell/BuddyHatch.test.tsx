import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import BuddyHatch, {
  type BuddyHatchProps,
  type HatchResult,
  type HatchReview,
  type HatchRemoval,
} from './BuddyHatch';

const result: HatchResult = {
  schema_version: 1,
  command_id: 'command-one',
  job_id: 'job-one',
  status: 'running',
  stage: 'expression_provider_started',
  pack_id: null,
  selected: false,
  completed_clips: 3,
  total_clips: 7,
  code: '',
  retained_copy: true,
  has_still: true,
};
function props(): BuddyHatchProps {
  return {
    scopeKey: 'owner-one',
    configRevision: 'revision-one',
    personality: 'warm_mystical',
    styleNotes: 'Warm and luminous',
    result: null,
    selectedPack: {
      id: 'hatch-one',
      name: 'Synthetic',
      revision: 'pack-one',
      runtime: 'generated_motion_pack',
      generated: true,
      available: true,
      assets: [{ id: 'preview', content_type: 'image/png' }],
      animation_map: {},
    },
    review: vi.fn(async (request) => ({
      review_id: 'review-one',
      action: request.action,
      config_revision: request.config_revision,
      image_model: ['full', 'motion'].includes(request.action)
        ? 'openai/image'
        : null,
      video_model: null,
      provider_calls:
        request.action === 'full' ? 7 : request.action === 'motion' ? 6 : 0,
    })),
    confirm: vi.fn(async () => result),
    refresh: vi.fn(async () => result),
    cancel: vi.fn(async () => {}),
  };
}
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}
function generateNew() {
  fireEvent.change(
    screen.getByRole('textbox', { name: 'Describe your Buddy' }),
    { target: { value: 'Synthetic Buddy' } },
  );
  fireEvent.click(screen.getByRole('button', { name: 'Hatch Buddy' }));
}

describe('Buddy Hatch explicit controls', () => {
  it('seeds the local draft from the saved owner prompt without reviewing or generating', () => {
    const input = props();
    render(<BuddyHatch {...input} initialPrompt="Saved Buddy concept" />);

    expect(screen.getByLabelText('Describe your Buddy')).toHaveValue(
      'Saved Buddy concept',
    );
    expect(input.review).not.toHaveBeenCalled();
    expect(input.confirm).not.toHaveBeenCalled();
  });

  it('presents the owner generation hierarchy without starting on mount', () => {
    const input = props();
    render(<BuddyHatch {...input} />);

    expect(screen.getByRole('button', { name: 'Hatch Buddy' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Bring to life' })).toBeVisible();
    expect(screen.getByRole('radio', { name: 'Pick for me' })).toBeChecked();
    expect(input.review).not.toHaveBeenCalled();
    expect(input.confirm).not.toHaveBeenCalled();
  });

  it('never generates on mount and uses the exact review for one-click generation', async () => {
    const input = props();
    render(<BuddyHatch {...input} />);
    expect(input.review).not.toHaveBeenCalled();
    expect(input.confirm).not.toHaveBeenCalled();
    generateNew();
    expect(input.review).toHaveBeenCalledWith(
      expect.objectContaining({
        prompt: expect.stringContaining('User style notes: Warm and luminous'),
      }),
    );
    await screen.findByText('Painting expressions · 3 of 6');
    expect(input.confirm).toHaveBeenCalledExactlyOnceWith('review-one');
    expect(input.review).toHaveBeenCalledWith(
      expect.not.objectContaining({ family: expect.anything() }),
    );
  });
  it('sends a chosen body family with a new Buddy, and only with a new Buddy', async () => {
    const input = props();
    render(<BuddyHatch {...input} />);
    fireEvent.click(screen.getByRole('radio', { name: 'Winged' }));
    generateNew();
    await waitFor(() => expect(input.confirm).toHaveBeenCalledOnce());
    expect(input.review).toHaveBeenLastCalledWith(
      expect.objectContaining({ action: 'full', family: 'winged' }),
    );
  });
  it('offers Bring to life only for a generated look without painted expressions', () => {
    const input = props();
    const view = render(<BuddyHatch {...input} />);
    expect(screen.getByRole('button', { name: 'Bring to life' })).toBeVisible();
    view.rerender(
      <BuddyHatch
        {...input}
        selectedPack={{
          ...input.selectedPack!,
          assets: [
            { id: 'art', content_type: 'image/png' },
            { id: 'patches', content_type: 'image/png' },
          ],
        }}
      />,
    );
    expect(
      screen.queryByRole('button', { name: 'Bring to life' }),
    ).not.toBeInTheDocument();
    view.rerender(
      <BuddyHatch
        {...input}
        selectedPack={{ ...input.selectedPack!, generated: false }}
      />,
    );
    expect(
      screen.queryByRole('button', { name: 'Bring to life' }),
    ).not.toBeInTheDocument();
  });
  it('drops a late review when configuration changes before generation', async () => {
    const input = props();
    const pending = deferred<HatchReview>();
    input.review = vi.fn(() => pending.promise);
    const view = render(<BuddyHatch {...input} />);
    generateNew();
    view.rerender(<BuddyHatch {...input} configRevision="revision-two" />);
    await act(async () =>
      pending.resolve({
        review_id: 'late',
        action: 'full',
        config_revision: 'revision-one',
        provider_calls: 7,
        image_model: 'openai/image',
        video_model: null,
      }),
    );
    expect(input.confirm).not.toHaveBeenCalled();
  });
  it('does not release an active submission when authority or selection changes', async () => {
    const input = props();
    const pending = deferred<HatchResult>();
    input.confirm = vi.fn(() => pending.promise);
    const view = render(<BuddyHatch {...input} />);
    generateNew();
    await waitFor(() => expect(input.confirm).toHaveBeenCalledOnce());
    view.rerender(
      <BuddyHatch
        {...input}
        scopeKey="owner-two"
        configRevision="revision-two"
      />,
    );
    expect(
      screen.getByRole('button', { name: 'Bring to life' }),
    ).toBeDisabled();
    await act(async () => pending.resolve(result));
    expect(
      screen.queryByText('Painting expressions · 3 of 6'),
    ).not.toBeInTheDocument();
    expect(input.confirm).toHaveBeenCalledTimes(1);
  });
  it('ignores delayed review after revocation', async () => {
    const input = props();
    const pending = deferred<HatchReview>();
    input.review = vi.fn(() => pending.promise);
    const view = render(<BuddyHatch {...input} />);
    fireEvent.click(screen.getByRole('button', { name: 'Bring to life' }));
    view.rerender(<BuddyHatch {...input} configRevision={null} />);
    await act(async () =>
      pending.resolve({
        review_id: 'late',
        action: 'motion',
        config_revision: 'revision-one',
        provider_calls: 6,
        image_model: 'openai/image',
        video_model: null,
      }),
    );
    expect(
      screen.queryByRole('region', { name: 'Hatch a Buddy' }),
    ).not.toBeInTheDocument();
  });
  it('refreshes uncertain outcomes without repeating generation and recovers still explicitly', async () => {
    const input = props();
    input.result = { ...result, status: 'uncertain' };
    input.refresh = vi.fn(async () => input.result!);
    render(<BuddyHatch {...input} />);
    fireEvent.click(
      screen.getByRole('button', { name: 'Check on the new look' }),
    );
    await act(async () => {});
    expect(input.refresh).toHaveBeenCalledExactlyOnceWith('command-one');
    expect(input.confirm).not.toHaveBeenCalled();
    fireEvent.click(
      screen.getByRole('button', { name: 'Use the painting as it is' }),
    );
    await waitFor(() => expect(input.confirm).toHaveBeenCalledOnce());
    expect(input.review).toHaveBeenCalledWith(
      expect.objectContaining({
        action: 'still',
        source_command_id: 'command-one',
      }),
    );
  });
  it('cancels exact active job and retains status after request', async () => {
    const input = props();
    input.result = result;
    render(<BuddyHatch {...input} />);
    fireEvent.click(screen.getByRole('button', { name: 'Stop Hatch' }));
    await screen.findByText(/Stop requested/);
    expect(input.cancel).toHaveBeenCalledExactlyOnceWith('job-one');
    expect(
      screen.getByText('Painting expressions · 3 of 6'),
    ).toBeInTheDocument();
  });
  it('consumes failed generation and requires a fresh explicit action', async () => {
    const input = props();
    input.confirm = vi.fn(async () => {
      throw new Error('private provider body');
    });
    render(<BuddyHatch {...input} />);
    generateNew();
    await screen.findByText(/couldn’t tell whether the new look started/);
    expect(
      screen.queryByRole('button', { name: 'Confirm Hatch action' }),
    ).not.toBeInTheDocument();
    expect(screen.queryByText('private provider body')).not.toBeInTheDocument();
  });
  it('reviews removal with exact pack revision and reports retained files', async () => {
    const input = props();
    input.confirm = vi.fn(async (): Promise<HatchRemoval> => ({
      status: 'removed',
      pack_id: 'hatch-one',
      retained_copy: true,
      config_changed: true,
    }));
    render(<BuddyHatch {...input} />);
    fireEvent.click(
      screen.getByRole('button', { name: 'Remove generated look' }),
    );
    await screen.findByRole('button', { name: 'Confirm removal' });
    expect(input.review).toHaveBeenCalledWith(
      expect.objectContaining({
        action: 'remove',
        source_pack_id: 'hatch-one',
        source_pack_revision: 'pack-one',
      }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Confirm removal' }));
    await screen.findByText(
      'Generated look removed. Its files are retained for recovery.',
    );
  });
});
