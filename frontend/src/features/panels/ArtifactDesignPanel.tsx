import { useEffect, useSyncExternalStore, type ReactNode } from 'react';
import { Button, ErrorState } from '../../ui/primitives';
import ArtifactDesignControls, {
  type DesignControlsView,
} from './ArtifactDesignControls';
import {
  NOT_ACCEPTED,
  type ArtifactDesignSession,
  type DesignSessionState,
} from './artifact-design-sessions';
import type { DesignLook } from './artifact-design-values';

/** What is known about a change Row-Bot hasn't confirmed, and what happens next. */
function words(
  { attempt, stillUnknown }: DesignSessionState,
  offline: boolean,
): string {
  if (attempt?.status === 'preparing' || attempt?.status === 'pending')
    return 'Your last change is still being saved.';
  if (attempt?.status === 'rejected') return NOT_ACCEPTED;
  if (attempt?.status === 'partial')
    return 'Your last change may be only partly saved. Check now finishes it; new changes wait until then.';
  return `${
    stillUnknown
      ? "Row-Bot still can't tell whether your last change was saved."
      : "Row-Bot couldn't confirm your last change."
  } ${
    offline
      ? 'It checks by itself once the connection is back; new changes wait until then.'
      : 'New changes wait until it can.'
  }`;
}

export type ArtifactDesignPanelProps = {
  session: ArtifactDesignSession;
  /** Row-Bot can't be reached: a lost change is looked up once it can. */
  offline?: boolean;
  resourceRevision: string;
  pageId: string;
  selectedElementId?: string;
  /** How the selected element looks on the canvas now. */
  look?: DesignLook;
  /** The selected text's own text field. */
  textEditor?: ReactNode;
  onSelectElement: (elementId: string) => void;
  onClearSelection?: () => void;
  onSelectionLost: (elementId: string) => void;
  onReload: () => void;
  visible: boolean;
  onDraftText: (text: string) => void;
  /** Which inspector view to show. */
  view: DesignControlsView;
};

export default function ArtifactDesignPanel(props: ArtifactDesignPanelProps) {
  const { session, visible } = props;
  const state = useSyncExternalStore(session.subscribe, session.getSnapshot);
  useEffect(() => {
    if (!visible) session.hide();
    return () => session.hide();
  }, [session, visible]);
  if (!visible) return null;
  if (state.revoked)
    return (
      <ErrorState title="Design access changed">
        This retained draft is unavailable in the current binding.
      </ErrorState>
    );
  const attempt = state.attempt;
  return (
    <div className="design-controls-host">
      {state.notice && (
        <p className="inspector-status" role="status">
          {state.notice}
        </p>
      )}
      {attempt && (
        <div
          className="inspector-callout"
          role="group"
          aria-label="Your last change"
        >
          <p role="status">{words(state, Boolean(props.offline))}</p>
          {attempt.status === 'rejected' ? (
            <Button onClick={session.dismissRejection}>OK</Button>
          ) : (
            ['uncertain', 'partial'].includes(attempt.status) && (
              <Button
                disabled={state.recovering}
                onClick={() => {
                  void session.recover().catch(() => undefined);
                }}
              >
                {state.recovering ? 'Checking…' : 'Check now'}
              </Button>
            )
          )}
        </div>
      )}
      <ArtifactDesignControls
        view={props.view}
        resourceId={session.scope.resource_id}
        resourceRevision={props.resourceRevision}
        pageId={props.pageId}
        selectedElementId={props.selectedElementId}
        look={props.look}
        textEditor={props.textEditor}
        visible={visible}
        session={session.form}
        blocked={Boolean(attempt)}
        load={session.load}
        thumbnail={session.thumbnail}
        review={session.review}
        apply={session.apply}
        upload={session.upload}
        mutatePreset={session.mutatePreset}
        draftFix={session.draftFix}
        suggestBrand={session.suggestBrand}
        onSelectElement={props.onSelectElement}
        onClearSelection={props.onClearSelection}
        onSelectionLost={props.onSelectionLost}
        onReload={props.onReload}
        onDraftText={(text) => {
          session.guard();
          props.onDraftText(text);
        }}
      />
    </div>
  );
}
