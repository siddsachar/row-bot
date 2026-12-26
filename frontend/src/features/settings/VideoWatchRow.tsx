import { useState } from 'react';
import { Film } from 'lucide-react';
import type { ModelsSettingsState } from '../../api/types';
import { Button, Menu } from '../../ui/primitives';
import { SettingsItem, StatusLine } from './anatomy';

type VideoWatch = NonNullable<ModelsSettingsState['video_watch']>;

/**
 * No clutter: the row shows once a native route can be chosen (its key is
 * connected), or while one is still chosen. Until then its links lead to Vision.
 */
export function videoWatchShown(watch: VideoWatch | undefined) {
  const options = watch?.options ?? [];
  const current =
    options.find((option) => option.value === watch?.route) ?? options[0];
  return (
    !!current &&
    (current.value !== 'frames' ||
      options.some((option) => option.value !== 'frames' && option.available))
  );
}

/**
 * "Watch videos with" (5.6 W4), under Vision: Row-Bot's own frames, or a
 * model that watches the video itself on the person's key or plan. Each
 * choice says what it sends and roughly what it costs; one without its key
 * says so. The row keeps to one short line of what the person must know;
 * Details puts the whole hint in its place, so nothing is said twice (W8).
 */
export default function VideoWatchRow({
  watch,
  disabled,
  onChoose,
}: {
  watch: VideoWatch | undefined;
  disabled: boolean;
  onChoose: (route: string) => void;
}) {
  const [details, setDetails] = useState(false);
  const options = watch?.options ?? [];
  const current =
    options.find((option) => option.value === watch?.route) ?? options[0];
  if (!current || !videoWatchShown(watch)) return null;
  const native = current.value !== 'frames' && !!current.hint;
  const more = native && !!current.summary && current.summary !== current.hint;
  const line = more && !details ? current.summary : current.hint;
  return (
    <SettingsItem
      label="Watch videos with"
      help="How Row-Bot watches a video you share."
      icon={<Film size={16} aria-hidden />}
      anchor="video-watch"
      sub
      bind={false}
      // What leaves the computer and its price, wherever a native route is chosen (D5).
      status={
        native ? (
          <StatusLine>
            {line}
            {more && (
              <>
                {' '}
                <Button
                  className="settings-link settings-link-inline"
                  aria-expanded={details}
                  onClick={() => setDetails(!details)}
                >
                  {details ? 'Less' : 'Details'}
                </Button>
              </>
            )}
          </StatusLine>
        ) : undefined
      }
      control={
        <Menu
          label="Watch videos with"
          className="settings-default-model"
          disabled={disabled}
          actions={options.map((option) => ({
            label: option.label,
            description: option.hint,
            selected: option.value === current.value,
            disabled: !option.available,
            onSelect: () => {
              if (option.value !== current.value) {
                setDetails(false);
                onChoose(option.value);
              }
            },
          }))}
        >
          <span className="settings-default-model-name">{current.label}</span>
        </Menu>
      }
    />
  );
}
