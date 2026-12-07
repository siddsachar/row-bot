import { useEffect, useRef, useState } from 'react';
import { Upload } from 'lucide-react';
import { clientError } from '../../api/errors';
import { useRuntime } from '../../runtime';
import { IconButton, Select } from '../../ui/primitives';
import { FIT } from './video-words';

/**
 * A video's music (V12): none, music made to fit its cut, or the person's own
 * track. The chat's sound files are offered by name, and a track added here
 * is uploaded into the chat first, as any file the person adds.
 */
export function VideoMusic({
  conversationId,
  value,
  disabled,
  onChange,
  onError,
}: {
  conversationId: string;
  value: string;
  disabled: boolean;
  onChange: (music: string) => void;
  onError: (message: string) => void;
}) {
  const { controller } = useRuntime();
  const [tracks, setTracks] = useState<string[]>([]);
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
    value && value !== FIT && !tracks.includes(value)
      ? [value, ...tracks]
      : tracks;
  return (
    <div className="video-look" role="group" aria-label="Music">
      <span className="video-cast-name">Music</span>
      <Select
        aria-label="Music for this video"
        className="video-music"
        value={value}
        disabled={disabled || adding}
        onChange={(event) => onChange(event.target.value)}
      >
        <option value="">No music</option>
        <option value={FIT}>Made to fit</option>
        {names.map((name) => (
          <option key={name} value={name}>
            {name}
          </option>
        ))}
      </Select>
      <IconButton
        size="sm"
        label="Add your own music file"
        disabled={disabled || adding}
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
    </div>
  );
}
