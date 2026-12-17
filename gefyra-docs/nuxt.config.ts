export default defineNuxtConfig({
  modules: [
    '@nuxtjs/i18n',
    '@nuxt/eslint',
    '@nuxt/scripts',
    '@barzhsieh/nuxt-content-mermaid',
    '@blueshoe/community-widget',
  ],

  community: {
    apiBase: 'https://community.gefyra.dev',
    authCallback: true,
  },

  site: {
    name: 'Gefyra',
    url: 'https://gefyra.dev',
    description: 'Bridge local containers and AI coding agents into live Kubernetes clusters — instant hot-reload, zero image builds. 100% open source.',
  },

  // Docus pages use `[[lang]]` while Docus also forces i18n `strategy: 'prefix'`.
  // That yields `/en/:lang?` (landing) and `/en/:lang?/:slug(.*)*` (docs), so
  // `/en/quickstart` is stolen by landing and 404s. Strip the redundant param.
  hooks: {
    'pages:resolved': function (pages) {
      for (const page of pages) {
        if (page.path === '/:lang?' || /^\/[a-z]{2}\/:lang\?$/.test(page.path)) {
          page.path = page.path.replace(/\/:lang\?$/, '') || '/'
        }
        else if (page.path.includes('/:lang?/:slug')) {
          page.path = page.path.replace('/:lang?/:slug', '/:slug')
        }
      }
    },
  },

  devServer: {
    host: 'localhost',
    port: 3000,
  },

  contentMermaid: {
    loader: {
      init: {
        theme: 'base',
        flowchart: {
          padding: 20,
          nodeSpacing: 36,
          rankSpacing: 44,
          diagramPadding: 16,
          htmlLabels: true,
          useMaxWidth: true,
        },
        sequence: {
          diagramMarginX: 16,
          diagramMarginY: 16,
          actorMargin: 40,
          width: 150,
          height: 50,
          boxMargin: 12,
          messageMargin: 36,
          noteMargin: 12,
          useMaxWidth: true,
        },
        themeVariables: {
          fontSize: '16px',
          actorFontSize: '16px',
          messageFontSize: '14px',
          noteFontSize: '14px',
          background: 'transparent',
          primaryColor: '#fffbeb',
          primaryTextColor: '#78350f',
          primaryBorderColor: '#92400e',
          lineColor: '#92400e',
          secondaryColor: '#f0fdf4',
          tertiaryColor: '#f1f5f9',
          mainBkg: '#ffffff',
          nodeBorder: '#92400e',
          clusterBkg: '#f1f5f9',
          clusterBorder: '#64748b',
          titleColor: '#78350f',
          edgeLabelBackground: '#ffffff',
          actorBkg: '#ffffff',
          actorBorder: '#92400e',
          actorTextColor: '#0f172a',
          actorLineColor: '#475569',
          signalColor: '#92400e',
          signalTextColor: '#0f172a',
          labelBoxBkgColor: '#ffffff',
          labelBoxBorderColor: '#92400e',
          labelTextColor: '#0f172a',
          loopTextColor: '#78350f',
          noteBkgColor: '#fef9c3',
          noteTextColor: '#713f12',
          noteBorderColor: '#a16207',
        },
      } as unknown as import('@barzhsieh/nuxt-content-mermaid').RuntimeMermaidConfig,
    },
    theme: {
      light: 'base',
      dark: 'base',
    },
    toolbar: {
      buttons: {
        copy: false,
        fullscreen: false,
        expand: true,
      },
    },
    expand: true,
  },

  css: ['~/assets/scss/main.scss'],

  app: {
    head: {
      script: [
        {
          'data-collect-dnt': true,
          'async': true,
          'src': 'https://scripts.simpleanalyticscdn.com/latest.js',
        },
      ],
    },
  },

  // Drop Cloudflare Content-Signal (unknown to Google's robots.txt parser / Lighthouse SEO).
  agentDiscovery: {
    robots: {
      contentSignal: false,
    },
  },

  image: {
    quality: 80,
    format: ['webp'],
  },

  $development: {
    vite: {
      optimizeDeps: {
        include: [
          '@vue/devtools-core',
          '@vue/devtools-kit',
        ],
      },
    },
  },

  eslint: {
    config: {
      standalone: false,
    },
  },
  ssr: true, // Enable server-side rendering for pre-rendering

  nitro: {
    prerender: {
      // Crawl all linked pages
      crawlLinks: true,
      // Explicitly add routes
      routes: ['/sitemap.xml', '/robots.txt', '/en/community-widget-test'],
      // autoSubfolderIndex: true,
    },
    preset: 'github_pages',
  },

  routeRules: {
    // Internal widget smoke-test page — keep out of robots / indexing.
    '/en/community-widget-test': { robots: false },
    '/en/community-widget-test/': { robots: false },
  },

  i18n: {
    defaultLocale: 'en',
    baseUrl: 'https://gefyra.dev',
    strategy: 'prefix_except_default',
    locales: [
      {
        code: 'en',
        name: 'English',
      },
    ],
  },

  fonts: {
    provider: 'google',
    families: [
      {
        name: 'Public Sans',
        provider: 'google',
        weights: [300, 400, 500, 700],
        styles: ['normal', 'italic'],
        // Required so nuxt-og-image / Takumi can draw page titles on OG images.
        global: true,
      },
    ],
  },

  icon: {
    provider: 'server',
    customCollections: [
      {
        prefix: 'gefyra',
        dir: './app/assets/icons',
      },
    ],
  },

  llms: {
    domain: 'https://gefyra.dev',
    title: 'Gefyra — Kubernetes Local Development',
    description: 'Docs for Gefyra: bridge local Docker/Podman containers and AI coding agents into live Kubernetes clusters with instant hot-reload. No image builds, no CI waiting loops.',
    full: {
      title: 'Gefyra Documentation',
      description: 'Complete Gefyra documentation: quickstart, AI agent workflows, developer bridges, shared staging clusters, cloud guides (GKE, EKS), architecture, and CLI reference.',
    },
  },

  content: {
    build: {
      markdown: {
        highlight: {
          langs: [
            'js',
            'jsx',
            'json',
            'ts',
            'tsx',
            'vue',
            'css',
            'html',
            'vue',
            'bash',
            'md',
            'mdc',
            'yaml',
            'dockerfile',
            'py',
            'mermaid',
            'diff',
          ],
        },
      },
    },
  },
})
