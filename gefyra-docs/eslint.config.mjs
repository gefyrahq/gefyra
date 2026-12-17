// @ts-check
import antfu from '@antfu/eslint-config'
import betterTailwindcss from 'eslint-plugin-better-tailwindcss'
import withNuxt from './.nuxt/eslint.config.mjs'

export default withNuxt(
  antfu({
    vue: true,
    formatters: {
      css: true,
    },
    rules: {
      'no-console': 'warn',
    },
    ignores: [
      'content/**',
    ],
  }),
  betterTailwindcss.configs.recommended,
  {
    name: 'blueshoe/tailwindcss',
    rules: {
      'better-tailwindcss/no-unknown-classes': 'off',
    },
    settings: {
      'better-tailwindcss': {
        entryPoint: 'app/assets/scss/main.scss',
      },
    },
  },
)
