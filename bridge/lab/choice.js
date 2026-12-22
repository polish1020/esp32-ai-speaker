import { catalog } from './catalog.js'
const key='xiaodou.lab.voice'
export function selectedVoice(){
  try {
    const id=localStorage.getItem(key)
    return catalog.find(v=>v.id===id) ?? catalog[8]
  } catch { return catalog[8] }
}
export function selectVoice(v){
  localStorage.setItem(key,v.id)
}
