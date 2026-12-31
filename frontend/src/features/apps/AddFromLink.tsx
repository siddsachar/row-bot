import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useRuntime } from '../../runtime';
import { clientError } from '../../api/errors';
import type {
  IntegrationEntry,
  IntegrationEntryPage,
  IntegrationResolveRequest,
} from '../../api/types';
import { Button, Field, Input, Select } from '../../ui/primitives';
import { ModalTask } from '../../ui/overlays';
import type { InstallKind } from './install-link';
import { itemHref } from './parts';

/** What an install link (EC-M1) brought: an address to fill in, or a link Row-Bot didn't open. */
export type LinkedAddress =
  | { address: string; kind: InstallKind; refused?: undefined }
  | { refused: true; address?: undefined; kind?: undefined };

/** Paste a link (its type is detected) or pick a .zip, .skill or .mcpb file; nothing is fetched or run yet. */
export default function AddFromLink({
  open,
  kind,
  linked = null,
  onClose,
}: {
  open: boolean;
  kind: 'app' | 'skill';
  linked?: LinkedAddress | null;
  onClose: () => void;
}) {
  const { controller } = useRuntime();
  const navigate = useNavigate();
  const [link, setLink] = useState(linked?.address ?? '');
  const [file, setFile] = useState<File | null>(null);
  const [type, setType] = useState<IntegrationResolveRequest['kind']>(
    linked?.kind ?? '',
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [here, setHere] = useState<IntegrationEntry | null>(null);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError('');
    setHere(null);
    try {
      const page: IntegrationEntryPage = file
        ? await controller.uploadIntegration(file, file.name)
        : await controller.resolveIntegration({
            reference: link.trim(),
            kind: type,
          });
      if (page.items[0].installed) {
        setHere(page.items[0]);
        return;
      }
      onClose();
      navigate(itemHref(page.items[0], page.revision));
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <ModalTask
      open={open}
      onOpenChange={(value) => !value && onClose()}
      title="Add from link or file"
      description={
        linked?.address
          ? 'A link from a web page filled this in. Row-Bot looks it up only when you continue, and shows what it found before anything is added.'
          : 'Row-Bot shows what it found before anything is added.'
      }
    >
      <form className="stack" onSubmit={(event) => void submit(event)}>
        {linked?.refused && (
          <p role="alert" className="settings-dialog-error">
            That link wasn't safe to open, so nothing was filled in. If you
            trust the app, paste its https address below.
          </p>
        )}
        <Field
          label="Link"
          hint="An app's address, a GitHub repository, or a skill page."
        >
          <Input
            type="url"
            inputMode="url"
            data-initial-focus
            value={link}
            disabled={Boolean(file)}
            maxLength={2048}
            placeholder={
              kind === 'skill'
                ? 'https://github.com/…/SKILL.md'
                : 'https://mcp.example.com/mcp'
            }
            onChange={(event) => {
              setLink(event.target.value);
              setHere(null);
            }}
          />
        </Field>
        {!file && link.trim() && (
          <Field label="This is">
            <Select
              value={type}
              onChange={(event) => setType(event.target.value as typeof type)}
            >
              <option value="">Detect automatically</option>
              <option value="mcp">An app connection</option>
              <option value="skill">A skill</option>
              <option value="plugin">A package</option>
            </Select>
          </Field>
        )}
        <Field
          label="Or choose a file"
          hint=".zip or .skill for skills and packages, or a .mcpb app bundle."
        >
          <Input
            type="file"
            accept=".zip,.skill,.mcpb"
            onChange={(event) => setFile(event.target.files?.[0] ?? null)}
          />
        </Field>
        {error && <p role="alert">{error}</p>}
        {here && (
          <p role="status">
            You have this app already:{' '}
            <Link to={itemHref(here)} onClick={onClose}>
              {here.name}
            </Link>
          </p>
        )}
        <div className="app-dialog-actions">
          <Button onClick={onClose}>Cancel</Button>
          <Button
            type="submit"
            variant="primary"
            disabled={busy || (!file && !link.trim())}
          >
            Continue
          </Button>
        </div>
      </form>
    </ModalTask>
  );
}
