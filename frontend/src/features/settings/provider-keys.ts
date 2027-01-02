/**
 * Where to get each provider's API key and what one looks like. The hint is
 * only a hint: formats change, so a key that doesn't match still goes to the
 * provider for the real check.
 */
export type ProviderKeyInfo = {
  /** The provider's own page for creating a key. */
  url: string;
  /** The usual beginning of a key, when it has one. */
  prefix?: string;
  /** Shown before the key is saved, when the provider has something people should know first. */
  notice?: string;
};

export const PROVIDER_KEYS: Readonly<Record<string, ProviderKeyInfo>> = {
  openai: { url: 'https://platform.openai.com/api-keys', prefix: 'sk-' },
  anthropic: {
    url: 'https://console.anthropic.com/settings/keys',
    prefix: 'sk-ant-',
  },
  google: { url: 'https://aistudio.google.com/apikey', prefix: 'AIza' },
  openrouter: { url: 'https://openrouter.ai/settings/keys', prefix: 'sk-or-' },
  xai: { url: 'https://console.x.ai', prefix: 'xai-' },
  minimax: { url: 'https://platform.minimax.io' },
  requesty: { url: 'https://router.requesty.ai' },
  opencode_zen: { url: 'https://opencode.ai' },
  opencode_go: { url: 'https://opencode.ai' },
  atlascloud: { url: 'https://atlascloud.ai' },
  ollama_cloud: { url: 'https://ollama.com' },
  deepseek: { url: 'https://platform.deepseek.com/api_keys', prefix: 'sk-' },
  mistral: { url: 'https://console.mistral.ai/api-keys' },
  groq: { url: 'https://console.groq.com/keys', prefix: 'gsk_' },
  moonshot: {
    url: 'https://platform.moonshot.ai/console/api-keys',
    prefix: 'sk-',
  },
  zai: { url: 'https://z.ai/manage-apikey/apikey-list' },
  dashscope: { url: 'https://modelstudio.console.alibabacloud.com' },
  together: { url: 'https://api.together.ai/settings/api-keys' },
  fireworks: { url: 'https://fireworks.ai/account/api-keys', prefix: 'fw_' },
  cerebras: { url: 'https://cloud.cerebras.ai', prefix: 'csk-' },
  huggingface: { url: 'https://huggingface.co/settings/tokens', prefix: 'hf_' },
  nvidia: {
    url: 'https://build.nvidia.com/settings/api-keys',
    prefix: 'nvapi-',
  },
  vercel: { url: 'https://vercel.com/ai-gateway' },
  orcarouter: { url: 'https://www.orcarouter.ai/console', prefix: 'sk-orca-' },
  martllm: {
    url: 'https://martllm.com/dashboard/keys',
    notice:
      "MartLLM runs your requests on sellers' provider accounts. A seller may be able to read what you send.",
  },
  trustedrouter: {
    url: 'https://trustedrouter.com/console/api-keys',
    notice:
      "Your requests go to TrustedRouter, which passes them to the model's provider.",
  },
  aiapi_network: {
    url: 'https://aiapi.network/keys',
    notice:
      'Your requests go to AI API (aiapi.network), which sends them to independent AI providers. They run the models or pass requests on to other companies.',
  },
};

/** Recommended first in Setup; every other API-key provider sits under "More providers". */
export const RECOMMENDED_KEY_PROVIDERS = [
  'openai',
  'anthropic',
  'google',
  'openrouter',
] as const;

export function keyFormatHint(providerId: string): string {
  const prefix = PROVIDER_KEYS[providerId]?.prefix;
  return prefix ? `Starts with ${prefix}` : 'Paste the whole key';
}

/** A gentle warning when a key does not look like this provider's. */
export function keyFormatWarning(providerId: string, value: string): string {
  const key = value.trim();
  if (!key) return '';
  if (/\s/.test(key))
    return 'Keys have no spaces. Check that you copied only the key.';
  const prefix = PROVIDER_KEYS[providerId]?.prefix;
  if (prefix && !key.startsWith(prefix))
    return `This provider's keys usually start with ${prefix}. Check that you copied the right key.`;
  if (key.length < 16)
    return 'This looks too short for a key. Check that you copied all of it.';
  return '';
}
