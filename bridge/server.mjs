import { readFileSync, chmodSync, unlinkSync } from 'node:fs'
import { createServer } from 'node:http'
import { createHub } from './hub.mjs'
import { socketPath } from './protocol.mjs'

const hub = createHub({
  token: readFileSync(process.env.SPEAKER_KEY_FILE, 'utf8').trim(),
  target: process.env.SPEAKER_TARGET,
})
// A dedicated systemd runtime directory gives only the Harness group local access.
try { unlinkSync(socketPath) } catch (e) { if (e.code !== 'ENOENT') throw e }
const ipc = createServer({ requestTimeout: 6000 }, async (req, res) => {
  if (req.method !== 'POST' || req.url !== '/' || !(Number(req.headers['content-length']) <= 512))
    return res.writeHead(400).end()
  const ac = new AbortController()
  res.on('close', () => ac.abort())
  try {
    let body = ''
    for await (const chunk of req) body += chunk
    const result = await hub.call(JSON.parse(body), ac.signal)
    res.end(JSON.stringify(result))
  } catch { res.writeHead(400).end() }
})
ipc.listen(socketPath, () => chmodSync(socketPath, 0o660))
hub.http.listen(Number(process.env.SPEAKER_PORT || 3082), '127.0.0.1')
