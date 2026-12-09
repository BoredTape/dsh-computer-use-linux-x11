# GitHub upload and dsh-market submission

## GitHub

1. Create a **public** repository named `dsh-computer-use-linux-x11` under your account and add the topic `dsh-plugin`.
2. Replace `<owner>` in `README.md`, `README.zh.md`, `docs/dsh-market/*.yml|json`, and the install command with your GitHub owner.
3. Set an email and initialise Git in this checkout:
   ```sh
   git config user.email you@example.com
   git init -b main
   git add .
   git commit -m "feat: Linux X11 native CUA provider for DSH"
   git remote add origin https://github.com/<owner>/dsh-computer-use-linux-x11.git
   git push -u origin main
   ```
   If the repository was created on GitHub first, clone it instead and replace step 3 with `git remote add origin https://github.com/<owner>/dsh-computer-use-linux-x11.git` followed by `git push -u origin main`.
4. Tag a release so the market index can point at a fixed commit:
   ```sh
   git tag v0.1.0
   git push origin v0.1.0
   ```
5. Wait **at least one day** before submitting to the curated catalog; CI rejects repositories created minutes before the PR.

`npm whoami` currently returns `ENEEDAUTH`, so npm publish is not prepared here. Git installation works without npm publish when the repo contains buildable sources and `dsh.bundle`.

## Pre-publish checks

`lib/` is committed so GitHub source installs work without a build step. `npm run build` regenerates it locally, and `prepack` refreshes it automatically before `npm pack` / `npm publish`. After changing `src/`, rerun the build and commit the updated `lib/`.

1. Local verification (needs X11):
   ```
   npm install --ignore-scripts
   npm run build
   npm run smoke
   ```
2. Package check:
   ```
   npm pack --dry-run --json
   ```
   The package should include `lib/index.js`, `lib/guidance.js`, `lib/cua_linux_helper.py`, `cordis.patch.yml`, README files, and licenses.
3. Replace `<owner>`, the 40-character commit SHA, `publishTimestamp`, and the `tarball` URL in the market docs. Git sources require a real GitHub commit SHA.

## dsh-market / catalog

The official DSH plugin market app has no built-in catalog and no submission form. Two discoverability routes:

1. **Automatic collection**: keep the `dsh-plugin` topic on the public repository. Community collectors scan for it; add a short DSH mention in the repository description.
2. **Curated list (recommended)**: open a PR against `awesome-dsh-plugin/awesome-dsh-plugin`, adding exactly one file: `data/plugins/<owner>__dsh-computer-use-linux-x11.yml`. Copy `docs/dsh-market/awesome-dsh-plugin-entry.yml`, replace `<owner>`, and ensure `description.en` is one line. Do **not** edit generated READMEs and do **not** submit to the `dsh-market/dsh-market` app repository.
3. Optional custom index for friends/teams: fill `<owner>`, the real 40-hex `commit`, and `publishTimestamp` in `docs/dsh-market/index.json.template`, publish the JSON over HTTPS (e.g. GitHub Pages), then in DSH enable **Plugins → Experimental → Custom plugin indexes** and **Discover → Add index source** with its URL.

Local catalog pre-check (in a clone of the curated list):

```sh
npm ci && node scripts/generate-readme.mjs
```
