import React from 'react';
import useBaseUrl from '@docusaurus/useBaseUrl';

type Props = {mobile?: boolean};

/** A search box in the navbar: it opens the search page with what was typed. */
export default function NavbarSearch({mobile}: Props): JSX.Element {
  const searchUrl = useBaseUrl('/search/');
  const form = (
    <form
      className={mobile ? 'rowBotNavbarSearch rowBotNavbarSearchMobile' : 'rowBotNavbarSearch navbar__item'}
      action={searchUrl}
      method="get"
      role="search"
    >
      <input type="search" name="q" aria-label="Search docs" placeholder="Search docs" required />
    </form>
  );
  // The phone menu is a list, so there the box is one of its items.
  return mobile ? <li className="menu__list-item">{form}</li> : form;
}
