import { useEffect, useId, useRef, useState } from 'react';
import {
  ProviderSettingsSession,
  useProviderSettingsValue,
} from './provider-settings-sessions';
import { clientError } from '../../api/errors';
import { usePlace } from '../../api/place';
import type {
  ProviderKeyCheck,
  ProviderSettingsSnapshot,
} from '../../api/types';
import { Button, Field, Input, Select, Skeleton } from '../../ui/primitives';
import {
  apiKeyLabel,
  credentialSourceLabel,
  SHARED_KEY_FROM,
} from '../../ui/format';
import { ExternalLink, KeyRound, RefreshCw, Trash2, X } from 'lucide-react';
import { RemoveKeyQuestion } from './RemoveKeyQuestion';
import KeptKeys from './KeptKeys';
import {
  keyFormatHint,
  keyFormatWarning,
  PROVIDER_KEYS,
} from './provider-keys';

type ProviderSettingsView = ProviderSettingsSnapshot;
type Operation = 'save' | 'clear' | 'restore';
export type ProviderSettingsEditorProps = {
  compact?: boolean;
  providerId: string;
  session?: ProviderSettingsSession;
  load: (
    providerId: string,
    signal?: AbortSignal,
  ) => Promise<ProviderSettingsView>;
  review: (
    providerId: string,
    revision: string,
    operation: Operation,
    value?: string,
    signal?: AbortSignal,
  ) => Promise<ProviderSettingsView>;
  apply: (
    providerId: string,
    revision: string,
    operation: Operation,
    value: string | undefined,
    commandId: string,
  ) => Promise<ProviderSettingsView>;
  receipt: (
    providerId: string,
    commandId: string,
    signal?: AbortSignal,
  ) => Promise<
    | ProviderSettingsView
    | { rejected: true; snapshot: ProviderSettingsView }
    | null
  >;
  /**
   * Ask the provider whether a key works before it is saved (nothing is
   * stored by the check). Only for providers with a known key page.
   */
  check?: (providerId: string, value: string) => Promise<ProviderKeyCheck>;
  onSaved: (snapshot: ProviderSettingsView) => void;
  onCancel: () => void;
};

export default function ProviderSettingsEditor(
  props: ProviderSettingsEditorProps,
) {
  const { providerId, load, review, apply, receipt, onSaved, onCancel } = props;
  const keyInfo = PROVIDER_KEYS[providerId];
  const hintId = useId();
  const place = usePlace();
  const server = place.kind === 'this_computer' ? undefined : place.name;
  const check = keyInfo ? props.check : undefined;
  const local = useRef<ProviderSettingsSession | null>(null);
  if (!local.current || local.current.providerId !== providerId)
    local.current = new ProviderSettingsSession(providerId);
  const session = props.session ?? local.current;
  const [snapshot, setSnapshot] =
    useProviderSettingsValue<ProviderSettingsView | null>(
      session,
      'snapshot',
      null,
    );
  const [operation, setOperation] = useProviderSettingsValue<Operation>(
    session,
    'operation',
    'save',
  );
  const [secret, setSecret] = useProviderSettingsValue(session, 'secret', '');
  const [busy, setBusy] = useProviderSettingsValue(session, 'busy', 'load');
  const [error, setError] = useProviderSettingsValue(session, 'error', '');
  const [notice, setNotice] = useProviderSettingsValue(session, 'notice', '');
  const [pending, setPending] = useProviderSettingsValue<string | null>(
    session,
    'pending',
    null,
  );
  const [reload, setReload] = useProviderSettingsValue(session, 'reload', 0);
  const shared = snapshot?.source === 'shared';
  const epoch = useRef(0);
  const effectPending = useRef(false);
  const readAbort = useRef<AbortController | null>(null);

  useEffect(() => {
    const generation = ++epoch.current;
    const abort = session.beginRead(reload);
    const cleanup = () => {
      epoch.current += 1;
      if (!props.session) {
        abort?.abort();
        readAbort.current?.abort();
      }
    };
    if (!abort) return cleanup;
    setSnapshot(null);
    setSecret('');
    setPending(null);
    setOperation('save');
    setError('');
    setNotice('');
    setBusy('load');
    load(providerId, abort.signal)
      .then(
        (result) => {
          if (
            abort.signal.aborted ||
            !session.active ||
            (!props.session && generation !== epoch.current)
          )
            return;
          if (result.provider_id !== providerId)
            setError('The provider response did not match this request.');
          else setSnapshot(result);
          setBusy('');
        },
        (cause: unknown) => {
          if (
            abort.signal.aborted ||
            !session.active ||
            (!props.session && generation !== epoch.current)
          )
            return;
          setError(clientError(cause).message);
          setBusy('');
        },
      )
      .finally(() => session.finishRead(abort));
    return cleanup;
  }, [
    providerId,
    load,
    reload,
    session,
    props.session,
    setSnapshot,
    setSecret,
    setPending,
    setOperation,
    setError,
    setNotice,
    setBusy,
  ]);

  const [removing, setRemoving] = useState(false);
  const alive = (generation: number) =>
    session.active && (!!props.session || generation === epoch.current);

  function changed() {
    setNotice('');
    setError('');
  }
  async function checkReceipt() {
    if (!pending || busy || effectPending.current) return;
    const abort = session.read();
    readAbort.current?.abort();
    readAbort.current = abort;
    const generation = epoch.current;
    setBusy('receipt');
    setError('');
    try {
      const result = await receipt(providerId, pending, abort.signal);
      if (abort.signal.aborted || !alive(generation)) return;
      if (result) {
        const rejected = 'rejected' in result;
        const current = rejected ? result.snapshot : result;
        if (current.provider_id !== providerId)
          throw { code: 'operation_uncertain' };
        setSnapshot(current);
        setPending(null);
        session.resolved();
        setNotice(
          rejected
            ? 'The original change was rejected. Review the current saved status before trying again.'
            : 'The original change is confirmed. Provider connectivity has not been tested.',
        );
        if (!rejected && generation === epoch.current) onSaved(current);
      } else
        setNotice(
          "Row-Bot can't confirm what happened. Nothing was sent twice.",
        );
    } catch (cause) {
      if (!abort.signal.aborted && alive(generation))
        setError(clientError(cause).message);
    } finally {
      session.finishRead(abort);
      if (!abort.signal.aborted && alive(generation)) setBusy('');
    }
  }
  const locked =
    !session.active ||
    !!busy ||
    !!pending ||
    !!snapshot?.externally_managed ||
    (!!snapshot?.storage_unavailable && operation !== 'restore');
  async function performDirect(next: Operation) {
    if (
      !snapshot ||
      locked ||
      effectPending.current ||
      (next === 'save' && !secret.trim()) ||
      (next === 'restore' && !snapshot.recovery_available)
    )
      return;
    const generation = epoch.current;
    setError('');
    setNotice('');
    if (next === 'save' && check) {
      // The provider checks the key before it is saved (errors stay here).
      setBusy('check');
      try {
        const result = await check(providerId, secret);
        if (!alive(generation)) return;
        if (result.state === 'invalid' || result.state === 'unreachable') {
          setError(result.detail);
          return;
        }
      } catch (cause) {
        if (alive(generation)) setError(clientError(cause).message);
        return;
      } finally {
        if (alive(generation)) setBusy('');
      }
    }
    const abort = session.read();
    setBusy('review');
    let reviewedSnapshot: ProviderSettingsView;
    try {
      reviewedSnapshot = await review(
        providerId,
        snapshot.revision,
        next,
        next === 'save' ? secret : undefined,
        abort.signal,
      );
      if (abort.signal.aborted || !alive(generation)) return;
      if (
        reviewedSnapshot.provider_id !== providerId ||
        reviewedSnapshot.revision !== snapshot.revision
      )
        throw { code: 'revision_conflict' };
      if (
        reviewedSnapshot.externally_managed ||
        (reviewedSnapshot.storage_unavailable && next !== 'restore')
      )
        throw { code: 'action_denied' };
    } catch (cause) {
      if (!abort.signal.aborted && alive(generation))
        setError(clientError(cause).message);
      return;
    } finally {
      session.finishRead(abort);
      if (alive(generation)) setBusy('');
    }
    if (!alive(generation)) return;
    const identity = crypto.randomUUID();
    const value = next === 'save' ? secret : undefined;
    effectPending.current = true;
    setPending(identity);
    setBusy('save');
    setSecret('');
    try {
      const result = await session.perform(
        [providerId, snapshot.revision, next, value, identity],
        () => apply(providerId, snapshot.revision, next, value, identity),
      );
      if (!alive(generation)) return;
      if (result.provider_id !== providerId)
        throw { code: 'operation_uncertain' };
      // A result without the provider's name keeps the one shown (I1). It says
      // nothing of older keys either: they are still kept, and none is in use.
      setSnapshot({
        ...result,
        display_name:
          result.display_name && result.display_name !== providerId
            ? result.display_name
            : snapshot.display_name,
        kept_keys: snapshot.kept_keys?.map((key) => ({
          ...key,
          in_use: false,
        })),
      });
      setPending(null);
      session.resolved();
      setNotice(
        next === 'save'
          ? 'API key saved.'
          : next === 'clear'
            ? 'API key removed.'
            : 'Previous local credential restored.',
      );
      if (generation === epoch.current) onSaved(result);
    } catch (cause) {
      const failure = clientError(cause);
      setError(failure.message);
      if (failure.code === 'provider_key_not_removed') {
        // Nothing changed: there is no outcome to check, and it can be tried again.
        setPending(null);
        session.resolved();
        return;
      }
      setNotice(
        "Row-Bot couldn't confirm that. Check again before another change.",
      );
    } finally {
      effectPending.current = false;
      setBusy('');
    }
  }
  if (props.compact)
    return (
      <section
        className="stack settings-provider-key-dialog"
        aria-label="Provider credential settings"
        aria-busy={!!busy}
      >
        <h2 className="settings-key-title">
          {apiKeyLabel(snapshot?.display_name)}
        </h2>
        {busy === 'load' && <Skeleton label="Loading API key status" />}
        {error && (
          <p role="alert" className="settings-key-error">
            {error}
          </p>
        )}
        {/* "API key saved." is what the status line now says: read out, not shown twice (I1). */}
        {notice && (
          <p
            role="status"
            className={
              notice === 'API key saved.' && snapshot?.configured
                ? 'sr-only'
                : undefined
            }
          >
            {notice}
          </p>
        )}
        {snapshot && (
          <>
            <p className="settings-key-state">
              {snapshot.configured ? 'Connected' : 'Not connected'} ·{' '}
              {snapshot.configured
                ? snapshot.source === 'keyring'
                  ? 'Saved in keyring'
                  : snapshot.source === 'shared'
                    ? `Uses your ${SHARED_KEY_FROM[providerId] ?? 'other'} key`
                    : `Key saved · ${credentialSourceLabel(snapshot.source, server) || `on ${place.name}`}`
                : 'No saved key'}
            </p>
            {snapshot.externally_managed ? (
              <p>
                This key is managed by the environment or server secret file.
              </p>
            ) : (
              <>
                {keyInfo?.notice && (
                  <p className="settings-help" data-provider-notice="true">
                    {keyInfo.notice}
                  </p>
                )}
                {keyInfo && (
                  <p className="settings-key-link">
                    <a
                      href={keyInfo.url}
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      Get a key
                      <ExternalLink size={12} aria-hidden />
                    </a>
                  </p>
                )}
                <Field label="API key">
                  <Input
                    type="password"
                    autoComplete="new-password"
                    value={secret}
                    maxLength={16384}
                    disabled={locked}
                    placeholder={
                      shared
                        ? 'Or paste a key of its own'
                        : snapshot.configured
                          ? 'Paste a new key to replace the saved one'
                          : undefined
                    }
                    aria-describedby={keyInfo ? hintId : undefined}
                    onChange={(event) => {
                      setSecret(event.target.value);
                      setError('');
                    }}
                  />
                </Field>
                {keyInfo && (
                  <p
                    id={hintId}
                    className="settings-key-hint"
                    data-warning={
                      keyFormatWarning(providerId, secret) ? 'true' : undefined
                    }
                  >
                    {keyFormatWarning(providerId, secret) ||
                      keyFormatHint(providerId)}
                  </p>
                )}
                {keyInfo && (
                  <p className="settings-help">
                    Saving sends the key to {snapshot.display_name} to check it,
                    then keeps it{' '}
                    {place.kind === 'this_computer'
                      ? "in this computer's keychain"
                      : `encrypted ${place.on}`}
                    .
                  </p>
                )}
                <div className="actions">
                  <Button
                    variant="primary"
                    disabled={locked || !secret.trim()}
                    onClick={() => void performDirect('save')}
                  >
                    {snapshot.configured && !shared ? (
                      <RefreshCw size={15} aria-hidden />
                    ) : (
                      <KeyRound size={15} aria-hidden />
                    )}
                    {busy === 'check'
                      ? 'Checking…'
                      : snapshot.configured && !shared
                        ? 'Replace key'
                        : 'Save key'}
                  </Button>
                  {snapshot.configured && !shared && (
                    <Button disabled={locked} onClick={() => setRemoving(true)}>
                      <Trash2 size={15} aria-hidden />
                      Remove key
                    </Button>
                  )}
                  <RemoveKeyQuestion
                    open={removing}
                    name={`the ${apiKeyLabel(snapshot.display_name)}`}
                    onClose={() => setRemoving(false)}
                    onRemove={() => void performDirect('clear')}
                  />
                </div>
                <KeptKeys
                  keys={snapshot.kept_keys}
                  onChanged={(_, restored) => {
                    if (restored) onSaved(snapshot);
                    setReload((value) => value + 1);
                  }}
                />
              </>
            )}
          </>
        )}
        <div className="actions">
          {pending && (
            <Button disabled={!!busy} onClick={() => void checkReceipt()}>
              Check again
            </Button>
          )}
          <Button disabled={!!busy || !!pending} onClick={onCancel}>
            <X size={15} aria-hidden />
            Close
          </Button>
        </div>
      </section>
    );
  return (
    <section
      className="stack"
      aria-label="Provider credential settings"
      aria-busy={!!busy}
    >
      <h2>{snapshot?.display_name ?? 'Provider'} credentials</h2>
      <p>
        Credentials are write-only. Saving verifies local secure storage; it
        does not contact the provider or refresh models.
      </p>
      {busy === 'load' && <Skeleton label="Loading saved credential status" />}
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      {snapshot && (
        <>
          <p>
            {snapshot.configured
              ? 'Credential configured'
              : 'No active saved credential'}{' '}
            · Source: {snapshot.source}
          </p>
          {snapshot.externally_managed && (
            <p role="status">
              This credential is managed by the environment or a secret file.
              Update it through that existing owner.
            </p>
          )}
          {snapshot.storage_unavailable && (
            <p role="status">
              Secure storage is unavailable. Existing credentials are retained.
            </p>
          )}
          <Field label="Credential action">
            <Select
              value={operation}
              disabled={!!busy || !!pending || !!snapshot.externally_managed}
              onChange={(event) => {
                changed();
                setSecret('');
                setOperation(event.target.value as Operation);
              }}
            >
              <option value="save">Replace saved API key</option>
              <option value="clear">Remove saved API key</option>
              <option value="restore" disabled={!snapshot.recovery_available}>
                Restore previous local credential
              </option>
            </Select>
          </Field>
          {operation === 'save' && (
            <Field label="New API key">
              <Input
                type="password"
                autoComplete="new-password"
                spellCheck={false}
                maxLength={16384}
                value={secret}
                disabled={locked}
                onChange={(event) => {
                  changed();
                  setSecret(event.target.value);
                }}
              />
            </Field>
          )}
          <p>
            Replacing keeps the previous key, so you can restore it. Removing
            deletes every copy.
          </p>
          <div className="actions">
            <Button
              disabled={
                locked ||
                (operation === 'save' && !secret.trim()) ||
                (operation === 'restore' && !snapshot.recovery_available)
              }
              onClick={() => void performDirect(operation)}
            >
              {operation === 'save'
                ? 'Save key'
                : operation === 'clear'
                  ? 'Remove key'
                  : 'Restore key'}
            </Button>
            {pending && (
              <Button disabled={!!busy} onClick={() => void checkReceipt()}>
                Check again
              </Button>
            )}
          </div>
        </>
      )}
      <div className="actions">
        <Button
          disabled={!!busy || !!pending}
          onClick={() => {
            setSecret('');
            setReload((value) => value + 1);
          }}
        >
          Reload saved status
        </Button>
        <Button
          disabled={!!busy}
          onClick={() => {
            setSecret('');
            onCancel();
          }}
        >
          Cancel
        </Button>
      </div>
    </section>
  );
}
