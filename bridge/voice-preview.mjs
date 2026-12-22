// Authenticated preview. No microphone, Harness calls or device connections.
import { catalog } from './lab/catalog.js'
import { SpeechLink } from './voice-stream.mjs'

export const previewPath = '/speaker/lab/preview'
export function previewHandler({authorizeLab, key, makeLink = () => new SpeechLink(key)}) {
  let busy = false, next = 0
  return async (req,res) => {
    const reply = status => res.writeHead(status,{'Cache-Control':'no-store'}).end()
    if (req.url !== previewPath || !authorizeLab) return reply(404)
    if (req.method !== 'POST') return reply(405)
    if (!/^application\/json(?:;|$)/i.test(req.headers['content-type'] || '')) return reply(415)
    if (!await authorizeLab(req)) return reply(401)
    const body=[]
    let size=0, data
    for await (const part of req) {
      if ((size+=part.length)>2048) return reply(413)
      body.push(part)
    }
    try { data=JSON.parse(Buffer.concat(body)) } catch { return reply(400) }
    const {voice,text}=data ?? {}
    if (!Number.isInteger(voice) || !catalog[voice] || typeof text!=='string' ||
        !text.trim() || text.length>120) return reply(400)
    if (busy || Date.now()<next) return reply(429)
    busy=true
    next=Date.now()+800
    const ctrl=new AbortController()
    const abort=()=>ctrl.abort()
    const timer=setTimeout(abort,20000)
    res.once('close',abort)
    let link
    try {
      link=makeLink()
      const pcm=[]
      size=0
      for await (const part of link.speak(text.trim(),ctrl.signal,voice)) {
        if ((size+=part.length)>48000*60) return reply(413)
        pcm.push(part)
      }
      if (!size || size%2) return reply(502)
      res.writeHead(200,{'Cache-Control':'no-store','Content-Type':'application/octet-stream',
        'Content-Length':size,'X-Sample-Rate':'24000'}).end(Buffer.concat(pcm))
    } catch {
      if (!res.destroyed) reply(ctrl.signal.aborted?504:502)
    } finally {
      clearTimeout(timer)
      res.off('close',abort)
      link?.close()
      busy=false
    }
  }
}
