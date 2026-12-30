import { Trash2 } from 'lucide-react';
import { ModalTask } from '../../ui/overlays';
import { Button } from '../../ui/primitives';

/** What Row-Bot says when secure storage refuses to delete a key: nothing changed. */
export const KEY_NOT_REMOVED =
  'The key couldn’t be removed. It’s still saved and in use. Unlock your computer’s keychain, then try again.';

/**
 * The one question before a saved key, token or password goes. It names the key and removes it at once: nothing
 * keeps a copy, so there is no Undo.
 */
export function RemoveKeyQuestion({
  open,
  name,
  effect,
  onClose,
  onRemove,
}: {
  open: boolean;
  /** The key as the sentence reads it: "the You.com API key", "Slack’s bot token". */
  name: string;
  /** What else stops or goes on, when there is something to say. */
  effect?: string;
  onClose: () => void;
  onRemove: () => void;
}) {
  return (
    <ModalTask
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
      className="alert-dialog remove-key-question"
      title={`Remove ${name}?`}
      description={`Row-Bot deletes it and stops using it right away.${effect ? ` ${effect}` : ''} This can’t be undone: to use it again, you’d enter it again.`}
    >
      <div className="button-row">
        <Button data-initial-focus onClick={onClose}>
          Cancel
        </Button>
        <Button
          variant="danger"
          onClick={() => {
            onClose();
            onRemove();
          }}
        >
          <Trash2 size={15} aria-hidden />
          Remove
        </Button>
      </div>
    </ModalTask>
  );
}
