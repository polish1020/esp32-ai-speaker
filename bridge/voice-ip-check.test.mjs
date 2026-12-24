import {test} from 'node:test'
import assert from 'node:assert/strict'
import {timing,downsample} from './voice-ip-check.mjs'

test('IP probe preserves 20 ms frames and ignores incomplete sample triples',()=>{
  const raw=Buffer.alloc(960)
  for(let i=0;i<960;i+=2)raw.writeInt16LE(-16384,i)
  const out=downsample(Buffer.concat([raw,Buffer.alloc(4)]))
  assert.equal(out.length,640)
  for(let i=0;i<640;i+=2)assert.equal(out.readInt16LE(i),-16384)
})

test('IP probe reports segment timings, not caption, PCM or credentials',()=>{
  assert.deepEqual(timing({end:500,final:1300,text:2500,pcm:2888,bytes:48000,gap:250,caption:'private'}),
    {asr:800,model:1200,tts:388,total:2388,maxGap:250,audio:1000})
  assert.equal(timing({end:500}).total,null)
})
