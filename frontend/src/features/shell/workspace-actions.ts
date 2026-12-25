import { createContext, useContext, type ReactNode } from 'react';
import type { ProfileSummary } from '../settings/GoalProfileSettings';

export type WorkspaceActions = {
  resetLayout: () => void;
  /** Start a new chat that uses this agent profile. */
  startProfileChat?: (profile: ProfileSummary) => void;
  /** Start a new chat with this text waiting in the composer (never sent), pointed at `documents` in Knowledge. */
  newChat?: (draft?: string, options?: { documents?: string[] }) => void;
  /** Start a new chat in a project, sending this first message (none: an empty chat); with `coordinator`, its coordinator (P9). */
  newProjectChat?: (
    project: string,
    firstMessage?: string,
    options?: { coordinator?: boolean },
  ) => void;
  /** Open the sidebar's Agents dialog (the reusable agent profiles). */
  openAgentProfiles?: (returnFocusTo: HTMLElement | null) => void;
  /**
   * Below desktop width a routed page that has its own header carries the
   * navigation toggle and Workspace commands there, so phones and tablets
   * see one header, not two stacked bars (B119).
   */
  compactControls?: { navigation: ReactNode; commands: ReactNode };
  /** A phone header's end, after Search: a place portals its own icons here (Chats' New chat and ⋯). */
  phoneHeaderSlot?: HTMLElement | null;
  /** Where a phone header names the place: Chats portals its Chats | Files here, in place of the name. */
  phoneTitleSlot?: HTMLElement | null;
};

export const WorkspaceActionsContext = createContext<WorkspaceActions | null>(
  null,
);

export function useWorkspaceActions() {
  return useContext(WorkspaceActionsContext);
}
