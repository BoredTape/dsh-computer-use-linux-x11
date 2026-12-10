import { copyFileSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs'
import { stripTypeScriptTypes } from 'node:module'
import { fileURLToPath } from 'node:url'
import { extname, join, basename } from 'node:path'

const root = fileURLToPath(new URL('..', import.meta.url))
const source = join(root, 'src')
const out = join(root, 'lib')
mkdirSync(out, { recursive: true })
for (const entry of readdirSync(source)) {
  if (extname(entry) !== '.ts') continue
  const code = stripTypeScriptTypes(
    readFileSync(join(source, entry), 'utf8'),
    { mode: 'strip', sourceUrl: join(source, entry) },
  )
  const emitted = code.replace(/(from\s+['"]\.\/[^'"]+)\.ts(['"])/g, '$1.js$2')
  writeFileSync(join(out, basename(entry, '.ts') + '.js'), emitted)
}
copyFileSync(join(source, 'cua_linux_helper.py'), join(out, 'cua_linux_helper.py'))
