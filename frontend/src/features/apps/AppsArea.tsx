import type { ReactNode } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import { ArrowLeft } from 'lucide-react';
import Advanced from './Advanced';
import ItemPage from './ItemPage';
import Library from './Library';
import { usePhone } from '../../ui/on-your-computer';
import { PhoneBack } from '../projects/PhoneProjects';
import { PhonePlace } from '../shell/PhonePlace';
import { idPath, useAppCatalog } from './parts';

/** The app a built-in way belongs to, where its own name differs. */
const BUILT_IN_APPS: Record<string, string> = {
  microsoft: 'outlook',
  web_search: 'tavily',
  wolfram_alpha: 'wolfram-alpha',
};

/**
 * Settings › Apps and Settings › Skills: the library, one item's page, or the
 * advanced editor scoped to that one item (`?edit=1`, `skills/new`).
 */
export default function AppsArea({
  kind,
  item,
  editor,
  setting,
  settingPending = false,
}: {
  kind: 'app' | 'skill';
  item: string;
  editor: (kind: 'app' | 'skill', id: string) => ReactNode;
  /** A setting shown above the library, unsearched (Skills: Create skills while chatting). */
  setting?: ReactNode;
  /** Still being read: whether it shows isn't known yet. */
  settingPending?: boolean;
}) {
  const [search] = useSearchParams();
  const phone = usePhone();
  const catalog = useAppCatalog();
  // An item that opened straight into its setup says where Back goes.
  const backTo = (useLocation().state as { back?: string } | null)?.back;
  // Item ids travel as `item?id=`; app ids, skill names, `new` and `custom` as the path.
  const id = item === 'item' ? (search.get('id') ?? '') : item;
  if (!id)
    return kind === 'app' && search.get('view') === 'advanced' ? (
      <Advanced />
    ) : (
      <Library kind={kind} setting={setting} settingPending={settingPending} />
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
    // An account's, a channel's or a key tool's own settings go by its app ("WhatsApp"); other items are edited raw.
    const ref = /^builtin:(?:account|channel|tool):(.+)$/.exec(id)?.[1];
    const title =
      (ref && catalog.get(BUILT_IN_APPS[ref] ?? ref)?.name) ||
      'Advanced settings';
    return (
      <section className="stack" aria-label={title}>
        {phone ? (
          <PhonePlace back={<PhoneBack to={back} />}>
            <h1>
              {id === 'new'
                ? 'Create a skill'
                : id === 'custom'
                  ? 'Custom connection'
                  : title}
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
