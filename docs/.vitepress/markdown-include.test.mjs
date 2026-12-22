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

import assert from 'node:assert/strict'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, sep } from 'node:path'
import test from 'node:test'

import { registerMarkdownIncludePlugin } from './markdown-include.mjs'

function createHarness(repositoryRoot) {
  const rules = new Map()
  const md = {
    block: {
      ruler: {
        before(_before, name, rule) {
          rules.set(name, rule)
        },
      },
    },
    render(source) {
      return `<rendered>${source}</rendered>`
    },
  }
  registerMarkdownIncludePlugin(md, repositoryRoot)
  return rules.get('gabby_markdown_include')
}

function createState(line) {
  return {
    env: {},
    line: 0,
    tokens: [],
    getLines() {
      return line
    },
    push(type, tag, nesting) {
      const token = { type, tag, nesting, content: '' }
      this.tokens.push(token)
      return token
    },
  }
}

test('renders included Markdown without a duplicate page title and rewrites site links', () => {
  const repositoryRoot = mkdtempSync(join(tmpdir(), 'gabby-docs-'))
  try {
    const sourcePath = join(repositoryRoot, 'CHANGELOG.md')
    writeFileSync(
      sourcePath,
      '<!-- license -->\n\n# Contributor guide\n\n## Reporting\n\nSee the [operations guide](docs/OPERATIONS.md#upgrade).\n',
    )
    const state = createState('@include-markdown CHANGELOG.md')

    assert.equal(
      createHarness(repositoryRoot)(state, 0, 1, false),
      true,
    )
    assert.equal(state.env.includes[0], sourcePath.split(sep).join('/'))
    assert.equal(state.tokens[0].type, 'html_block')
    assert.match(state.tokens[0].content, /See the \[operations guide\]\(\/OPERATIONS#upgrade\)/)
    assert.doesNotMatch(state.tokens[0].content, /^# Contributor guide/m)
    assert.match(state.tokens[0].content, /<!-- license -->/)
    assert.match(state.tokens[0].content, /## Reporting/)
  } finally {
    rmSync(repositoryRoot, { recursive: true, force: true })
  }
})

test('strips a page title after a BOM and leading whitespace', () => {
  const repositoryRoot = mkdtempSync(join(tmpdir(), 'gabby-docs-'))
  try {
    writeFileSync(
      join(repositoryRoot, 'DETAILS.md'),
      '\uFEFF  <!-- license -->\n\n# Details\n\n## Reporting\n',
    )
    const state = createState('@include-markdown DETAILS.md')

    assert.equal(createHarness(repositoryRoot)(state, 0, 1, false), true)
    assert.match(state.tokens[0].content, /<!-- license -->/)
    assert.doesNotMatch(state.tokens[0].content, /^# Details$/m)
    assert.match(state.tokens[0].content, /## Reporting/)
  } finally {
    rmSync(repositoryRoot, { recursive: true, force: true })
  }
})

test('rejects Markdown includes outside the repository', () => {
  const repositoryRoot = mkdtempSync(join(tmpdir(), 'gabby-docs-'))
  try {
    const state = createState('@include-markdown ../outside.md')
    assert.throws(
      () => createHarness(repositoryRoot)(state, 0, 1, false),
      /must stay inside the repository/,
    )
  } finally {
    rmSync(repositoryRoot, { recursive: true, force: true })
  }
})

test('preserves a leading level-two heading in included Markdown', () => {
  const repositoryRoot = mkdtempSync(join(tmpdir(), 'gabby-docs-'))
  try {
    writeFileSync(join(repositoryRoot, 'DETAILS.md'), '## Details\n\nIncluded text.\n')
    const state = createState('@include-markdown DETAILS.md')

    assert.equal(createHarness(repositoryRoot)(state, 0, 1, false), true)
    assert.match(state.tokens[0].content, /## Details/)
  } finally {
    rmSync(repositoryRoot, { recursive: true, force: true })
  }
})

test('ignores lines that are not Markdown include directives', () => {
  const repositoryRoot = mkdtempSync(join(tmpdir(), 'gabby-docs-'))
  try {
    const state = createState('ordinary Markdown')
    assert.equal(createHarness(repositoryRoot)(state, 0, 1, false), false)
    assert.deepEqual(state.tokens, [])
  } finally {
    rmSync(repositoryRoot, { recursive: true, force: true })
  }
})
