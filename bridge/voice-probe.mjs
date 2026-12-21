// Simulated BOX. Synthesizes one public math question and sends only audio.
// Do not print ASR, conversation contents, audio or credentials.
import { WebSocket } from 'ws'
import { readFileSync } from 'node:fs'
import { synthesis } from './voice-volc.mjs'
import { route } from './voice.mjs'
import { setTimeout as sleep } from 'node:timers/promises'

export async function probe(url, token, key, wsOptions = {}) {
  const parts = []
  for await (const pcm of synthesis(key, '七加八等于几？请只说答案。', new AbortController().signal, 5)) parts.push(pcm)
  const raw = Buffer.concat(parts)
  const input = Buffer.alloc(Math.floor(raw.length / 6) * 4)
  for (let j=0; j<input.length/4; j++) {
    const a=raw.readInt16LE(j*6), b=raw.readInt16LE(j*6+2), c=raw.readInt16LE(j*6+4)
    input.writeInt16LE((2*a+b)/3, j*4); input.writeInt16LE((b+2*c)/3, j*4+2)
  }
  const start = performance.now()
  const trace = {}
  const stamp = name => { trace[name] ??= Math.round(performance.now()-start) }
  const ws = new WebSocket(url + route, { ...wsOptions, headers: { Authorization: 'Bearer ' + token } })
  const send = obj => ws.send(JSON.stringify(obj))
  let n = 0, caption = '', done = false
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => fail('TIMEOUT'), 40000)
    function fail(code) {
      if (done) return
      done = true; clearTimeout(timer); ws.terminate()
      reject(new Error(code + ' ' + JSON.stringify(trace)))
    }
    ws.on('error', () => fail('WSS')).on('close', () => fail('CLOSED'))
    ws.on('open', () => send({type:'session.create'}))
    ws.on('message', async data => {
      const {type, delta, transcript, code, progress} = JSON.parse(data)
      if (type === 'error') return fail(code)
      if (type === 'session.created') {
        stamp('ready')
        for (let i=0; !done && ws.readyState === WebSocket.OPEN; i+=640) {
          const chunk = Buffer.alloc(640)
          if (i < input.length) input.copy(chunk, 0, i, i+640)
          else stamp('inputEnd')
          send({type:'input_audio_buffer.append',audio:chunk.toString('base64')})
          await sleep(20)
        }
      } else if (type.endsWith('transcription.started')) stamp('started')
      else if (type.endsWith('transcription.completed')) {
        stamp('final')
        trace.math = /七|7/.test(transcript) && /八|8/.test(transcript)
      } else if (type === 'response.output_text.delta') {
        caption += delta; stamp('text')
      } else if (type === 'response.output_audio.delta') {
        stamp('firstPCM'); n+=Buffer.from(delta,'base64').length
      } else if (type === 'response.output_audio.done' && !progress) {
        done = true; clearTimeout(timer)
        send({type:'session.close'}); ws.close()
        resolve({...trace, pcmBytes:n, correct:/15|十五/.test(caption)})
      }
    })
  })
}

if (import.meta.main) {
  const dir = process.env.CREDENTIALS_DIRECTORY
  const secret = name => readFileSync(dir+'/'+name,'utf8').trim()
  try {
    const r = await probe(process.argv[2],secret('box'),secret('speech'))
    console.log(r)
    if (!r.math || !r.correct || !r.pcmBytes) process.exitCode=1
  } catch (e) { console.error(e.message); process.exitCode=1 }
}
