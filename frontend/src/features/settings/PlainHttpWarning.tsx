import { TriangleAlert } from 'lucide-react';

/** Said beside a key that would go to a plain http:// address. */
export function PlainHttpWarning() {
  return (
    <p className="app-key-warning" role="note">
      <TriangleAlert size={15} aria-hidden />
      <span>
        This address starts with http://, so your key travels unencrypted and
        others on the network could read it. Use its https:// address if it has
        one.
      </span>
    </p>
  );
}
