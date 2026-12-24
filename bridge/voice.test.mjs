import { test } from 'node:test'
import assert from 'node:assert/strict'
import { once } from 'node:events'
import { gzipSync, gunzipSync } from 'node:zlib'
import { setImmediate as turn } from 'node:timers/promises'
import { WebSocket } from 'ws'
import { chunks, decode, transcripts, packet, voices } from './voice-volc.mjs'
import { boxEcho, conversation, gateway, route } from './voice.mjs'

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
  const item={text:'讲个故事',start_time:100,end_time:400}
  push({utterances:[item]})
  const final={...item,definite:true}
  push({utterances:[final]})
  push({utterances:[final,{...final,start_time:1400,end_time:2000}]})
  assert.deepEqual(heard,[['讲个故事',false,true,400,100],['讲个故事',true,false,400,100],['讲个故事',true,true,2000,1400]])
})

test('TTS fragmented payload, terminal status and denial', async () => {
  const msg=Buffer.from('{"data":"AQA="}\n{"code":20000000}')
  const take=body=>Array.fromAsync(chunks(body))
  assert.deepEqual(await take([msg.subarray(0,7),msg.subarray(7)]),[Buffer.from([1,0])])
  await assert.rejects(take([msg.subarray(0,16)]))
  await assert.rejects(take([Buffer.from('{"code":45000030,"message":"AgentPlanDeductNotEnabled"}\n')]),/PLAN_DISABLED/)
  assert.equal(new Set(voices).size,voices.length)
})

function farewellChat() {
  const calls=[], done=[]
  const chat=conversation({
    send(type,data) { if (type==='response.output_audio.done') done.push(data) },
    ask(q,cb) {
      const call={q,cb,close(){this.closed=true},reply:assert.fail}
      calls.push(call)
      return call
    },
    fail:assert.fail,
    async *speak() {yield Buffer.alloc(960); await turn(); yield Buffer.alloc(960)}
  })
  return {chat,calls,done}
}

test('only a complete farewell marks the final model response for exit',async()=>{
  const {chat,calls,done}=farewellChat()
  chat.heard('再见',false,true)
  assert.equal(calls.length,0)
  for (const [q,exit] of [['再见是什么意思？',false],['下次再见',false],['结束对话',false],
                          ['再见',true],['再见！',true],['小豆再见',true],['小豆，再见。',true]]) {
    const n=calls.length
    chat.heard(q,true,n!==0)
    assert.equal(calls.length,n+1)
    assert.equal(calls[n].q,q)
    calls[n].cb({answer:'下次见。'})
    await turn(); await turn()
    assert.equal(done.length,n+1)
    assert.equal(done[n].end_session,exit)
  }
  chat.close()
})

test('progress and streamed fragments never end a farewell before the final audio',async()=>{
  const {chat,calls,done}=farewellChat()
  chat.heard('再见。',true,true)
  const {cb}=calls[0]
  cb({progress:'请稍等'})
  await turn(); await turn()
  assert.equal(done[0].end_session,false)
  cb({delta:'明天见，'})
  await turn(); await turn()
  assert.equal(done.length,1)
  cb({answer:'明天见，晚安！'})
  await turn(); await turn()
  assert.equal(done.length,2)
  assert.ok(done[1].end_session && !done[1].progress)
  chat.close()
})

test('interrupting a farewell during inference or speech never ends a later turn',async()=>{
  for(const phase of ['waiting','speaking','streaming','button']){
    const {chat,calls,done}=farewellChat()
    chat.heard('再见',true,true)
    if(phase==='streaming') calls[0].cb({delta:'下次见'})
    if(phase!=='waiting') calls[0].cb({answer:'下次见。'})
    await Promise.resolve(); await Promise.resolve()
    if(phase==='button') chat.interrupt()
    else chat.heard('等',false,true)
    calls[0].cb({answer:'过期回复'})
    chat.heard('等一下',true,phase==='button')
    calls[1].cb({answer:'还在呢。'})
    await turn(); await turn()
    assert.deepEqual(done.map(d=>d.end_session),[false],phase)
    chat.close()
  }
})

test('a farewell cannot confirm a pending tool action',async()=>{
  const {chat,calls}=farewellChat()
  chat.heard('打开灯',true,true)
  calls[0].cb({ask:'确认吗？',id:'confirm'})
  chat.heard('再见',true,true)
  assert.equal(calls[0].closed,true)
  assert.equal(calls[1].q,'再见')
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

for (const [wake, follow, expected] of [[true, false, ['小豆']], [true, true, ['今天几号']], [false, false, []]]) {
  test('BOX greeting, wake='+wake+', follow-up='+follow, {timeout:5000}, async t=>{
    const token='c'.repeat(64), seen=[]
    const app=gateway({
      token, key:'fake',
      asr(key, heard, ready) {
        queueMicrotask(()=>{
          ready()
          if (follow) heard('今天几号',true,true)
        })
        return {close(){}}
      },
      async *tts(){yield Buffer.alloc(3840)},
      dsh(path,q){seen.push(q);return {close(){}}}
    })
    app.listen(0,'127.0.0.1')
    await once(app,'listening')
    t.after(()=>app.close())
    const client=new WebSocket('ws://127.0.0.1:'+app.address().port+route,
      {headers:{Authorization:'Bearer '+token}})
    t.after(()=>client.terminate())
    await once(client,'open')
    client.send(JSON.stringify({type:'session.create',wake}))
    await once(client,'message')
    await new Promise(resolve=>setTimeout(resolve,1350))
    assert.deepEqual(seen,expected)
  })
}

test('BOX holds playback only during its acoustic window and releases real interruptions', () => {
  const events = []
  const echo = boxEcho((...args) => events.push(args))
  const say = (id, text) => {
    echo.sent('response.output_text.delta', {response_id:id, delta:text})
    echo.sent('response.output_audio.delta', {response_id:id, delta:Buffer.alloc(3840).toString('base64')})
  }
  for (let i = 0; i < 10; i++) echo.input()
  say('a','两个苹果，三颗糖。')
  echo.heard('两个',false,true,250)
  echo.heard('两个平果，三颗糖。',true,false,420)
  echo.heard('三颗糖',false,true,430)
  echo.heard('三颗糖够吗',false,false,480)
  echo.heard('三颗糖够吗？',true,false,600)
  echo.heard('停一下',true,true,620)
  echo.heard('两个苹果',true,true,950)
  assert.deepEqual(events, [
    ['三颗糖够吗',false,true],['三颗糖够吗？',true,false],
    ['停一下',true,true],['两个苹果',true,true]
  ])
  for (let i = 0; i < 50; i++) echo.input()
  say('b','答案是 7。')
  for (let i = 0; i < 80; i++) echo.input()
  echo.heard('七',true,true,1380)
  echo.heard('再见',true,true,1440)
  assert.equal(echo.filtered, 2)
  assert.deepEqual(events.slice(4), [['再见',true,true]])
})

test('BOX WebSocket protocol filters self-talk before invoking DSH, then accepts a new turn', {timeout:4000}, async t => {
  const token = 'd'.repeat(64), questions = []
  let receive
  const app = gateway({
    token, key:'test',
    asr(key, heard, ready) {
      receive = heard
      queueMicrotask(ready)
      return {feed(){},close(){}}
    },
    async *tts() { yield Buffer.alloc(3840) },
    dsh(path,q,cb) {
      questions.push(q)
      queueMicrotask(() => cb({answer:'蓝色。'}))
      return {close(){}}
    }
  })
  app.listen(0,'127.0.0.1')
  await once(app,'listening')
  t.after(() => app.close())
  const client = new WebSocket('ws://127.0.0.1:'+app.address().port+route,
    {headers:{Authorization:'Bearer '+token}})
  t.after(() => client.terminate())
  await once(client,'open')
  client.send(JSON.stringify({type:'session.create'}))
  await once(client,'message')
  const done = new Promise(resolve => client.on('message', raw => {
    if (JSON.parse(raw).type === 'response.output_audio.done') resolve()
  }))
  receive('天空什么颜色',true,true,0)
  await done
  receive('蓝色',true,true,300)
  receive('继续',true,true,420)
  assert.deepEqual(questions, ['天空什么颜色','继续'])
})

test('BOX retains only a matching partial across the ASR end-of-utterance delay', () => {
  const accepted = []
  const echo = boxEcho((...args) => accepted.push(args))
  for (let i = 0; i < 50; i++) echo.input()
  echo.sent('response.output_text.delta', {response_id:'r', delta:'我在呢，今天想聊点什么？'})
  echo.sent('response.output_audio.delta', {response_id:'r', delta:Buffer.alloc(2215 * 48).toString('base64')})
  echo.heard('我在呢',false,true,1702)
  echo.heard('我在呢，今天想聊点什么？',true,false,3772)
  assert.equal(echo.filtered, 1)
  echo.heard('我在呢',false,true,5602)
  echo.heard('我在呢，今天想聊点什么？',true,false,8022)
  assert.deepEqual(accepted, [['我在呢',false,true],['我在呢，今天想聊点什么？',true,false]])
})

test('BOX rechecks a tentative syllable before cutting off playback or repeating an answer', () => {
  const accepted = []
  const echo = boxEcho((...args) => accepted.push(args))
  const push = transcripts(echo.heard)
  echo.sent('response.output_text.delta', {response_id:'r', delta:'9。'})
  echo.sent('response.output_audio.delta', {response_id:'r', delta:Buffer.alloc(48000).toString('base64')})
  for (let i=0; i<50; i++) echo.input(Buffer.alloc(640), i>=20)
  const heard = (text, start_time, end_time, definite=false) =>
    push({utterances:[{text, start_time, end_time, definite}]})
  heard('就', 580, 880)
  assert.deepEqual(accepted, [])
  assert.equal(echo.deferred, 1)
  heard('9。', 580, 1680, true)
  assert.deepEqual(accepted, [])
  assert.equal(echo.filtered, 1)
  heard('9。', 1810, 2260, true)
  assert.deepEqual(accepted, [['9。',true,true]])
})

test('BOX keeps a revised story name provisional until its ending stabilizes', () => {
  for (const [next, drop] of [
    ['小松鼠的森林探险，小松鼠阿力有一只漂。', true],
    ['小松鼠的森林探险，小松鼠阿力是谁？', false],
    ['小松鼠的森林探险，小松鼠阿力', false],
    ['别讲了', false]
  ]) {
    const events = []
    const echo = boxEcho((...args) => events.push(args))
    echo.sent('response.output_text.delta', {response_id:'s', delta:'小松鼠的森林探险 小松鼠阿栗有一只漂亮的木盒子'})
    echo.sent('response.output_audio.delta', {response_id:'s', delta:Buffer.alloc(48000 * 5).toString('base64')})
    for (let i=0; i<170; i++) echo.input(Buffer.alloc(640), true)
    echo.heard('小松鼠的森林探险', false, true, 1800, 320)
    echo.heard('小松鼠的森林探险小松鼠阿力', false, false, 2400, 320)
    echo.heard('小松鼠的森林探险小松鼠阿力有', false, false, 2600, 320)
    assert.deepEqual(events, [])
    assert.equal(echo.deferred, 2)
    echo.heard(next, true, false, 3300, 320)
    assert.deepEqual(events, drop ? [] : [[next,true,true]])
    assert.equal(echo.filtered, Number(drop))
  }
})

test('BOX releases short corrections and stop commands during live speaker output', () => {
  for (const [partial, final, immediate] of [
    ['十','十八',false], ['停','停一下',true], ['别讲','别讲了',true], ['改成八','改成八。',true]
  ]) {
    const events = []
    const echo = boxEcho((...a) => events.push(a))
    echo.sent('response.output_text.delta', {response_id:'r', delta:'9。'})
    echo.sent('response.output_audio.delta', {response_id:'r', delta:Buffer.alloc(48000).toString('base64')})
    for (let i=0; i<30; i++) echo.input(Buffer.alloc(640), true)
    echo.heard(partial, false, true, 580, 350)
    assert.deepEqual(events, immediate ? [[partial,false,true]] : [])
    assert.equal(echo.deferred, immediate ? 0 : 1)
    echo.heard(final, true, false, 1610, 350)
    assert.deepEqual(events.at(-1), [final,true,!immediate])
  }
})

test('BOX treats Chinese tens and normalized ASR digits as the same playback', () => {
  for (const [caption, partial, final] of [
    ['17', '十七', '17。'], ['30', '三十', '30。'], ['二十四', '二十', '24。'],
    ['10', '十', '10。'], ['007', '零零七', '007。']
  ]) {
    const accepted = []
    const echo = boxEcho((...args) => accepted.push(args))
    const push = transcripts(echo.heard)
    const heard = (text, end_time, definite) => push({utterances:[{text, end_time, definite}]})
    echo.sent('response.output_text.delta', {response_id:'n', delta:caption})
    echo.sent('response.output_audio.delta', {response_id:'n', delta:Buffer.alloc(48000).toString('base64')})
    heard(partial, 1116, false)
    heard(final, 1687, true)
    assert.deepEqual(accepted, [])
    assert.equal(echo.filtered, 1)
    heard(final, 2900, true)
    assert.deepEqual(accepted, [[final, true, true]])
  }
})

test('BOX suppresses a clipped greeting only if ASR started inside the greeting', () => {
  for (const [start_time, final, drop] of [
    [720, '在吗？', true], [720, '我在吗？', true], [720, '在吗，能听见吗？', false],
    [720, '不在吗？', false], [1600, '在吗？', false], [100, '在吗？', false],
    [undefined, '在吗？', false], [null, '在吗？', false]
  ]) {
    const accepted = []
    const echo = boxEcho((...args) => accepted.push(args))
    const push = transcripts(echo.heard)
    for (let i=0; i<25; i++) echo.input()
    echo.sent('response.output_text.delta', {response_id:'g', delta:'我在呢～'})
    echo.sent('response.output_audio.delta', {response_id:'g', delta:Buffer.alloc(48000).toString('base64')})
    if (start_time === 720) push({utterances:[{text:'在吗', start_time, end_time:1350}]})
    push({utterances:[{text:final, start_time, end_time:2080, definite:true}]})
    assert.deepEqual(accepted, drop ? [] : [[final, true, true]])
    assert.equal(echo.filtered, drop ? 1 : 0)
  }
})

test('BOX checks a delayed greeting suffix even if ASR sends only a final', () => {
  for (const [text, start, end, drop] of [
    ['在呢。', 540, 1650, true], ['我在呢', 180, 1780, true],
    ['在呢，我想问个问题', 540, 1650, false], ['在呢', 1250, 1800, false],
    ['在呢', 540, 2500, false], ['在呢', undefined, 1650, false]
  ]) {
    const accepted = []
    const echo = boxEcho((...args) => accepted.push(args))
    echo.sent('response.output_text.delta', {response_id:'g', delta:'我在呢～'})
    echo.sent('response.output_audio.delta', {response_id:'g', delta:Buffer.alloc(48000).toString('base64')})
    echo.heard(text, true, true, end, start)
    assert.deepEqual(accepted, drop ? [] : [[text, true, true]])
    assert.equal(echo.filtered, drop ? 1 : 0)
  }
})

test('BOX aligns a greeting with omitted erhua and keeps a changed ending', () => {
  for (const [text, drop] of [['我在这呢。', true], ['我在这里吗？', false], ['我在这呢，继续', false]]) {
    const accepted = []
    const echo = boxEcho((...args) => accepted.push(args))
    echo.sent('response.output_text.delta', {response_id:'g', delta:'我在这儿呢～'})
    echo.sent('response.output_audio.delta', {response_id:'g', delta:Buffer.alloc(48000).toString('base64')})
    echo.heard('我在这', false, true, 940, 200)
    echo.heard(text, true, false, 1610, 200)
    assert.deepEqual(accepted, drop ? [] : [[text, true, true]])
  }
})

test('BOX lets a correction or follow-up interrupt a spoken number', () => {
  for (const final of ['十八', '17 加一呢', '不是十七', '停一下']) {
    const accepted = []
    const echo = boxEcho((...args) => accepted.push(args))
    echo.sent('response.output_text.delta', {response_id:'n', delta:'17'})
    echo.sent('response.output_audio.delta', {response_id:'n', delta:Buffer.alloc(48000).toString('base64')})
    echo.heard('十', false, true, 990)
    echo.heard(final, true, false, 1600)
    assert.deepEqual(accepted, [[final, true, true]])
  }
})

test('a late final containing a new request is still a genuine interruption', () => {
  const accepted = []
  const echo = boxEcho((...args) => accepted.push(args))
  echo.sent('response.output_text.delta', {response_id:'r', delta:'讲个故事'})
  echo.sent('response.output_audio.delta', {response_id:'r', delta:Buffer.alloc(48000).toString('base64')})
  echo.heard('讲个故事',false,true,900)
  echo.heard('讲个故事，等一下',true,false,1770)
  assert.deepEqual(accepted, [['讲个故事，等一下',true,true]])
  assert.equal(echo.filtered, 0)
})

test('BOX tail replay: a held farewell prefix cannot swallow the next question or reuse its exit', async () => {
  const requests = [], events = []
  const chat = conversation({
    send(type, data) {
      echo.sent(type, data)
      events.push({ type, ...data })
    },
    ask(q, reply) {
      requests.push(q)
      queueMicrotask(() => reply({answer:q === '再见' ? '再见，晚安。' : '好的。'}))
      return { close() {} }
    },
    // 160 ms of zero bytes as a timing fixture. No TTS, network or microphone.
    async *speak() { yield Buffer.alloc(160 * 48) },
    fail:assert.fail
  })
  const echo = boxEcho(chat.heard)
  const push = transcripts(echo.heard)
  const heard = (text, end_time, definite) => push({utterances:[{ text, end_time, definite }]})
  const done = () => events.filter(e => e.type === 'response.output_audio.done')
  for (let i=0;i<50;i++) echo.input()
  heard('再见', 980, true)
  await turn()
  assert.equal(done()[0].end_session, true)
  // First PCM at t=1000. The observed ASR notification was 121 + 802 ms
  // later. Feed the ASR clock separately from transcript end timestamps.
  const startCount = () => events.filter(e => e.type.endsWith('transcription.started')).length
  for (let i=0;i<46;i++) echo.input()
  heard('再见', 1150, false)
  assert.equal(startCount(), 1)
  heard('再见是什么意思', 1690, false)
  assert.equal(startCount(), 2)
  heard('再见是什么意思？', 1820, true)
  heard('再见是什么意思？', 1820, true)
  await turn()
  assert.equal(echo.filtered, 0)
  assert.deepEqual(requests, ['再见','再见是什么意思？'])
  assert.deepEqual(done().map(e => e.end_session), [true, false])
  assert.notEqual(done()[0].response_id, done()[1].response_id)
  // The old marker does not prevent a later, deliberate farewell.
  for (let i=0;i<70;i++) echo.input()
  heard('再见', 3200, true)
  await turn()
  assert.deepEqual(done().map(e => e.end_session), [true, false, true])
  chat.close()
})

test('BOX late final cannot introduce a new fuzzy match after a shared prefix', () => {
  for (const [partial, final, expected] of [
    ['明天', '明天再讲故事', []],
    ['明天', '明天要讲故事', [['明天要讲故事', true, true]]],
    ['两个平果呀', '两个平果呀。', []],
  ]) {
    const accepted = []
    const echo = boxEcho((...args) => accepted.push(args))
    echo.sent('response.output_text.delta', {response_id:'r', delta:'两个苹果呀。明天再讲故事。再见！'})
    echo.sent('response.output_audio.delta', {response_id:'r', delta:Buffer.alloc(48000).toString('base64')})
    echo.heard(partial, false, true, 960)
    echo.heard(final, true, false, 1558)
    assert.deepEqual(accepted, expected)
    assert.equal(echo.filtered, expected.length ? 0 : 1)
  }
})

test('BOX does not treat a changed negation as a playback typo, including at the 450 ms boundary', () => {
  for (const offset of [0, 449, 450, 451, 557, 558]) {
    const accepted = []
    const echo = boxEcho((...args) => accepted.push(args))
    echo.sent('response.output_text.delta', {response_id:'r', delta:'明天再讲故事。再见！'})
    echo.sent('response.output_audio.delta', {response_id:'r', delta:Buffer.alloc(48000).toString('base64')})
    echo.heard('明天', false, true, 960)
    echo.heard('明天别讲故事', true, false, 1000 + offset)
    assert.deepEqual(accepted, [['明天别讲故事', true, true]])
    assert.equal(echo.filtered, 0)
  }
})

test('BOX follows delayed physical playback, then accepts a new turn', () => {
  const accepted = []
  const echo = boxEcho((...a) => accepted.push(a))
  const frame = (sample, reference) => {
    const pcm = Buffer.alloc(640)
    pcm.writeInt16LE(sample)
    echo.input(pcm, reference)
    return pcm.readInt16LE()
  }
  assert.equal(frame(512, undefined), 512)
  assert.equal(frame(512, false), 8192)
  assert.equal(frame(-32768, false), -32768)
  assert.equal(frame(12288, false), 32767)
  echo.sent('response.output_text.delta', {response_id:'a', delta:'我在呢～'})
  echo.sent('response.output_audio.delta', {response_id:'a', delta:Buffer.alloc(48000).toString('base64')})
  for (let i=0; i<150; i++) frame(0, false)
  assert.equal(frame(24000, true), 1024)
  assert.equal(frame(-4800, false), -1024)
  for (let i=0; i<12; i++) assert.equal(frame(512, false), 512)
  assert.equal(frame(512, false), 8192)
  echo.heard('我在呢。', true, true, 3300, 3010)
  assert.equal(echo.filtered, 1)
  echo.heard('七加八等于几', true, true, 4600, 3410)
  assert.deepEqual(accepted, [['七加八等于几', true, true]])
  assert.throws(() => frame(500, 'false'), /REFERENCE/)
})

test('offline BOX greeting, five questions and goodbye produce seven replies despite delayed echoes', async () => {
  const calls = [], endings = []
  const chat = conversation({
    send(type, data) {
      echo.sent(type, data)
      if (type === 'response.output_audio.done') endings.push(data.end_session)
    },
    ask(q, reply) {
      calls.push(q)
      queueMicrotask(() => reply({answer:'收到，下一轮。'}))
      return { close() {} }
    },
    async *speak() { yield Buffer.alloc(80 * 48) },
    fail:assert.fail
  })
  const echo = boxEcho(chat.heard)
  const push = transcripts(echo.heard)
  const heard = (text, end_time, definite) => push({utterances:[{ text, end_time, definite }]})
  const questions = ['小豆','第一问','第二问','第三问','结束对话','第五问','再见']
  for (const [i, question] of questions.entries()) {
    for (let n=0;n<50;n++) echo.input()
    const start = (i + 1) * 1000
    heard(question, start - 20, true)
    await turn()
    heard('收到', start + 60, false)
    heard('收到，下一轮。', start + 80 + 557 + i % 2, true)
    await turn()
  }
  assert.deepEqual(calls, questions)
  assert.equal(echo.filtered, 7)
  assert.deepEqual(endings, [false, false, false, false, false, false, true])
  chat.close()
})

test('BOX synthesizes the next phrase before the first drains, without flooding the device',async()=>{
  const events=[], synthesis=[], fragments=[]
  let feed
  const chat=conversation({
    lookaheadMs:640, fail:assert.fail,
    ask(q,cb){feed=cb;return {close(){}}},
    send(type,data){
      if(type.endsWith('audio.delta')) fragments.push(Buffer.from(data.delta,'base64')[0])
      if(type.endsWith('text.delta')) events.push(data.delta)
      if(type.endsWith('audio.done')) events.push('done')
    },
    async *speak(text){
      synthesis.push(text)
      yield Buffer.alloc(text==='前段'?480*48:80*48,synthesis.length)
    }
  })
  chat.heard('接着说',true,true)
  feed({delta:'前段'})
  feed({answer:'前段后段'})
  await turn()
  assert.deepEqual(synthesis,['前段','后段'])
  assert.ok(fragments.length>0 && fragments.length<=3)
  assert.deepEqual(events,['前段'])
  await new Promise(resolve=>setTimeout(resolve,600))
  assert.deepEqual(fragments,[1,1,1,1,1,1,2])
  assert.deepEqual(events,['前段','后段','done'])
  chat.close()
})

test('BOX interrupts queued PCM and captions, even after synthesis already finished',async()=>{
  const seen=[]
  let feed
  const chat=conversation({
    lookaheadMs:640, fail:assert.fail,
    ask(q,cb){feed=cb;return {close(){}}},
    send(type){seen.push(type)},
    async *speak(){ yield Buffer.alloc(480*48) }
  })
  chat.heard('再见',true,true)
  feed({delta:'前段'})
  feed({answer:'前段后段'})
  await turn()
  chat.heard('等一等',false,true)
  const count=seen.length
  await new Promise(resolve=>setTimeout(resolve,300))
  assert.equal(seen.length,count)
  assert.ok(!seen.includes('response.output_audio.done'))
  chat.close()
})

test('BOX long answers apply backpressure and stop synthesis when the client disconnects',async()=>{
  let feed, generated=0, flushed=0, released=false
  const chat=conversation({
    lookaheadMs:640, fail:assert.fail,
    ask(q,cb){feed=cb;return {close(){}}},
    send(type){if(type.endsWith('audio.delta')) flushed++},
    async *speak(){
      try {
        while (generated<1000) {generated++;yield Buffer.alloc(3840)}
      } finally {released=true}
    }
  })
  chat.heard('讲故事',true,true)
  feed({delta:'第一段'})
  await turn()
  assert.ok(flushed>0 && generated>flushed)
  assert.ok(generated-flushed<=9) // 640 ms of 80 ms chunks, plus one being pushed
  chat.close()
  await turn()
  assert.equal(released,true)
})

test('paired standby is silent, can be replaced, and cannot evict the live lab', {timeout:5000}, async t=>{
  const token='c'.repeat(64)
  let starts=0, feeds=0
  const firstFrame=Promise.withResolvers()
  const app=gateway({
    token,key:'fake', authorizeLab:async()=>true,
    asr(key,heard,ready){
      starts++
      queueMicrotask(ready)
      return {feed(){ if(++feeds===2) firstFrame.resolve() },close(){}}
    },
    tts:assert.fail, dsh:assert.fail
  })
  app.listen(0,'127.0.0.1')
  await once(app,'listening')
  t.after(()=>app.close())
  async function connect(lab=false) {
    const ws=new WebSocket('ws://127.0.0.1:'+app.address().port+(lab?'/speaker/lab/live':route),
      {headers:{Authorization:'Bearer '+token}})
    t.after(()=>ws.terminate())
    await once(ws,'open')
    return ws
  }
  async function exchange(ws,type,expected,data={}) {
    ws.send(JSON.stringify({type,...data}))
    assert.equal(JSON.parse((await once(ws,'message'))[0]).type,expected)
  }
  const old=await connect()
  await exchange(old,'standby.open','standby.ready')
  const closed=once(old,'close')
  const box=await connect()
  await exchange(box,'standby.open','standby.ready')
  await closed
  await exchange(box,'standby.check','standby.ready',{connect_ms:320,rtt_ms:25})
  assert.equal(starts,0)
  const lab=await connect(true)
  await exchange(lab,'session.create','session.created')
  await exchange(box,'session.create','error')
  assert.equal(starts,1)
  const audio=Buffer.alloc(640).toString('base64')
  lab.send(JSON.stringify({type:'input_audio_buffer.append',audio}))
  lab.send('{"type":"session.close"}')
  await once(lab,'close')
  assert.equal(feeds,1)
  const badLab=await connect(true)
  await exchange(badLab,'standby.open','error')
  const premature=await connect()
  await exchange(premature,'standby.open','standby.ready')
  await exchange(premature,'input_audio_buffer.append','error',{audio})
  assert.equal(starts,1)
  assert.equal(feeds,1)
  const next=await connect()
  await exchange(next,'standby.open','standby.ready')
  await exchange(next,'session.create','session.created')
  assert.equal(starts,2)
  const log=t.mock.method(console,'log',()=>{})
  let now=Date.now()
  t.mock.method(Date,'now',()=>now)
  next.send(JSON.stringify({type:'input_audio_buffer.append',audio}))
  await firstFrame.promise
  now+=317
  next.send(JSON.stringify({type:'input_audio_buffer.append',audio}))
  next.send('{"type":"session.close"}')
  await once(next,'close')
  assert.equal(feeds,3)
  const entries=log.mock.calls.filter(c=>c.arguments[0]==='BOX stream')
  assert.equal(entries.length,1)
  assert.equal(entries[0].arguments[1],'client')
  assert.deepEqual(JSON.parse(entries[0].arguments[2]),{frames:2,maxInputGap:317,maxPending:0,finals:0})
})

test('BOX can wait an hour without ASR, then promote, and silent abandoned sockets expire', {timeout:8000},async t=>{
  const token='d'.repeat(64)
  let starts=0
  const app=gateway({
    token,key:'fake',tts:assert.fail,dsh:assert.fail,
    asr(key,heard,ready) {
      starts++
      queueMicrotask(ready)
      return {feed:assert.fail,close(){}}
    }
  })
  app.listen(0,'127.0.0.1')
  await once(app,'listening')
  t.after(()=>app.close())
  t.mock.timers.enable({apis:['setTimeout','setInterval','Date'],now:1000})
  async function request(ws,obj,expected='standby.ready'){
    ws.send(JSON.stringify(obj))
    assert.equal(JSON.parse((await once(ws,'message'))[0]).type,expected)
  }
  async function park(){
    const ws=new WebSocket('ws://127.0.0.1:'+app.address().port+route,
      {headers:{Authorization:'Bearer '+token}})
    t.after(()=>ws.terminate())
    await once(ws,'open')
    await request(ws,{type:'standby.open'})
    return ws
  }
  const abandoned=await park()
  const closed=once(abandoned,'close')
  for(let i=0;i<7;i++) t.mock.timers.tick(5000)
  await closed
  const box=await park()
  for(let i=0;i<450;i++){
    t.mock.timers.tick(8000)
    await request(box,{type:'standby.check',connect_ms:400,rtt_ms:50})
  }
  assert.equal(starts,0)
  await request(box,{type:'session.create'},'session.created')
  assert.equal(starts,1)
  // The active watchdog must apply again, regardless of prior idle duration.
  const ended=once(box,'close')
  for(let i=0;i<5;i++) t.mock.timers.tick(5000)
  await ended
})
