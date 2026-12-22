import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { once } from 'node:events'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { WebSocket } from 'ws'
import { gateway, route } from './voice.mjs'
import { labControls, labRoute, ownerLogin } from './voice-lab.mjs'
import { Player } from './lab/playback.js'

test('only wake activates Harness, same-breath question preserved, stop is local',()=>{
  const messages=[],questions=[]
  const controls=labControls({
    heard:(...args)=>questions.push(args),
    interrupt:()=>messages.push('cancel')
  }, type=>messages.push(type))
  controls.heard('你听说过小豆吗？',true,true)
  controls.heard('小豆',false,true)
  assert.deepEqual(messages,[])
  assert.deepEqual(questions,[])
  controls.heard('你好，小豆，为什么下雨？',true,false)
  controls.heard('停一下。',true,true)
  controls.heard('能再说一遍吗？',true,true)
  assert.deepEqual(messages,['lab.awake','cancel','lab.stopped'])
  assert.deepEqual(questions,[['为什么下雨？',true,true],['能再说一遍吗？',true,true]])
})

test('a standalone spoken wake submits exactly one real turn, even after partial recognition',()=>{
  for(const [spoken, expected] of [['小豆。','小豆。'],['你好，小度！','你好，小豆！'],['小豆小豆','小豆小豆']]){
    const events=[]
    const controls=labControls({heard:(...args)=>events.push(args)},type=>events.push(type))
    controls.heard('小',false,true)
    controls.heard('小豆',false,false)
    controls.heard(spoken,true,false)
    assert.deepEqual(events,['lab.awake',[expected,true,true]])
  }
})

test('manual and direct activation stay silent, and a wake with a stop command stays local',()=>{
  const events=[]
  const chat={heard:assert.fail,interrupt:()=>events.push('stop')}
  const manual=labControls(chat,type=>events.push(type))
  manual.wake()
  manual.wake()
  assert.deepEqual(events,['lab.awake'])
  labControls(chat,type=>events.push(type)).heard('小豆，停一下。',true,true)
  assert.deepEqual(events,['lab.awake','lab.awake','stop','lab.stopped'])
})

test('browser requires same origin plus active DSH cookie and shares the hardware slot',async t=>{
  const origin='https://example.test'
  const dsh=createServer((req,res)=>{
    assert.equal(req.url,'/')
    assert.equal(req.headers.host,'example.test')
    assert.equal(req.headers.authorization,undefined)
    res.writeHead(req.headers.cookie==='session=ok'?200:401).end()
  })
  dsh.listen(0,'127.0.0.1')
  await once(dsh,'listening')
  const token='f'.repeat(64)
  let selected
  const app=gateway({token,key:'fake',authorizeLab:ownerLogin(origin,dsh.address().port),
    asr(_,heard,ready){queueMicrotask(ready);return {close(){},feed(){heard('你好',true,true)}}},
    dsh(_,q,cb){queueMicrotask(()=>cb({answer:'早上好'}));return {close(){}}},
    async *tts(_,text,signal,index){selected=index;yield Buffer.alloc(640)}})
  app.listen(0,'127.0.0.1')
  await once(app,'listening')
  t.after(()=>{app.close(); dsh.close()})
  const base='ws://127.0.0.1:'+app.address().port
  const connect=(site=origin,cookie='session=ok',path=labRoute)=>
    new WebSocket(base+path,{origin:site,headers:{host:'example.test',cookie,authorization:'Bearer '+token}})
  await assert.rejects(once(connect('https://evil.example'),'open'),/401/)
  await assert.rejects(once(connect(origin,'session=expired'),'open'),/401/)
  await assert.rejects(once(connect(origin,'session=ok',route),'open'),/401/)
  const ws=connect()
  t.after(()=>ws.terminate())
  await once(ws,'open')
  const device=new WebSocket(base+route,{headers:{authorization:'Bearer '+token}})
  await assert.rejects(once(device,'open'),/409/)
  for(const [type,expected] of [['session.create','session.created'],['lab.wake','lab.awake'],['lab.stop','lab.stopped']]){
    ws.send(JSON.stringify(type==='session.create'?{type,voice:9}:{type}))
    assert.equal(JSON.parse((await once(ws,'message'))[0]).type,expected)
  }
  const audioDone=new Promise(resolve=>ws.on('message',bytes=>{
    if(JSON.parse(bytes).type==='response.output_audio.done')resolve()
  }))
  ws.send(JSON.stringify({type:'input_audio_buffer.append',audio:Buffer.alloc(640).toString('base64')}))
  await audioDone
  assert.equal(selected,9)
  ws.close()
  await once(ws,'close')
})

test('microphone worklet emits 50 little-endian 20 ms frames per second',()=>{
  for(const sampleRate of [16000,44100,48000,96000]){
    const frames=[]
    let C
    runInNewContext(readFileSync(new URL('lab/mic.js',import.meta.url),'utf8'),{
      AudioWorkletProcessor:class{},sampleRate,registerProcessor(name,ctor){C=ctor}
    })
    const node=new C()
    node.port={postMessage:frame=>frames.push(frame)}
    for(let i=0;i<sampleRate;i+=128)
      node.process([[new Float32Array(Math.min(128,sampleRate-i)).fill(.25)]])
    assert.equal(frames.length,50)
    for(const frame of frames) {
      assert.equal(frame.byteLength,640)
      assert.equal(Buffer.from(frame.buffer).readInt16LE(0),8192)
    }
  }
})

test('idle callback waits for last sample, interruption cancels scheduled sources and callbacks',()=>{
  const sources=[]
  const player=new Player({
    currentTime:0,
    createBuffer(_,n,rate){return {duration:n/rate,getChannelData:()=>new Float32Array(n)}},
    createBufferSource(){
      const source={connect(){},disconnect(){},start(t){this.startAt=t},stop(){this.stopped=true}}
      sources.push(source)
      return source
    }
  },{})
  const pcm=Buffer.alloc(3840).toString('base64')
  let idle=0
  player.append(pcm)
  player.append(pcm)
  player.finish(()=>idle++)
  assert.ok(sources[1].startAt>sources[0].startAt)
  sources[0].onended()
  assert.equal(idle,0)
  sources[1].onended()
  assert.equal(idle,1)
  player.append(pcm)
  player.append(pcm)
  player.finish(()=>idle++)
  player.clear()
  assert.equal(idle,1)
  assert.ok(sources.slice(2).every(s=>s.stopped && !s.onended))
})

test('lab only disconnects after an uninterrupted farewell has drained',()=>{
  const source=readFileSync(new URL('./lab/app.js',import.meta.url),'utf8')
    .replace(/^import .*$/gm,'')
  for(const mode of ['finish','speech','button','late speech','progress']) {
    let ended=false, drained, grace
    const node={append(){},classList:{toggle(){},remove(){}},setAttribute(){},removeAttribute(){},
      querySelector:()=>node}
    const player={append:()=>0,finish:fn=>{drained=fn},clear:()=>{drained=null}}
    const s={player,send(){},stream:{getTracks:()=>[{stop(){ended=true}}]}}
    const context={
      s,performance,clearTimeout,setInterval(){},setTimeout(fn){grace=fn},animate(){},
      selectedVoice:()=>({name:'test'}),WebSocket,window:{addEventListener(){}},
      document:{body:node,createElement:()=>node,getElementById:()=>node,
        createTextNode:()=>node,addEventListener(){}}
    }
    runInNewContext(source+'\nlive=s; globalThis.feed=m=>receive(s,m)',context)
    const feed=type=>context.feed({type,response_id:'a',delta:'再见',transcript:'再见。',
      end_session:true,progress:mode==='progress'})
    const asr='conversation.item.input_audio_transcription.'
    feed(asr+'completed')
    assert.equal(ended,false)
    feed('agent.working')
    feed('response.output_text.delta')
    feed('response.output_audio.delta')
    feed('response.output_audio.done')
    assert.equal(ended,false)
    const stale=drained
    if(mode==='button') feed('lab.stopped')
    if(mode==='speech') feed(asr+'started')
    stale()
    if(mode==='late speech') feed(asr+'started')
    grace?.()
    assert.equal(ended,mode==='finish',mode)
  }
})
