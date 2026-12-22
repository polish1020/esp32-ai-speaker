// Real, audible-input test with a private DSH cookie jar. Never prints speech or credentials.
// Consumes Agent Plan quota and leaves the two voice questions in the bound conversation.
import { readFileSync } from 'node:fs'
import { once } from 'node:events'
import { WebSocket } from 'ws'
import { synthesis } from './voice-volc.mjs'
import { labRoute } from './voice-lab.mjs'

async function pcm(key, text) {
  const parts = await Array.fromAsync(synthesis(key,text,new AbortController().signal,5))
  const raw=Buffer.concat(parts), input=Buffer.alloc(Math.floor(raw.length/6)*4)
  for(let i=0;i<input.length/4;i++) {
    const a=raw.readInt16LE(6*i), b=raw.readInt16LE(6*i+2), c=raw.readInt16LE(6*i+4)
    input.writeInt16LE((2*a+b)/3,4*i)
    input.writeInt16LE((b+2*c)/3,4*i+2)
  }
  return input
}
async function run(origin, jar, keyFile) {
  const key=readFileSync(keyFile,'utf8').trim()
  const cookie=Object.entries(JSON.parse(readFileSync(jar))).map(([k,v])=>k+'='+v).join('; ')
  const input=await pcm(key,'小豆，讲一个关于太空旅行的故事，大约一百个字。')
  const barge=await pcm(key,'三加五等于几？请只说答案。')
  const ws=new WebSocket(origin.replace('https:','wss:')+labRoute,{origin,headers:{cookie},handshakeTimeout:6000})
  const send=obj=>ws.send(JSON.stringify(obj))
  let timer, queue=input, pos=0, old, cut=false, question=0, bytes=0, text='', t=0
  const start=performance.now()
  const stamp=label=>console.log(Math.round(performance.now()-start),label)
  try {
    await once(ws,'open')
    await new Promise((resolve,reject)=>{
      const failed=code=>reject(Error(code))
      ws.on('close',()=>failed('CLOSED')).on('error',()=>failed('WSS'))
      ws.on('message',data=>{
        const m=JSON.parse(data)
        if(m.type==='error') return failed(m.code)
        if(m.type==='session.created'){
          stamp('ready')
          timer=setInterval(()=>{
            if(ws.readyState!==WebSocket.OPEN) return
            const frame=Buffer.alloc(640)
            if(pos<queue.length) {
              queue.copy(frame,0,pos,pos+640)
              pos+=640
              if(pos>=queue.length) stamp('utterance sent')
            }
            send({type:'input_audio_buffer.append',audio:frame.toString('base64')})
          },20)
        } else if(m.type==='lab.awake') stamp('awake')
        else if(m.type.endsWith('transcription.started')) {
          if(old) cut=true
          stamp(cut?'interrupted':'speech')
        } else if(m.type==='agent.working') {
          question++
          t=performance.now()
          stamp('working')
        } else if(m.type.startsWith('response.')) {
          if(cut && m.response_id===old) return failed('STALE_OUTPUT')
          if(m.type==='response.output_text.delta' && cut) text+=m.delta
          if(m.type==='response.output_audio.delta') {
            if(!old) {old=m.response_id;queue=barge;pos=0;stamp('first audio, start interruption')}
            else if(cut) {
              if(!bytes) stamp('second audio')
              bytes+=Buffer.from(m.delta,'base64').length
            }
            if(t) {console.log('final to PCM ms',Math.round(performance.now()-t)); t=0}
          }
          if(m.type==='response.output_audio.done' && !m.progress) {
            if(!cut || question!==2 || bytes===0 || !/[8八]/.test(text)) return failed('INCOMPLETE')
            stamp('correct, '+bytes+' bytes, no stale audio')
            resolve()
          }
        }
      })
      send({type:'session.create',voice:8})
    })
  } finally { clearInterval(timer);ws.close() }
}
if(import.meta.main){
  const timeout=setTimeout(()=>{console.error('TIMEOUT');process.exit(1)},65000)
  try { await run(...process.argv.slice(2)) }
  catch(e) { console.error(e.message?.slice(0,80));process.exitCode=1 }
  finally { clearTimeout(timeout) }
}
