import {test} from 'node:test'
import assert from 'node:assert/strict'
import {createServer} from 'node:http'
import {once} from 'node:events'
import {catalog} from './lab/catalog.js'
import {voices} from './voice-volc.mjs'
import {previewHandler,previewPath} from './voice-preview.mjs'

test('published catalog preserves the firmware indices and streaming limits',()=>{
  assert.deepEqual(voices.slice(0,9),['female_xiaohe','female_vv','female_wenrouxiaoya',
    'female_tianmeiyueyue','female_shaoergushi','male_yangguangqingnian',
    'male_wennuanahu','female_lingling','female_tuanzi'].map(s=>'zh_'+s+'_uranus_bigtts'))
  assert.equal(catalog.length,473)
  assert.equal(catalog.filter(v=>v.oneWay).length,27)
  assert.equal(catalog.filter(v=>v.language==='中文').length,283)
  for(const v of catalog){
    assert.equal(v.id,voices[v.index])
    assert.match(v.id,/^[a-zA-Z0-9_-]+$/)
    assert.ok(v.name && v.language)
  }
})

test('preview rejects unauthorized and oversized inputs, bounds calls, returns only PCM',async t=>{
  let calls=0, closes=0
  const serve=previewHandler({
    authorizeLab:req=>req.headers.cookie==='owner',
    makeLink:()=>({
      async *speak(text,signal,voice){
        assert.equal(voice,9)
        assert.equal(text,'你好')
        assert.ok(!signal.aborted)
        calls++
        yield Buffer.from([3,5])
        yield Buffer.from([7,9])
      }, close(){closes++}
    })
  })
  const server=createServer(serve).listen(0,'127.0.0.1')
  await once(server,'listening')
  t.after(()=>server.close())
  const post=(voice,text,cookie='owner')=>fetch('http://127.0.0.1:'+server.address().port+previewPath,{
    method:'POST',headers:{'Content-Type':'application/json',cookie},body:JSON.stringify({voice,text})})
  assert.equal((await post(9,'你好','guest')).status,401)
  for (const bad of [-1,null,473,'__proto__','9',1.1])
    assert.equal((await post(bad,'你好')).status,400)
  assert.equal((await post(9,' ')).status,400)
  assert.equal((await post(9,'a'.repeat(121))).status,400)
  assert.equal((await post(9,'a'.repeat(3000))).status,413)
  assert.equal(calls,0)
  const r=await post(9,' 你好 ')
  assert.equal(r.status,200)
  assert.equal(r.headers.get('X-Sample-Rate'),'24000')
  assert.deepEqual([...new Uint8Array(await r.arrayBuffer())],[3,5,7,9])
  assert.equal((await post(9,'你好')).status,429)
  assert.equal(calls,1)
  assert.equal(closes,1)
})
