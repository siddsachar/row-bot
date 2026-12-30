import type { ReactNode } from 'react';
import type { SettingsSnapshot } from '../../api/types';
import {
  PreferencesSnapshotPanel,
  type SettingsMutationIO,
} from './SettingsSnapshotPanels';

/**
 * General › Preferences, and the Updates and Data pages that share the
 * preferences snapshot. Appearance (local to this device) has its own page.
 */
export default function Preferences({
  snapshot,
  mutation,
  snapshotState,
  showUpdateControls = false,
  part = 'preferences',
  host = null,
  onImportMemories,
  memoriesWaiting,
}: {
  snapshot?: SettingsSnapshot['preferences'];
  mutation?: SettingsMutationIO | null;
  snapshotState?: ReactNode;
  showUpdateControls?: boolean;
  part?: 'preferences' | 'updates' | 'data';
  /** The hosting company that runs this Row-Bot (H13), when Row-Bot knows it. */
  host?: SettingsSnapshot['system']['hosted_by'];
  /** Data: opens Import memories, beside the import from Hermes or OpenClaw. */
  onImportMemories?: () => void;
  /** Data: how many imported memories wait to be checked there, in words. */
  memoriesWaiting?: string;
}) {
  return (
    <div className={`stack settings-preferences settings-${part}`}>
      {snapshot && mutation ? (
        <PreferencesSnapshotPanel
          snapshot={snapshot}
          mutation={mutation}
          showUpdateControls={showUpdateControls}
          part={part}
          host={host}
          onImportMemories={onImportMemories}
          memoriesWaiting={memoriesWaiting}
        />
      ) : (
        snapshotState
      )}
    </div>
  );
}
