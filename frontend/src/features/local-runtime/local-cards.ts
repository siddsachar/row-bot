import type { ProviderLiveCard } from '../../api/types';

/** Row-Bot's own llama.cpp, shown by Local as its download rather than a runtime card. */
export const MANAGED = 'custom_openai_llamacpp';

/** A runtime Settings › Models › Local lists: connected, and running models on this computer. */
export function shownInLocal(card: ProviderLiveCard): boolean {
  return (
    card.billing === 'local' &&
    card.configured &&
    card.provider_id !== MANAGED &&
    !card.provider_id.includes('row-bot-personal')
  );
}
