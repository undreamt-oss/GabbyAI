// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//      https://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.
//
// Copyright 2026-present Gabby Contributors.

import { defineConfig } from 'vitepress'
import { readFileSync } from 'node:fs'
import { dirname, extname, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

const repoRoot = resolve(dirname(fileURLToPath(import.meta.url)), '../..')
const siteBase = '/gabby/'

function sourceSnippetPlugin(md: { block: { ruler: { before: (before: string, name: string, rule: (...args: any[]) => boolean) => void } } }) {
  md.block.ruler.before('fence', 'gabby_source_snippet', (state, startLine, _endLine, silent) => {
    const line = state.getLines(startLine, startLine + 1, 0, false).trim()
    const match = /^@include-source\s+(.+)$/.exec(line)
    if (!match) return false
    if (silent) return true

    const sourcePath = resolve(repoRoot, match[1])
    if (sourcePath !== repoRoot && !sourcePath.startsWith(`${repoRoot}${sep}`)) {
      throw new Error(`Source snippet must stay inside the repository: ${match[1]}`)
    }
    const language = extname(sourcePath).slice(1)
    const token = state.push('fence', 'code', 0)
    token.info = language === 'yaml' ? 'yaml' : language
    token.content = readFileSync(sourcePath, 'utf8')
    token.map = [startLine, startLine + 1]
    state.line = startLine + 1
    return true
  })
}

function markdownIncludePlugin(md: {
  block: { ruler: { before: (before: string, name: string, rule: (...args: any[]) => boolean) => void } }
  render: (source: string, env: Record<string, unknown>) => string
}) {
  md.block.ruler.before('fence', 'gabby_markdown_include', (state, startLine, _endLine, silent) => {
    const line = state.getLines(startLine, startLine + 1, 0, false).trim()
    const match = /^@include-markdown\s+(.+)$/.exec(line)
    if (!match) return false
    if (silent) return true

    const sourcePath = resolve(repoRoot, match[1])
    if (sourcePath !== repoRoot && !sourcePath.startsWith(`${repoRoot}${sep}`)) {
      throw new Error(`Markdown include must stay inside the repository: ${match[1]}`)
    }
    const source = readFileSync(sourcePath, 'utf8')
      .replace(/^# Changelog\s*$/m, '')
      .replace(/(\]\()docs\/([^)#]+?)(?:\.md)?(#[^)]*)?(\))/g, '$1/$2$3$4')
    const token = state.push('html_block', '', 0)
    token.content = md.render(source, state.env)
    state.line = startLine + 1
    return true
  })
}

const sections = [
  {
    text: 'Start here',
    items: [
      ['Feature catalog', 'FEATURES'], ['Performance baselines', 'PERFORMANCE'],
      ['User guide', 'README_GUIDE'], ['HTTP client', 'CLIENT'],
      ['Multi-tenant model routing', 'MULTI_TENANT_ROUTING'], ['Build and preview this site', 'BUILDING_DOCS'],
      ['Examples', 'EXAMPLES'], ['Integration checks', 'INTEGRATION_TESTS'],
      ['Example source files', 'SOURCE_EXAMPLES'], ['Starter bundles', 'STARTER_BUNDLES'],
    ],
  },
  {
    text: 'Concepts',
    items: [
      ['Architecture', 'ARCHITECTURE'], ['Host-orchestrated pipelines', 'HOST_ORCHESTRATED_PIPELINES'],
      ['Extension contracts', 'EXTENSION_CONTRACTS'], ['Extension guide', 'EXTENSIONS'],
      ['API stability', 'API_STABILITY'], ['Compatibility proposal', 'COMPATIBILITY'],
      ['Architecture decisions', 'architecture/adr/README'],
    ],
  },
  {
    text: 'Capabilities',
    items: [
      ['Persona builder', 'PERSONA_BUILDER'], ['Approvals', 'APPROVALS'],
      ['Structured output', 'STRUCTURED_OUTPUT'], ['Skills and registry', 'SKILL_REGISTRY'],
      ['SQLite data tool', 'SQLITE_DATA'], ['Sandboxed Python tool', 'PYTHON_TOOL'],
      ['Integrations', 'INTEGRATIONS'],
    ],
  },
  {
    text: 'Operate securely',
    items: [
      ['Threat model', 'THREAT_MODEL'], ['Operations', 'OPERATIONS'],
      ['Scaling', 'SCALING_AND_OPERATIONS'], ['Container deployment', 'DEPLOYMENT_CONTAINER'],
      ['Kubernetes deployment', 'DEPLOYMENT_KUBERNETES'],
    ],
  },
  {
    text: 'Project',
    items: [
      ['Readiness scorecard', 'PROJECT_SCORECARD'], ['OpenSSF audit', 'OPENSSF_AUDIT'],
      ['Repository governance', 'REPOSITORY_GOVERNANCE'], ['AI usage', 'AI_USAGE'],
      ['Releasing', 'RELEASING'], ['Contributing', 'CONTRIBUTING'], ['Roadmap', 'ROADMAP'],
      ['Maintainer handoff', 'HANDOFF'], ['Security policy', 'SECURITY'],
      ['Changelog', 'CHANGELOG'], ['License', 'LICENSE'],
    ],
  },
]

export default defineConfig({
  title: 'Gabby',
  description: 'Documentation for the Gabby agent governance and execution runtime.',
  lang: 'en-US',
  base: '/gabby/',
  cleanUrls: true,
  lastUpdated: true,
  head: [
    ['link', { rel: 'icon', type: 'image/svg+xml', href: `${siteBase}assets/logo/svg/Background=Square%20Fill.svg` }],
    ['meta', { name: 'theme-color', content: '#171035' }],
  ],
  markdown: {
    theme: { light: 'github-light', dark: 'github-dark' },
    lineNumbers: true,
    config(md) {
      sourceSnippetPlugin(md)
      markdownIncludePlugin(md)
    },
  },
  themeConfig: {
    logo: '/assets/logo/svg/Background=No%20Fill.svg',
    siteTitle: 'Gabby',
    outline: { label: 'On this page' },
    search: { provider: 'local' },
    socialLinks: [{ icon: 'github', link: 'https://github.com/undreamt-oss/gabby' }],
    editLink: { pattern: 'https://github.com/undreamt-oss/gabby/edit/main/docs/:path', text: 'Edit this page on GitHub' },
    footer: { message: 'Released under the Apache-2.0 License.', copyright: 'Copyright © 2026-present Gabby Contributors' },
    nav: [
      { text: 'Guide', link: '/README_GUIDE' },
      { text: 'Features', link: '/FEATURES' },
      { text: 'Architecture', link: '/ARCHITECTURE' },
    ],
    sidebar: [{ text: 'Home', link: '/' }, ...sections.map((section) => ({
      text: section.text,
      collapsed: false,
      items: section.items.map(([text, link]) => ({ text, link: `/${link}` })),
    }))],
  },
})
