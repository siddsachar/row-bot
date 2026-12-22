/**
 * Install links (EC-M1): `row-bot://add-app?url=…` from a web page opens Apps with Add from link or file
 * filled in. The launcher and the window check the link first; the page checks again, since anyone can
 * open its address. A link only fills in an https address: the person presses Continue to look it up and
 * reviews the plan before anything is added.
 */

export const INSTALL_LINK_EVENT = 'row-bot-open-install-link';
export const APPS_PAGE = 'settings/apps';
const KINDS = ['', 'mcp', 'skill', 'plugin'] as const;
export type InstallKind = (typeof KINDS)[number];

/** The address an install link fills in: https, with a host and no sign-in in it; else null. */
export function installAddress(value: string): string | null {
  if (!value || value.length > 2048 || /[\s\\]/.test(value)) return null;
  try {
    const url = new URL(value);
    if (url.protocol !== 'https:' || !url.hostname) return null;
    if (url.username || url.password) return null;
    return value;
  } catch {
    return null;
  }
}

export function installKind(value: string | null): InstallKind {
  return (KINDS as readonly string[]).includes(value ?? '')
    ? (value as InstallKind)
    : '';
}

/** The page an install link opens, as the host sends it; null for anything else. */
export function installLinkPage(value: unknown): string | null {
  if (typeof value !== 'string' || !value.startsWith(`${APPS_PAGE}?`))
    return null;
  const params = new URLSearchParams(value.slice(APPS_PAGE.length + 1));
  const names = [...params.keys()];
  if (names.length === 1 && params.get('add_refused') === '1') return value;
  if (
    names.length > 2 ||
    new Set(names).size !== names.length ||
    !names.every((name) => name === 'add' || name === 'kind') ||
    installAddress(params.get('add') ?? '') === null ||
    (params.has('kind') && installKind(params.get('kind')) === '')
  )
    return null;
  return value;
}
