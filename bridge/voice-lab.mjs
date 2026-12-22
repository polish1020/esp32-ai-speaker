// Same-origin browser entry. Only the owner's DSH login can open a voice connection.
// Never forward query parameters, bearer credentials or arbitrary hosts to DSH.
import { request } from 'node:http'

export const labRoute = '/speaker/lab/live'

export function ownerLogin(origin, port = 3080) {
  const site = new URL(origin)
  if (site.protocol !== 'https:' || site.origin !== origin) throw Error('Invalid lab origin')
  return req => new Promise(resolve => {
    const { cookie } = req.headers
    if (!cookie || req.headers.origin !== origin || req.headers.host !== site.host)
      return resolve(false)
    const check = request({
      host: '127.0.0.1', port, path: '/', method: 'GET', signal: AbortSignal.timeout(4000),
      headers: { Host:site.host, 'X-Forwarded-Proto':'https', cookie }
    }, res => {
      res.resume()
      resolve(res.statusCode === 200)
    })
    check.on('error', () => resolve(false))
    check.end()
  })
}

// Browser wake emulation. Only finalized utterances after activation can reach Harness.
const wakeWord = /^(?:(?:你好|嗨|嘿|哈喽)[，,、。！!\s]*)?(?:小[豆度逗痘]|乐鑫)(?:[，,、。！!\s]*小[豆度逗痘])?[，,、。！？!?\s]*/u
export function labControls(chat, send) {
  let awake = false
  const wake = () => {
    if (awake) return
    awake = true
    send('lab.awake')
  }
  const stop = () => {
    chat.interrupt()
    send('lab.stopped')
  }
  return {
    wake, stop,
    heard(text, final, first) {
      if (!awake) {
        if (!final || !wakeWord.test(text)) return
        wake()
        // A standalone call is itself the first turn. A follow-on question
        // (including local commands) takes precedence over a greeting.
        text = text.replace(wakeWord, '') || text.replace(/小[度逗痘]|乐鑫/gu, '小豆')
        first = true
      }
      if (final && /^(?:停|暂停|停一下|停止播放|别说了|停下|打断)[。！？?!]?$/u.test(text)) return stop()
      chat.heard(text, final, first)
    }
  }
}
