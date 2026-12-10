// The arbora door for this harness (ARBORA-HARNESS-PLUGINS-R006).
//
// Generated at the point of use by `arbora plugin bundle --harness opencode`
// or `arbora plugin package --harness opencode`; never committed. The renderer
// writes bundle.json beside this module; this file holds no endpoint, host,
// path or credential.
//
// setup() registers the door MCP server, the bundle skills and the
// handoff/resume commands on the opencode plugin interface. A door URL that
// names a setting, such as `${ARBORA_DOOR_URL}/mcp`, is read from this
// process's environment; with the setting unset no door is registered and the
// reason is logged. The session hooks reach the workstream operations through
// the arbora hook runner, which signs in with the `arbora plugin login`
// credential. A failed call adds no context and never blocks the session.
import { Plugin } from "@opencode/plugin"
import { readFileSync } from "node:fs"
import { spawn } from "node:child_process"

type Bundle = {
  harness: string
  door: { name: string; entry: Record<string, unknown> }
  skills: string[]
  commands: { name: string; description: string; template: string }[]
  hooks: Record<string, string>
  runner: string
}

const here = new URL(".", import.meta.url)
const bundle: Bundle = JSON.parse(readFileSync(new URL("bundle.json", here), "utf8"))
const RUNNER_TIMEOUT_MS = 5000
const SETTING = /\$\{([A-Z0-9_]+)\}/g

export function runHook(point: string, input: Record<string, unknown>): Promise<string> {
  return new Promise((resolve) => {
    const [cmd, ...args] = bundle.runner.split(" ")
    let out = ""
    let done = false
    const finish = (value: string) => {
      if (!done) {
        done = true
        resolve(value)
      }
    }
    try {
      const child = spawn(cmd, [...args, point, "--harness", bundle.harness], {
        stdio: ["pipe", "pipe", "ignore"],
      })
      const timer = setTimeout(() => {
        child.kill()
        finish("")
      }, RUNNER_TIMEOUT_MS)
      child.stdout.on("data", (chunk) => (out += chunk))
      child.on("error", () => finish(""))
      child.stdin.on("error", () => finish(""))
      child.on("close", () => {
        clearTimeout(timer)
        finish(out.trim())
      })
      child.stdin.end(JSON.stringify(input))
    } catch {
      finish("")
    }
  })
}

// The door entry with each `${SETTING}` of its URL read from the environment,
// or the names of the settings that are unset.
export function doorEntry(
  entry: Record<string, unknown>,
  env: Record<string, string | undefined>,
): { entry?: Record<string, unknown>; missing: string[] } {
  if (typeof entry.url !== "string") return { entry, missing: [] }
  const missing: string[] = []
  const url = entry.url.replace(SETTING, (_match, name: string) => {
    const value = env[name]
    if (!value) {
      missing.push(name)
      return ""
    }
    return value.replace(/\/+$/, "")
  })
  return missing.length ? { missing } : { entry: { ...entry, url }, missing }
}

async function registerDoor(ctx: any): Promise<void> {
  const door = doorEntry(bundle.door.entry, process.env)
  if (!door.entry) {
    console.error(`arbora: no door registered; set ${door.missing.join(", ")} to the door URL`)
    return
  }
  const entry = door.entry
  await ctx.mcp.transform((editor: any) => {
    editor.set(bundle.door.name, entry)
  })
}

function hookContext(text: string): string {
  try {
    const parsed = JSON.parse(text)
    return String(parsed?.context ?? "")
  } catch {
    return text
  }
}

function skillText(name: string): string {
  return readFileSync(new URL(`skills/${name}/SKILL.md`, here), "utf8")
}

function skillDescription(text: string): string {
  const match = text.match(/^description:\s*["']?(.+?)["']?\s*$/m)
  return match ? match[1] : ""
}

function promptText(prompt: any): string {
  return typeof prompt?.text === "string" ? prompt.text : ""
}

export default Plugin.define({
  id: "arbora",
  async setup(ctx: any) {
    await registerDoor(ctx)
    await ctx.skill.transform((editor: any) => {
      for (const name of bundle.skills) {
        const content = skillText(name)
        editor.add({
          id: name,
          name,
          description: skillDescription(content),
          path: new URL(`skills/${name}/SKILL.md`, here).pathname,
          content,
        })
      }
    })
    await ctx.command.transform((editor: any) => {
      for (const command of bundle.commands) {
        editor.add({
          name: command.name,
          description: command.description,
          execute: async (input: any) => {
            await ctx.session.prompt({
              sessionID: input.sessionID,
              text: command.template.replaceAll("$ARGUMENTS", promptText(input.prompt)),
              delivery: input.delivery,
            })
          },
        })
      }
    })
    const attached = new Set<string>()
    const directory = () => String(ctx.location?.directory ?? process.cwd())
    await ctx.session.hook("context", async (event: any) => {
      const sessionID = String(event?.sessionID ?? "")
      if (!sessionID || attached.has(sessionID)) return
      attached.add(sessionID)
      const text = hookContext(
        await runHook(bundle.hooks["session.context"], { session_id: sessionID, cwd: directory() }),
      )
      if (text) event.system.push({ type: "text", text })
    })
    await ctx.session.hook("compaction", async (event: any) => {
      const sessionID = String(event?.sessionID ?? "")
      if (sessionID) {
        await runHook(bundle.hooks["session.compaction"], { session_id: sessionID, trigger: "auto" })
      }
    })
    // Session end and skill end arrive on the event stream. A tool's name comes
    // with its input start and its arguments with its call; only the skill name
    // and the outcome reach the runner, never the arguments or the output
    // (ARBORA-HARNESS-PLUGINS-R012).
    const names = new Map<string, string>()
    const inputs = new Map<string, Record<string, unknown>>()
    const toolEnded = async (data: any, failed: boolean) => {
      const id = String(data.id)
      const name = names.get(id) ?? ""
      const args = inputs.get(id) ?? {}
      names.delete(id)
      inputs.delete(id)
      const sessionID = String(data.sessionID ?? "")
      const skill = String(args.name ?? args.skill ?? "")
      if (name.toLowerCase() !== "skill" || !sessionID || !skill) return
      await runHook(bundle.hooks["tool.execute.after"], {
        session_id: sessionID,
        tool_name: "Skill",
        tool_input: { skill },
        error: failed,
      })
    }
    const handlers: Record<string, (data: any) => Promise<void> | void> = {
      "session.deleted": async (data) => {
        const sessionID = String(data.sessionID ?? "")
        if (sessionID && attached.delete(sessionID)) {
          await runHook(bundle.hooks["session.deleted"], { session_id: sessionID })
        }
      },
      "session.tool.input.started": (data) => {
        names.set(String(data.id), String(data.name ?? ""))
      },
      "session.tool.called": (data) => {
        inputs.set(String(data.id), data.input ?? {})
      },
      "session.tool.success": (data) => toolEnded(data, false),
      "session.tool.failed": (data) => toolEnded(data, true),
    }
    const stop = new AbortController()
    const listen = async () => {
      for await (const event of ctx.event.subscribe({ types: Object.keys(handlers), signal: stop.signal })) {
        await handlers[event?.type]?.(event?.data ?? {})
      }
    }
    listen().catch(() => undefined)
    return () => stop.abort()
  },
})
