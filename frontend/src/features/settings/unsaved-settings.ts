import { createContext } from 'react';
import type { SettingsDraftOwner } from './SettingsSnapshotPanels';

/** What is typed and not saved in Settings, for a field deep in one of its pages. */
export const UnsavedSettings = createContext<SettingsDraftOwner | null>(null);
