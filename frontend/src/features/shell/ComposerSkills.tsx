import { useRef, useState, type ReactNode } from 'react';
import * as Popover from '@radix-ui/react-popover';
import { Check } from 'lucide-react';
import type { ConversationComposer } from '../../api/types';
import { Button, Input } from '../../ui/primitives';
import { useTouchFirst } from '../../ui/use-media';

export type ComposerSkillAction = (
  action: 'activate' | 'remove' | 'reset',
  skillId?: string,
) => Promise<void>;

/** Wrap the element the Skills picker should open from. */
export const SkillsAnchor = Popover.Anchor;

interface Row {
  id: string;
  name: string;
  icon: string;
  description: string;
  /** Can't be turned off here: the chat's agent brings it. */
  kept: boolean;
}

/**
 * The skills of this chat: the ones that are on, then the rest of the
 * library. Row-Bot finds a fitting skill by itself, so this is the one place
 * that lists them; the composer shows none. Its children must contain a `SkillsAnchor` (the
 * composer's + button); it opens from the + menu or the /skills command.
 */
export default function ComposerSkills({
  composer,
  disabled,
  action,
  open: controlledOpen,
  onOpenChange,
  onFindMore,
  children,
}: {
  composer: ConversationComposer;
  disabled: boolean;
  action: ComposerSkillAction;
  open?: boolean;
  onOpenChange?(open: boolean): void;
  /** Opens the Skills library. */
  onFindMore?(): void;
  /** Content containing the `SkillsAnchor`. */
  children: ReactNode;
}) {
  const [localOpen, setLocalOpen] = useState(false);
  const open = controlledOpen ?? localOpen;
  const setOpen = onOpenChange ?? setLocalOpen;
  const [query, setQuery] = useState('');
  const touch = useTouchFirst();
  const cameFrom = useRef<Element | null>(null);
  const matches = (row: Row) =>
    `${row.name} ${row.description} ${row.id}`
      .toLocaleLowerCase()
      .includes(query.trim().toLocaleLowerCase());
  const active = composer.active_skills.map((skill) => ({
    id: skill.id,
    name: skill.display_name,
    icon: skill.icon,
    description: skill.description,
    kept: !skill.removable,
  }));
  const library = composer.commands.flatMap((command) =>
    command.handler_kind === 'activate_skill' &&
    command.skill_id &&
    !active.some((row) => row.id === command.skill_id)
      ? {
          id: command.skill_id,
          name: command.label,
          icon: command.icon,
          description: command.description,
          kept: false,
        }
      : [],
  );
  const group = (title: string, rows: Row[], on: boolean) =>
    rows.length > 0 && (
      <div role="group" aria-label={title} className="skills-menu-list">
        <small aria-hidden>{title}</small>
        {rows.map((row) => (
          <button
            key={row.id}
            type="button"
            role="switch"
            aria-checked={on}
            aria-label={row.name}
            className="menu-item skills-menu-row"
            disabled={disabled || row.kept}
            title={row.description}
            onClick={() => void action(on ? 'remove' : 'activate', row.id)}
          >
            <span aria-hidden>{row.icon}</span>
            <span className="menu-item-label">
              {row.name}
              <small>
                {row.kept ? 'From this chat’s agent' : row.description}
              </small>
            </span>
            {on && <Check size={16} aria-hidden />}
          </button>
        ))}
      </div>
    );
  const shownActive = active.filter(matches);
  const shownLibrary = library.filter(matches);
  return (
    <Popover.Root open={open} onOpenChange={setOpen}>
      {children}
      <Popover.Portal>
        <Popover.Content
          className="popover surface-effect skills-menu"
          side="top"
          align="start"
          sideOffset={8}
          collisionPadding={12}
          aria-label="Skills"
          // On a phone the search field's keyboard would cover the list.
          onOpenAutoFocus={(event) => {
            cameFrom.current = document.activeElement;
            if (!touch) return;
            event.preventDefault();
            (event.currentTarget as HTMLElement).focus();
          }}
          // Back to the message, unless the person went somewhere else; on a
          // phone that would raise its keyboard.
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            const back = cameFrom.current;
            if (
              !touch &&
              document.activeElement === document.body &&
              back instanceof HTMLElement &&
              back.isConnected
            )
              back.focus({ preventScroll: true });
          }}
        >
          <small>
            Row-Bot finds the right skill by itself. Turn one on to use it in
            every reply of this chat.
          </small>
          <Input
            type="search"
            aria-label="Search skills"
            value={query}
            placeholder="Search skills"
            onChange={(event) => setQuery(event.target.value)}
          />
          {group('On in this chat', shownActive, true)}
          {composer.library.availability === 'unavailable' ? (
            <small role="status">The Skills library is unavailable.</small>
          ) : (
            group('All skills', shownLibrary, false)
          )}
          {composer.library.availability === 'available' &&
            !shownActive.length &&
            !shownLibrary.length && (
              <small role="status">
                {query.trim() ? 'No skills match.' : 'No skills yet.'}
              </small>
            )}
          <div className="skills-menu-actions">
            {onFindMore && (
              <Button
                variant="ghost"
                onClick={() => {
                  setOpen(false);
                  onFindMore();
                }}
              >
                Find more skills
              </Button>
            )}
            <Button
              variant="ghost"
              disabled={disabled}
              title="Back to the skills new chats start with"
              onClick={() => void action('reset')}
            >
              Reset
            </Button>
          </div>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}
