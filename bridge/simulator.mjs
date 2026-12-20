import { readFileSync } from 'node:fs'
import { randomBytes } from 'node:crypto'
import { WebSocket } from 'ws'
import { command, tools } from './protocol.mjs'

const endpoint = new URL(process.env.SPEAKER_URL)
if (endpoint.protocol !== 'wss:' &&
    !(endpoint.protocol === 'ws:' && endpoint.hostname === '127.0.0.1')) throw Error('Use WSS')
const secret = readFileSync(process.env.SPEAKER_KEY_FILE, 'utf8').trim()
if (!/^[a-f0-9]{64}$/.test(secret)) throw Error('Invalid simulator key')
const result = { volume: 32, brightness: 65, provider: 'doubao', state: 'Speaking' }

function connect() {
  const session = randomBytes(16).toString('hex')
  const ws = new WebSocket(endpoint, {
    headers: { Authorization: 'Bearer ' + secret }, maxPayload: 1024, handshakeTimeout: 8000,
    // Exercise Nginx, SNI, certificate verification and WSS on the same host.
    ...(process.env.SPEAKER_LOOPBACK === '1' ? {
      family: 4, lookup: (_host, _options, cb) => cb(null, '127.0.0.1', 4),
    } : {}),
  })
  let last
  ws.on('open', () => {
    ws.send(JSON.stringify({ type: 'hello', version: 1, session, tools: Object.keys(tools) }))
    console.log('simulator connected')
  })
  ws.on('message', data => {
    let packet
    try { packet = command.parse(JSON.parse(data)) } catch { return ws.terminate() }
    if (session !== packet.session) return ws.terminate()
    const { id, name, expires, arguments: args } = packet
    const reject = error => ws.send(JSON.stringify({ session, id, ok: false, error }))
    if (last && id === last.id) return ws.send(last.wire)
    if (last && id < last.id) return reject('stale')
    if (expires * 1000 <= Date.now()) return reject('expired')
    if (name === 'set_volume') result.volume = args.value
    if (name === 'set_brightness') result.brightness = args.value
    if (name === 'stop') result.state = 'Idle'
    last = { id, wire: JSON.stringify({ session, id, ok: true, result }) }
    console.log('simulator', id, name, JSON.stringify(result))
    ws.send(last.wire)
  })
  ws.on('error', error => console.error('simulator link:', error.code || 'upgrade failed'))
  ws.on('close', () => setTimeout(connect, 2500))
}
connect()
