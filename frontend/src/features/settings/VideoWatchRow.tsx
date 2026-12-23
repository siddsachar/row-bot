import { Film } from 'lucide-react';
import type { ModelsSettingsState } from '../../api/types';
import { Menu } from '../../ui/primitives';
import { SettingsItem, StatusLine } from './anatomy';

type VideoWatch = NonNullable<ModelsSettingsState['video_watch']>;

/**
 * "Watch videos with" (5.6 W4), under Vision: Row-Bot's own frames, or a
 * model that watches the video itself on the person's key. Each choice says
 * what it sends and roughly what it costs; one without its key says so. The
 * row shows only once a native route is offered at all.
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
  const options = watch?.options ?? [];
  if (options.length < 2) return null;
  const current =
    options.find((option) => option.value === watch?.route) ?? options[0];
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
        current.value !== 'frames' && current.hint ? (
          <StatusLine>{current.hint}</StatusLine>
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
              if (option.value !== current.value) onChoose(option.value);
            },
          }))}
        >
          <span className="settings-default-model-name">{current.label}</span>
        </Menu>
      }
    />
  );
}
