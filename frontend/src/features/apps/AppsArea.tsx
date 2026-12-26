import type { ReactNode } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import { ArrowLeft } from 'lucide-react';
import Advanced from './Advanced';
import ItemPage from './ItemPage';
import Library from './Library';
import { usePhone } from '../../ui/on-your-computer';
import { PhoneBack } from '../projects/PhoneProjects';
import { PhonePlace } from '../shell/PhonePlace';
import { idPath } from './parts';

/**
 * Settings › Apps and Settings › Skills: the library, one item's page, or the
 * advanced editor scoped to that one item (`?edit=1`, `skills/new`).
 */
export default function AppsArea({
  kind,
  item,
  editor,
  setting,
}: {
  kind: 'app' | 'skill';
  item: string;
  editor: (kind: 'app' | 'skill', id: string) => ReactNode;
  /** A setting shown above the library, unsearched (Skills: Create skills while chatting). */
  setting?: ReactNode;
}) {
  const [search] = useSearchParams();
  const phone = usePhone();
  // An item that opened straight into its setup says where Back goes.
  const backTo = (useLocation().state as { back?: string } | null)?.back;
  // Item ids travel as `item?id=`; app ids, skill names, `new` and `custom` as the path.
  const id = item === 'item' ? (search.get('id') ?? '') : item;
  if (!id)
    return kind === 'app' && search.get('view') === 'advanced' ? (
      <Advanced />
    ) : (
      <Library kind={kind} setting={setting} />
    );
  if (
    search.get('edit') ||
    (kind === 'skill' && id === 'new') ||
    id === 'custom'
  ) {
    const back =
      backTo ??
      (id === 'new' || id === 'custom'
        ? `/settings/${kind === 'app' ? 'apps?view=advanced' : 'skills'}`
        : idPath(
            kind,
            kind === 'skill' && !id.includes(':') ? `skill:${id}` : id,
          ));
    return (
      <section className="stack" aria-label="Advanced settings">
        {phone ? (
          <PhonePlace back={<PhoneBack to={back} />}>
            <h1>
              {id === 'new'
                ? 'Create a skill'
                : id === 'custom'
                  ? 'Custom connection'
                  : 'Advanced settings'}
            </h1>
          </PhonePlace>
        ) : (
          <Link className="settings-link app-back" to={back}>
            <ArrowLeft size={14} aria-hidden /> Back
          </Link>
        )}
        {editor(kind, id)}
      </section>
    );
  }
  return <ItemPage key={`${kind}:${id}`} kind={kind} param={id} />;
}
