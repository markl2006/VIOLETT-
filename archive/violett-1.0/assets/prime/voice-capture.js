// Keep the render thread light and batch transfers to the page. The output is silent.
class PrimeVoiceCapture extends AudioWorkletProcessor {
    constructor(options) {
        super();
        this.limit = options.processorOptions.limit;
        this.received = 0;
        this.batch = new Float32Array(4096);
        this.length = 0;
        this.port.onmessage = (event) => {
            if (event.data === 'flush') {
                this.flush();
                this.port.postMessage('flushed');
            }
        };
    }

    flush() {
        if (!this.length) return;
        const samples = this.length === this.batch.length ? this.batch : this.batch.slice(0, this.length);
        this.port.postMessage(samples, [samples.buffer]);
        this.batch = new Float32Array(4096);
        this.length = 0;
    }

    process(inputs) {
        const samples = inputs[0]?.[0];
        if (!samples || this.received >= this.limit) return true;
        const count = Math.min(samples.length, this.limit - this.received);
        for (let index = 0; index < count; index++) {
            this.batch[this.length++] = samples[index];
            if (this.length === this.batch.length) this.flush();
        }
        this.received += count;
        if (this.received === this.limit) {
            this.flush();
            this.port.postMessage('limit');
        }
        return true;
    }
}

registerProcessor('prime-voice-capture', PrimeVoiceCapture);
