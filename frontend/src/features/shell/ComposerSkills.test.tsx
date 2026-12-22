import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { expect, it, vi } from 'vitest';
import type { ConversationComposer } from '../../api/types';
import ComposerSkills, { SkillsAnchor } from './ComposerSkills';

const composer: ConversationComposer = {
  schema_version: 1,
  conversation_id: 'conversation-a',
  conversation_revision: '4',
  composer_revision: 'composer-4',
  library: { availability: 'available', revision: 'skills-2' },
  smart_skills_off: false,
  active_skills: [
    {
      id: 'review',
      display_name: 'Careful review',
      icon: '🔎',
      description: 'Review carefully.',
      library_source: 'bundled',
      source: 'auto',
      removable: true,
    },
  ],
  commands: ['review', 'write'].map((id) => ({
    id: `skill:${id}`,
    token: `/${id}`,
    aliases: [],
    label: id === 'review' ? 'Careful review' : 'Clear writing',
    description: id === 'review' ? 'Review carefully.' : 'Write clearly.',
    icon: '✍️',
    category: 'Skills',
    argument_mode: 'none',
    argument_hint: '',
    handler_kind: 'activate_skill',
    skill_id: id,
  })),
  command_total: 2,
  commands_truncated: false,
};

async function openPicker(
  props: Partial<Omit<Parameters<typeof ComposerSkills>[0], 'children'>> = {},
) {
  const user = userEvent.setup();
  const action = vi.fn().mockResolvedValue(undefined);
  function Anchored() {
    const [open, setOpen] = useState(false);
    return (
      <ComposerSkills
        composer={composer}
        disabled={false}
        action={action}
        {...props}
        open={open}
        onOpenChange={setOpen}
      >
        <SkillsAnchor asChild>
          <button type="button" onClick={() => setOpen(true)}>
            Add files and more
          </button>
        </SkillsAnchor>
      </ComposerSkills>
    );
  }
  render(<Anchored />);
  await user.click(screen.getByRole('button', { name: 'Add files and more' }));
  return { user, action, menu: within(screen.getByRole('dialog')) };
}

it('lists what is on first, once, and turns skills on and off', async () => {
  const { user, action, menu } = await openPicker();
  const on = within(menu.getByRole('group', { name: 'On in this chat' }));
  const all = within(menu.getByRole('group', { name: 'All skills' }));
  expect(all.queryByRole('switch', { name: 'Careful review' })).toBeNull();

  await user.click(on.getByRole('switch', { name: 'Careful review' }));
  expect(action).toHaveBeenLastCalledWith('remove', 'review');
  await user.click(all.getByRole('switch', { name: 'Clear writing' }));
  expect(action).toHaveBeenLastCalledWith('activate', 'write');
  await user.click(menu.getByRole('button', { name: 'Reset' }));
  expect(action).toHaveBeenLastCalledWith('reset');
});

it('searches names and what skills do', async () => {
  const { menu } = await openPicker();
  const box = menu.getByRole('searchbox', { name: 'Search skills' });
  fireEvent.change(box, { target: { value: 'write clearly' } });
  expect(menu.getAllByRole('switch')).toHaveLength(1);
  fireEvent.change(box, { target: { value: 'nothing like it' } });
  expect(menu.getByRole('status')).toHaveTextContent('No skills match.');
});

it("can't turn off a skill the chat's agent brings, and says where it's from", async () => {
  const { menu } = await openPicker({
    composer: {
      ...composer,
      active_skills: [{ ...composer.active_skills[0], removable: false }],
    },
  });
  const kept = menu.getByRole('switch', { name: 'Careful review' });
  expect(kept).toBeDisabled();
  expect(kept).toHaveTextContent('From this chat’s agent');
});

it('reports unavailable libraries truthfully', async () => {
  const { menu } = await openPicker({
    composer: {
      ...composer,
      library: { availability: 'unavailable', revision: 'unavailable' },
    },
  });
  expect(menu.getByRole('status')).toHaveTextContent(
    'The Skills library is unavailable.',
  );
});

it('leads to the Skills library to find more', async () => {
  const onFindMore = vi.fn();
  const { user, menu } = await openPicker({ onFindMore });
  await user.click(menu.getByRole('button', { name: 'Find more skills' }));
  expect(onFindMore).toHaveBeenCalledOnce();
  expect(screen.queryByRole('dialog')).toBeNull();
});
