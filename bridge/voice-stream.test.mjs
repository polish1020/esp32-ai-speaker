import {test} from 'node:test'
import assert from 'node:assert/strict'
import {EventEmitter} from 'node:events'
import {SpeechLink,unpack,packet} from './voice-stream.mjs'

test('bidirectional TTS reuses transport, rotates session IDs and cancels on interrupt',async()=>{
  let count=0
  const ids=[]
  const link=new SpeechLink('test',(url)=>{
    assert.ok(url.endsWith('/plan/tts/bidirection'))
    count++
    const ws=new EventEmitter()
    const answer=(event,id)=>{
      const data=packet(event,id)
      data[1]=event===352?0xb4:0x94
      queueMicrotask(()=>ws.emit('message',data))
    }
    ws.send=buf=>{
      const event=buf.readUInt32BE(4)
      if(event===1)return answer(50,'connection')
      buf[1]=0x94
      const {id}=unpack(buf)
      if(event===100){ids.push(id);answer(150,id)}
      if(event===200)answer(352,id)
      if(event===102)answer(152,id)
    }
    ws.terminate=()=>ws.emit('close')
    queueMicrotask(()=>ws.emit('open'))
    return ws
  })
  const ctrl=new AbortController()
  for(const q of ['一','二']){
    const arr=await Array.fromAsync(link.speak(q,ctrl.signal))
    assert.equal(arr.length,1)
  }
  assert.equal(count,1)
  assert.notEqual(ids[0],ids[1])
  const reader=link.speak('三',ctrl.signal)
  await reader.next();ctrl.abort()
  await assert.rejects(reader.next())
  await Array.fromAsync(link.speak('四',new AbortController().signal))
  assert.equal(count,2)
  link.close()
  assert.throws(()=>unpack(Buffer.alloc(6)))
})
