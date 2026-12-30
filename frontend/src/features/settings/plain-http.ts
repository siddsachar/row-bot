/**
 * Whether a key sent to this address travels unencrypted beyond this computer and its network: a plain http://
 * address that isn't one of theirs. A name counts as elsewhere, as it does for an app's own setup form.
 */
export function plainHttpElsewhere(address: string): boolean {
  let url: URL;
  try {
    url = new URL(address.trim());
  } catch {
    return false;
  }
  if (url.protocol !== 'http:') return false;
  const host = url.hostname.replace(/^\[|\]$/g, '').replace(/\.$/, '');
  if (!host || /(^|\.)(localhost|local)$/.test(host)) return false;
  const v4 = /^(\d+)\.(\d+)\.\d+\.\d+$/.exec(host);
  if (v4) {
    const [first, second] = [Number(v4[1]), Number(v4[2])];
    return !(
      [0, 10, 127].includes(first!) ||
      (first === 100 && second! >= 64 && second! <= 127) ||
      (first === 169 && second === 254) ||
      (first === 172 && second! >= 16 && second! <= 31) ||
      (first === 192 && second === 168)
    );
  }
  // This computer (::1), a private network (fc00::/7) or the link itself (fe80::/10).
  return !(host.includes(':') && /^(::1?$|f[cd]|fe[89ab])/.test(host));
}
