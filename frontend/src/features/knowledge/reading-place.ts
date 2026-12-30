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

/**
 * Who gets a document's text to make it searchable, or nothing when that runs
 * here. It goes there however the document is kept, read by a model or not.
 */
export function whoMakesItSearchable(embedding: {
  provider: string;
  execution_location: string;
}) {
  return embedding.execution_location === 'local'
    ? ''
    : humanizeToken(embedding.provider);
}

/** Who reads the person's own words for a job of Row-Bot's, and where. */
export type WordsModel = {
  name: string;
  /** A provider, or a server of the person's by its name. */
  provider: string;
  execution_location: string;
};

/**
 * "Uses qwen3.8:27b on this computer.", or who gets the words: "Uses GPT-6.1
 * Sol through OpenAI API. Your memories are sent there."
 */
export function usesModelWords(model: WordsModel, words: string) {
  return model.execution_location === 'local'
    ? `Uses ${model.name} ${currentPlace().on}.`
    : `Uses ${model.name} through ${model.provider}. ${words} sent there.`;
}

/** Who gets the document when it is read, or nothing when it stays here. */
export function whoGetsIt(reader: ReadingModel) {
  if (reader.execution_location === 'local') return '';
  return (
    (reader.execution_location === 'remote' && reader.connection) ||
    humanizeToken(reader.provider_id)
  );
}
