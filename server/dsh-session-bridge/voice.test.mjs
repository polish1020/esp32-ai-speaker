import {test} from 'node:test'
import assert from 'node:assert/strict'
import {parseAnswer, voiceTurn} from './voice.mjs'

const q={id:'activity',question:'去哪儿？',options:[{label:'爬山'},{label:'逛博物馆'}]}
test('choice by ordinal, name, multiple selections, skip and free response',()=>{
 for (const word of ['选第二个','第二项。','我选逛博物馆','选2','选择第二个'])
   assert.deepEqual(parseAnswer(q,word).selected,['逛博物馆'])
 assert.deepEqual(parseAnswer({...q,multiSelect:true},'选一和二').selected,['爬山','逛博物馆'])
 assert.deepEqual(parseAnswer(q,'跳过').selected,[])
 assert.equal(parseAnswer({id:'city'},'杭州。').custom,'杭州')
 assert.throws(()=>parseAnswer(q,'取消'),/cancelled/)
 for(const x of ['好','第三个','好吧','1和2','这个'])assert.equal(parseAnswer(q,x),null)
})
function setup(t){
 const handlers={},agent={session:{},ctx:{on(name,fn){handlers[name]=fn;return ()=>delete handlers[name]}}}
 const log=[]
 const answers=['选第二个']
 const stop=voiceTurn(agent,'mic',{signal:new AbortController().signal,question:'天气',progress:l=>log.push(l),ask:async l=>{log.push(l);return answers.shift()},cancel:()=>log.push('cancel')})
 t.after(stop)
 const event=(type,data,s=agent.session)=>handlers['session/event'](s,{type,data})
 const prompt=(id,s)=>event('user/message',{source:{kind:'user',rpcId:id}},s)
 const ask=(question=q,who=agent)=>handlers['user-questions/request']({agent:who,questions:[question]},()=> 'web')
 return {handlers,agent,log,answers,stop,event,prompt,ask}
}
test('other session and web requests stay with DSH',async t=>{
 const {log,stop,handlers,prompt,ask}=setup(t)
 prompt('mic',{})
 assert.equal(await ask(),'web')
 prompt('browser')
 assert.equal(await ask(),'web')
 assert.equal(log.length,0)
 stop()
 assert.deepEqual(Object.keys(handlers),[])
})
test('voice only during its own turn, never claim approvals or plan reviews',async t=>{
 const {prompt,ask,log,event}=setup(t)
 prompt('mic')
 assert.equal(await ask(q,{}),'web')
 for(const kind of ['approval','plan-review'])assert.equal(await ask({...q,intent:{kind}}),'web')
 assert.equal(log.length,2)
 assert.deepEqual((await ask()).answers,[{id:q.id,selected:['逛博物馆']}])
 event('turn/end',{})
 assert.equal(await ask(),'web')
})
test('unexpected web input stops voice routing before question',async t=>{
 const {prompt,ask,log}=setup(t)
 prompt('mic');prompt('web')
 assert.equal(await ask(),'web')
 assert.deepEqual(log,[])
})
test('no guessing after two unrecognized choices',async t=>{
 const {prompt,ask,log,answers}=setup(t)
 answers.splice(0,1,'听不懂','第四个')
 prompt('mic')
 await assert.rejects(ask(),/unrecognized/)
 assert.equal(log.at(-1),'cancel')
})
test('progress is scoped, sanitized, deduplicated and cancelled on final response',t=>{
 t.mock.timers.enable({apis:['setTimeout','setInterval']})
 const {prompt,event,log}=setup(t)
 prompt('mic')
 const tool={name:'web_fetch',arguments:{url:'https://example.org/?private=sensitive'}}
 event('tool/call',tool,{})
 t.mock.timers.tick(3000)
 assert.deepEqual(log,[])
 event('tool/call',tool)
 event('tool/call',tool)
 t.mock.timers.tick(2300)
 assert.deepEqual(log,['正在查天气。'])
 event('tool/call',{name:'bash'})
 event('turn/end',{})
 t.mock.timers.tick(12000)
 assert.deepEqual(log,['正在查天气。'])
})
