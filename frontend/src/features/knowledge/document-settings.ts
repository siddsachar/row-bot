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
  /** Memory is off: no model reads a document, it is only made searchable. */
  memoryOff: boolean;
  /** A check said otherwise: memory was switched in a chat or on another device. */
  memoryChecked: (off: boolean) => void;
} {
  const { controller } = useRuntime();
  const state = useClientState('handshake');
  const session = state.handshake?.client_session_id ?? '';
  const epoch = state.handshake?.server_epoch;
  const [loaded, setLoaded] = useState<{
    session: string;
    snapshot: SettingsSnapshot;
  } | null>(null);
  // One draft owner per sign-in, as Settings keeps.
  const drafts = useRef({ session, owner: new SettingsDraftOwner() });
  if (drafts.current.session !== session)
    drafts.current = { session, owner: new SettingsDraftOwner() };
  const [reads, setReads] = useState(0);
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
    return () => abort.abort();
  }, [controller, session, epoch, reads]);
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
  // Settings that can't be read leave memory off, as the server does.
  const memoryOff =
    snapshot?.knowledge.memory_enabled === false ||
    snapshot?.tool_settings_unreadable === true;
  return {
    documents: snapshot?.documents,
    mutation,
    memoryOff,
    memoryChecked: (off) => {
      if (snapshot && off !== memoryOff) setReads((value) => value + 1);
    },
  };
}
