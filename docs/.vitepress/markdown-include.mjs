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

import { readFileSync } from 'node:fs'
import { resolve, sep } from 'node:path'

export function registerMarkdownIncludePlugin(md, repositoryRoot) {
  md.block.ruler.before('fence', 'gabby_markdown_include', (state, startLine, _endLine, silent) => {
    const line = state.getLines(startLine, startLine + 1, 0, false).trim()
    const match = /^@include-markdown\s+(.+)$/.exec(line)
    if (!match) return false
    if (silent) return true

    const sourcePath = resolve(repositoryRoot, match[1])
    if (sourcePath !== repositoryRoot && !sourcePath.startsWith(`${repositoryRoot}${sep}`)) {
      throw new Error(`Markdown include must stay inside the repository: ${match[1]}`)
    }

    const source = readFileSync(sourcePath, 'utf8')
      .replace(/^\uFEFF?\s*(<!--[\s\S]*?-->\s*)?# [^\n]+\n/, '$1')
      .replace(/(\]\()docs\/([^)#]+?)(?:\.md)?(#[^)]*)?(\))/g, '$1/$2$3$4')
    const includes = state.env.includes ??= []
    includes.push(sourcePath.split(sep).join('/'))
    const token = state.push('html_block', '', 0)
    token.content = md.render(source, state.env)
    state.line = startLine + 1
    return true
  })
}
