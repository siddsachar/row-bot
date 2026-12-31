import { useEffect, useRef, useState } from 'react';
import { Upload } from 'lucide-react';
import { clientError } from '../../api/errors';
import { useRuntime } from '../../runtime';
import { IconButton, Select, Toggle } from '../../ui/primitives';
import { FIT } from './video-words';

/** One of the person's own tracks kept in another chat: copied into this one when the video is saved. */
type Track = { ref: string; name: string };

/**
 * A video's music (V12, V15's track library): none, music made to fit its
 * cut, or the person's own track; and whether it has any sound at all. This chat's sound files come first, then
 * the person's tracks from their other chats; a track added here is uploaded
 * into the chat first, as any file the person adds.
 */
export function VideoMusic({
  conversationId,
  value,
  from,
  silent,
  disabled,
  onChange,
  onSilent,
  onError,
}: {
  conversationId: string;
  value: string;
  /** The other chat's track chosen, by its reference, until saved. */
  from?: string;
  /** Made with no sound at all: its music is kept, not heard. */
  silent: boolean;
  disabled: boolean;
  onChange: (music: string, from?: string) => void;
  onSilent: (silent: boolean) => void;
  onError: (message: string) => void;
}) {
  const { controller } = useRuntime();
  const [tracks, setTracks] = useState<string[]>([]);
  const [others, setOthers] = useState<Track[]>([]);
  const [adding, setAdding] = useState(false);
  const picker = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const abort = new AbortController();
    controller
      .outputs(
        { conversation_id: conversationId, show: 'uploads', kind: 'audio' },
        abort.signal,
      )
      .then(
        (page) => setTracks(page?.items.map((item) => item.name) ?? []),
        () => undefined, // No list: the current choice still shows.
      );
    controller.outputs({ show: 'uploads', kind: 'audio' }, abort.signal).then(
      (page) =>
        setOthers(
          (page?.items ?? [])
            .filter((item) => item.conversation_id !== conversationId)
            .map((item) => ({ ref: item.ref, name: item.name })),
        ),
      () => undefined, // No library: this chat's tracks still show.
    );
    return () => abort.abort();
  }, [controller, conversationId]);

  async function add(file: File) {
    setAdding(true);
    try {
      const saved = await controller.upload(conversationId, file);
      setTracks((names) => [
        saved.name,
        ...names.filter((name) => name !== saved.name),
      ]);
      onChange(saved.name);
    } catch (cause) {
      onError(clientError(cause).message);
    } finally {
      setAdding(false);
    }
  }

  const names =
    value && value !== FIT && !from && !tracks.includes(value)
      ? [value, ...tracks]
      : tracks;
  // A track kept in several chats is offered once, its newest copy.
  const library = others.filter(
    (track, index) =>
      !names.includes(track.name) &&
      others.findIndex((other) => other.name === track.name) === index,
  );
  return (
    <div className="video-look" role="group" aria-label="Music">
      <span className="video-cast-name">Music</span>
      <Select
        aria-label="Music for this video"
        className="video-music"
        value={from || value}
        disabled={disabled || silent || adding}
        onChange={(event) => {
          const track = library.find((item) => item.ref === event.target.value);
          if (track) onChange(track.name, track.ref);
          else onChange(event.target.value);
        }}
      >
        <option value="">No music</option>
        <option value={FIT}>Made to fit</option>
        {names.map((name) => (
          <option key={name} value={name}>
            {name}
          </option>
        ))}
        {library.length > 0 && (
          <optgroup label="Your other tracks">
            {library.map((track) => (
              <option key={track.ref} value={track.ref}>
                {track.name}
              </option>
            ))}
          </optgroup>
        )}
      </Select>
      <IconButton
        size="sm"
        label="Add your own music file"
        disabled={disabled || silent || adding}
        onClick={() => picker.current?.click()}
      >
        <Upload size={16} aria-hidden />
      </IconButton>
      <input
        ref={picker}
        type="file"
        accept="audio/*"
        hidden
        onChange={(event) => {
          const file = event.target.files?.[0];
          event.target.value = '';
          if (file) void add(file);
        }}
      />
      <label className="video-captions">
        <Toggle
          label="No sound"
          checked={silent}
          disabled={disabled}
          onChange={(event) => onSilent(event.target.checked)}
        />
        <span aria-hidden>No sound</span>
      </label>
      {silent && (
        <p className="video-silent-note">
          Lines and music are kept, not heard.
        </p>
      )}
    </div>
  );
}
