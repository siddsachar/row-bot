import { useEffect, useState } from 'react';
import { Check } from 'lucide-react';
import { clientError } from '../../api/errors';
import type { SkillDetail } from '../../api/types';
import { useRuntime } from '../../runtime';
import { IconButton } from '../../ui/primitives';
import SayToRunField from '../voice/SayToRunField';

const same = (a: readonly string[], b: readonly string[]) =>
  a.length === b.length && a.every((phrase, index) => phrase === b[index]);

/**
 * Say to run on a skill's page: its phrases, saved with Enter, the tick, or
 * by leaving the field. One that is refused says why and keeps the words.
 */
export default function SkillPhrases({ skillId }: { skillId: string }) {
  const { controller } = useRuntime();
  const [skill, setSkill] = useState<SkillDetail['skill'] | null>(null);
  const [draft, setDraft] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [problem, setProblem] = useState('');
  useEffect(() => {
    const abort = new AbortController();
    controller.skill(skillId, abort.signal).then(
      (detail) => {
        if (abort.signal.aborted || !detail) return;
        setSkill(detail.skill);
        setDraft([...(detail.skill.say_to_run ?? [])]);
      },
      // The page says what is wrong with the skill itself.
      () => undefined,
    );
    return () => abort.abort();
  }, [controller, skillId]);
  // A tool's own guide is not a skill to run.
  if (!skill || skill.tool_guide) return null;
  const kept = skill.say_to_run ?? [];
  const changed = !same(draft, kept);
  const save = async () => {
    // Refused once, it waits for other words.
    if (!changed || saving || problem) return;
    setSaving(true);
    setSaved(false);
    try {
      // The library as it is now: another change may have moved it on.
      const now = await controller.skill(skillId);
      const payload = {
        revision: now!.library_revision,
        name: skillId,
        preference: 'say_to_run',
        value: draft,
      };
      const review = await controller.reviewSkill('skill.preference', payload);
      const receipt = await controller.executeSkill({
        command_id: crypto.randomUUID(),
        type: 'skill.preference',
        payload: { ...payload, review_id: review!.review_id },
      });
      if (receipt.status !== 'completed')
        throw { code: receipt.code ?? 'operation_uncertain' };
      setSkill({ ...skill, say_to_run: draft });
      setSaved(true);
    } catch (cause) {
      setProblem(clientError(cause).message);
    } finally {
      setSaving(false);
    }
  };
  return (
    <form
      className="settings-skill-phrases"
      aria-label="Say to run"
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
      onBlur={(event) => {
        // To the tick is still this field; its press saves.
        if (!event.currentTarget.contains(event.relatedTarget)) void save();
      }}
    >
      <SayToRunField
        kind="skill"
        value={draft}
        error={problem}
        onChange={(phrases) => {
          setProblem('');
          setSaved(false);
          setDraft(phrases);
        }}
      />
      {changed && (
        <IconButton
          type="submit"
          label="Save Say to run"
          variant="primary"
          disabled={saving || Boolean(problem)}
        >
          <Check size={18} aria-hidden />
        </IconButton>
      )}
      <span className="visually-hidden" role="status">
        {saved ? 'Say to run saved.' : ''}
      </span>
    </form>
  );
}
