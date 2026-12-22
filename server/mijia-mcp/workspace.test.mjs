import assert from 'node:assert/strict'
import { registerHooks } from 'node:module'
import test from 'node:test'

// The production DSH module is only installed on the server.
const hooks = registerHooks({
  resolve(specifier, context, next) {
    if (specifier.endsWith('/@deepseek-ai/dsh-mcp-client/lib/index.js')) {
      return { shortCircuit: true, url: 'data:text/javascript,export const name="stub"' }
    }
    return next(specifier, context)
  },
})
const { apply } = await import('./workspace.mjs')
hooks.deregister()

test('only the exact workspace attaches once per agent and unloads cleanly', async t => {
  const old = process.env.DSH_BRIDGE_WORKSPACE
  const root = '/work/test-speaker'
  process.env.DSH_BRIDGE_WORKSPACE = root
  t.after(() => {
    if (old === undefined) delete process.env.DSH_BRIDGE_WORKSPACE
    else process.env.DSH_BRIDGE_WORKSPACE = old
  })
  const handlers = new Map()
  const calls = []
  let disposed = 0
  const agent = cwd => ({
    session: { header: { cwd } },
    ctx: { async plugin(module, config) {
      calls.push([cwd, module.name, config.serverName, config.transport])
      return { dispose() { disposed++ } }
    } },
  })
  const first = agent(root)
  await apply({
    on: (event, handler) => handlers.set(event, handler),
    agents: { list: () => [first, agent(root + '/child'), agent('/work/other')] },
  })
  const create = handlers.get('agent/created')
  await create({ agent: first })
  await create({ agent: agent(root + '-copy') })
  await create({ agent: agent(root) })
  const expected = [root, 'stub', 'mijia', 'stdio']
  assert.deepEqual(calls, [expected, expected])
  await handlers.get('dispose')()
  assert.equal(disposed, 2)
  await create({ agent: agent(root) })
  assert.equal(calls.length, 2)
})
