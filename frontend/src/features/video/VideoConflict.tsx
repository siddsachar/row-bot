import type { VideoProjectView } from '../../api/types';
import { useOverlay } from '../../ui/overlays';
import { Button } from '../../ui/primitives';
import { shortTime } from '../shell/conversation-groups';
import type { KeptVideoDraft } from './video-drafts';
import { changeWords, versionWords } from './video-words';

/** The video got a newer version while the person had unsaved changes: they say which goes on. */
export function VideoConflict({
  view,
  kept,
  onChoose,
}: {
  view: VideoProjectView;
  kept: KeptVideoDraft;
  onChoose: (mine: boolean) => void;
}) {
  const overlay = useOverlay();
  const newer = view.versions.filter((item) => item.number > kept.base);
  const choose = (mine: boolean) => {
    onChoose(mine);
    overlay.close();
  };
  return (
    <div className="stack draft-conflict">
      <div className="draft-comparison-grid">
        <section aria-labelledby="newer-video-heading">
          <h3 id="newer-video-heading">Newer in this video</h3>
          <ul className="video-conflict-list">
            {newer.map((item) => (
              <li key={item.number}>
                {versionWords(item)}, {shortTime(item.at)}
              </li>
            ))}
          </ul>
        </section>
        <section aria-labelledby="own-video-heading">
          <h3 id="own-video-heading">What you changed</h3>
          <ul className="video-conflict-list">
            {changeWords(kept.was, kept.draft).map((words) => (
              <li key={words}>{words}</li>
            ))}
          </ul>
        </section>
      </div>
      <p className="muted">
        With yours, the scenes and settings are as you have them here once you
        save. Version {view.latest} stays in the list of versions.
      </p>
      <div
        className="button-row draft-conflict-actions"
        role="group"
        aria-label="Choose which to keep"
      >
        <Button onClick={() => choose(false)}>
          Keep version {view.latest}
        </Button>
        <Button onClick={() => choose(true)}>Keep what I changed here</Button>
      </div>
    </div>
  );
}
