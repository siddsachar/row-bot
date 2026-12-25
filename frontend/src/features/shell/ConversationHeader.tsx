import { useEffect, useRef, useState, type ReactNode } from 'react';
import {
  ArrowLeft,
  ChevronDown,
  Cpu,
  MoreHorizontal,
  PanelRight,
  Pencil,
  Share,
  SquarePen,
  TextSearch,
} from 'lucide-react';
import { AppLink } from '../../ui/app-link';
import { IconButton, Menu, type MenuAction } from '../../ui/primitives';
import { IncognitoMark } from './incognito';
import '../../ui/styles/phone-conversation.css';

/** The server keeps at most 120 characters of a title (B135). */
export const TITLE_LIMIT = 120;

/**
 * The conversation header: the title (click to rename), the current model as
 * a chip, and icon actions for find, share/export and Conversation details.
 * On phones it is one row (D8): `leading` (‹ back), the title with the model
 * under it (a tap switches the model), New chat and a ⋯ menu with Find,
 * Conversation details, Export and Rename, then `menuActions`. The work the
 * chat is on (`workingOn`) and what it waits for (`waiting`, V18) sit under
 * that row; on a desktop `waiting` follows the model. A delegated agent's
 * conversation links back to its parent before the title (above it on
 * phones, B242).
 */
export default function ConversationHeader({
  title,
  canRename,
  onRename,
  model,
  onModel,
  modelWaits = false,
  onNewChat,
  onFind,
  onShare,
  onContext,
  contextPressed,
  contextNew = false,
  contextDisabled = false,
  actions,
  leading,
  incognito = false,
  menuActions,
  trailingMenuActions = [],
  breadcrumb,
  workingOn,
  waiting,
  children,
}: {
  title: string;
  canRename: boolean;
  onRename: (title: string) => Promise<void>;
  model?: string;
  /** Phone layout: the title and the model under it open the model sheet. */
  onModel?: () => void;
  /** The model can't change now (a reply is running). */
  /** The model can't change right now: *onModel* says why. */
  modelWaits?: boolean;
  /** Phone layout: New chat beside ⋯. */
  onNewChat?: () => void;
  onFind?: () => void;
  onShare?: () => void;
  /** Shows or hides Conversation details, or opens its sheet when compact. */
  onContext?: () => void;
  /** Whether the details are on screen (desktop); undefined for a sheet. */
  contextPressed?: boolean;
  /** Something came to the closed details since the chat opened (5.6 K1). */
  contextNew?: boolean;
  contextDisabled?: boolean;
  /** Workspace-owned icon actions (Open panel). */
  actions?: ReactNode;
  /** Shown before the title on compact layouts (the navigation button). */
  leading?: ReactNode;
  /** An incognito chat (N11): its mark beside the title, its words in the tooltip. */
  incognito?: boolean;
  /**
   * Phone layout: fold the actions into one ⋯ menu. These entries (the
   * chat's Incognito, the workspace's own) follow the header's.
   */
  menuActions?: MenuAction[];
  /** Phone layout: items after the header's own (Learning's check item). */
  trailingMenuActions?: MenuAction[];
  /**
   * A delegated agent's conversation: the way back to its parent, and the
   * agent's icon shown before the title on wide layouts. A chat in a
   * project: the project, with its mark (`lead`) in place of the arrow.
   */
  breadcrumb?: {
    to: string;
    title: string;
    icon?: ReactNode;
    lead?: ReactNode;
    label?: string;
  };
  /**
   * Phone layout: the one tap from the chat to the deck or folder it works
   * on (D7), under the header's row.
   */
  workingOn?: ReactNode;
  /** What the chat waits for (V18). */
  waiting?: ReactNode;
  /** Rare, urgent actions such as checking a pending receipt. */
  children?: ReactNode;
}) {
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState(title);
  const [saving, setSaving] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  // Enter commits and disables the input, and disabling a focused input
  // blurs it: without this guard the blur renamed a second time with the
  // same revision and the server answered 409.
  const committing = useRef(false);
  useEffect(() => {
    if (!editing) setValue(title);
  }, [editing, title]);
  useEffect(() => {
    if (!editing) return;
    input.current?.focus();
    input.current?.select();
  }, [editing]);
  async function commit() {
    if (committing.current) return;
    const next = value.trim().slice(0, TITLE_LIMIT);
    if (!next || next === title) {
      setEditing(false);
      return;
    }
    committing.current = true;
    setSaving(true);
    try {
      await onRename(next);
      setEditing(false);
    } finally {
      committing.current = false;
      setSaving(false);
    }
  }
  const phone = menuActions !== undefined;
  const menu: MenuAction[] = phone
    ? [
        ...(onFind
          ? [
              {
                label: 'Find in conversation',
                icon: <TextSearch size={16} />,
                onSelect: onFind,
              },
            ]
          : []),
        ...(onContext
          ? [
              {
                label: 'Conversation details',
                icon: <PanelRight size={16} />,
                disabled: contextDisabled,
                onSelect: onContext,
              },
            ]
          : []),
        ...(onShare
          ? [
              {
                label: 'Export conversation',
                icon: <Share size={16} />,
                onSelect: onShare,
              },
            ]
          : []),
        ...(canRename
          ? [
              {
                label: 'Rename conversation',
                icon: <Pencil size={16} />,
                onSelect: () => undefined,
                // After the menu lets go of focus, so the field keeps it.
                afterClose: () => setEditing(true),
              },
            ]
          : []),
      ]
    : [];
  // The chat's and the workspace's entries, then Learning's, each a group.
  if (phone)
    for (const group of [menuActions, trailingMenuActions])
      group.forEach((action, index) =>
        menu.push(
          index === 0 && menu.length > 0
            ? { ...action, separatorBefore: true }
            : action,
        ),
      );
  // The model under the title: what this chat answers with. Its button
  // reaches up over the title, so a tap on either switches the model.
  const switchModel = phone && onModel;
  return (
    <header
      className="conversation-heading"
      data-layout={phone ? 'phone' : leading ? 'compact' : undefined}
    >
      {leading}
      <div
        className="conversation-title-block"
        data-breadcrumb={breadcrumb ? 'true' : undefined}
      >
        {breadcrumb && (
          <>
            <AppLink
              className="conversation-breadcrumb"
              to={breadcrumb.to}
              aria-label={breadcrumb.label ?? `Back to ${breadcrumb.title}`}
            >
              {breadcrumb.lead ?? <ArrowLeft size={14} aria-hidden />}
              <span>{breadcrumb.title}</span>
            </AppLink>
            {!phone && (
              <>
                <span className="conversation-breadcrumb-separator" aria-hidden>
                  /
                </span>
                {breadcrumb.icon}
              </>
            )}
          </>
        )}
        {editing ? (
          <input
            ref={input}
            className="conversation-title-input"
            aria-label="Conversation title"
            value={value}
            maxLength={TITLE_LIMIT}
            disabled={saving}
            onChange={(event) => setValue(event.target.value)}
            onBlur={() => void commit()}
            onKeyDown={(event) => {
              if (event.key === 'Enter') {
                event.preventDefault();
                void commit();
              } else if (event.key === 'Escape') {
                event.preventDefault();
                setValue(title);
                setEditing(false);
              }
            }}
          />
        ) : (
          <h1
            title={title}
            onClick={() => canRename && !switchModel && setEditing(true)}
            data-renamable={canRename && !switchModel ? 'true' : undefined}
          >
            {title}
          </h1>
        )}
        {incognito && !editing && <IncognitoMark />}
        {switchModel && !editing && (
          <button
            type="button"
            className="conversation-model-switch"
            aria-label={model ? `Model: ${model}` : 'Choose a model'}
            aria-haspopup="dialog"
            aria-disabled={modelWaits || undefined}
            onClick={onModel}
          >
            <span className="conversation-model-name">
              {model || 'Choose a model'}
            </span>
            <ChevronDown size={14} aria-hidden />
          </button>
        )}
        {canRename && !editing && !phone && (
          <IconButton
            size="sm"
            label="Rename conversation"
            className="conversation-rename"
            onClick={() => setEditing(true)}
          >
            <Pencil size={14} aria-hidden />
          </IconButton>
        )}
        {model && !phone && (
          // The composer's model pill is the control; this chip only says
          // which model the conversation uses.
          <span className="conversation-model-chip" title={`Model: ${model}`}>
            <Cpu size={12} aria-hidden />
            <span>{model}</span>
          </span>
        )}
        {!phone && !editing && waiting}
      </div>
      <div
        className="conversation-actions"
        role="group"
        aria-label="Conversation actions"
      >
        {children}
        {phone && onNewChat && (
          <IconButton size="sm" label="New chat" onClick={onNewChat}>
            <SquarePen size={20} aria-hidden />
          </IconButton>
        )}
        {phone && menu.length > 0 && (
          <Menu
            label="Conversation menu"
            iconOnly
            variant="ghost"
            className="conversation-menu icon-action icon-action-sm"
            actions={menu}
          >
            <MoreHorizontal size={20} aria-hidden />
          </Menu>
        )}
        {!phone && onFind && (
          <IconButton label="Find" onClick={onFind}>
            <TextSearch size={16} aria-hidden />
          </IconButton>
        )}
        {!phone && onShare && (
          <IconButton label="Export" onClick={onShare}>
            <Share size={16} aria-hidden />
          </IconButton>
        )}
        {!phone && actions}
        {!phone && onContext && (
          <IconButton
            label="Conversation details"
            data-context-toggle=""
            data-new={contextNew || undefined}
            aria-description={contextNew ? 'Something new' : undefined}
            hint={
              contextNew ? 'Conversation details: something new' : undefined
            }
            shortcut={contextPressed === undefined ? undefined : 'Mod+.'}
            pressed={contextPressed}
            disabled={contextDisabled}
            onClick={onContext}
          >
            <PanelRight size={16} aria-hidden />
            {contextNew && <span className="context-toggle-dot" aria-hidden />}
          </IconButton>
        )}
      </div>
      {phone && (workingOn || waiting) && (
        <div className="conversation-working-on">
          {workingOn}
          {waiting}
        </div>
      )}
    </header>
  );
}
