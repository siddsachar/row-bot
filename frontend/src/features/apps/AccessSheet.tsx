import { useEffect, useState } from 'react';
import type {
  AccessPresetView,
  PlanAccess,
  PlanContinueRequest,
  PlanTool,
} from '../../api/types';

type AccessPresetId = AccessPresetView['id'];
import { Button, Disclosure, Select } from '../../ui/primitives';
import { ModalTask } from '../../ui/overlays';
import { APP_APPROVALS } from '../shell/approval-levels';

const PRESETS: [AccessPresetId, string, string][] = [
  ['read_only', 'Read only', 'Looks things up. Cannot change anything.'],
  ['ask', 'Ask before changes', 'Looks things up. Changes need approval.'],
  [
    'full',
    'Full access',
    'Makes routine changes without asking. Risky actions still need approval.',
  ],
];
/** Offered only while it is what the app has, so picking a preset is always a change the person made. */
const CUSTOM: ['custom', string, string] = [
  'custom',
  'Custom',
  'Keeps each tool as it is now.',
];

const asSet = (access: PlanAccess) =>
  access.preset === 'custom'
    ? Object.fromEntries(access.tools.map((tool) => [tool.name, tool.state]))
    : {};

/** Which group a tool belongs to; the groups do not depend on the preset. */
function groupOf(tool: PlanTool) {
  if (tool.always_asks) return 'Always needs approval';
  if (tool.effect === 'spends') return 'Uses credits';
  return tool.effect === 'read_only' ? 'Looks things up' : 'Makes changes';
}

function readable(tool: PlanTool) {
  return tool.title || tool.name;
}

export function ToolGroups({ tools }: { tools: PlanTool[] }) {
  return (
    <div className="access-groups">
      {[
        'Looks things up',
        'Makes changes',
        'Uses credits',
        'Always needs approval',
      ].map((group) => {
        const members = tools.filter((tool) => groupOf(tool) === group);
        return members.length ? (
          <Disclosure key={group} summary={group} meta={String(members.length)}>
            <ul className="access-tools">
              {members.map((tool) => (
                <li key={tool.name}>
                  <strong>{readable(tool)}</strong>
                  {tool.description && <small>{tool.description}</small>}
                </li>
              ))}
            </ul>
          </Disclosure>
        ) : null;
      })}
    </div>
  );
}

/** "Here's what {app} can do": a preset, readable tools, and optional per-tool choices. */
export default function AccessSheet({
  open,
  name,
  access,
  change,
  chosen = false,
  busy,
  onAllow,
  onCancel,
}: {
  open: boolean;
  name: string;
  access: PlanAccess | null;
  change: boolean;
  /** Chosen when connecting (look things up, or make changes too): shown, not asked again. */
  chosen?: boolean;
  busy: boolean;
  onAllow: (choice: PlanContinueRequest) => void;
  onCancel: () => void;
}) {
  const [preset, setPreset] = useState<AccessPresetId | 'custom'>('ask');
  const [overrides, setOverrides] = useState<Record<string, PlanTool['state']>>(
    {},
  );
  useEffect(() => {
    if (open && access) {
      setPreset(access.preset);
      // A custom policy stays as it is until the person changes a tool.
      setOverrides(access.keeps ? {} : asSet(access));
    }
  }, [open, access]);
  const tools = access?.tools ?? [];
  // Signed in to look things up only: changes are allowed later, from its Access, with one more sign-in.
  const readsOnly = Boolean(access?.limited) && !change;
  // Presets differ only in how changes are made: none to make, none allowed, or already chosen: nothing to ask.
  const changes = tools.some((tool) => tool.effect !== 'read_only');
  // Signed in to look things up, with uses of credits ticked: those tools are on, and ask.
  const credits = tools.filter(
    (tool) =>
      tool.state === 'ask' &&
      (readsOnly ? tool.effect !== 'read_only' : tool.effect === 'spends'),
  );
  // It has its access already: what it may do stays, and only its new or changed tools are shown to be allowed.
  const keeps = change ? '' : (access?.keeps ?? '');
  const choosing = changes && !readsOnly && !(chosen && !change) && !keeps;
  // What it says comes from what its tools do, never from the choice alone.
  const makes = tools.filter(
    (tool) => tool.effect !== 'read_only' && tool.state !== 'off',
  );
  const unasked = makes.some((tool) => tool.state === 'use');
  const title = change
    ? `Change what ${name} can do`
    : `Here's what ${name} can do`;
  return (
    <ModalTask
      open={open}
      title={title}
      description={
        keeps
          ? 'Look over what is new, then allow it. You can change this later.'
          : choosing
            ? 'Choose how much it can do on its own. You can change this later.'
            : !changes
              ? 'It only looks things up: it cannot change anything.'
              : unasked
                ? 'It can make changes without asking. You can change this later.'
                : !makes.length ||
                    ((readsOnly || access?.preset === 'read_only') &&
                      makes.length === credits.length)
                  ? credits.length
                    ? 'It looks things up, as you chose. Its Access can allow changes later.'
                    : 'It looks things up only, as you chose. Its Access can allow changes later.'
                  : 'Its changes need approval, as you chose. You can change this later.'
      }
      onOpenChange={(value) => {
        if (!value) onCancel();
      }}
    >
      <div className="stack">
        {keeps && <p>{keeps}</p>}
        {choosing && (
          <fieldset className="access-presets">
            <legend className="visually-hidden">Access</legend>
            {(access?.preset === 'custom' ? [CUSTOM, ...PRESETS] : PRESETS).map(
              ([id, label, description]) => (
                <label
                  key={id}
                  className="access-preset"
                  data-selected={preset === id}
                >
                  <input
                    type="radio"
                    name="access-preset"
                    value={id}
                    checked={preset === id}
                    disabled={readsOnly && id !== 'read_only'}
                    onChange={() => {
                      // Picking a preset sets every tool from it; Customise can then adjust single tools.
                      setPreset(id);
                      setOverrides(
                        id === 'custom' && access ? asSet(access) : {},
                      );
                    }}
                    data-initial-focus={preset === id ? true : undefined}
                  />
                  <span>
                    <strong>{label}</strong>
                    <small>{description}</small>
                  </span>
                </label>
              ),
            )}
          </fieldset>
        )}
        {changes && !readsOnly && access?.preset !== 'read_only' && (
          <p className="settings-help">{APP_APPROVALS}</p>
        )}
        {choosing && tools.some((tool) => tool.effect === 'spends') && (
          <p className="settings-help">
            Tools that use your credits are off in Read only. Otherwise they ask
            the first time in each chat.
          </p>
        )}
        {!choosing && !keeps && credits.length > 0 && (
          <p className="settings-help">
            You allowed it to use your credits. It asks{' '}
            {credits.every((tool) => tool.effect === 'spends')
              ? 'the first time in each chat.'
              : 'the first time in each chat, and every time if that also changes something or Row-Bot can’t tell.'}
          </p>
        )}
        {access?.note && <p className="settings-help">{access.note}</p>}
        {tools.length ? (
          <ToolGroups tools={tools} />
        ) : (
          <p className="settings-help">It has no tools to choose yet.</p>
        )}
        {tools.length > 0 && (
          <Disclosure summary="Customise">
            <ul className="access-tools">
              {tools.map((tool) => (
                <li key={tool.name} className="access-tool-choice">
                  <span>
                    <strong>{readable(tool)}</strong>
                    <small>
                      {groupOf(tool)}
                      {tool.uses_credits && tool.effect !== 'spends'
                        ? ', uses credits'
                        : ''}
                    </small>
                  </span>
                  <Select
                    aria-label={`What ${readable(tool)} may do`}
                    value={overrides[tool.name] ?? (keeps ? tool.state : '')}
                    onChange={(event) => {
                      const value = event.target.value as
                        PlanTool['state'] | '';
                      const next = { ...overrides };
                      if (value) next[tool.name] = value;
                      else delete next[tool.name];
                      setOverrides(next);
                    }}
                  >
                    {preset !== 'custom' && !keeps && (
                      <option value="">As chosen above</option>
                    )}
                    {!tool.always_asks && (
                      <option
                        value="use"
                        disabled={readsOnly && tool.beyond_sign_in}
                      >
                        Use without asking
                      </option>
                    )}
                    <option
                      value="ask"
                      disabled={readsOnly && tool.beyond_sign_in}
                    >
                      {tool.effect === 'spends'
                        ? 'Ask the first time in each chat'
                        : 'Needs approval'}
                    </option>
                    {tool.uses_credits && tool.effect === 'mutation' && (
                      <option
                        value="first"
                        disabled={readsOnly && tool.beyond_sign_in}
                      >
                        Ask the first time in each chat
                      </option>
                    )}
                    <option value="off">Off</option>
                  </Select>
                </li>
              ))}
            </ul>
          </Disclosure>
        )}
        <div className="app-dialog-actions">
          <Button onClick={onCancel}>Cancel</Button>
          <Button
            variant="primary"
            disabled={busy || !access}
            onClick={() =>
              access &&
              onAllow(
                keeps
                  ? // Only what was changed here: everything else stays as it is.
                    { overrides, tools_digest: access.tools_digest }
                  : {
                      // Every tool says its own state; only one its sign-in doesn't cover signs in again.
                      preset:
                        preset !== 'custom'
                          ? preset
                          : access.limited
                            ? 'read_only'
                            : 'ask',
                      overrides,
                      tools_digest: access.tools_digest,
                    },
              )
            }
          >
            {change ? 'Save' : 'Allow'}
          </Button>
        </div>
      </div>
    </ModalTask>
  );
}
