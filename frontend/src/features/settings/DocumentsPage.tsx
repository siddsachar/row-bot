import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import type { SettingsSnapshot } from '../../api/types';
import { useClientState } from '../../runtime';
import { KNOWLEDGE_DOCUMENTS_HREF } from '../knowledge/document-words';
import { DangerAction, SettingsDangerZone, SettingsGroup } from './anatomy';
import { SearchModelMoved } from './SearchModelSetting';
import {
  DocumentModelSetting,
  type SettingsMutationIO,
} from './SettingsSnapshotPanels';

/**
 * Settings › Documents: what reads documents, and how search is. The
 * documents themselves are in Knowledge › Documents (C1), one link away.
 */
export default function DocumentsPage({
  snapshot,
  mutation,
  snapshotState,
}: {
  snapshot: SettingsSnapshot['documents'] | undefined;
  mutation: SettingsMutationIO | null;
  /** Shown while the saved settings load, or why they couldn't. */
  snapshotState: ReactNode;
}) {
  const state = useClientState('handshake');
  const models = state.handshake?.models ?? [];
  return (
    <div className="stack settings-snapshot-page settings-documents-flow">
      <SettingsGroup title="Your documents" surface={false}>
        <div className="settings-divided settings-documents-moved">
          <p>
            Your documents are in Knowledge › Documents: add them, see how far
            each one is read, and remove them there.
          </p>
          <Link className="button" to={KNOWLEDGE_DOCUMENTS_HREF}>
            Open Documents
          </Link>
        </div>
      </SettingsGroup>
      {snapshot && mutation ? (
        <>
          <SettingsGroup title="Reading">
            <DocumentModelSetting
              snapshot={snapshot}
              mutation={mutation}
              models={models}
            />
          </SettingsGroup>
          {/* The search model serves memories too: it's set in Models (A1). */}
          <SearchModelMoved snapshot={snapshot} />
        </>
      ) : (
        snapshotState
      )}
      <SettingsDangerZone meta="Remove all documents">
        <DangerAction
          title="Remove all documents"
          description="Takes every document out of search, with the memories Row-Bot took from them. It's reviewed in Knowledge › Documents."
        >
          <Link className="button danger" to={KNOWLEDGE_DOCUMENTS_HREF}>
            Open Documents
          </Link>
        </DangerAction>
      </SettingsDangerZone>
    </div>
  );
}
