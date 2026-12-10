import { spawn } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { setTimeout as sleep } from 'node:timers/promises'

const helper = fileURLToPath(new URL('../lib/cua_linux_helper.py', import.meta.url))
const env = {
  ...process.env,
  DISPLAY: process.env.DISPLAY || ':0',
  XAUTHORITY: process.env.XAUTHORITY || `${process.env.HOME}/.Xauthority`,
}

function countOverlays() {
  const proc = spawn('python3', ['-c', `
from Xlib import display, Xatom
d = display.Display(${JSON.stringify(env.DISPLAY)})
found = []
def walk(w):
    try:
        for c in w.query_tree().children:
            try:
                prop = c.get_full_property(Xatom.WM_NAME, Xatom.STRING)
                if prop and b'DSH_VIRTUAL_CURSOR' in bytes(prop.value):
                    found.append((hex(c.id), c.get_attributes().map_state))
            except Exception:
                pass
            walk(c)
    except Exception:
        pass
walk(d.screen().root)
print(len([1 for _, state in found if state == 2]))
`], { env, stdio: ['ignore', 'pipe', 'ignore'] })
  return new Promise((resolve, reject) => {
    let out = ''
    proc.stdout.on('data', (c) => (out += c))
    proc.on('error', reject)
    proc.on('close', () => resolve(Number(out.trim())))
  })
}

function request(child, id, method, params = {}) {
  child.stdin.write(`${JSON.stringify({ id, method, params })}\n`)
}

const child = spawn('python3', [helper], { env, stdio: ['pipe', 'pipe', 'inherit'] })
const appId = await new Promise((resolve, reject) => {
  let buf = ''
  const onData = (chunk) => {
    buf += chunk.toString()
    const line = buf.split('\n')[0]
    if (!line) return
    try {
      const msg = JSON.parse(line)
      if (msg.id === 1) {
        child.stdout.off('data', onData)
        if (msg.error) reject(new Error(JSON.stringify(msg.error)))
        else resolve(msg.result[0].id)
      }
    } catch (e) { /* wait for full line */ }
  }
  child.stdout.on('data', onData)
  request(child, 1, 'listApps')
})
// find a window belonging to a running app
const windowId = await new Promise((resolve, reject) => {
  let buf = ''
  const onData = (chunk) => {
    buf += chunk.toString()
    const line = buf.split('\n')[0]
    if (!line) return
    try {
      const msg = JSON.parse(line)
      if (msg.id === 2) {
        child.stdout.off('data', onData)
        if (msg.error) reject(new Error(JSON.stringify(msg.error)))
        else resolve(msg.result[0].windowId)
      }
    } catch (e) { /* wait */ }
  }
  child.stdout.on('data', onData)
  request(child, 2, 'listWindows', { appHandle: appId })
})
const baseline = await countOverlays()
request(child, 3, 'mouseMove', { windowId, x: 100, y: 100 })
await sleep(800)
if (await countOverlays() <= baseline) throw new Error('virtual cursor window was not mapped')
child.kill('SIGTERM')
await sleep(1200)
const leftovers = await countOverlays()
if (leftovers > baseline) {
  throw new Error(`virtual cursor window left visible after SIGTERM (${leftovers} > ${baseline})`)
}
console.log('CURSOR CLEANUP OK')
