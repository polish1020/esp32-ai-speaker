// Opt in per binding. Never call sessionController.selectModel here:
// that API also persists the selection as the default for unrelated chats.
export async function applyProfile(ctx, agent, binding) {
  const mode = binding.xiaodouThinking
  if (mode === undefined) return
  if (agent.id !== binding.sessionId || agent.status !== 'idle') throw new Error('binding mismatch or busy')
  if (!['off', 'default'].includes(mode)) throw new Error('unknown thinking mode')
  const model = 'deepseek-v4.1-flash'
  const current = agent.model.current()
  if (current?.model !== model || !['ark-plan', 'ark-xiaodou'].includes(current.provider)) return
  const target = mode === 'off'
    ? {provider: 'ark-xiaodou', model, reasoningEffort: 'off'}
    : {provider: 'ark-plan', model}
  if (current.provider === target.provider && current.reasoningEffort === target.reasoningEffort) return
  await ctx.llm.resolveCallConfig(target)
  if (agent.status !== 'idle') throw new Error('busy')
  agent.model.select(target)
  await ctx.sessions.flush(agent.session)
}
