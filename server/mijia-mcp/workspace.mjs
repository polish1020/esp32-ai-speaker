import * as mcp from '/opt/dsh-speaker/stable/node_modules/@deepseek-ai/dsh-mcp-client/lib/index.js'
import {resolve} from 'node:path'
export const name = 'xiaodou-mijia'
export const inject = ['agents', 'tools']
export async function apply(ctx) {
  const root = resolve(process.env.DSH_BRIDGE_WORKSPACE || process.env.HOME + '/xiaodou')
  const active = new Map()
  let stopped = false
  const attach = async agent => {
    if (stopped || agent.session.header.cwd !== root || active.has(agent)) return
    active.set(agent, null)
    try {
      const fiber = await agent.ctx.plugin(mcp, {
        serverName: 'mijia', transport:'stdio', command:'/opt/dsh-speaker/node/bin/node',
        args:['/opt/mijia-mcp/stdio.mjs'], startupTimeoutMs:20000, toolCallTimeoutMs:30000,
        failOnStartupError:false
      })
      if (stopped || !active.has(agent)) await fiber.dispose()
      else active.set(agent,fiber)
    } catch(e) {
      active.delete(agent)
      ctx.logger.warn('mijia setup failed: '+String(e).slice(0,180))
    }
  }
  ctx.on('agent/created', ({agent})=>attach(agent))
  ctx.on('agent/disposed', ({agent})=>{active.delete(agent)})
  ctx.on('dispose', async ()=>{
    stopped=true
    for(const fiber of active.values()) if (fiber) await fiber.dispose()
    active.clear()
  })
  for (const agent of ctx.agents.list()) await attach(agent)
}
