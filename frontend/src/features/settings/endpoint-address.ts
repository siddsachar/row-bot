/** Names that never leave the person's network (`browser/addresses.py` reads them the same way). */
const PRIVATE_NAME =
  /(?:^|\.)localhost$|\.(?:local|internal|lan)$|\.home\.arpa$/;

/** 10/8, 172.16/12, 192.168/16, 100.64/10 (Tailscale), this computer and link-local. */
function privateIPv4(host: string) {
  const [a, b] = host.split('.').map(Number);
  return (
    a === 0 ||
    a === 10 ||
    a === 127 ||
    (a === 100 && b >= 64 && b < 128) ||
    (a === 169 && b === 254) ||
    (a === 172 && b >= 16 && b < 32) ||
    (a === 192 && b === 168)
  );
}

/**
 * Whether an endpoint's address is on the internet, as far as the address
 * itself says: nothing is looked up. An address still being typed isn't.
 */
export function isPublicAddress(url: string): boolean {
  let host: string;
  try {
    host = new URL(url.trim()).hostname.replace(/\.$/, '');
  } catch {
    return false;
  }
  if (host.startsWith('[')) {
    // The browser writes an IPv4 address inside an IPv6 one as ::ffff:a00:5.
    const mapped = /^\[::ffff:([\da-f]{1,4}):([\da-f]{1,4})\]$/.exec(host);
    if (mapped) {
      const [high, low] = mapped.slice(1).map((part) => parseInt(part, 16));
      return !privateIPv4(
        [high >> 8, high & 255, low >> 8, low & 255].join('.'),
      );
    }
    // ::, ::1, fc00::/7 and fe80::/10
    return !/^\[(?:::1?\]|f[cd]|fe[89ab])/.test(host);
  }
  if (/^\d+(?:\.\d+){3}$/.test(host)) return !privateIPv4(host);
  return host.includes('.') && !PRIVATE_NAME.test(host);
}
