import type { CSSProperties } from 'react';
import { ArrowUp, Check, RotateCcw } from 'lucide-react';
import { IconButton, Segmented, Toggle } from '../../ui/primitives';
import { usePhone } from '../../ui/on-your-computer';
import { useResolvedTheme, useTheme } from '../../ui/theme';
import { useOverlay } from '../../ui/overlays';
import { TOKENS, type Accent, type Appearance } from '../../ui/theme-model';
import { useWorkspaceActions } from '../shell/workspace-actions';
import {
  SettingsGroup,
  SettingsItem,
  SettingsSummary,
  SummaryChip,
} from './anatomy';
import '../../ui/styles/phone-settings.css';

const appearanceLabels: Record<Appearance, string> = {
  system: 'System',
  light: 'Light',
  dark: 'Dark',
};

/**
 * Light or dark on a phone (C3): System, Light and Dark in one segmented
 * control, on This phone in the Settings list and first on Appearance.
 */
export function ThemeChoice() {
  const { preference, update } = useTheme();
  return (
    <Segmented<Appearance>
      label="Theme"
      className="phone-settings-theme"
      value={preference.appearance}
      onChange={(appearance) => update({ appearance })}
      options={(['system', 'light', 'dark'] as const).map((value) => ({
        value,
        label: appearanceLabels[value],
      }))}
    />
  );
}
const ACCENTS: readonly Accent[] = ['blue', 'teal', 'violet', 'amber'];
const accentLabels: Record<Accent, string> = {
  blue: 'Blue',
  teal: 'Teal',
  violet: 'Violet',
  amber: 'Amber',
};

/** Palette variables for one theme, scoped to an element. */
function previewVariables(mode: 'light' | 'dark', accent: Accent) {
  const tokens = TOKENS[mode];
  const style: Record<string, string> = {};
  for (const [name, value] of Object.entries(tokens))
    style[`--${name}`] = value;
  style['--accent-solid'] = TOKENS.accents[accent][mode];
  style['--accent-on-solid'] = tokens['text-inverse'];
  style['--text-link'] = TOKENS.accents[accent][mode];
  style.colorScheme = mode;
  return style as CSSProperties;
}

function MiniApp({
  mode,
  accent,
  density,
  opaque,
}: {
  mode: 'light' | 'dark';
  accent: Accent;
  density: 'compact' | 'comfortable';
  opaque: boolean;
}) {
  return (
    <div
      className="appearance-mini"
      aria-hidden
      data-density={density}
      data-opaque={opaque ? 'true' : undefined}
      style={previewVariables(mode, accent)}
    >
      <div className="appearance-mini-sidebar">
        <span className="appearance-mini-logo" />
        <span className="appearance-mini-nav is-current" />
        <span className="appearance-mini-nav" />
        <span className="appearance-mini-label" />
        <span className="appearance-mini-nav" />
        <span className="appearance-mini-nav short" />
        <span className="appearance-mini-nav" />
      </div>
      <div className="appearance-mini-chat">
        <span className="appearance-mini-bubble">Plan a weekend in Lisbon</span>
        <span className="appearance-mini-answer">
          Here is a relaxed two-day plan with{' '}
          <span className="appearance-mini-link">three neighbourhoods</span> to
          walk.
        </span>
        <span className="appearance-mini-step">
          <Check size={11} aria-hidden /> Searched the web · 3 sources
        </span>
        <span className="appearance-mini-composer">
          <span>Ask anything…</span>
          <span className="appearance-mini-send">
            <ArrowUp size={11} aria-hidden />
          </span>
        </span>
      </div>
      <div className="appearance-mini-context">
        <span className="appearance-mini-label" />
        <span className="appearance-mini-card" />
        <span className="appearance-mini-switch" />
      </div>
    </div>
  );
}

export default function AppearanceSettings({
  onReset,
}: {
  onReset?: () => void;
}) {
  const { preference, update } = useTheme();
  const resolved = useResolvedTheme();
  const { notify } = useOverlay();
  const workspaceActions = useWorkspaceActions();
  const reset = onReset ?? workspaceActions?.resetLayout;
  const opaque = preference.reduce_transparency;
  const phone = usePhone();
  return (
    <div className="stack settings-appearance">
      <SettingsSummary>
        <SummaryChip>
          {preference.appearance === 'system'
            ? `System · ${resolved === 'dark' ? 'Dark' : 'Light'} now`
            : appearanceLabels[preference.appearance]}
        </SummaryChip>
      </SettingsSummary>
      {phone ? (
        // A phone has no room for three previews: the same choice, first, as
        // one segmented control (U37: still one control for it).
        <section
          className="phone-settings-appearance-theme"
          aria-label="Light or dark"
          data-setting-anchor="theme"
        >
          <ThemeChoice />
          <p>
            {preference.appearance === 'system'
              ? `Follows your device (${resolved === 'dark' ? 'Dark' : 'Light'} now).`
              : 'Changes apply immediately on this device.'}
          </p>
        </section>
      ) : (
        <figure
          className="appearance-preview"
          aria-label={`Preview: ${appearanceLabels[preference.appearance]} appearance, ${accentLabels[preference.accent]} accent, ${preference.density} density`}
        >
          {/* The looks are the choice: System follows the device, Light and
            Dark keep one (U37: no second control for the same thing). */}
          <div className="appearance-preview-pair" data-count={3}>
            {(['system', 'light', 'dark'] as const).map((choice) => (
              <button
                key={choice}
                type="button"
                className="appearance-choice"
                aria-label={
                  choice === 'system'
                    ? `System, follows your device (${resolved === 'dark' ? 'Dark' : 'Light'} now)`
                    : appearanceLabels[choice]
                }
                aria-pressed={preference.appearance === choice}
                onClick={() => update({ appearance: choice })}
              >
                <MiniApp
                  mode={choice === 'system' ? resolved : choice}
                  accent={preference.accent}
                  density={preference.density}
                  opaque={opaque}
                />
                <span className="appearance-choice-label">
                  {appearanceLabels[choice]}
                  {choice === 'system' && (
                    <small aria-hidden> · follows your device</small>
                  )}
                </span>
              </button>
            ))}
          </div>
          <figcaption>Changes apply immediately on this device.</figcaption>
        </figure>
      )}
      <SettingsGroup title="Look" anchor={phone ? undefined : 'theme'}>
        <SettingsItem
          anchor="accent"
          label="Colour theme"
          help="The accent for links, selection and primary actions."
          bind={false}
          control={
            <Segmented<Accent>
              label="Colour theme"
              value={preference.accent}
              onChange={(accent) => update({ accent })}
              options={ACCENTS.map((accent) => ({
                value: accent,
                label: accentLabels[accent],
                icon: (
                  <span
                    className="appearance-swatch"
                    style={{ background: TOKENS.accents[accent][resolved] }}
                    aria-hidden
                  />
                ),
              }))}
            />
          }
        />
        <SettingsItem
          anchor="density"
          label="Density"
          help="Touch controls always keep their full size."
          bind={false}
          control={
            <Segmented<'comfortable' | 'compact'>
              label="Density"
              value={preference.density}
              onChange={(density) => update({ density })}
              options={[
                { value: 'comfortable', label: 'Comfortable' },
                { value: 'compact', label: 'Compact' },
              ]}
            />
          }
        />
        <SettingsItem
          anchor="transparency"
          label="Reduce transparency"
          help="Solid surfaces instead of frosted glass."
          layout="inline"
          control={
            <Toggle
              label="Reduce transparency"
              checked={preference.reduce_transparency}
              onChange={(event) =>
                update({ reduce_transparency: event.target.checked })
              }
            />
          }
        />
      </SettingsGroup>
      <SettingsGroup title="Workspace layout" anchor="layout">
        <SettingsItem
          label="Panel sizes"
          help={
            reset
              ? 'Restore panel sizes without changing conversations or look.'
              : 'Layout reset is available from the workspace shell.'
          }
          layout="inline"
          bind={false}
          control={
            reset ? (
              <IconButton
                label="Reset layout"
                onClick={() => {
                  reset();
                  notify('Layout reset');
                }}
              >
                <RotateCcw size={16} aria-hidden />
              </IconButton>
            ) : undefined
          }
        />
      </SettingsGroup>
    </div>
  );
}
