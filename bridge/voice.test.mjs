import { test } from 'node:test'
import assert from 'node:assert/strict'
import { once } from 'node:events'
import { gzipSync, gunzipSync } from 'node:zlib'
import { setImmediate as turn } from 'node:timers/promises'
import { WebSocket } from 'ws'
import { chunks, decode, transcripts, packet, voices } from './voice-volc.mjs'
import { conversation, gateway, route } from './voice.mjs'

test('Volcengine packets, errors and partial/final utterances', () => {
  const first = packet(1)
  assert.equal(JSON.parse(gunzipSync(first.subarray(12))).audio.rate,16000)
  const pcm=Buffer.alloc(3200, 42)
  assert.deepEqual(gunzipSync(packet(2,pcm).subarray(12)),pcm)
  const payload=gzipSync(JSON.stringify({result:{text:'好'}}))
  const h=Buffer.alloc(12)
  h.set([17,145,17,0])
  h.writeUInt32BE(payload.length,8)
  assert.deepEqual(decode(Buffer.concat([h,payload])),{text:'好'})
  assert.throws(()=>decode(h))
  const heard=[]
  const push=transcripts((...a)=>heard.push(a))
  const item={text:'讲个故事',end_time:400}
  push({utterances:[item]})
  const final={...item,definite:true}
  push({utterances:[final]})
  push({utterances:[final,{...final,end_time:2000}]})
  assert.deepEqual(heard,[['讲个故事',false,true],['讲个故事',true,false],['讲个故事',true,true]])
})

test('TTS fragmented payload, terminal status and denial', async () => {
  const msg=Buffer.from('{"data":"AQA="}\n{"code":20000000}')
  const take=body=>Array.fromAsync(chunks(body))
  assert.deepEqual(await take([msg.subarray(0,7),msg.subarray(7)]),[Buffer.from([1,0])])
  await assert.rejects(take([msg.subarray(0,16)]))
  await assert.rejects(take([Buffer.from('{"code":45000030,"message":"AgentPlanDeductNotEnabled"}\n')]),/PLAN_DISABLED/)
  assert.equal(new Set(voices).size,voices.length)
})

test('only a complete standalone goodbye ends the chat locally', () => {
  const asked = [], finals = []
  const chat = conversation({
    send(type, data) { if (type.endsWith('transcription.completed')) finals.push(data.transcript) },
    ask(q) { asked.push(q); return {close(){}} },
    fail: assert.fail, speak: assert.fail
  })
  chat.heard('再见', false, true)
  assert.deepEqual(finals, [])
  chat.heard('再见是什么意思？', true, false)
  chat.heard('下次再见', true, true)
  const commands = ['再见', '再见。', '再见！', '小豆再见', '结束对话']
  for (const cmd of commands) chat.heard(cmd, true, true)
  assert.deepEqual(asked, ['再见是什么意思？', '下次再见'])
  assert.deepEqual(finals, [...asked, ...commands])
  chat.close()
})

test('confirmation stays on one turn, progress is spoken, stale output discarded', async () => {
  const sent=[], calls=[], replies=[]
  const c=conversation({
    send:(type,data)=>sent.push({type,...data}), fail:assert.fail,
    ask(q,cb) {
      const t={q,cb,closed:false,close(){this.closed=true},reply:(...a)=>replies.push(a)}
      calls.push(t); return t
    },
    async *speak(text,signal) { await turn(); if (!signal.aborted) yield Buffer.alloc(960) }
  })
  c.heard('查一下',true,true)
  calls[0].cb({progress:'正在搜索'})
  await turn(); await turn()
  assert.equal(sent.at(-1).progress,true)
  calls[0].cb({ask:'选哪一个？',id:'one'})
  c.heard('第二',false,true)
  c.heard('第二个',true,false)
  assert.deepEqual(replies,[['one','第二个']])
  c.heard('讲个故事',true,true)
  assert.equal(calls[0].closed,true)
  calls[0].cb({answer:'旧回答'})
  calls[1].cb({answer:'故事'})
  c.heard('切换到豆包。',true,true)
  await turn(); await turn()
  assert.equal(calls.length,2)
  assert.equal(sent.some(e=>e.delta==='旧回答'),false)
  assert.equal(sent.filter(e=>e.type==='response.output_audio.delta').length,1)
  c.close()
})

for (const selected of [undefined,2]) {
test('BOX WSS authenticates audio and uses '+(selected===undefined?'Tuanzi by default':'an explicit voice'),async t=>{
  const token='a'.repeat(64)
  let voice, done=false, calls=0
  const app=gateway({
    token,key:'fake',
    asr(key,heard,ready) {
      queueMicrotask(ready)
      return {feed:audio=>{assert.equal(audio.length,640);heard('一加一',true,true)},close(){done=true}}
    },
    async *tts(key,text,signal,index) { voice=index; yield Buffer.alloc(3840) },
    dsh(path,q,cb) { calls++;queueMicrotask(()=>cb({answer:'二'}));return {close(){}} }
  })
  app.listen(0,'127.0.0.1')
  await once(app,'listening')
  t.after(()=>app.close())
  const url='ws://127.0.0.1:'+app.address().port+route
  await assert.rejects(once(new WebSocket(url),'open'),/401/)
  const auth={headers:{Authorization:'Bearer '+token}}
  const client=new WebSocket(url,auth)
  t.after(()=>client.terminate())
  const seen=[]
  client.on('message', raw=>{
    const m=JSON.parse(raw)
    seen.push(m.type)
    if(m.type==='session.created') client.send(JSON.stringify({type:'input_audio_buffer.append',audio:Buffer.alloc(640).toString('base64')}))
    if(m.type==='response.output_audio.done') client.send(JSON.stringify({type:'session.close'}))
  })
  await once(client,'open')
  await assert.rejects(once(new WebSocket(url,auth),'open'),/409/)
  client.send(JSON.stringify({type:'session.create',voice:selected}))
  await once(client,'close')
  if (selected===undefined) assert.equal(voices[voice],'zh_female_tuanzi_uranus_bigtts')
  else assert.equal(voice,selected)
  assert.ok(done)
  assert.ok(seen.includes('agent.working'))
  const bad=new WebSocket(url,auth)
  await once(bad,'open')
  bad.send(JSON.stringify({type:'question',question:'no'}))
  assert.equal((await once(bad,'close'))[0],1011)
  assert.equal(calls,1)
})
}

test('streaming DSH starts before final text, speaks each suffix once, emits one end',async()=>{
  const seen=[],synth=[]
  let feed
  const c=conversation({
    send:(type,data)=>seen.push([type,data]),fail:assert.fail,
    ask:(q,cb)=>{feed=cb;return {close(){}}},
    async *speak(text){synth.push(text);yield Buffer.alloc(960)}
  })
  c.heard('为什么？',true,true)
  feed({delta:'月亮很远，'})
  await turn()
  assert.ok(seen.some(([t])=>t==='response.output_audio.delta'))
  assert.ok(!seen.some(([t])=>t==='response.output_audio.done'))
  feed({delta:'所以看起来没有动。'})
  feed({answer:'月亮很远，所以看起来没有动。抬头看看吧。'})
  await turn()
  assert.deepEqual(synth,['月亮很远，','所以看起来没有动。','抬头看看吧。'])
  assert.equal(seen.filter(([t])=>t==='response.output_audio.done').length,1)
  c.close()
})

test('barge-in cancels queued suffix and stale final answer',async()=>{
  const seen=[],calls=[]
  const c=conversation({send:(type,data)=>seen.push(data?.delta),fail:assert.fail,
    ask:(q,cb)=>{calls.push(cb);return {close(){}}},
    async *speak(text,signal){await turn();if(!signal.aborted)yield Buffer.alloc(960)}
  })
  c.heard('请说',true,true)
  calls[0]({delta:'前文'})
  calls[0]({delta:'不该读'})
  await Promise.resolve()
  c.heard('改口',true,true)
  calls[0]({answer:'前文不该读'})
  calls[1]({answer:'新一轮'})
  await turn();await turn()
  assert.ok(!seen.includes('不该读')&&!seen.includes('前文不该读')&&seen.includes('新一轮'))
  c.close()
})
