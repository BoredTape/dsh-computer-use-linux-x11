/** Linux X11 native CUA provider for DSH. */
import assert from 'node:assert/strict'
import { isAbsolute, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { homedir } from 'node:os'
import { PassThrough, Writable,               } from 'node:stream'
                                                  
import Schema from '@deepseek-ai/schemastery'
                                                                                      
import { CuaConfig, installCua,                             } from '@deepseek-ai/dsh-cua'
import { CuaConfigFields } from '@deepseek-ai/dsh-cua/config'
import { NativeError,                                             } from '@deepseek-ai/dsh-cua/native-client'
import { linuxGuidance } from './guidance.js'

const DEFAULT_HELPER = resolve(fileURLToPath(new URL('.', import.meta.url)), '..', 'lib', 'cua_linux_helper.py')
const closedFrame = Buffer.from('{"type":"closed"}\n')

const CAPABILITIES                         = {
  platform: 'linux',
  methods: [
    'getCapabilities', 'listApps', 'findApps', 'getApp', 'launchApp', 'activate', 'show', 'listWindows', 'getState',
    'listActions', 'getActionSchema', 'performAction', 'invoke', 'mouseMove', 'toggleMouse', 'click', 'setValue',
    'selectText', 'typeText', 'paste', 'pressKey', 'sendKeyEvent', 'scroll', 'drag', 'screenshot',
  ],
  appLevelAccessibility: true,
  systemInput: true,
  keyboard: ['window'],
  browser: false,
  coordinateSpace: 'screenshot-pixels',
}

/** Loader identity of the Linux provider. */
export const name = 'cua-linux'
/** Services required by the shared CUA execution pipeline. */
export const inject = ['computerUse', 'tools', 'systemPrompt', 'subprocess', 'agents']

                                            

export const Config = Schema.object({
  ...CuaConfigFields,
  helperPath: Schema.string().default(DEFAULT_HELPER),
  timeoutMs: CuaConfigFields.timeoutMs.default(60_000),
  connectTimeoutMs: CuaConfigFields.connectTimeoutMs.default(15_000),
  screenshotTimeoutMs: CuaConfigFields.screenshotTimeoutMs.default(60_000),
  axTimeoutMs: CuaConfigFields.axTimeoutMs.default(30_000),
  graceMs: CuaConfigFields.graceMs.default(5_000),
  textEventIntervalMs: CuaConfigFields.textEventIntervalMs.default(0),
})                                                  

                                                             

/** The web process has no X11 variables; point each helper at the live desktop session. */
function x11Env()                    {
  const uid = process.getuid?.() ?? 1000
  const home = process.env.HOME || homedir()
  return {
    DISPLAY: process.env.DISPLAY || ':0',
    XAUTHORITY: process.env.XAUTHORITY || `${home}/.Xauthority`,
    XDG_RUNTIME_DIR: process.env.XDG_RUNTIME_DIR || `/run/user/${uid}`,
    DBUS_SESSION_BUS_ADDRESS: process.env.DBUS_SESSION_BUS_ADDRESS || `unix:path=/run/user/${uid}/bus`,
  }
}

function failure(error         )        {
  return error instanceof Error ? error : new Error(String(error))
}

/** One Agent's owned helper process speaking JSONL over piped stdio. */
export class LinuxHelperChannel                          {
           stdout = new PassThrough()
           stdin          
           done               
                   owner       
                   config                    
          handle                              
          closing = false
          ended = false
          pending = Buffer.alloc(0)
          closeTimer                                           
                   closed = Promise.withResolvers      ()

  constructor(owner       , config                    ) {
    this.owner = owner
    this.config = config
    this.stdin = new Writable({
      write: (chunk        , _encoding, callback) => {
        if (this.closing || !this.handle?.stdin) {
          callback(new NativeError('NATIVE_CLOSED', 'Native connection is closing'))
          return
        }
        this.handle.stdin.write(chunk, callback)
      },
      final: (callback) => { this.close(); callback() },
      destroy: (error, callback) => { this.close(); callback(error) },
    })
    for (const stream of [this.stdin, this.stdout]) stream.on('error', () => {})
    void this.closed.promise.catch(() => {})
    this.done = this.run()
    void this.done.catch(() => {})
  }

  close()       {
    if (this.closing) return
    this.closing = true
    try { this.handle?.stdin?.write(closedFrame) } catch { /* process already closed */ }
    this.handle?.stdin?.end()
    this.closeTimer ??= setTimeout(() => { this.handle?.terminate() }, this.config.graceMs)
  }

  waitForClose()                { return this.closed.promise }

  /** The helper acknowledges close with a private frame that the shared reply parser must not see. */
          receive(chunk        )       {
    let data = this.pending.length ? Buffer.concat([this.pending, chunk]) : chunk
    this.pending = Buffer.alloc(0)
    for (let index = data.indexOf(closedFrame); index >= 0; index = data.indexOf(closedFrame)) {
      data = Buffer.concat([data.subarray(0, index), data.subarray(index + closedFrame.length)])
    }
    // Hold only a suffix that could still become the private close frame.
    const hold = Math.min(closedFrame.length - 1, data.length)
    for (let size = hold; size > 0; size--) {
      if (data.subarray(data.length - size).equals(closedFrame.subarray(0, size))) {
        this.pending = data.subarray(data.length - size)
        data = data.subarray(0, data.length - size)
        break
      }
    }
    if (data.length) this.stdout.write(data)
  }

          flush()       {
    if (this.ended) return
    this.ended = true
    if (this.pending.length && !closedFrame.subarray(0, this.pending.length).equals(this.pending)) {
      this.stdout.write(this.pending)
    }
    this.pending = Buffer.alloc(0)
    this.stdout.end()
  }

          async run()                {
    let handle                              
    let error                   
    try {
      handle = this.owner.subprocess.spawn({
        argv: [this.config.helperPath],
        cwd: this.config.cwd,
        graceMs: this.config.graceMs,
        stdio: { stdin: 'pipe', stdout: 'pipe', stderr: { maxBytes: 65_536 } },
        env: x11Env(),
      })
      this.handle = handle
      assert(handle.stdin && handle.stdout, 'The Linux helper requested piped stdio')
      if (this.closing) {
        handle.stdin.write(closedFrame)
        handle.stdin.end()
      }
      handle.stdout.on('data', (chunk        ) => this.receive(chunk))
      handle.stdout.on('error', (cause       ) => {
        error ??= new NativeError('NATIVE_IO', `Linux helper output failed: ${cause.message}`, { cause })
        this.stdout.destroy(error)
      })
      handle.stdout.on('end', () => this.flush())
      const outcome = await handle.done
      if (outcome.exitCode !== 0 && !error) {
        const diagnostic = handle.collected.stderr?.readFrom(0).text.trim() || 'no diagnostic output'
        error = new NativeError('NATIVE_EXITED',
          `Linux helper exited (${String(outcome.exitCode)}, ${String(outcome.signal)}): ${diagnostic}`)
      }
    } catch (cause) {
      error ??= failure(cause)
    } finally {
      clearTimeout(this.closeTimer)
      try { handle?.stdin?.end() } catch { /* process already closed */ }
      if (!this.closing) {
        try { handle?.terminate() } catch { /* process already exited */ }
      }
      this.flush()
      if (error) {
        this.stdout.destroy(error)
        this.closed.reject(error)
      } else {
        this.closed.resolve()
      }
    }
    if (error) throw error
  }
}

/** Install the shared authorized operation pipeline over the local X11 helper. */
export async function apply(ctx         , config        )                {
  if (!isAbsolute(config.helperPath)) throw new Error('Linux CUA helperPath must be absolute')
  installCua(ctx, config, {
    helperPath: config.helperPath,
    createChannel: (owner, native) => new LinuxHelperChannel(owner, native),
    getGuidance: (_kind, systemInput) => linuxGuidance(systemInput),
    capabilities: CAPABILITIES,
    heldInputState: true,
    permissionParameters: (_method, permission) => ({ permission }),
  })
}


//# sourceURL=/data/workspace/dsh-computer-use-linux-x11/src/index.ts