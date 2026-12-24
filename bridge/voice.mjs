// One authenticated BOX, one active speech session. Only finalized ASR can call Harness.
import { timingSafeEqual, randomUUID } from 'node:crypto'
import { createServer } from 'node:http'
import { createConnection } from 'node:net'
import { setTimeout as sleep } from 'node:timers/promises'
import { WebSocketServer, WebSocket } from 'ws'
import { recognition, voices } from './voice-volc.mjs'

import { previewHandler } from './voice-preview.mjs'
import { labRoute, labControls } from './voice-lab.mjs'
import { SpeechLink } from './voice-stream.mjs'

export const route = '/speaker/voice/v1'
const ASR = 'conversation.item.input_audio_transcription.'
const local = /^(切换到(豆包|我的助手|小豆|本地小豆|云端小豆)|音量调高|音量调低|屏幕调亮|屏幕调暗)[。！？?!]?$/
const farewell = /^(?:小豆[，,、\s]*)?再见[。！？?!]?$/
const clean = text => text.replace(/[#*_~`]/g, '').replace(/\s+/g, ' ').trim()

// Same request and continuation envelopes as the existing LX06 Unix bridge.
export function harness(path, question, handle, fail) {
  let buffer = '', finished = false
  const socket = createConnection(path)
  const close = () => { finished = true; socket.destroy() }
  const error = () => { if (!finished) { close(); fail(new Error('HARNESS')) } }
  function send(value) { socket.write(JSON.stringify(value) + '\n') }
  socket.setEncoding('utf8')
  socket.setTimeout(310000, error)
  socket.on('error', error).on('close', error)
  socket.on('connect', () => send({ question, voice: true, stream: true }))
  socket.on('data', chunk => {
    buffer += chunk
    if (buffer.length > 262144) return error()
    while (!finished && buffer.includes('\n')) {
      const pos = buffer.indexOf('\n')
      try {
        const obj = JSON.parse(buffer.slice(0, pos))
        buffer = buffer.slice(pos + 1)
        if (obj.error || !(obj.progress || obj.ask || obj.answer || obj.delta || obj.reset)) return error()
        handle(obj)
        if (obj.answer) close()
      } catch { return error() }
    }
  })
  return { close, reply: (id, speech) => send({ id, speech }) }
}

export function conversation({ send, ask, speak, fail, lookaheadMs = 0 }) {
  let turn, prompt, audio, stopped = false, stream
  function cancelStream() {
    if (stream) { stream.cancelled = true; stream = undefined }
    audio?.abort()
    audio = undefined
  }
  function interrupt() {
    cancelStream()
    if (!prompt) { turn?.close(); turn = undefined }
  }
  // Only a completed model answer can end a session. The client still owns
  // queued audio and can cancel that response while it is playing.
  function done(id, progress, endSession) {
    send('response.output_audio.done', { response_id:id, progress, end_session:endSession })
  }
  // One producer (the shared TTS transport) and one paced writer. Keep the
  // extra lead on the server. A single abort signal cancels both on barge-in.
  function playback() {
    const ctrl = audio = new AbortController()
    let end = 0, bytes = 0, tail = Promise.resolve()
    const queue = []
    function schedule(write, size = 0) {
      bytes += size
      const job = tail = tail.then(async () => {
        if (!ctrl.signal.aborted) await write()
      }).catch(e => {
        if (!ctrl.signal.aborted) { ctrl.abort(); fail(e) }
      }).finally(() => { bytes -= size; queue.shift() })
      queue.push(job)
    }
    return {
      signal:ctrl.signal,
      caption(id, words) {
        schedule(() => send('response.output_text.delta', { response_id:id, delta:words }))
      },
      async push(id, pcm) {
        for (let p=0; p<pcm.length; p+=3840) {
          const part = pcm.subarray(p,p+3840)
          while (queue.length && (queue.length >= 64 || bytes + part.length > lookaheadMs * 48)) {
            await queue[0]
          }
          if (ctrl.signal.aborted) return
          schedule(async () => {
            const wait = end - performance.now() - 160
            if (wait > 0) await sleep(wait, undefined, {signal:ctrl.signal})
            if (ctrl.signal.aborted) return
            send('response.output_audio.delta', { response_id:id, delta:part.toString('base64') })
            end = Math.max(end, performance.now()) + part.length / 48
          }, part.length)
        }
      },
      drain:() => tail,
      get played() { return end > 0 }
    }
  }
  async function say(text, progress, batch, endSession = false) {
    if (stopped) return
    if (!batch) cancelStream()
    const output = batch?.output ?? playback()
    const id = batch?.id ?? randomUUID()
    try {
      const words = clean(text)
      if (!words || words.length > 12000) throw new Error('ANSWER_SIZE')
      output.caption(id, words)
      let count = 0
      for await (const pcm of speak(words, output.signal)) {
        await output.push(id, pcm)
        if (output.signal.aborted) return
        count += pcm.length
      }
      if (!count) throw new Error('EMPTY_TTS')
      if (!batch || !lookaheadMs) await output.drain()
      if (!batch && !output.signal.aborted) done(id, progress, endSession)
    } catch (e) { if (!output.signal.aborted) fail(e) }
  }
  // A final answer contains the whole text. Never replay the part already queued.
  function enqueue(fragment, final, endSession = false) {
    if (!stream) {
      cancelStream()
      stream = { id: randomUUID(), prefix: '', chain: Promise.resolve(), output: playback() }
    }
    const batch = stream
    if (final && !fragment.startsWith(batch.prefix)) {
      cancelStream()
      return void say(fragment, false, undefined, endSession)
    }
    const suffix = final ? fragment.slice(batch.prefix.length) : fragment
    batch.prefix += suffix
    if (batch.prefix.length > 12000) return fail(new Error('ANSWER_SIZE'))
    batch.chain = batch.chain.then(async () => {
      if (batch.cancelled || stopped) return
      for (const part of clean(suffix).match(/[\s\S]{1,240}/gu) ?? []) {
        if (batch.cancelled || stopped) return
        if (part.trim()) await say(part, false, batch)
      }
      if (final && !batch.cancelled && !stopped) {
        await batch.output.drain()
        if (batch.cancelled || stopped || batch.output.signal.aborted) return
        if (!batch.output.played) return fail(new Error('EMPTY_TTS'))
        done(batch.id, false, endSession)
        if (stream === batch) stream = undefined
      }
    }).catch(fail)
  }
  return {
    interrupt,
    heard(text, final, first) {
      if (stopped) return
      if (first) { interrupt(); send(ASR + 'started') }
      if (!final) return send(ASR + 'delta', { delta: text, replace: true })
      send(ASR + 'completed', { transcript: text })
      if (local.test(text)) {
        prompt = undefined
        interrupt()
        return
      }
      if (text.length > 4000) return fail(new Error('QUESTION_SIZE'))
      let goodbye = farewell.test(text.trim())
      // Never use a farewell as the answer to a pending tool confirmation.
      if (goodbye && prompt) { prompt = undefined; interrupt() }
      send('agent.working')
      if (prompt) {
        const id = prompt
        prompt = undefined
        turn.reply(id, text)
        return
      }
      const active = turn = ask(text, msg => {
        if (stopped || turn !== active) return
        if (msg.reset) return cancelStream()
        if (msg.delta) return enqueue(msg.delta, false)
        if (msg.progress && stream) return
        if (msg.ask) {
          if (!msg.id) return fail(new Error('ASK_ID'))
          goodbye = false
          prompt = msg.id
        }
        if (msg.answer) {
          prompt = undefined; turn = undefined
          if (stream || msg.answer.length > 240) return enqueue(msg.answer, true, goodbye)
        }
        void say(msg.answer || msg.ask || msg.progress, !!msg.progress, undefined, goodbye && !!msg.answer)
      }, fail)
    },
    close() { stopped = true; prompt = undefined; interrupt() }
  }
}

// Compare the BOX transcript with the audio actually sent, on the ASR sample
// clock. A delayed final may arrive after playback has already finished.
function speechWords(text) {
  // Streaming ASR can emit 十七 before number normalization produces 17.
  // Preserve leading zeroes and longer digit sequences such as identifiers.
  return text.toLowerCase()
    .replace(/这儿(?=呢)/g, '这')
    .replace(/(?<![0-9.])([1-9])([0-9])(?![0-9])/g, (_, tens, units) =>
      (tens === '1' ? '' : tens) + '十' + (units === '0' ? '' : units))
    .replace(/[0-9]/g, n => '零一二三四五六七八九'[n])
    .replace(/[^\p{L}\p{N}]/gu, '')
}

function playbackMatch(spoken, words, provisional = false) {
  if (spoken.includes(words)) return true
  if (words.length < 4 || words.length > spoken.length) return false
  // Finals need an identical ending. A partial can still be revising
  // its last syllable, but allow only one changed character in that case.
  const suffix = words.slice(-2)
  const limit = provisional ? 1 : Math.floor(words.length / 4)
  for (let i = 0; i <= spoken.length - words.length; i++) {
    if (!provisional && !spoken.startsWith(suffix, i + words.length - 2)) continue
    let errors = 0
    for (let j = 0; j < words.length; j++) {
      if (spoken[i+j] === words[j]) continue
      // Do not discard a changed instruction such as 再讲 → 别讲.
      if (/[不别没勿]/u.test(spoken[i+j]) || /[不别没勿]/u.test(words[j])) {
        errors = words.length
        break
      }
      if (++errors > limit) break
    }
    if (errors <= limit) return true
  }
  return false
}

export function boxEcho(accept) {
  let incoming = 0, start = Infinity, end = 0, filtered = 0
  let referenceUntil = 0, deferred = 0
  let spoken = '', pending = '', response, forwarding = false, held = ''
  return {
    get filtered() { return filtered },
    get deferred() { return deferred },
    input(pcm, reference) {
      incoming += 20
      if (reference === undefined) return // older BOX firmware
      if (typeof reference !== 'boolean') throw new Error('REFERENCE')
      // The BOX tags capture frames before queueing. A cold connection can
      // separate actual speaker output from our send clock by seconds.
      if (reference) {
        referenceUntil = incoming + 260
        if (spoken) end = Math.max(end, incoming)
      }
      // The AFE trails the raw reference. Limit loud playback without muting
      // quiet speech in the mix. Raise far-field speech outside the tail.
      let peak = 1
      for (let i = 0; i < pcm.length; i += 2)
        peak = Math.max(peak, Math.abs(pcm.readInt16LE(i)))
      const gain = incoming <= referenceUntil ? Math.min(1, 1024 / peak) : Math.min(16, 32768 / peak)
      if (gain === 1) return
      for (let i = 0; i < pcm.length; i += 2)
        pcm.writeInt16LE(Math.min(32767, Math.round(pcm.readInt16LE(i) * gain)), i)
    },
    sent(type, data) {
      if (type === 'response.output_text.delta') pending = data.delta
      if (type !== 'response.output_audio.delta') return
      if (response !== data.response_id) {
        response = data.response_id
        held = ''
        start = end = incoming
        spoken = ''
      }
      if (pending) {
        spoken = (spoken + speechWords(pending)).slice(-256)
        pending = ''
      }
      // Downstream is mono 24 kHz s16, paced by conversation.say.
      const b64 = data.delta
      const bytes = b64.length * 3 / 4 - (b64.endsWith('==') ? 2 : b64.endsWith('=') ? 1 : 0)
      end = Math.max(end, incoming) + bytes / 48
    },
    heard(text, final, first, endMs, startMs) {
      if (first) {
        forwarding = false
        held = ''
      }
      // A delayed ASR final can include trailing silence. Beyond the echo
      // window keep exact playback and an unchanged held hypothesis only.
      // A new one-character substitution can reverse a user's instruction.
      const late = endMs > end + 450
      if (!forwarding && spoken && endMs >= start) {
        const words = speechWords(text)
        // The BOX can hear its own 我在呢 as 在吗 or a final-only 在呢.
        // Only extend the window for these complete, overlapping fragments.
        const overlaps = Number.isFinite(startMs) && startMs >= start && startMs < end &&
          startMs < endMs && endMs <= end + 1000
        const greeting = overlaps && spoken === '我在呢' && /^我?在[吗呢]$/.test(words)
        // A short reply can come back as a final only, after trailing silence.
        // Do not extend fuzzy matching or suppress a later independent repeat.
        const repeated = overlaps && final && words === spoken && words.length <= 3
        const match = late ? held && (words === held || spoken.includes(words))
                           : playbackMatch(spoken, words)
        if (words && (greeting || repeated || match)) {
          held = final ? '' : words
          if (final) filtered++
          return
        }
        // Don't commit an unstable ending to "held": a changed final must
        // still be evaluated with the strict ending rule above.
        if (!final && incoming <= referenceUntil && referenceUntil > 0 &&
            !/停|别|不|等|打住|再见/u.test(words) &&
            ((first && words.length <= 2) || (!late && playbackMatch(spoken, words, true)))) {
          deferred++
          return
        }
      }
      held = ''
      // The first accepted update must still start the turn after a held prefix.
      accept(text, final, !forwarding)
      forwarding = !final
    }
  }
}

export function gateway({ token, key, path = '/run/box-voice.sock', asr = recognition,
                          tts, dsh = harness, authorizeLab }) {
  if (!/^[0-9a-f]{64}$/.test(token) || !key) throw new Error('Voice configuration missing')
  const auth = Buffer.from('Bearer ' + token)
  const wss = new WebSocketServer({ noServer: true, maxPayload: 2048, perMessageDeflate: false })
  const preview = previewHandler({authorizeLab,key})
  const http = createServer((req, res) => {
    preview(req,res).catch(() => { if (!res.headersSent) res.writeHead(500); res.end() })
  })
  let active, parked
  http.on('upgrade', async (req, socket, head) => {
    socket.on('error', () => socket.destroy())
    const got = Buffer.from(req.headers.authorization ?? '')
    const reject = code => socket.end('HTTP/1.1 ' + code + ' Rejected\r\nConnection: close\r\n\r\n')
    const lab = req.url === labRoute && !!authorizeLab
    if (lab) {
      try { if (!await authorizeLab(req)) return reject(401) }
      catch { return reject(401) }
      if (socket.destroyed) return
    } else if (req.url !== route || req.headers.origin !== undefined || got.length !== auth.length ||
        !timingSafeEqual(got, auth)) return reject(401)
    if (active) return reject(409)
    wss.handleUpgrade(req, socket, head, ws => attach(ws, lab))
  })
  function attach(ws, lab) {
    active = ws
    const link = tts ? null : new SpeechLink(key)
    let greeting
    let voice = 8, source, ended = false, ready = false, last = Date.now(), credits = 100
    let setup, life, standby = false, checked = false
    let frames = 0, maxInputGap = 0, maxPending = 0, finals = 0, reason = 'socket'
    function arm() {
      setup = setTimeout(() => fail(new Error('SETUP')), 11000)
      life = setTimeout(() => fail(new Error('LIMIT')), 30 * 60 * 1000)
    }
    arm()
    const watchdog = setInterval(() => {
      if (Date.now() - last > (standby ? 25000 : 15000)) {
        reason = 'idle'
        ws.terminate()
      }
    }, 5000)
    function send(type, data) {
      if (ended || ws.readyState !== WebSocket.OPEN) return
      maxPending = Math.max(maxPending, ws.bufferedAmount)
      if (ws.bufferedAmount > 128000) {
        reason = 'backpressure'
        return ws.terminate()
      }
      ws.send(JSON.stringify({ type, ...data }))
      echo?.sent(type, data)
    }
    function close() {
      if (ended) return
      ended = true
      clearTimeout(greeting); clearTimeout(setup); clearTimeout(life); clearInterval(watchdog)
      if (active === ws) active = undefined
      if (parked === ws) parked = undefined
      if (echo?.filtered) console.log('BOX echo candidates filtered:', echo.filtered)
      if (echo?.deferred) console.log('BOX provisional starts deferred:', echo.deferred)
      // Log fixed categories and counters only, never transcripts or peer close reasons.
      if (!lab && source)
        console.log('BOX stream', reason, JSON.stringify({frames, maxInputGap, maxPending, finals}))
      source?.close(); chat.close(); link?.close()
    }
    function fail(error) {
      if (ended) return
      const code = ['PLAN_DISABLED','HARNESS','SPEECH_DENIED','ASR_CLOSED','LIMIT']
        .includes(error.message) ? error.message : 'VOICE_ERROR'
      reason = code
      send('error', { code })
      close()
      ws.close(1011, code)
    }
    const chat = conversation({
      send, fail, lookaheadMs: lab ? 0 : 640, ask: (q, handler, error) => {
        // Re-establish a provider-idled connection while Harness is thinking.
        link?.warm().catch(()=>{})
        return dsh(path, q, handler, error)
      },
      speak: (text, signal) => tts ? tts(key, text, signal, voice) : link.speak(text, signal, voice)
    })
    const controls = lab && labControls(chat, send)
    const echo = lab ? null : boxEcho(chat.heard)
    ws.on('close', close).on('error', close)
    ws.on('message', (bytes, binary) => {
      if (ended) return
      try {
        if (binary) throw new Error('FRAME')
        const m = JSON.parse(bytes)
        if (m.type === 'session.close') { reason = 'client'; close(); return ws.close() }
        // Only the paired physical BOX may park. Never acquire provider
        // resources or reserve the live conversation while waiting for wake.
        if (!lab && !source && !standby && m.type === 'standby.open') {
          if (parked) parked.terminate()
          parked = ws
          active = undefined
          standby = true
          clearTimeout(setup); clearTimeout(life)
          last = Date.now()
          return send('standby.ready')
        }
        if (standby && m.type === 'standby.check') {
          if (parked !== ws || ![m.connect_ms, m.rtt_ms].every(n => Number.isInteger(n) && n >= 0 && n <= 30000))
            throw new Error('CHECK')
          if (!checked) console.log('BOX standby connect_ms=%d rtt_ms=%d', m.connect_ms, m.rtt_ms)
          checked = true
          last = Date.now()
          return send('standby.ready')
        }
        if (!source && m.type === 'session.create') {
          if (standby) {
            if (parked !== ws || active) throw new Error('BUSY')
            parked = undefined
            active = ws
            standby = false
            last = Date.now()
            arm()
          }
          voice = m.voice ?? 8
          if (!Number.isInteger(voice) || !voices[voice] || (!lab && voice>8)) throw new Error('VOICE_ID')
          link?.warm().catch(()=>{})
          const heard = controls ? controls.heard : (...args) => {
            clearTimeout(greeting)
            if (args[1]) finals++
            echo.heard(...args)
          }
          source = asr(key, heard, () => {
            if (!lab && m.wake === true && !ended)
              greeting = setTimeout(() => chat.heard('小豆', true, true), 1200)
            clearTimeout(setup); ready = true; last = Date.now(); send('session.created')
          }, fail)
          return
        }
        if (controls && ready && m.type === 'lab.wake') return controls.wake()
        if (controls && ready && m.type === 'lab.stop') return controls.stop()
        if (!ready || m.type !== 'input_audio_buffer.append' ||
            typeof m.audio !== 'string' || m.audio.length !== 856) throw new Error('FRAME')
        const pcm = Buffer.from(m.audio, 'base64')
        const now = Date.now()
        credits = Math.min(100, credits + (now - last) / 18) - 1
        if (pcm.length !== 640 || credits < 0) throw new Error('RATE')
        if (frames) maxInputGap = Math.max(maxInputGap, now - last)
        last = now
        frames++
        echo?.input(pcm, m.reference)
        source.feed(pcm)
      } catch (e) { fail(e) }
    })
  }
  return http
}
