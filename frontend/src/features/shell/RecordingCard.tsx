import { useContext, useEffect, useRef, useState } from 'react';
import { Monitor, Square, Video } from 'lucide-react';
import { clientError } from '../../api/errors';
import { Button, Skeleton, StatusDot } from '../../ui/primitives';
import { MediaPreview } from './MediaPreview';
import { useNow } from './background-processes';
import { useFileChanges } from './deleted-files';
import {
  RecordingIoContext,
  clockWords,
  keptWords,
  recordingKept,
  recordingLive,
  recordingSeconds,
  recordingStatus,
  recordingSubject,
  stoppedWords,
  useRecordings,
} from './recordings';

/**
 * A recording a step started (F2), in the conversation: while it records,
 * "Recording · 0:42" with Stop; then the video with a player, saved to the
 * conversation's files, or why there is none. A video that couldn't be saved
 * is kept (5.6): the card says where, with Try saving again and Show in folder.
 */
export function RecordingCard({
  recordingId,
  conversationId,
}: {
  recordingId: string;
  conversationId?: string | null;
}) {
  const io = useContext(RecordingIoContext);
  const feed = useRecordings(io, conversationId ?? undefined);
  const { want, refresh } = feed;
  useEffect(() => want(recordingId), [want, recordingId]);
  // Its video deleted, or brought back: the card says so at once.
  const changes = useFileChanges();
  const seen = useRef(changes);
  useEffect(() => {
    if (seen.current === changes) return;
    seen.current = changes;
    refresh();
  }, [changes, refresh]);
  const view = feed.items.find((item) => item.recording_id === recordingId);
  const [stopping, setStopping] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const live = view ? recordingLive(view) : false;
  const now = useNow(live);

  async function stop() {
    if (!io || !view || stopping) return;
    setStopping(true);
    setError('');
    try {
      feed.merge(await io.stop(view.recording_id));
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setStopping(false);
    }
  }

  async function save() {
    if (!io || !view || saving) return;
    setSaving(true);
    setError('');
    try {
      feed.merge(await io.save(view.recording_id));
    } catch (cause) {
      setError(clientError(cause).message);
      feed.refresh(); // The person may have moved the file meanwhile.
    } finally {
      setSaving(false);
    }
  }

  async function reveal() {
    if (!io || !view) return;
    setError('');
    try {
      const shown = await io.reveal(view.recording_id);
      if (shown?.status === 'opened') return;
      setError("Row-Bot couldn't open the folder.");
      feed.refresh();
    } catch (cause) {
      setError(clientError(cause).message);
    }
  }

  if (!io) return null;
  if (!view)
    return (
      <div
        className="transcript-card recording-card"
        data-kind="recording"
        data-state={feed.loaded ? 'unavailable' : 'loading'}
        role="group"
        aria-label="Recording"
      >
        <Video className="transcript-card-icon" aria-hidden />
        <div className="transcript-card-text">
          {feed.loaded && !feed.error ? (
            <span>This recording is no longer listed.</span>
          ) : feed.error ? (
            <span>Couldn&apos;t check this recording.</span>
          ) : (
            <Skeleton label="Checking the recording" />
          )}
        </div>
        {feed.error && (
          <div className="transcript-card-actions">
            <Button variant="ghost" onClick={feed.refresh}>
              Try again
            </Button>
          </div>
        )}
      </div>
    );

  const seconds = recordingSeconds(view, feed.readAt, now);
  const status = recordingStatus(view, seconds);
  const subject = recordingSubject(view);
  const Icon = view.kind === 'screen' ? Monitor : Video;
  const stopped = view.status === 'recording' ? '' : stoppedWords(view);
  const kept = recordingKept(view);
  return (
    <div
      className="transcript-card recording-card"
      data-kind="recording"
      data-state={view.status}
      role="group"
      aria-label={`${subject}: ${status.label}`}
    >
      <Icon className="transcript-card-icon" aria-hidden />
      <div className="transcript-card-text recording-card-text">
        <strong>
          {view.status === 'recording'
            ? view.kind === 'screen'
              ? 'Recording your screen'
              : "Recording Row-Bot's browser"
            : subject}
        </strong>
        <span className="recording-card-meta">
          <StatusDot
            tone={status.tone}
            pulse={status.pulse}
            label={status.label}
            showLabel
          />
          {view.status === 'recording'
            ? view.max_seconds > 0 && (
                <span>Stops by itself at {clockWords(view.max_seconds)}</span>
              )
            : stopped && <span>{stopped}</span>}
        </span>
        {kept && (
          <span className="recording-card-kept">
            {keptWords(view, feed.here)}
          </span>
        )}
      </div>
      {kept && (view.problem !== 'too_large' || feed.here) && (
        <div className="transcript-card-actions">
          {view.problem !== 'too_large' && (
            <Button disabled={saving} onClick={() => void save()}>
              {saving ? 'Saving…' : 'Try saving again'}
            </Button>
          )}
          {feed.here && (
            <Button variant="ghost" onClick={() => void reveal()}>
              Show in folder
            </Button>
          )}
        </div>
      )}
      {view.status === 'recording' && (
        <div className="transcript-card-actions">
          <Button disabled={stopping} onClick={() => void stop()}>
            <Square size={12} aria-hidden />
            Stop
          </Button>
        </div>
      )}
      {error && (
        <p role="alert" className="transcript-card-error">
          {error}
        </p>
      )}
      {view.status === 'saved' &&
        view.media_ref &&
        [view.media_ref, ...view.later_parts].map((reference, index, all) => (
          <div className="recording-card-preview" key={reference}>
            <MediaPreview
              reference={reference}
              mime={view.mime_type ?? 'video/mp4'}
              label={
                all.length > 1
                  ? `${subject}, part ${index + 1} of ${all.length}`
                  : subject
              }
              downloadName={`${view.kind === 'screen' ? 'screen' : 'browser'}-recording${
                all.length > 1 ? `-part-${index + 1}` : ''
              }.mp4`}
              size={all.length > 1 ? undefined : (view.size_bytes ?? undefined)}
            />
          </div>
        ))}
    </div>
  );
}
