import { act, renderHook } from '@testing-library/react';
import { expect, it } from 'vitest';
import { watchSignIn } from '../../api/behind-page';
import type { ClientState } from '../../api/types';
import { useSettingsDrafts } from './SettingsSnapshotPanels';

const signedIn = (session: string, instance = 'one') => {
  const handshake = {
    instance_id: instance,
    client_session_id: session,
    server_epoch: session,
  } as unknown as NonNullable<ClientState['handshake']>;
  return { handshake, lastHandshake: handshake };
};

it('keeps a typed setting for the person who typed it, and for nobody else', () => {
  const first = signedIn('first');
  const { result, rerender } = renderHook(useSettingsDrafts, {
    initialProps: first as Parameters<typeof useSettingsDrafts>[0],
  });
  const read = () => result.current.read('system', 'name');
  act(() => result.current.write('system', 'name', 'Half typed'));
  // The line goes down, Row-Bot refuses the page, then the person signs in again.
  rerender({ ...first, handshake: null });
  expect(read()).toBe('Half typed');
  rerender({ handshake: null, lastHandshake: null });
  rerender(signedIn('second'));
  expect(read()).toBe('Half typed');
  rerender({ handshake: null, lastHandshake: null });
  rerender(signedIn('third', 'another'));
  expect(read()).toBeUndefined();
});

it('drops a typed key at once when the sign-in is over, and keeps it over a lost line', () => {
  let state: ReturnType<typeof signedIn> | Record<string, unknown> =
    signedIn('first');
  let notify = () => {};
  const stop = watchSignIn({
    getSnapshot: () => state as ReturnType<typeof signedIn>,
    subscribe: (listener) => {
      notify = listener;
      return () => {};
    },
  });
  const { result } = renderHook(() =>
    useSettingsDrafts(signedIn('first') as never),
  );
  const drafts = result.current;
  drafts.holdsSecret('system', 'api_key');
  drafts.write('system', 'api_key', 'private-key');
  drafts.write('system', 'name', 'Half typed');
  state = { ...state, handshake: null };
  notify();
  expect(drafts.read('system', 'api_key')).toBe('private-key');
  state = { handshake: null, lastHandshake: null };
  notify();
  expect(drafts.read('system', 'api_key')).toBeUndefined();
  expect(drafts.read('system', 'name')).toBe('Half typed');
  stop();
});
