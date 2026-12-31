<!--
Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

     https://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
Copyright 2026-present Gabby Contributors.
-->

# Build and preview the documentation

The documentation site is built from the Markdown files in `docs/` with VitePress. It is deployed
to GitHub Pages at `https://docs.undreamt.in/gabby/`.

## Requirements

- Node.js 22 or newer
- npm

## Preview locally

From the repository root:

```sh
cd docs
npm ci
npm run docs:dev
```

Open the local URL printed by VitePress, usually `http://127.0.0.1:5173/gabby/`. The development
server reloads pages as Markdown or site configuration changes.

Build the static site for a production-style check with:

```sh
npm run docs:build
```

The generated site is written to `docs/.vitepress/dist/`, which should remain a build artifact and
not be committed. To serve the built site locally, run `npm run docs:preview`.

## Publish on GitHub Pages

The repository's GitHub Actions workflow installs the lockfile with `npm ci`, builds VitePress, and
deploys `docs/.vitepress/dist/`. The published docs are available at
`https://docs.undreamt.in/gabby/`; the domain root redirects to GabbyAI's docs. In the repository's
**Settings → Pages**, set **Build and deployment → Source** to **GitHub Actions**. The workflow runs
for documentation changes on `main`, or can be started manually from the Actions tab.

To use `docs.undreamt.in` with GitHub Pages, set `docs.undreamt.in` as the custom domain in
**Settings → Pages** (enter the hostname only; `/gabby` is the site path) and create a DNS `CNAME`
record with name `docs` pointing to `undreamt-oss.github.io`. If Cloudflare hosts the DNS zone, set
the record to **DNS only**. Wait for GitHub's DNS check and HTTPS certificate before enforcing HTTPS.

After publishing, open the site and check navigation, search, code blocks, and internal links. Keep
the generated `dist/` directory out of Git.
