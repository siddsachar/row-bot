import ComponentTypes from '@theme-original/NavbarItem/ComponentTypes';
import NavbarSearch from '@site/src/components/NavbarSearch';

// The navbar's own item types, plus a search box (`type: 'custom-search'` in docusaurus.config.ts).
export default {
  ...ComponentTypes,
  'custom-search': NavbarSearch,
};
