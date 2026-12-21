// Live paired test. One DSH answer, two TTS paths, no playback.
import {SpeechLink} from './voice-stream.mjs'
import {synthesis} from './voice-volc.mjs'
import {readFileSync} from 'node:fs'
import {createConnection} from 'node:net'
import {createInterface} from 'node:readline'

if(process.env.DSH_LIVE_TEST!=='1') throw Error('Set DSH_LIVE_TEST=1 for live quota-consuming test')
const key=readFileSync(process.env.CREDENTIALS_DIRECTORY+'/speech','utf8').trim()
const speech=new SpeechLink(key)
const questions=["为什么雨后会有彩虹？请用两句话解释。","月亮为什么有时候是弯的？用三句话给孩子讲讲。","讲一个小兔子在森林里找星星的故事，八十字左右。"]
let initial
try {
  for (const question of questions) {
    const t={}, start=performance.now(), stamp=k=>t[k]??=Math.round(performance.now()-start)
    const ctrl=new AbortController()
    const warm=speech.warm()
    warm.catch(()=>{})
    const socket=createConnection('/run/box-voice.sock')
    socket.setTimeout(25000,()=>socket.destroy())
    const lines=createInterface({input:socket})
    let prefix='',task
    async function first(text) {
      for await(const pcm of speech.speak(text,ctrl.signal)){
        stamp('new')
        t.bytes=(t.bytes||0)+pcm.length
      }
    }
    try {
      socket.write(JSON.stringify({question,voice:true,stream:true})+'\n')
      for await(const line of lines) {
        const r=JSON.parse(line)
        if (r.error||r.ask||r.reset) throw Error('Expected single-attempt answer')
        if (r.delta&&!task) {
          stamp('phrase')
          prefix=r.delta
          task=first(prefix)
          task.catch(()=>{})
        }
        if (r.answer) {
          stamp('final')
          t.length=r.answer.length
          if (!r.answer.startsWith(prefix)) throw Error('Prefix changed')
          task??=first(r.answer)
          task.catch(()=>{})
          for await(const pcm of synthesis(key,r.answer,ctrl.signal)) {
            if (pcm.length) { stamp('old');break }
          }
          break
        }
      }
      await task
      if (!t.old || !t.new) throw Error('Missing audio')
      initial??=await warm
      console.log({...t,reused:speech.link===initial})
    } finally { socket.destroy();ctrl.abort() }
  }
} finally { speech.close() }
