import { useRef, useState, type RefObject } from 'react';
import * as Popover from '@radix-ui/react-popover';
import { AlertTriangle, ChevronDown, SlidersHorizontal } from 'lucide-react';
import type {
  ConversationModelStatus,
  ModelChoice,
  ReasoningSelectionValue,
  ReasoningView,
} from '../../api/types';
import { usePlace } from '../../api/place';
import {
  Button,
  Disclosure,
  Hint,
  IconButton,
  Input,
  Segmented,
  Select,
  StatusDot,
} from '../../ui/primitives';
import { hasLocalModelSettings } from '../local-runtime/LocalModelSheet';
import ModelList, {
  type ListedModel,
  type VisibilityAction,
} from './ModelList';
import {
  modelPlaceIcon,
  modelRefName,
  reconnectWords,
  splitModelLabel,
} from './model-choices';

function selectionKey(value: ReasoningSelectionValue) {
  return JSON.stringify(value);
}

/**
 * The composer's model pill and picker (parity row 6): a local/cloud glyph,
 * "Chat only" when tools are off, and the unavailable state with its reason
 * and one fix ("Reconnect", "Choose another model"); never "Ready" for a
 * model that cannot answer (B115). The list itself is the shared ModelList.
 */
export default function ModelPicker({
  models,
  current,
  status,
  runtimeMode,
  disabled,
  waits = '',
  onWait,
  open,
  onOpenChange,
  onChoose,
  onChatOnly,
  reasoning,
  thinkingLabel,
  onThinking,
  onConnect,
  onReconnect,
  onManage,
  onModelSettings,
  onSetup,
  onVisibility,
  search,
  anchor,
  returnFocusTo,
}: {
  models: readonly ModelChoice[];
  current: string | undefined;
  /** The server's view of the conversation's model (ready, unavailable, missing). */
  status?: ConversationModelStatus | null;
  runtimeMode?: string;
  disabled: boolean;
  /** Why the model can't change right now; pressing the control says it (*onWait*) instead of opening the list. */
  waits?: string;
  onWait?: () => void;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onChoose: (model: ModelChoice) => void;
  /** Switch the chat to Chat only, the fix for a model that can't use tools. */
  onChatOnly?: () => void;
  reasoning: ReasoningView | null;
  thinkingLabel: string;
  onThinking: (selection: ReasoningSelectionValue) => void;
  /** Open a provider's sheet to connect it (its ID), or Settings › Models. */
  onConnect: (providerId?: string) => void;
  /** Reconnect the conversation's provider (defaults to onConnect). */
  onReconnect?: () => void;
  /** Open the model catalog settings. */
  onManage: () => void;
  /** Open a model's own settings sheet (a model on this computer, U1). */
  onModelSettings?: (modelRef: string) => void;
  /** Open Setup when no model can be chosen yet (a fresh profile). */
  onSetup?: () => void;
  /** Favourite or hide a model from its row (F10). */
  onVisibility?: (model: ModelChoice, action: VisibilityAction) => void;
  /** Every connected provider's models matching what is typed. */
  search?: (
    query: string,
    signal: AbortSignal,
  ) => Promise<readonly ListedModel[]>;
  /**
   * Open over this element instead of from the pill: a one-line composer
   * keeps the model in its + menu, so the picker opens above the field.
   */
  anchor?: RefObject<HTMLElement | null>;
  /** Where focus goes when a triggerless picker closes. */
  returnFocusTo?: () => HTMLElement | null;
}) {
  const place = usePlace();
  const [budget, setBudget] = useState('');
  // The level just chosen here: only then does the picker say new chats start
  // on it, so the line is never out of date. Closing or another model forgets it.
  const [chosen, setChosen] = useState<{ model: string; key: string } | null>(
    null,
  );
  if (chosen && (!open || chosen.model !== reasoning?.model_ref))
    setChosen(null);
  const think = (selection: ReasoningSelectionValue) => {
    setChosen(
      reasoning && selection.kind !== 'provider_default'
        ? { model: reasoning.model_ref, key: selectionKey(selection) }
        : null,
    );
    onThinking(selection);
  };
  const input = useRef<HTMLInputElement>(null);
  // A triggerless picker opened from elsewhere (a phone's header model)
  // gives focus back to what opened it while that is still on screen.
  const opener = useRef<HTMLElement | null>(null);
  const selected = models.find((model) => model.model_ref === current);
  const missing = status?.state === 'missing' || !current;
  const unavailable =
    status?.state === 'unavailable' ||
    (!status && selected?.available === false);
  const name = missing
    ? 'Choose a model'
    : selected
      ? splitModelLabel(selected.label).name
      : modelRefName(current) || 'Choose a model';
  const where = status?.execution_location ?? selected?.execution_location;
  const chatOnly = runtimeMode === 'chat_only';
  const choices = reasoning?.choices ?? [];
  const short = (label: string) =>
    label === 'Provider default' ? 'Default' : label;
  const segmented =
    choices.length > 1 &&
    choices.length <= 5 &&
    choices.every((choice) => short(choice.label).length <= 12);
  const currentThinking = reasoning ? selectionKey(reasoning.selection) : '';
  const reason = unavailable
    ? `Unavailable — ${status?.reason || "it isn't ready right now"}`
    : '';
  // Its server's check hasn't run or is running: messages go, and wait for it.
  const checking = status?.state === 'checking' ? status.reason : '';
  const Glyph = modelPlaceIcon(where);
  const runs =
    where === 'cloud'
      ? 'Cloud model'
      : where === 'remote'
        ? `Runs through ${status?.server_name || 'your server'}`
        : place.kind === 'this_computer'
          ? 'Runs on this computer'
          : `Runs on ${place.name}`;
  // What the icon before the name means, in the tip as in the icon's own words.
  const hint = missing
    ? 'No model chosen yet'
    : `Model: ${name}${Glyph && !unavailable ? ` · ${runs}` : ''}${chatOnly ? ' · Chat only' : ''}${reason ? ` · ${reason}` : checking ? ` · ${checking}` : ''}${reasoning?.available ? ` · Thinking: ${thinkingLabel}` : ''}`;
  return (
    <Popover.Root open={open} onOpenChange={onOpenChange}>
      {anchor ? (
        <Popover.Anchor virtualRef={anchor as RefObject<HTMLElement>} />
      ) : (
        <Hint label={waits ? `${hint} · ${waits}` : hint}>
          <Popover.Trigger asChild>
            <Button
              variant="ghost"
              className="composer-model-pill"
              aria-label="Model"
              aria-description={hint}
              aria-haspopup="dialog"
              disabled={disabled}
              aria-disabled={waits ? true : undefined}
              onClick={(event) => {
                if (!waits) return;
                event.preventDefault();
                onWait?.();
              }}
              data-state-model={
                missing ? 'missing' : unavailable ? 'unavailable' : 'ready'
              }
            >
              {missing ? (
                <StatusDot tone="neutral" label="No model yet" />
              ) : unavailable ? (
                <AlertTriangle
                  className="composer-model-warning"
                  size={13}
                  role="img"
                  aria-label="Unavailable"
                />
              ) : (
                Glyph && (
                  <Glyph
                    className="composer-model-glyph"
                    size={13}
                    role="img"
                    aria-label={runs}
                  />
                )
              )}
              <span className="composer-model-name">{name}</span>
              {chatOnly && !missing && (
                <span className="composer-model-tag">Chat only</span>
              )}
              <ChevronDown size={14} aria-hidden />
            </Button>
          </Popover.Trigger>
        </Hint>
      )}
      <Popover.Portal>
        <Popover.Content
          className="model-picker surface-effect"
          side="top"
          align="start"
          sideOffset={8}
          collisionPadding={12}
          aria-label="Choose a model"
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            const active = document.activeElement;
            opener.current =
              anchor &&
              active instanceof HTMLElement &&
              active !== document.body
                ? active
                : null;
            input.current?.focus();
          }}
          onCloseAutoFocus={(event) => {
            const target = opener.current?.isConnected
              ? opener.current
              : returnFocusTo?.();
            opener.current = null;
            if (!target?.isConnected) return;
            event.preventDefault();
            target.focus({ preventScroll: true });
          }}
        >
          {unavailable && (
            <div className="model-picker-unavailable" role="status">
              <AlertTriangle size={14} aria-hidden />
              <p>
                <strong>{name}</strong> · {reason}
              </p>
              <div className="model-picker-unavailable-actions">
                {status?.fix === 'reconnect' && (
                  <Button
                    className="small"
                    onClick={() => {
                      onOpenChange(false);
                      (onReconnect ?? onConnect)();
                    }}
                  >
                    {reconnectWords(current?.split(':')[1])}
                  </Button>
                )}
                {onChatOnly && selected?.chat_only && !chatOnly && (
                  <Button
                    className="small"
                    onClick={() => {
                      onOpenChange(false);
                      onChatOnly();
                    }}
                  >
                    Switch to Chat only
                  </Button>
                )}
                <Button
                  className="small"
                  variant="ghost"
                  onClick={() => input.current?.focus()}
                >
                  Choose another model
                </Button>
              </div>
            </div>
          )}
          <ModelList
            models={models}
            current={current}
            inputRef={input}
            emptyText={
              onSetup
                ? 'No models yet. Choose how Row-Bot thinks in Setup.'
                : undefined
            }
            onChoose={(model) => {
              onChoose(model);
              onOpenChange(false);
            }}
            onConnect={(model) => {
              onOpenChange(false);
              onConnect(model.provider_id);
            }}
            onVisibility={onVisibility}
            search={search}
          />
          <div className="model-picker-footer">
            {reasoning?.available && (
              <div className="model-picker-thinking">
                <span className="model-picker-footer-label">Thinking</span>
                {segmented ? (
                  <Segmented
                    size="sm"
                    label="Thinking"
                    value={currentThinking}
                    onChange={(value) =>
                      think(
                        choices.find(
                          (choice) => selectionKey(choice.selection) === value,
                        )!.selection,
                      )
                    }
                    options={choices.map((choice) => ({
                      value: selectionKey(choice.selection),
                      label: short(choice.label),
                    }))}
                  />
                ) : (
                  <Select
                    aria-label="Thinking"
                    value={currentThinking}
                    onChange={(event) =>
                      think(
                        choices.find(
                          (choice) =>
                            selectionKey(choice.selection) ===
                            event.target.value,
                        )?.selection ?? reasoning.selection,
                      )
                    }
                  >
                    {!choices.some(
                      (choice) =>
                        selectionKey(choice.selection) === currentThinking,
                    ) && (
                      <option value={currentThinking}>{thinkingLabel}</option>
                    )}
                    {choices.map((choice) => (
                      <option
                        key={selectionKey(choice.selection)}
                        value={selectionKey(choice.selection)}
                      >
                        {choice.label}
                      </option>
                    ))}
                  </Select>
                )}
              </div>
            )}
            {reasoning?.available &&
              !reasoning.stale &&
              chosen?.key === currentThinking && (
                <p className="model-picker-note">
                  New chats with this model start here too.
                </p>
              )}
            {reasoning?.available && reasoning.supports_budget && (
              <Disclosure
                summary="Thinking budget"
                className="model-picker-budget"
              >
                <div className="model-picker-budget-row">
                  <Input
                    type="number"
                    aria-label="Thinking budget"
                    min={reasoning.budget_min ?? 1}
                    max={reasoning.budget_max ?? undefined}
                    step={1}
                    placeholder={`${reasoning.budget_min ?? 1}–${reasoning.budget_max ?? 'max'} tokens`}
                    value={budget}
                    onChange={(event) => setBudget(event.target.value)}
                  />
                  <Button
                    disabled={
                      !Number.isSafeInteger(Number(budget)) ||
                      Number(budget) < (reasoning.budget_min ?? 1) ||
                      Number(budget) >
                        (reasoning.budget_max ?? Number.MAX_SAFE_INTEGER)
                    }
                    onClick={() =>
                      think({ kind: 'budget', budget: Number(budget) })
                    }
                  >
                    Use budget
                  </Button>
                </div>
              </Disclosure>
            )}
            {reasoning?.stale && (
              <p role="status" className="composer-control-notice">
                The saved Thinking choice is no longer available. Provider
                default will be used.
              </p>
            )}
            {onSetup && !models.some((model) => model.available) ? (
              <Button
                variant="ghost"
                className="model-picker-manage"
                onClick={() => {
                  onOpenChange(false);
                  onSetup();
                }}
              >
                Set up a model
              </Button>
            ) : (
              <div className="model-picker-manage-row">
                <Button
                  variant="ghost"
                  className="model-picker-manage"
                  onClick={() => {
                    onOpenChange(false);
                    onManage();
                  }}
                >
                  Manage models
                </Button>
                {onModelSettings &&
                  current &&
                  !selected?.personal &&
                  hasLocalModelSettings(
                    current,
                    status?.local ?? selected?.billing === 'local',
                  ) && (
                    <IconButton
                      size="sm"
                      label={`Settings for ${name}`}
                      onClick={() => {
                        onOpenChange(false);
                        onModelSettings(current);
                      }}
                    >
                      <SlidersHorizontal size={14} aria-hidden />
                    </IconButton>
                  )}
              </div>
            )}
          </div>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}
