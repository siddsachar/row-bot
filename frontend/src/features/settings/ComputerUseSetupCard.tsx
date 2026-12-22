import { useEffect, useState } from 'react';
import { clientError } from '../../api/errors';
import type { SettingsSnapshot } from '../../api/types';
import { useRuntime } from '../../runtime';
import { Skeleton } from '../../ui/primitives';
import { StatusLine } from './anatomy';
import {
  ComputerUseSetup,
  SettingsDraftOwner,
  type SettingsMutationIO,
} from './SettingsSnapshotPanels';

/**
 * Computer use's setup steps outside Settings, for the chat's setup card:
 * the same component and reviewed actions as Settings › System, with its own
 * read of the saved settings.
 */
export function ComputerUseSetupCard({
  onDone,
  conversationId,
}: {
  onDone?: () => void;
  /** The chat waiting for computer use: it carries on after a restart for a Mac permission. */
  conversationId?: string;
}) {
  const { controller } = useRuntime();
  const [snapshot, setSnapshot] = useState<SettingsSnapshot | null>(null);
  const [error, setError] = useState('');
  const [drafts] = useState(() => new SettingsDraftOwner());
  useEffect(() => {
    const abort = new AbortController();
    controller.settingsSnapshot(abort.signal).then(
      (next) => {
        if (!abort.signal.aborted) setSnapshot(next);
      },
      (cause) => {
        if (!abort.signal.aborted) setError(clientError(cause).message);
      },
    );
    return () => abort.abort();
  }, [controller]);
  if (error) return <StatusLine tone="warning">{error}</StatusLine>;
  if (!snapshot) return <Skeleton label="Loading computer use" />;
  const mutation: SettingsMutationIO = {
    revision: snapshot.revision,
    page: 'system',
    review: controller.reviewSettingsMutation,
    execute: controller.executeSettingsMutation,
    receipt: controller.settingsMutationReceipt,
    refreshSnapshot: () => controller.settingsSnapshot(),
    downloads: controller.settingsDownloads,
    drafts,
    onSnapshot: setSnapshot,
  };
  return (
    <ComputerUseSetup
      computer={snapshot.system.computer_use}
      mutation={mutation}
      onDone={onDone}
      conversationId={conversationId}
    />
  );
}
