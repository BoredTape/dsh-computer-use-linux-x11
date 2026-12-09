/** Platform guidance for the Linux X11/AT-SPI native CUA provider. */
import { COMMON_GUIDANCE, PLATFORM_INPUT_NOTES } from '@deepseek-ai/dsh-cua/guidance'

export const PLATFORM_GUIDANCE = 'Linux: the helper observes applications through AT-SPI where the application exposes an accessibility tree and through window screenshots otherwise. Element ids are snapshot-local strings such as "e1" and must be copied unchanged. Window bounds and element bounds are in screenshot pixels; relative coordinates use thousandths of the target window. DSH uses a separate blue virtual cursor and does not move the real pointer; mouse moves are visual only, while clicks and keys are simulated with XTest and may activate the target window.'

const methodDetails = new Map                ([
  ['listApps', 'Linux lists applications with visible X11 windows plus a desktop pseudo-application. Copy an id from listApps or findApps into getApp; do not construct ids.'],
  ['getApp', 'Application handles are opaque stable ids. After consent, a non-running application is launched from its resolved executable path. The authorization id is a stable digest of the application and executable.'],
  ['findApps', 'Linux searches currently running applications by name or window title; it does not scan the whole filesystem. Ask the user for an absolute executable path when an application is missing.'],
  ['getAccessibilityTree', 'AT-SPI is used when available. Some applications expose no tree; then the tree is a short note and screenshot coordinates are the reliable route. maxElements and maxDepth cap one read. Element ids are valid only until the next state observation.'],
  ['invoke', 'The helper first tries the element AT-SPI default action; when unavailable it clicks the center of the element. A successful dispatch is not proof that the application applied the action; observe again.'],
  ['paste', 'The helper writes text to the GTK clipboard and sends Ctrl+V to the target window. The clipboard contents remain afterwards. A failure is reported without substituting typeText.'],
  ['click', 'Linux uses XTest for clicks after moving the blue virtual cursor visually. The real system pointer does not move. The target window is activated before input; this may change foreground focus. mouseButton accepts left, middle, or right.'],
  ['screenshot', 'Screenshots are window-relative PNG images captured from X11. Coordinates in later operations on that window use the same pixel space.'],
])

const inputNotes = `Linux input notes:
- DSH does not move your real pointer. It draws a separate blue virtual cursor for hover and click targets; click and type events still go to the X server through XTest, so they can interrupt your own input. Prefer invoke for elements that expose an accessibility action.
- Input activates the target window first; this changes focus. Element-level actions may execute without focus.
- Modifier aliases are ctrl, alt, shift, win; control is an alias for ctrl.
- The helper refuses system input when the X11 screen saver reports very recent user activity.`

const catalog = `${PLATFORM_GUIDANCE}

${COMMON_GUIDANCE.replace(/^CuaAppInfo = .*$/m,
  '$& Linux application ids are opaque selectors derived from the application name and pid. Copy the returned id unchanged. Linux records have identity: null.')
  .replace(/^- ([\w.]+)\(.*$/gm, (entry, method        ) => {
    const detail = methodDetails.get(method)
    if (!detail) return entry
    if (method === 'getAccessibilityTree' || method === 'paste') return `${entry.replace(/ — .*$/, '')} — ${detail}`
    return `${entry} ${detail}`
  })}`

export function linuxGuidance(systemInput         )         {
  return catalog.replace(PLATFORM_INPUT_NOTES, systemInput ? `${inputNotes}\n\n` : '')
}

export const GUIDANCE = linuxGuidance(false)


//# sourceURL=/data/workspace/dsh-computer-use-linux-x11/src/guidance.ts