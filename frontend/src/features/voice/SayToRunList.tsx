import { useNavigate } from 'react-router-dom';
import { Pencil, Sparkles, Zap } from 'lucide-react';
import type { SettingsSnapshot } from '../../api/types';
import { IconButton } from '../../ui/primitives';
import { SettingsGroup, SettingsItem } from '../settings/anatomy';

type Phrase = NonNullable<SettingsSnapshot['voice']['say_to_run']>[number];

/** Why a phrase does nothing now, in the person's words. */
export const PHRASE_REASONS: Record<string, string> = {
  say_to_run_taken: 'Another workflow or skill has it too, so neither runs',
  say_to_run_end_voice: 'Talk keeps it for End voice',
  say_to_run_answer: 'Talk keeps it for yes or no',
  say_to_run_run_control: 'Talk keeps it for Stop and Status',
  say_to_run_filler: 'It has only filler words',
  say_to_run_skill_off: 'The skill is off',
  say_to_run_skill_missing: 'The skill was removed',
};

/** Where the phrase is edited: the workflow's editor, or the skill's settings (`?edit=1`). */
export function phraseEditor(phrase: Pick<Phrase, 'kind' | 'item_id'>) {
  return phrase.kind === 'workflow'
    ? `/?tab=workflows&workflow=${encodeURIComponent(phrase.item_id)}&fix=say_to_run`
    : `/settings/skills/${encodeURIComponent(phrase.item_id)}?edit=1`;
}

/**
 * Settings › Voice › Say to run: every phrase set on a workflow or skill,
 * read-only here. Each row says what it runs (or why it does nothing) and
 * opens the item, where its phrases are edited.
 */
export default function SayToRunList({
  phrases,
}: {
  phrases: readonly Phrase[];
}) {
  const navigate = useNavigate();
  return (
    <SettingsGroup
      title="Say to run"
      anchor="say-to-run"
      note="Talk only: Live voice can’t, and typing has /skill and Run now."
    >
      {phrases.length === 0 ? (
        <SettingsItem
          label="No phrases yet"
          help="Give a workflow or skill a phrase in its editor."
        />
      ) : (
        phrases.map((phrase) => {
          const reason = phrase.reason ? PHRASE_REASONS[phrase.reason] : '';
          const what =
            phrase.kind === 'workflow'
              ? `Starts ${phrase.name}`
              : `Uses the ${phrase.name} skill`;
          return (
            <SettingsItem
              key={`${phrase.kind}:${phrase.item_id}:${phrase.phrase}`}
              label={`“${phrase.phrase}”`}
              help={what}
              icon={
                phrase.kind === 'workflow' ? (
                  <Zap size={16} aria-hidden />
                ) : (
                  <Sparkles size={16} aria-hidden />
                )
              }
              off={Boolean(reason)}
              status={
                reason ? (
                  <span className="status-chip warning">{reason}</span>
                ) : undefined
              }
              bind={false}
              trailing={
                <IconButton
                  size="sm"
                  label={`Edit ${phrase.name}`}
                  onClick={() => navigate(phraseEditor(phrase))}
                >
                  <Pencil size={16} aria-hidden />
                </IconButton>
              }
            />
          );
        })
      )}
    </SettingsGroup>
  );
}
