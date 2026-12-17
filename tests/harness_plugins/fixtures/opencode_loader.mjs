// Loader fixture for the generated opencode plugin (ARBORA-HARNESS-PLUGINS-R006.4).
// Usage: node --experimental-strip-types opencode_loader.mjs <plugin dir> <record.json>
// Stubs the harness plugin module with the shape of the opencode plugin interface
// (transforms that resolve a registration, session hooks that resolve a
// registration, an event stream to iterate), runs setup() with a recording
// context, then fires the session context, compaction, end and skill events once
// each and runs one command.
import { register } from "node:module"
import { writeFileSync } from "node:fs"
import { pathToFileURL } from "node:url"

const stub = "data:text/javascript,export const Plugin = { define: (d) => d }"
register(
  "data:text/javascript," +
    encodeURIComponent(
      `export async function resolve(s, c, n) { return s === "@opencode/plugin" ? { url: ${JSON.stringify(stub)}, shortCircuit: true } : n(s, c) }`,
    ),
)

const [dir, out] = process.argv.slice(2)
const record = { mcp: {}, skills: [], commands: [], hooks: [], events: [], system: [], prompts: [] }
const registration = async () => ({ dispose: async () => undefined })
const transform = (editor) => async (fn) => {
  fn(editor)
  return registration()
}
const hooks = {}
const commands = {}
// One event stream: the fixture pushes events after setup and closes it at the end.
const queue = []
let wake = () => undefined
let closed = false
let idle = []
async function* events() {
  while (true) {
    while (queue.length) yield queue.shift()
    // Every event so far is handled: the plugin asks for the next one.
    idle.splice(0).forEach((resolve) => resolve())
    if (closed) return
    await new Promise((resolve) => (wake = resolve))
  }
}
const stream = { [Symbol.asyncIterator]: events }
const emit = (event) => {
  queue.push(event)
  wake()
}
const drained = () => new Promise((resolve) => idle.push(resolve))
const ctx = {
  location: { directory: "/workspace/project" },
  mcp: { transform: transform({ set: (name, value) => (record.mcp[name] = value) }) },
  skill: { transform: transform({ add: (value) => record.skills.push(value) }) },
  command: {
    transform: transform({
      add: (value) => {
        record.commands.push(value.name)
        commands[value.name] = value
      },
    }),
  },
  session: {
    hook: async (name, fn) => {
      record.hooks.push(name)
      hooks[name] = fn
      return registration()
    },
    prompt: async (input) => {
      record.prompts.push(input)
    },
  },
  event: {
    subscribe: (options) => {
      record.events.push(...options.types)
      return stream
    },
  },
}
const plugin = (await import(pathToFileURL(`${dir}/server.ts`).href)).default
const cleanup = await plugin.setup(ctx)
const event = { sessionID: "oc-1", system: [] }
await hooks.context(event)
await hooks.context(event)
await hooks.compaction({ sessionID: "oc-1" })
emit({ type: "session.deleted", data: { sessionID: "oc-1" } })
emit({ type: "session.tool.input.started", data: { sessionID: "oc-1", id: "t1", name: "read" } })
emit({ type: "session.tool.called", data: { sessionID: "oc-1", id: "t1", input: { path: "x" } } })
emit({ type: "session.tool.success", data: { sessionID: "oc-1", id: "t1" } })
emit({ type: "session.tool.input.started", data: { sessionID: "oc-1", id: "t2", name: "skill" } })
emit({ type: "session.tool.called", data: { sessionID: "oc-1", id: "t2", input: { name: "using-arbora", prompt: "private" } } })
emit({ type: "session.tool.success", data: { sessionID: "oc-1", id: "t2" } })
await drained()
if (commands.resume) {
  await commands.resume.execute({ sessionID: "oc-1", prompt: { text: "now" }, delivery: "queue" })
}
closed = true
wake()
if (typeof cleanup === "function") await cleanup()
record.system = event.system
record.skills = record.skills.map((s) => ({ id: s.id, description: s.description, hasContent: s.content.length > 0 }))
writeFileSync(out, JSON.stringify(record))
