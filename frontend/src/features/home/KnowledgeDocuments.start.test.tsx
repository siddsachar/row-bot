import { act, renderHook } from '@testing-library/react';
import { expect, it, onTestFinished, vi } from 'vitest';
import type { DocumentProcessingOwner } from '../knowledge/DocumentProcessingPanel';
import { useAddAndRead, useStartWhenLocal } from '../knowledge/add-and-read';

/** A processing check that comes back for one upload, read where it says. */
function owner(chat: string, embedding: string, memory_off = false) {
  const listeners = new Set<() => void>();
  let snapshot: Record<string, unknown> = { review: null, busy: false };
  const fake = {
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    getSnapshot: () => snapshot,
    confirm: vi.fn(async () => undefined),
    checked(batch: string) {
      snapshot = {
        busy: false,
        review: {
          batch_id: batch,
          chat: { execution_location: chat },
          embedding: { execution_location: embedding },
          memory_off,
        },
      };
      listeners.forEach((listener) => listener());
    },
  };
  return fake;
}

it('starts reading by itself after Add and read when everything stays on this computer', () => {
  const processing = owner('local', 'local');
  const { result } = renderHook(() =>
    useStartWhenLocal(processing as unknown as DocumentProcessingOwner),
  );
  result.current.current = 'batch';
  act(() => processing.checked('batch'));
  expect(processing.confirm).toHaveBeenCalledOnce();
  // Once only: the next check of the same upload waits for the person.
  act(() => processing.checked('batch'));
  expect(processing.confirm).toHaveBeenCalledOnce();
});

it('waits for Start reading when the documents would leave this computer', () => {
  for (const [chat, embedding] of [
    ['cloud', 'local'],
    ['unknown', 'local'],
    ['remote', 'local'],
    ['local', 'remote'],
  ]) {
    const processing = owner(chat, embedding);
    const { result } = renderHook(() =>
      useStartWhenLocal(processing as unknown as DocumentProcessingOwner),
    );
    result.current.current = 'batch';
    act(() => processing.checked('batch'));
    expect(processing.confirm).not.toHaveBeenCalled();
  }
});

it('waits while memory is off, so the person sees it will not be read', () => {
  const processing = owner('local', 'local', true);
  const { result } = renderHook(() =>
    useStartWhenLocal(processing as unknown as DocumentProcessingOwner),
  );
  result.current.current = 'batch';
  act(() => processing.checked('batch'));
  expect(processing.confirm).not.toHaveBeenCalled();
});

it('never starts an upload the person only chose to process later', () => {
  const processing = owner('local', 'local');
  renderHook(() =>
    useStartWhenLocal(processing as unknown as DocumentProcessingOwner),
  );
  // Start reading pressed on an older upload: nothing was armed.
  act(() => processing.checked('older'));
  expect(processing.confirm).not.toHaveBeenCalled();
});

it('leaves no timer behind once the new upload is listed and its review is open', () => {
  vi.useFakeTimers();
  onTestFinished(() => {
    vi.useRealTimers();
  });
  const listeners = new Set<() => void>();
  let items: { id: string; status: string }[] = [];
  const session = {
    getSnapshot: () => ({ batches: { items } }),
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    load: vi.fn(async () => undefined),
  };
  const open = vi.fn();
  const { result } = renderHook(() =>
    useAddAndRead(
      { session } as unknown as Parameters<typeof useAddAndRead>[0],
      undefined,
      open,
    ),
  );
  act(() => result.current('batch', false));
  expect(open).not.toHaveBeenCalled();
  items = [{ id: 'batch', status: 'paused' }];
  act(() => listeners.forEach((listener) => listener()));
  expect(open).toHaveBeenCalledOnce();
  expect(vi.getTimerCount()).toBe(0);
});
