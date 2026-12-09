import { useMemo, useSyncExternalStore } from 'react';
import { useOptionalRuntime } from '../../runtime';
import { leafShown, settingsLeaves, type SettingsLeaf } from './model';

const still = () => () => {};

/** The Settings pages this Row-Bot has: a preview's page only in its build. */
export function useSettingsLeaves(): SettingsLeaf[] {
  const runtime = useOptionalRuntime();
  const capabilities = useSyncExternalStore(
    runtime?.controller.subscribe ?? still,
    () => runtime?.controller.getSnapshot().handshake?.application_capabilities,
  );
  return useMemo(
    () => settingsLeaves.filter((leaf) => leafShown(leaf.id, capabilities)),
    [capabilities],
  );
}
