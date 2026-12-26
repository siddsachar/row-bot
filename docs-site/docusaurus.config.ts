import type {Config} from '@docusaurus/types';
import type * as Preset from '@docusaurus/preset-classic';

const landingPageUrl = 'https://row-bot.ai/';
const installationUrl = 'https://row-bot.ai/#install';
// CI and the release publish build on reference pages generated from the code as it is now, so a link
// to an anchor that doesn't exist fails there; a local build of the committed pages only warns.
const strictBuild = process.env.ROW_BOT_DOCS_STRICT === '1';
const editUrlBase = 'https://github.com/siddsachar/row-bot/edit/main/docs-site/';

const marketingSitemapUrls = [
  'https://row-bot.ai/features.html',
  'https://row-bot.ai/architecture.html',
  'https://row-bot.ai/research.html',
  'https://row-bot.ai/contact.html',
];

const config: Config = {
  title: 'Row-Bot',
  tagline: 'Reason. Orchestrate. Work.',
  favicon: 'favicon.ico',

  url: 'https://row-bot.ai',
  baseUrl: '/',

  organizationName: 'siddsachar',
  projectName: 'row-bot',

  onBrokenLinks: 'throw',
  onBrokenAnchors: strictBuild ? 'throw' : 'warn',
  trailingSlash: true,
  markdown: {
    hooks: {
      onBrokenMarkdownLinks: 'throw',
    },
  },

  i18n: {
    defaultLocale: 'en',
    locales: ['en'],
  },

  presets: [
    [
      'classic',
      {
        docs: {
          path: 'docs',
          routeBasePath: 'docs',
          sidebarPath: './sidebars.ts',
          // Generated reference pages are rewritten from the code at each release: no edit link.
          editUrl: ({docPath}) =>
            docPath.startsWith('reference/generated/') ? undefined : `${editUrlBase}docs/${docPath}`,
        },
        blog: false,
        theme: {
          customCss: './src/css/custom.css',
        },
        sitemap: {
          async createSitemapItems({
            routes,
            siteConfig,
            defaultCreateSitemapItems,
          }) {
            const docsItems = await defaultCreateSitemapItems({routes, siteConfig});
            const existingUrls = new Set(docsItems.map((item) => item.url));
            const marketingItems = marketingSitemapUrls
              .filter((url) => !existingUrls.has(url))
              .map((url) => ({url}));
            return [...docsItems, ...marketingItems];
          },
        },
      } satisfies Preset.Options,
    ],
  ],

  themeConfig: {
    image: 'img/brand/row_bot_preview.png',
    // The site has one designed look, dark like the landing page.
    colorMode: {
      defaultMode: 'dark',
      disableSwitch: true,
      respectPrefersColorScheme: false,
    },
    metadata: [
      {
        name: 'description',
        content:
          'Public documentation for Row-Bot, a local-first AI workbench with parent-led agents, durable documents, authenticated remote access, Docker operations, models, tools, workflows, studios, extensions, channels, and voice.',
      },
    ],
    navbar: {
      title: 'Row-Bot',
      logo: {
        alt: 'Row-Bot',
        src: 'img/brand/row_bot_glyph_256.png',
        href: landingPageUrl,
        target: '_self',
      },
      items: [
        {href: landingPageUrl, label: 'Home', position: 'left', target: '_self'},
        {to: '/docs/', label: 'Docs', position: 'left'},
        {to: '/docs/getting-started/installation', label: 'Install', position: 'left'},
        {to: '/docs/designer/', label: 'Designer', position: 'left'},
        {to: '/docs/developer/', label: 'Developer', position: 'left'},
        {to: '/docs/settings/', label: 'Settings', position: 'left'},
        {type: 'custom-search', position: 'right'},
        {
          href: 'https://github.com/siddsachar/row-bot',
          label: 'GitHub',
          position: 'right',
        },
        {
          href: installationUrl,
          label: 'Download',
          position: 'right',
          target: '_self',
        },
      ],
    },
    footer: {
      style: 'dark',
      links: [
        {
          title: 'Row-Bot',
          items: [
            {label: 'Home', href: landingPageUrl},
            {label: 'Features', href: 'https://row-bot.ai/features.html'},
            {label: 'Architecture', href: 'https://row-bot.ai/architecture.html'},
            {label: 'Contact', href: 'https://row-bot.ai/contact.html'},
            {label: 'Blog', href: 'https://sydsachar.com/category/row-bot/'},
          ],
        },
        {
          title: 'Docs',
          items: [
            {label: 'Getting Started', to: '/docs/getting-started/'},
            {label: 'Row-Bot Interface', to: '/docs/app-shell/navigation'},
            {label: 'Settings', to: '/docs/settings/'},
            {label: 'Troubleshooting', to: '/docs/troubleshooting/'},
          ],
        },
        {
          title: 'Project',
          items: [
            {label: 'GitHub', href: 'https://github.com/siddsachar/row-bot'},
            {label: 'Releases', href: 'https://github.com/siddsachar/row-bot/releases'},
            {label: 'Security', href: 'https://github.com/siddsachar/row-bot/blob/main/SECURITY.md'},
          ],
        },
        {
          title: 'Machine-readable',
          items: [
            {label: 'llms.txt', href: 'https://row-bot.ai/llms.txt'},
            {label: 'llms-full.txt', href: 'https://row-bot.ai/llms-full.txt'},
          ],
        },
      ],
      copyright: `Copyright © ${new Date().getFullYear()} Row-Bot contributors. Built with Docusaurus.`,
    },
    prism: {
      theme: require('prism-react-renderer').themes.github,
      darkTheme: require('prism-react-renderer').themes.dracula,
    },
  } satisfies Preset.ThemeConfig,
};

export default config;
