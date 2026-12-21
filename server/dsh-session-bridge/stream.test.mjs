import {test} from 'node:test'
import assert from 'node:assert/strict'
import {subscribe} from './stream.mjs'
test('isolates turns, ignores reasoning and tools, resets failed attempts',()=>{
  let handler,active=false
  const agent={ctx:{on(k,cb){handler=cb;return ()=>{handler=null}}}},out=[]
  const s=subscribe(agent,()=>active,v=>out.push(v),true)
  const frame=(kind,chunk,who=agent)=>handler({agent:who,frame:{type:kind,attemptId:'s',chunk}})
  const msg={type:'text-delta',text:'这是一条足够长的测试消息。'}
  frame('start');frame('chunk',msg)
  active=true;frame('start');frame('chunk',msg,{})
  for(const type of ['reasoning-delta','tool-call','tool-call-delta'])frame('chunk',{...msg,type})
  assert.deepEqual(out,[])
  frame('chunk',msg)
  frame('end')
  assert.deepEqual(out,[{delta:msg.text},{reset:true}])
  s.off();assert.equal(handler,null)
})
