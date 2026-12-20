// DSH web host plugin. No iLink credential or user identifier enters the Web profile.
import { readFile } from 'node:fs/promises'
import { homedir } from 'node:os'
import { join } from 'node:path'

export const name = 'weixin-workspace'
export const inject = ['workspaceRegistry', 'tools']
const dir = join(homedir(), 'weixin-workspace')
const marker = join(homedir(), '.dsh', 'weixin-session')

export function apply(ctx) {
  const masks = new Map()
  ctx.on('agent/created', ({ agent }) => {
    if (agent.session.header.cwd === dir && !masks.has(agent)) {
      masks.set(agent, agent.ctx.tools.restrict({ deny:
        ['get_status','set_volume','set_brightness','stop'].map(n => 'mcp__speaker__' + n) }))
    }
  }, { global: true })
  ctx.on('agent/disposed', ({ agent }) => {
    masks.get(agent)?.()
    masks.delete(agent)
  }, { global: true })
  let attached = '', busy = false
  async function sync() {
    if (busy) return
    busy = true
    try {
      const id = (await readFile(marker, 'utf8')).trim()
      if (!/^session-[a-f0-9-]{36}$/.test(id) || attached === id) return
      const w = await ctx.workspaceRegistry.create(dir, '微信 ClawBot')
      await w.attachSession(id) // registry validates the recorded cwd
      attached = id
    } catch (e) {
      if (e.code !== 'ENOENT') ctx.logger.warn('Weixin workspace attachment pending')
    } finally { busy = false }
  }
  ctx.effect(() => {
    void sync()
    const t = setInterval(sync, 5000)
    return () => {
      clearInterval(t)
      for (const dispose of masks.values()) dispose()
      masks.clear()
    }
  })
}
