import type { SettingsSnapshot } from '../../api/types';
import { SettingsGroup } from './anatomy';
import {
  SwitchSetting,
  type SettingsMutationIO,
} from './SettingsSnapshotPanels';

/**
 * "Create skills while chatting" (D29: Preferences' old "Learn new skills"),
 * on Settings › Skills above the drafts it makes (audit #9). It works with
 * Learning on or off, so Learning only links here.
 */
export default function SkillsWhileChatting({
  preferences,
  mutation,
}: {
  preferences: SettingsSnapshot['preferences'];
  mutation: SettingsMutationIO;
}) {
  return (
    <SettingsGroup
      title="While chatting"
      anchor="identity.self_improvement_enabled"
    >
      <SwitchSetting
        mutation={mutation}
        field="identity.self_improvement_enabled"
        label="Create skills while chatting"
        hint={`${preferences.identity.name || 'Row-Bot'} offers to save multi-step work as a skill, and suggests improvements to the skills it uses. Nothing is saved until you approve. This works with Learning on or off.`}
        value={preferences.identity.self_improvement_enabled}
      />
    </SettingsGroup>
  );
}
