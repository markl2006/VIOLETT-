const SAMPLE_RATE = 16000;
const MAX_SECONDS = 55;
let context;
let workletLoaded;

export async function openAudio() {
    if (!context || context.state === 'closed') {
        const AudioContext = window.AudioContext || window.webkitAudioContext;
        if (!AudioContext) throw new Error('Audio is unavailable in this browser.');
        context = new AudioContext();
        workletLoaded = undefined;
    }
    if (context.state !== 'running') {
        let timeout;
        try {
            await Promise.race([
                context.resume(),
                new Promise((_, reject) => {
                    timeout = setTimeout(() => reject(new Error('The browser paused audio. Try the control again.')), 2500);
                }),
            ]);
        } finally {
            clearTimeout(timeout);
        }
    }
    return context;
}

function createAnalyser(audio) {
    const analyser = audio.createAnalyser();
    analyser.fftSize = 256;
    return analyser;
}

function encodePcm(chunks, sourceRate, count) {
    const pcm = new ArrayBuffer(Math.floor(count * SAMPLE_RATE / sourceRate) * 2);
    const output = new DataView(pcm);
    const samples = new Float32Array(count);
    let sampleOffset = 0;
    for (const chunk of chunks) {
        samples.set(chunk, sampleOffset);
        sampleOffset += chunk.length;
    }
    const ratio = sourceRate / SAMPLE_RATE;
    for (let index = 0; index < output.byteLength / 2; index++) {
        const start = Math.floor(index * ratio);
        const end = Math.min(count, Math.max(start + 1, Math.floor((index + 1) * ratio)));
        let sum = 0;
        for (let sample = start; sample < end; sample++) sum += samples[sample];
        const value = Math.max(-1, Math.min(1, sum / (end - start)));
        output.setInt16(index * 2, Math.round(value * (value < 0 ? 32768 : 32767)), true);
    }
    return pcm;
}

export async function captureMicrophone(audio, onLimit, onDisconnect) {
    if (!navigator.mediaDevices?.getUserMedia || !audio.audioWorklet) {
        throw new Error('Microphone capture requires a browser with Web Audio on the Windows host or a private HTTPS connection.');
    }
    if (!workletLoaded) {
        workletLoaded = audio.audioWorklet.addModule('/prime-assets/voice-capture.js').catch((error) => {
            workletLoaded = undefined;
            throw error;
        });
    }
    await workletLoaded;
    const stream = await navigator.mediaDevices.getUserMedia({
        video: false,
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    const tracks = stream.getAudioTracks();
    let source;
    let analyser;
    let processor;
    let silent;
    let finished = false;
    let flush;
    let flushTimeout;
    let deadline;
    const chunks = [];
    let count = 0;

    function close() {
        if (finished) return;
        finished = true;
        clearTimeout(deadline);
        clearTimeout(flushTimeout);
        flush?.();
        for (const track of tracks) {
            track.removeEventListener('ended', onDisconnect);
            track.stop();
        }
        source?.disconnect();
        analyser?.disconnect();
        processor?.disconnect();
        silent?.disconnect();
        processor?.port.close();
    }

    try {
        source = audio.createMediaStreamSource(stream);
        analyser = createAnalyser(audio);
        processor = new AudioWorkletNode(audio, 'prime-voice-capture', {
            numberOfInputs: 1,
            numberOfOutputs: 1,
            channelCount: 1,
            channelCountMode: 'explicit',
            processorOptions: { limit: Math.floor(audio.sampleRate * MAX_SECONDS) },
        });
        silent = audio.createGain();
        silent.gain.value = 0;
        source.connect(analyser).connect(processor).connect(silent).connect(audio.destination);
        processor.port.onmessage = (event) => {
            if (event.data === 'flushed') {
                flush?.();
            } else if (event.data === 'limit') {
                onLimit();
            } else if (event.data instanceof Float32Array) {
                chunks.push(event.data);
                count += event.data.length;
            }
        };
        deadline = setTimeout(onLimit, MAX_SECONDS * 1000 + 200);
        for (const track of tracks) track.addEventListener('ended', onDisconnect, { once: true });
        return {
            analyser,
            close,
            async stop() {
                if (!finished) {
                    clearTimeout(deadline);
                    await new Promise((resolve) => {
                        flush = resolve;
                        flushTimeout = setTimeout(resolve, 500);
                        processor.port.postMessage('flush');
                    });
                    close();
                }
                if (count < audio.sampleRate * .16) throw new Error('The recording was too short. Try again after speaking.');
                return encodePcm(chunks, audio.sampleRate, count);
            },
        };
    } catch (error) {
        close();
        throw error;
    }
}

export async function playWave(audio, bytes, onEnd) {
    const buffer = await audio.decodeAudioData(bytes);
    const source = audio.createBufferSource();
    const analyser = createAnalyser(audio);
    source.buffer = buffer;
    source.connect(analyser).connect(audio.destination);
    function disconnect() {
        source.disconnect();
        analyser.disconnect();
    }
    source.onended = () => {
        disconnect();
        onEnd();
    };
    return {
        analyser,
        start: () => source.start(),
        stop() {
            source.onended = null;
            try {
                source.stop();
            } catch {
                // The caller can cancel before scheduling playback.
            }
            disconnect();
        },
    };
}

export function audioLevels(analyser, samples, bands) {
    analyser.getFloatTimeDomainData(samples);
    return Array.from({ length: bands }, (_, band) => {
        const start = Math.floor(band * samples.length / bands);
        const end = Math.floor((band + 1) * samples.length / bands);
        let squareSum = 0;
        for (let index = start; index < end; index++) squareSum += samples[index] ** 2;
        const rms = Math.sqrt(squareSum / (end - start));
        return Math.min(1, .15 + rms * 4.6);
    });
}
