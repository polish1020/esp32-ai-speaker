import { z } from 'zod'

export const tools = {
  get_status: {
    description: '读取音箱实时状态和当前服务。simulator 代表模拟设备，不能声称真机已执行。',
    args: z.strictObject({}),
  },
  set_volume: {
    description: '将音箱音量设为指定的绝对百分比。仅在用户要求时执行，0 表示静音。',
    args: z.strictObject({ value: z.int().min(0).max(100) }),
  },
  set_brightness: {
    description: '将音箱屏幕亮度设为指定的绝对百分比，最低 5。仅在用户要求时执行。',
    args: z.strictObject({ value: z.int().min(5).max(100) }),
  },
  stop: {
    description: '停止音箱正在进行的语音对话和回复，恢复待机。不会关闭云端助手。',
    args: z.strictObject({}),
  },
}

export const socketPath = process.env.SPEAKER_SOCKET || '/run/speaker-bridge/tools.sock'
export const route = '/speaker/v1'
const session = z.string().regex(/^[0-9a-f]{32}$/)
export const hello = z.strictObject({
  type: z.literal('hello'), version: z.literal(1), session,
  tools: z.array(z.enum(Object.keys(tools))).min(1).max(4),
})
export const invocation = z.strictObject({
  name: z.enum(Object.keys(tools)), arguments: z.record(z.string(), z.unknown()),
}).refine(x => tools[x.name].args.safeParse(x.arguments).success)

const ref = { session, id: z.int().positive().max(2147483647) }
export const command = z.strictObject({
  ...ref, type: z.literal('call'), expires: z.int().positive(),
  name: z.enum(Object.keys(tools)), arguments: z.record(z.string(), z.unknown()),
}).refine(x => tools[x.name].args.safeParse(x.arguments).success)
export const status = z.strictObject({
  volume: z.int().min(0).max(100), brightness: z.int().min(5).max(100),
  state: z.enum(['Idle', 'Listening', 'Speaking']), provider: z.enum(['doubao', 'agent', 'local']),
})
export const response = z.discriminatedUnion('ok', [
  z.strictObject({ ...ref, ok: z.literal(true), result: status }),
  z.strictObject({ ...ref, ok: z.literal(false), error: z.enum([
    'expired', 'stale', 'invalid', 'hardware', 'storage', 'cancelled',
  ]) }),
])

export function matches(call, result) {
  switch (call.name) {
    case 'set_volume': return result.volume === call.arguments.value
    case 'set_brightness': return result.brightness === call.arguments.value
    case 'stop': return result.state === 'Idle'
    case 'get_status': return true
    default: return false
  }
}
