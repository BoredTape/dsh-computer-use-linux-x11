import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { NativeClient } from '@deepseek-ai/dsh-cua/native-client'
import { LinuxHelperChannel } from '../src/index.ts'

const owner = {
  subprocess: {
    spawn(spec) {
      const child = spawn(spec.argv[0], spec.argv.slice(1), {
        cwd: spec.cwd, env: { ...process.env, ...spec.env }, stdio: ['pipe', 'pipe', 'pipe'],
      })
      let stderr = ''
      child.stderr.on('data', chunk => { stderr += chunk })
      return {
        stdin: child.stdin,
        stdout: child.stdout,
        collected: { stderr: { readFrom: () => ({ text: stderr }) } },
        done: new Promise((resolve, reject) => {
          child.on('error', reject)
          child.on('close', (exitCode, signal) => resolve({ exitCode, signal }))
        }),
        terminate: () => child.kill(),
      }
    },
  },
}

const config = {
  helperPath: fileURLToPath(new URL('../lib/cua_linux_helper.py', import.meta.url)),
  cwd: process.cwd(), timeoutMs: 10_000, connectTimeoutMs: 5_000, screenshotTimeoutMs: 10_000,
  axTimeoutMs: 10_000, maxRequestBytes: 1 << 20, maxResponseBytes: 1 << 25, graceMs: 3_000,
  textEventIntervalMs: 0, maxClickHoldMs: 5_000,
}
const native = new NativeClient(owner, config, (o, c) => new LinuxHelperChannel(o, c))
const caps = await native.request('getCapabilities', {}, new AbortController().signal)
assert.equal(caps.platform, 'linux')
const apps = await native.request('listApps', { limit: 3 }, new AbortController().signal)
assert.ok(apps.length > 0)
console.log('SMOKE OK', caps.platform, apps.length, caps.methods.length)
await native.dispose()
