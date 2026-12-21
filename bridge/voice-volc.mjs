// Agent Plan speech only. The device never sees the subscription key.
import { randomUUID } from 'node:crypto'
import { gzipSync, gunzipSync } from 'node:zlib'
import { WebSocket } from 'ws'

const root = 'openspeech.bytedance.com/api/v3/plan'
const request = {
  user: { uid: 'box' },
  audio: { format: 'pcm', codec: 'raw', rate: 16000, bits: 16, channel: 1 },
  request: { model_name: 'bigmodel', enable_itn: true, enable_punc: true,
    show_utterances: true, result_type: 'full', end_window_size: 700 }
}

export function packet(seq, audio) {
  const body = gzipSync(audio ?? Buffer.from(JSON.stringify(request)))
  const header = Buffer.from([0x11, audio ? 0x21 : 0x11, audio ? 1 : 0x11, 0, 0,0,0,0, 0,0,0,0])
  header.writeInt32BE(seq, 4)
  header.writeUInt32BE(body.length, 8)
  return Buffer.concat([header, body])
}

function failure(value) {
  return new Error(/AgentPlanDeductNotEnabled/.test(value) ? 'PLAN_DISABLED' : 'SPEECH_DENIED')
}

export function decode(b) {
  const type = b[1] >> 4, flags = b[1] & 15
  let pos = (b[0] & 15) * 4 + ((flags & 1) ? 4 : 0) + ((flags & 4) ? 4 : 0)
  if (type === 15) pos += 4
  if ((type !== 9 && type !== 15) || b.readUInt32BE(pos) !== b.length - pos - 4)
    throw new Error('ASR_FRAME')
  const payload = b.subarray(pos + 4)
  const raw = (b[2] & 15) === 1 ? gunzipSync(payload, { maxOutputLength: 1048576 }) : payload
  if (type === 15) throw failure(raw.toString())
  const obj = JSON.parse(raw)
  if (obj.code && obj.code !== 20000000) throw failure(JSON.stringify(obj))
  return obj.result
}

// The server repeats final utterances. Only time offsets identify them, never text.
export function transcripts(heard) {
  let through = -1, partial = ''
  return result => {
    for (const u of result?.utterances ?? []) {
      if (!u.text?.trim() || !Number.isFinite(u.end_time) || u.end_time <= through) continue
      if (!u.definite && u.text === partial) continue
      heard(u.text.trim(), !!u.definite, !partial)
      partial = u.definite ? '' : u.text
      if (u.definite) through = u.end_time
    }
  }
}

export function recognition(key, heard, ready, fail) {
  const id = randomUUID()
  const ws = new WebSocket('wss://' + root + '/sauc/bigmodel_async', {
    handshakeTimeout: 8000, maxPayload: 1048576, perMessageDeflate: false,
    headers: { 'X-Api-Key': key, 'X-Api-Resource-Id': 'volc.seedasr.sauc.duration',
      'X-Api-Request-Id': id, 'X-Api-Connect-Id': id, 'X-Api-Sequence': '-1' }
  })
  let seq = 1, closed = false, connected = false, frames = []
  const receive = transcripts(heard)
  const error = e => { if (!closed) fail(e) }
  ws.on('open', () => ws.send(packet(seq++)))
  ws.on('message', bytes => {
    try {
      const result = decode(bytes)
      if (!connected) { connected = true; ready() }
      receive(result)
    } catch (e) { error(e) }
  })
  ws.on('error', error)
  ws.on('close', () => error(new Error('ASR_CLOSED')))
  return {
    feed(pcm) {
      if (!connected || closed || ws.readyState !== WebSocket.OPEN) throw new Error('ASR_OFFLINE')
      frames.push(pcm)
      if (frames.length === 5) {
        if (ws.bufferedAmount > 64000) throw new Error('ASR_SLOW')
        ws.send(packet(seq++, Buffer.concat(frames)))
        frames = []
      }
    },
    close() { closed = true; frames = []; ws.terminate() }
  }
}

export async function* chunks(body) {
  let pending = '', size = 0
  const decoder = new TextDecoder()
  for await (const bytes of body) {
    pending += decoder.decode(bytes, { stream: true })
    if (pending.length > 2 ** 21) throw new Error('TTS_SIZE')
    const lines = pending.split('\n')
    pending = lines.pop()
    for (const line of lines) {
      if (!line.trim()) continue
      const item = JSON.parse(line)
      if (item.code === 20000000 && size) return
      if (item.code) throw failure(line)
      if (item.data) {
        const pcm = Buffer.from(item.data, 'base64')
        size += pcm.length
        if (!pcm.length || pcm.length % 2 || size > 24000 * 2 * 240) throw new Error('TTS_FORMAT')
        yield pcm
      }
    }
  }
  if (!size || !pending.trim() || JSON.parse(pending).code !== 20000000)
    throw failure(pending)
}

// Stable indices persisted in device NVS. Append only.
export const voices = ['female_xiaohe','female_vv','female_wenrouxiaoya','female_tianmeiyueyue',
  'female_shaoergushi','male_yangguangqingnian','male_wennuanahu','female_lingling','female_tuanzi']
  .map(name => 'zh_' + name + '_uranus_bigtts')

export async function* synthesis(key, text, signal, index=8) {
  if (!Number.isInteger(index) || !voices[index]) throw new Error('INVALID_VOICE')
  for (const part of text.match(/[\s\S]{1,240}/gu) ?? []) {
    const response = await fetch('https://' + root + '/tts/unidirectional', {
      method: 'POST', redirect: 'error', signal: AbortSignal.any([signal, AbortSignal.timeout(120000)]),
      headers: { 'Content-Type': 'application/json', 'X-Api-Key': key,
        'X-Api-Resource-Id': 'seed-tts-2.0' },
      body: JSON.stringify({ req_params: { text: part, speaker: voices[index],
        additions: JSON.stringify({ context_texts: ['请像在家里和好朋友聊天一样，声音温暖，带一点笑意，语气活泼自然，有轻重和停顿。'] }),
        audio_params: { format: 'pcm', sample_rate: 24000 } } })
    })
    if (!response.ok) throw new Error('TTS_HTTP')
    yield* chunks(response.body)
  }
}
