import { currentPlace } from '../../api/place';
import { humanizeToken } from '../../ui/format';

/** A model that reads a document, and where it runs as far as Row-Bot knows. */
export type ReadingModel = {
  provider_id: string;
  /** "remote" is a server the person connected; "cloud" a known cloud provider. */
  execution_location: string;
  /** The person's own name for that server. */
  connection?: string;
};

/**
 * Where a document is read, the same before and after (C2, H2): "on this
 * computer", "in the cloud", "through Rack server", or nothing when Row-Bot
 * doesn't know. A server of the person's own is never called the cloud.
 */
export function whereItReads(reader: ReadingModel) {
  switch (reader.execution_location) {
    case 'local':
      return currentPlace().on;
    case 'cloud':
      return 'in the cloud';
    case 'remote':
      return reader.connection ? `through ${reader.connection}` : '';
    default:
      return '';
  }
}

/** Who gets the document when it is read, or nothing when it stays here. */
export function whoGetsIt(reader: ReadingModel) {
  if (reader.execution_location === 'local') return '';
  return (
    (reader.execution_location === 'remote' && reader.connection) ||
    humanizeToken(reader.provider_id)
  );
}
