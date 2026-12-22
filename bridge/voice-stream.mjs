// One connection per device, one Volcengine session per utterance.
import {catalog} from './lab/catalog.js'
import {randomUUID} from 'node:crypto'
import {WebSocket} from 'ws'
import {voices,synthesis} from './voice-volc.mjs'
const url='wss://openspeech.bytedance.com/api/v3/plan/tts/bidirection'
function u32(n) { const b=Buffer.alloc(4);b.writeUInt32BE(n);return b }
function field(b){return Buffer.concat([u32(b.length),b])}
export function packet(event,id='',params) {
  const data=Buffer.from(JSON.stringify(params?{event,req_params:params}:{}))
  return Buffer.concat([Buffer.from([17,20,16,0]),u32(event),id?field(Buffer.from(id)):Buffer.alloc(0),field(data)])
}
export function unpack(b) {
  if(b.length<16||b[0]!==17||![9,11].includes(b[1]>>4)||!(b[1]&4))throw Error('TTS_FRAME')
  const event=b.readUInt32BE(4), offset=12+b.readUInt32BE(8)
  if(offset+4>b.length||b.readUInt32BE(offset)!==b.length-offset-4) throw Error('TTS_SIZE')
  return {event,id:b.toString('utf8',12,offset),data:b.subarray(offset+4)}
}
export class SpeechLink {
  constructor(key,connect=(url,opts)=>new WebSocket(url,opts)) {
    this.key=key;this.connect=connect
  }
  close() {
    const link=this.link
    this.link=undefined
    link?.ws.terminate()
  }
  async warm() {
    if(this.link)return this.link.ready
    const ws=this.connect(url,{headers:{'X-Api-Key':this.key,'X-Api-Resource-Id':'seed-tts-2.0',
      'X-Api-Connect-Id':randomUUID()},perMessageDeflate:false,handshakeTimeout:4000,maxPayload:2097152})
    const link=this.link={ws,queue:[],bytes:0}
    const lost=()=>{
      if(this.link===link)this.link=undefined
      link.lost=true
      link.wake?.()
    }
    ws.on('open',()=>ws.send(packet(1)))
    ws.on('error',lost).on('close',lost)
    ws.on('message',bytes=>{
      try{
        const frame=unpack(bytes)
        if((link.bytes+=frame.data.length)>12582912||link.queue.length>=4096) throw Error('TTS_QUEUE')
        link.queue.push(frame);link.wake?.()
      }catch{lost();ws.terminate()}
    })
    link.ready=this.read(link,5000).then(({event})=>{
      if(event!==50)throw Error('TTS_AUTH')
      return link
    }).catch(e=>{ws.terminate();lost();throw e})
    return link.ready
  }
  async read(link,ms=10000) {
    if(!link.lost&&!link.queue.length)await new Promise(resolve=>{
      const timer=setTimeout(resolve,ms)
      link.wake=()=>{clearTimeout(timer);resolve()}
    })
    link.wake=null
    const msg=link.queue.shift()
    if(!msg)throw Error('TTS_CLOSED')
    link.bytes-=msg.data.length
    return msg
  }
  async *speak(text,signal,index=8) {
    if(!voices[index])throw Error('INVALID_VOICE')
    // One active generator per link. On barge-in retire the transport and any late frames.
    if(catalog[index].oneWay) {
      yield* synthesis(this.key,text,signal,index)
      return
    }
    let emitted=false
    const cancel=()=>this.close()
    signal.throwIfAborted()
    signal.addEventListener('abort',cancel,{once:true})
    try{
      const link=await this.warm()
      signal.throwIfAborted()
      const id=randomUUID()
      const params={speaker:voices[index],audio_params:{format:'pcm',sample_rate:24000},
        additions:JSON.stringify({context_texts:['请像在家里和好朋友聊天一样，声音温暖，带一点笑意，语气活泼自然，有轻重和停顿。']})}
      link.ws.send(packet(100,id,params))
      const first=await this.read(link)
      if(first.event!==150||first.id!==id)throw Error('TTS_SESSION')
      for(const part of text.match(/[\s\S]{1,48}/gu)??[])link.ws.send(packet(200,id,{...params,text:part}))
      link.ws.send(packet(102,id))
      for(;;){
        const {event,id:session,data}=await this.read(link)
        signal.throwIfAborted()
        if(id!==session||event===153||event===151)throw Error('TTS_SESSION')
        if(event===152){if(!emitted)throw Error('TTS_EMPTY');return}
        if(event===352&&data.length){
          if(data.length%2)throw Error('TTS_AUDIO')
          emitted=true;yield data
        }
      }
    }catch(e){
      if(signal.aborted)throw e
      this.close()
      if(emitted)throw e
      console.warn('TTS fallback',e.message?.startsWith('TTS_')?e.message:'transport')
      yield* synthesis(this.key,text,signal,index)
    }finally{signal.removeEventListener('abort',cancel)}
  }
}
