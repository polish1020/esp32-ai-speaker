// Web Audio plays 24 kHz PCM on the hardware clock. Retire every scheduled
// source on interruption, including buffers whose start time is in the future.
export class Player {
  constructor(ctx, output) {
    this.ctx=ctx
    this.output=output
    this.pending=new Set()
    this.tail=0
  }
  append(encoded) {
    const bytes=Uint8Array.from(atob(encoded), c=>c.charCodeAt(0))
    const samples=new Int16Array(bytes.buffer)
    const buffer=this.ctx.createBuffer(1,samples.length,24000)
    const data=buffer.getChannelData(0)
    for(let i=0;i<data.length;i++) data[i]=samples[i]/32768
    const source=this.ctx.createBufferSource()
    source.buffer=buffer
    source.connect(this.output)
    this.pending.add(source)
    source.onended=()=>{
      source.disconnect()
      this.pending.delete(source)
      if(!this.pending.size) this.drain()
    }
    const now=this.ctx.currentTime
    const when=this.tail>now ? this.tail : now+.065
    source.start(when)
    this.tail=when+buffer.duration
    return (when-now)*1000
  }
  finish(fn) {
    this.callback=fn
    if(!this.pending.size) this.drain()
  }
  drain() {
    const fn=this.callback
    this.callback=null
    fn?.()
  }
  clear() {
    this.callback=null
    for(const source of this.pending) {
      source.onended=null
      source.stop()
      source.disconnect()
    }
    this.pending.clear()
    this.tail=0
  }
}
