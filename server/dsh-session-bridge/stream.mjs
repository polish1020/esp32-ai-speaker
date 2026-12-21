// Only the visible text of the owning turn. No reasoning, arguments or tool output.
export function subscribe(agent,eligible,emit,voice){
  let attempt, sent=false, total=0, pending=''
  const reset=()=>{
    if(sent)emit({reset:true})
    sent=false;pending='';attempt=undefined
  }
  const off=agent.ctx.on('agent/assistant-stream',({agent:source,frame})=>{
    if(source!==agent||!eligible())return
    if(frame.type==='start'){reset();attempt=frame.attemptId;return}
    if(!attempt||attempt!==frame.attemptId)return
    if(frame.type==='end'){
      if(frame.outcome?.eventType!=='assistant/message')reset()
      return
    }
    const part=frame.chunk
    if(part?.type!=='text-delta'||typeof part.text!=='string'||!part.text)return
    if((total+=part.text.length)>12000)return
    if(!voice){emit({delta:part.text});sent=true;return}
    pending+=part.text
    // End a short first phrase quickly. Later, prefer longer units for smooth playback.
    while(pending){
      const target=sent?90:10, max=sent?150:34
      const chars=Array.from(pending)
      let cut=chars.findIndex((c,i)=>i+1>=target&&/[。！？；，、,!?\n]/u.test(c))+1
      if(!cut&&chars.length<max)return
      cut=Math.min(cut||max,max)
      const delta=chars.slice(0,cut).join('')
      pending=chars.slice(cut).join('')
      if(delta){emit({delta});sent=true}
    }
  })
  return {off,reset}
}
