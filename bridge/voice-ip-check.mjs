// Opt-in, quota-consuming smoke test on the ECS host. The shared DSH session
// will retain the fixed test questions. No recordings, transcript or secrets in logs.
import {readFileSync} from 'node:fs'
import {X509Certificate} from 'node:crypto'
import {checkServerIdentity} from 'node:tls'
import {setTimeout as sleep} from 'node:timers/promises'
import {WebSocket} from 'ws'
import {synthesis} from './voice-volc.mjs'

export function downsample(raw) {
  const out = Buffer.alloc(Math.floor(raw.length / 6) * 4)
  for (let i=0, j=0; i<out.length; i+=4, j+=6) {
    const a=raw.readInt16LE(j), b=raw.readInt16LE(j+2), c=raw.readInt16LE(j+4)
    out.writeInt16LE((2*a+b)/3,i)
    out.writeInt16LE((b+2*c)/3,i+2)
  }
  return out
}

export function timing(t) {
  const ms = (a,b) => Number.isFinite(a-b) ? Math.round(a-b) : null
  return {asr:ms(t.final,t.end), model:ms(t.text,t.final), tts:ms(t.pcm,t.text),
    total:ms(t.pcm,t.end), maxGap:Math.round(t.gap), audio:Math.round(t.bytes/48)}
}

// Connect on loopback to avoid hairpin NAT. Verify the actual configured IP
// against the peer certificate as well as the pinned certificate fingerprint.
function pairedSocket() {
  const root='/opt/box-voice-visit/'
  if (!(Number(process.env.BOX_VISIT_UNTIL) > Date.now()/1000+160)) throw Error('EXPIRED')
  const ca=readFileSync(root+'server.crt')
  const pin=new X509Certificate(ca)
  const ip=pin.subjectAltName?.match(/^IP Address:([0-9.]+)$/)?.[1]
  if (!ip || !pin.checkIP(ip)) throw Error('SAN')
  const box=secret('box')
  return new WebSocket('wss://127.0.0.1:38444/speaker/voice/v1',{
    headers:{Authorization:'Bearer '+box}, perMessageDeflate:false, handshakeTimeout:5000,
    ca, rejectUnauthorized:true, minVersion:'TLSv1.2', maxVersion:'TLSv1.2',
    checkServerIdentity:(_,cert)=>cert.fingerprint256===pin.fingerprint256
      ? checkServerIdentity(ip,cert) : Error('PIN')
  })
}
const secret=name=>readFileSync('/run/credentials/speaker-voice.service/'+name,'utf8').trim()
const questions=[
  ['六加七等于几？请只说答案。', /13|十三/],
  ['再加二呢？只说答案。', /15|十五/],
  ['请用两句话解释为什么会下雨。', /雨|水|云/],
  ['一周有几天？只说答案。', /7|七/],
  ['一年有几个月？只说答案。', /12|十二/],
  ['再见。', /./]
]
const interruptQuestions=[
  ['给小朋友讲一个小兔子找星星的故事，大约八十个字。', /./],
  ['等一下，三加四等于几？只说答案。', /7|七/],
  ['再见。', /./]
]
async function run() {
  const long=process.env.BOX_INTERRUPT==='long'
  const bye=process.env.BOX_INTERRUPT==='bye'
  const interrupt=long || bye || process.env.BOX_INTERRUPT==='1'
  const cutAfter=long ? 50000 : bye ? 100 : 300
  // No initial silence in this test. A real first question must suppress
  // the auto-greeting. Interrupt the first goodbye, then finish normally.
  const script=bye ? [questions[0],questions.at(-1),...interruptQuestions.slice(1)] :
    interrupt ? interruptQuestions : questions
  if (!(Number(process.env.BOX_VISIT_UNTIL) > Date.now()/1000+160)) throw Error('EXPIRED')
  const inputs=bye ? [] : [Buffer.alloc(0)]
  for (const [index,[text]] of script.entries()) {
    const q=long && index===0 ? '请完整讲一个四百字的小兔子探险故事，至少讲一分钟。' : text
    const parts=[]
    for await (const chunk of synthesis(secret('speech'),q,AbortSignal.timeout(12000),5)) parts.push(chunk)
    const input=downsample(Buffer.concat(parts))
    if (!input.length) throw Error('EMPTY')
    inputs.push(input)
  }
  const standby=process.env.BOX_STANDBY==='1', ws=pairedSocket()
  let start=performance.now(), parked=false
  let ready=false, current, failed=false, completed=0, worked=0, next=0, oldId, cutAt
  const send=obj=>ws.send(JSON.stringify(obj))
  const create=()=>send({type:'session.create',wake:true,voice:8})
  ws.on('open',()=>standby ? send({type:'standby.open'}) : create())
  ws.on('error',()=>{failed=true})
  ws.on('message',bytes=>{
    const m=JSON.parse(bytes), now=performance.now(), t=current
    if(standby && !parked && m.type==='standby.ready') {
      parked=true
      console.log('parkMs',Math.round(now-start))
      // Cross the legacy setup deadline before simulating a wake.
      setTimeout(()=>{
        if (ws.readyState!==WebSocket.OPEN) return
        start=performance.now()
        create()
      },12500).unref()
      return
    }
    if(m.type==='session.created') {ready=true; console.log('readyMs',Math.round(now-start)); return}
    if(m.type==='error' || !t) {failed=true;return}
    if(oldId && m.type.endsWith('transcription.started') && !cutAt) {
      cutAt=now
      console.log('interruptMs', Math.round(now-t.start))
    }
    if(oldId && m.response_id===oldId) {
      // A short goodbye can drain before recognition starts. The device
      // keeps the tail cancellable for 1200 ms after the last DAC write.
      if(cutAt || (m.type.endsWith('audio.done') && (!bye || !m.end_session))) failed=true
      return
    }
    if(m.type.endsWith('transcription.completed')) {completed++; t.final=now}
    if(m.type==='agent.working') worked++
    if(m.type==='response.output_text.delta') {t.text??=now; t.caption+=m.delta}
    if(m.type==='response.output_audio.delta') {
      const n=Buffer.from(m.delta,'base64').length
      t.id=m.response_id
      t.pcm??=now
      t.gap=Math.max(t.gap,now-(t.tail??now))
      t.tail=Math.max(t.tail??0,now)+n/48
      t.bytes+=n
    }
    if(m.type==='response.output_audio.done' && !m.progress) {
      if(t.done) failed=true
      t.done=true; t.exit=m.end_session
    }
  })
  try {
    for(let i=0;i<inputs.length;i++) {
      const t=current={start:performance.now(),bytes:0,gap:0,caption:''}, input=inputs[i]
      const deadline=performance.now()+32000+(standby && i===0 ? 13000 : 0)+(long && i===1 ? cutAfter : 0)
      let sent=0
      while(!failed && ws.readyState<2 && performance.now()<deadline) {
        if(!ready) {await sleep(10);continue}
        const chunk=Buffer.alloc(640)
        if(sent<input.length) {input.copy(chunk,0,sent,sent+640);sent+=640}
        else t.end??=performance.now()
        send({type:'input_audio_buffer.append',audio:chunk.toString('base64')})
        if(interrupt && i===1 && t.pcm && performance.now()>t.pcm+cutAfter) {
          if(t.done || !t.id || !t.bytes || worked!==2 || completed!==2) throw Error('NO_STREAM')
          console.log(bye?'farewellMs':'storyMs', Math.round(performance.now()-t.pcm),'maxGapMs', Math.round(t.gap))
          oldId=t.id
          break
        }
        if(t.done && performance.now()>t.tail+500) break
        next=Math.max(next,performance.now()-20)+20
        await sleep(Math.max(0,next-performance.now()))
      }
      if(interrupt && i===1) {
        if(!oldId) throw Error('STORY_TOO_SHORT')
        continue
      }
      if(interrupt && i===2 && (!cutAt || (bye && cutAt-t.start>1200))) throw Error('NO_INTERRUPT')
      const correct=!bye && i===0 ? !!t.caption : script[bye?i:i-1][1].test(t.caption)
      console.log(JSON.stringify({round:i,...timing(t),correct,completed,worked,exit:t.exit}))
      if(failed || !t.done || !t.bytes || !t.text || !t.final || completed!==i+1 ||
          worked!==i+1 || !!t.exit!==(i===inputs.length-1) || !correct) throw Error('FAIL')
    }
    send({type:'session.close'})
  } finally { ws.close() }
}

if(process.env.BOX_LIVE_IP==='1' && (import.meta.main || process.argv[1]==='-')) {
  const timer=setTimeout(()=>process.exit(2),150000)
  try {await run(); console.log('PASS')}
  catch (e) {console.error('IP_CHECK_FAILED', /^[A-Z_]{2,25}$/.test(e.message) ? e.message : 'CHECK_ENV');process.exitCode=1}
  finally {clearTimeout(timer)}
}
