import { timingSafeEqual } from 'node:crypto'
import { createServer } from 'node:http'
import { WebSocketServer } from 'ws'
import { hello, invocation, response, matches, route } from './protocol.mjs'

// One enrolled speaker per installation. Never fall back to a simulator on disconnect.
export function createHub({ token, target, timeout = 5000, log = console.log }) {
  if (!['simulator', 'device'].includes(target) || !/^[0-9a-f]{64}$/.test(token))
    throw Error('Invalid enrollment')
  const auth = Buffer.from('Bearer ' + token)
  let active
  const wss = new WebSocketServer({ noServer: true, maxPayload: 1024, perMessageDeflate: false })
  const http = createServer((req, res) => res.writeHead(404).end())
  http.on('upgrade', (req, stream, head) => {
    const supplied = Buffer.from(req.headers.authorization || '')
    const deny = code => stream.end('HTTP/1.1 ' + code + ' Rejected\r\nConnection: close\r\n\r\n')
    if (req.url !== route || req.headers.origin !== undefined ||
        supplied.length !== auth.length || !timingSafeEqual(supplied, auth)) return deny(401)
    if (active) return deny(409)
    wss.handleUpgrade(req, stream, head, attach)
  })

  function failure(error) { return { target, ok: false, error } }
  function attach(ws) {
    const peer = active = { ws, queue: [], seq: 0 }
    let alive = true
    const first = setTimeout(() => ws.terminate(), 5000)
    const interval = setInterval(() => {
      if (!alive) return ws.terminate()
      alive = false
      ws.ping()
    }, 20000)
    ws.on('pong', () => { alive = true })
    ws.on('error', () => ws.terminate())
    ws.on('close', () => {
      clearInterval(interval)
      clearTimeout(first)
      if (peer === active) active = undefined
      for (const item of peer.queue.splice(0)) item.finish(failure('disconnected'))
      log(target, 'offline')
    })
    ws.on('message', (data, binary) => {
      if (binary) return ws.terminate()
      let packet
      try { packet = JSON.parse(data) } catch { return ws.terminate() }
      if (!peer.info) {
        const h = hello.safeParse(packet)
        if (!h.success) return ws.terminate()
        clearTimeout(first)
        peer.info = h.data
        log(target, 'ready')
        return
      }
      const parsed = response.safeParse(packet)
      if (!parsed.success || packet.session !== peer.info.session) return ws.terminate()
      const item = peer.queue[0]
      if (!item || item.call.id !== packet.id || !item.sent) return
      peer.queue.shift()
      if (!packet.ok) item.finish(failure(packet.error))
      else if (!matches(item.call, packet.result)) item.finish(failure('not_applied'))
      else item.finish({ target, ok: true, ...packet.result })
      if (item.call.name === 'stop') {
        for (const pending of peer.queue.splice(0)) pending.finish(failure('cancelled'))
      }
      dispatch(peer)
    })
  }

  // Never replay a possibly executed command after a timeout, reconnect or cancellation.
  function dispatch(peer) {
    const first = peer.queue[0]
    if (!first || first.sent || peer.ws.readyState !== 1) return
    first.sent = true
    peer.ws.send(JSON.stringify(first.call))
  }

  async function call(input, signal) {
    const req = invocation.safeParse(input)
    if (!req.success) return failure('invalid')
    const peer = active
    if (!peer?.info || peer.ws.readyState !== 1) return failure('offline')
    if (!peer.info.tools.includes(input.name)) return failure('unsupported')
    if (peer.queue.length >= 8) return failure('busy')
    if (signal?.aborted) return failure('cancelled')
    return new Promise(resolve => {
      const call = { type: 'call', session: peer.info.session, id: ++peer.seq,
        expires: Math.ceil((Date.now() + timeout) / 1000), ...req.data }
      const item = { call, finish(result) {
        clearTimeout(timer)
        signal?.removeEventListener('abort', abort)
        log(target, call.id, call.name, result.ok ? 'ack' : result.error)
        resolve(result)
      } }
      function cancel(reason) {
        const index = peer.queue.indexOf(item)
        if (index < 0) return
        peer.queue.splice(index, 1)
        item.finish(failure(reason))
        if (item.sent) peer.ws.terminate()
      }
      const abort = () => cancel('cancelled')
      const timer = setTimeout(() => cancel('timeout'), timeout)
      signal?.addEventListener('abort', abort, { once: true })
      peer.queue.push(item)
      dispatch(peer)
    })
  }

  return { http, call, close() {
    active?.ws.terminate()
    wss.close()
    http.close()
  } }
}
