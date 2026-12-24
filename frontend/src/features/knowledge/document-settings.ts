import { useEffect, useRef, useState } from 'react';
import type { SettingsSnapshot } from '../../api/types';
import { useClientState, useRuntime } from '../../runtime';
import {
  SettingsDraftOwner,
  type SettingsMutationIO,
} from '../settings/SettingsSnapshotPanels';

/**
 * The saved document settings outside Settings (Knowledge › Documents, C1):
 * what reads documents, changed with the same reviewed command Settings uses,
 * so "Read documents with" sits beside Add and read.
 */
export function useDocumentSettings(): {
  documents: SettingsSnapshot['documents'] | undefined;
  mutation: SettingsMutationIO | null;
  /** Whether the wiki vault, which keeps its own copies, is on. */
  vault: boolean;
} {
  const { controller } = useRuntime();
  const state = useClientState('handshake');
  const session = state.handshake?.client_session_id ?? '';
  const epoch = state.handshake?.server_epoch;
  const [loaded, setLoaded] = useState<{
    session: string;
    snapshot: SettingsSnapshot;
  } | null>(null);
  const [vault, setVault] = useState(false);
  // One draft owner per sign-in, as Settings keeps.
  const drafts = useRef({ session, owner: new SettingsDraftOwner() });
  if (drafts.current.session !== session)
    drafts.current = { session, owner: new SettingsDraftOwner() };
  useEffect(() => {
    if (!session) return;
    const abort = new AbortController();
    void controller.settingsSnapshot(abort.signal).then(
      (snapshot) => {
        if (!abort.signal.aborted) setLoaded({ session, snapshot });
      },
      // The list and the drop zone work without it; only the model choice waits.
      () => undefined,
    );
    void controller.wikiStatus(undefined, abort.signal).then(
      (status) => {
        if (!abort.signal.aborted) setVault(status.enabled);
      },
      () => undefined,
    );
    return () => abort.abort();
  }, [controller, session, epoch]);
  const snapshot = loaded?.session === session ? loaded.snapshot : null;
  const mutation: SettingsMutationIO | null = snapshot
    ? {
        revision: snapshot.revision,
        page: 'documents',
        sessionId: session,
        review: controller.reviewSettingsMutation,
        execute: controller.executeSettingsMutation,
        receipt: controller.settingsMutationReceipt,
        refreshSnapshot: () => controller.settingsSnapshot(),
        downloads: controller.settingsDownloads,
        drafts: drafts.current.owner,
        onSnapshot: (next) => setLoaded({ session, snapshot: next }),
        defaults: snapshot.defaults?.documents,
      }
    : null;
  return { documents: snapshot?.documents, mutation, vault };
}
