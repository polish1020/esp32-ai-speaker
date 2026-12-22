// Integrate over fractional input samples, including 44.1 and 48 kHz devices.
// Emit exactly one mono PCM16 frame every 20 ms of captured audio.
class Mic extends AudioWorkletProcessor {
  constructor() {
    super()
    this.remaining = this.ratio = sampleRate / 16000
    this.sum = this.index = 0
    this.frame = new Int16Array(320)
  }
  process(inputs) {
    const samples = inputs[0]?.[0]
    if (!samples) return true
    for (let i=0; i<samples.length; i++) {
      let weight = 1
      while (weight > 1e-8) {
        const n = Math.min(this.remaining, weight)
        this.sum += n * samples[i]
        this.remaining -= n
        weight -= n
        if (this.remaining < 1e-8) {
          this.frame[this.index++] = Math.max(-32768, Math.min(32767, Math.round(this.sum*32768/this.ratio)))
          this.sum = 0
          this.remaining = this.ratio
          if (this.index === 320) {
            this.port.postMessage(this.frame, [this.frame.buffer])
            this.frame = new Int16Array(320)
            this.index = 0
          }
        }
      }
    }
    return true
  }
}
registerProcessor('box-mic', Mic)
