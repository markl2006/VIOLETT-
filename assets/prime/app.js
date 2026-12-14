import { audioLevels, captureMicrophone, openAudio, playWave } from './audio.js';
import { renderMarkdown } from './markdown.js';

const byId = (id) => document.getElementById(id);
const apiRoot = '/api/prime';
const mobile = matchMedia('(max-width: 760px)');
const touchKeyboard = matchMedia('(pointer: coarse)');
const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
const messages = byId('messages');
const scrollpane = byId('scrollpane');
const prompt = byId('prompt');
const dialog = byId('devices-dialog');
const wave = byId('waveform');
const bands = [...wave.children];
const waveSamples = new Float32Array(256);
const gpuViews = {
    active: { status: 'GPU active', action: 'Pause GPU' },
    pausing: { status: 'GPU pausing', action: 'Pausing GPU…' },
    paused: { status: 'GPU paused', action: 'Resume GPU' },
    resuming: { status: 'GPU resuming', action: 'Resuming GPU…' },
    pause_failed: { status: 'GPU pause failed', action: 'Retry GPU pause' },
};

const state = {
    session: null,
    host: null,
    online: false,
    connecting: false,
    selected: null,
    thread: null,
    historyClosed: mobile.matches,
    history: [],
    stream: null,
    starting: false,
    settling: false,
    cancelling: false,
    voice: null,
    playback: null,
    gpuChange: null,
    follow: true,
};
const drafts = new Map();
const articles = new Map();
const liveSources = new Map();
const unconfirmed = new Map();
let noticeAction;
let noticeRequest;
let lastPoll = 0;
let lastHistoryPoll = 0;
let renderFrame;
let audioFrame;
let activeAnalyser;
let lastWaveUpdate = 0;
let currentAction;
let historyRefresh;
let listSignature = '';
let threadLoad = 0;
let replayAvailable;
let polling = false;
let gpuRevision = 0;

bands.forEach((band, index) => band.style.setProperty('--step', index));

class ApiError extends Error {
    constructor(message, status) {
        super(message);
        this.status = status;
    }
}

async function api(path, { method = 'GET', json, pcm, timeout = 12000, signal, format = 'json' } = {}) {
    const controller = new AbortController();
    const cancelled = () => controller.abort();
    if (signal?.aborted) cancelled();
    signal?.addEventListener('abort', cancelled, { once: true });
    let timedOut = false;
    const timer = setTimeout(() => {
        timedOut = true;
        controller.abort();
    }, timeout);
    const headers = {};
    if (json !== undefined) headers['Content-Type'] = 'application/json';
    if (pcm !== undefined) headers['Content-Type'] = 'application/octet-stream';
    try {
        const response = await fetch(`${apiRoot}${path}`, {
            method, headers, cache: 'no-store', credentials: 'same-origin', signal: controller.signal,
            body: json === undefined ? pcm : JSON.stringify(json),
        });
        if (!response.ok) {
            if (response.status === 401) queueMicrotask(refreshConnection);
            const data = await response.json().catch(() => ({}));
            throw new ApiError(typeof data.detail === 'string' ? data.detail : `Prime returned an error (${response.status}).`, response.status);
        }
        if (response.status === 204) return null;
        return format === 'arrayBuffer' ? await response.arrayBuffer() : await response.json();
    } catch (error) {
        if (timedOut) throw new ApiError('The Windows host did not answer in time.');
        if (error instanceof TypeError) throw new ApiError('The Windows host could not be reached.');
        throw error;
    } finally {
        clearTimeout(timer);
        signal?.removeEventListener('abort', cancelled);
    }
}

function setText(id, value) {
    const node = byId(id);
    if (node.textContent !== value) node.textContent = value;
}

function showNotice(message, action, label = 'Retry', requestId = null) {
    noticeAction = action;
    noticeRequest = requestId;
    setText('notice-text', message || '');
    byId('notice').hidden = !message;
    byId('notice-action').hidden = !action;
    setText('notice-action', label);
}

function formError(id, message) {
    setText(id, message ?? '');
    byId(id).hidden = !message;
}

function historyKey() {
    return state.selected ?? '';
}

function rememberedThread() {
    try { return sessionStorage.getItem('violett:selected'); } catch { return null; }
}

function rememberThread() {
    try {
        if (state.selected) sessionStorage.setItem('violett:selected', state.selected);
        else sessionStorage.removeItem('violett:selected');
    } catch {
        // The workspace also works when browser storage is disabled.
    }
}

function threadPath(id) {
    return `/conversations/${encodeURIComponent(id)}`;
}

function updateHistoryPanel() {
    byId('shell').classList.toggle('history-closed', state.historyClosed);
    byId('history-toggle').setAttribute('aria-expanded', String(!state.historyClosed));
    byId('history-backdrop').hidden = state.historyClosed || !mobile.matches;
}

function setHistoryClosed(closed) {
    state.historyClosed = closed;
    updateHistoryPanel();
}

function audioWave(analyser) {
    if (analyser === activeAnalyser) return;
    activeAnalyser = analyser;
    cancelAnimationFrame(audioFrame);
    bands.forEach((band) => band.style.removeProperty('--height'));
    if (!activeAnalyser) return;
    function update(now) {
        if (!activeAnalyser) return;
        const interval = reducedMotion.matches ? 180 : 42;
        if (now - lastWaveUpdate >= interval) {
            lastWaveUpdate = now;
            const heights = audioLevels(activeAnalyser, waveSamples, bands.length);
            bands.forEach((band, index) => band.style.setProperty('--height', heights[index].toFixed(2)));
        }
        audioFrame = requestAnimationFrame(update);
    }
    audioFrame = requestAnimationFrame(update);
}

function activeTurn() {
    if (state.stream?.conversation === state.selected) return state.stream.done ? null : state.stream;
    if (!state.thread?.active_request_id) return null;
    return { requestId: state.thread.active_request_id, attempt: state.thread.active_attempt ?? 1 };
}

function gpuMode() {
    return state.host?.gpu_state ?? 'active';
}

function gpuBlocksInput() {
    return Boolean(state.gpuChange) || gpuMode() !== 'active';
}

function applyHostStatus(host) {
    state.host = host;
    if (gpuBlocksInput() && state.voice) closeCapture();
}

function renderGpuControl(mode, online, stopping) {
    const available = state.session?.authenticated && state.session.local && state.host?.gpu_control;
    byId('gpu-panel').hidden = !available;
    const view = gpuViews[mode] ?? gpuViews.active;
    const transition = mode === 'pausing' || mode === 'resuming';
    const pending = state.gpuChange;
    byId('gpu-toggle').disabled = !available || !online || stopping || transition || Boolean(pending);
    setText('gpu-toggle', pending ? gpuViews[pending.paused ? 'pausing' : 'resuming'].action : view.action);
    byId('gpu-status').dataset.state = mode;
    setText('gpu-status', view.status);
}

async function toggleGpu() {
    if (byId('gpu-toggle').disabled) return;
    const change = { paused: gpuMode() !== 'paused', deviceId: state.session.device.id };
    const isCurrent = () => state.gpuChange === change && state.session?.device?.id === change.deviceId;
    state.gpuChange = change;
    gpuRevision += 1;
    if (state.voice) closeCapture();
    else updateControls();
    try {
        const host = await api('/gpu', { method: 'POST', json: { paused: change.paused } });
        if (isCurrent()) {
            gpuRevision += 1;
            applyHostStatus(host);
        }
    } catch (error) {
        if (isCurrent()) {
            showNotice(error.message);
            await refreshConnection();
        }
    } finally {
        if (isCurrent()) {
            state.gpuChange = null;
            updateControls();
        }
    }
}

function updateControls() {
    const loggedIn = Boolean(state.session?.authenticated);
    const online = navigator.onLine && state.online;
    const stopping = state.host?.accepting_requests === false;
    const mode = gpuMode();
    const gpuBlocked = gpuBlocksInput();
    const ready = loggedIn && online && Boolean(state.host?.inference_ready) && !stopping && !gpuBlocked;
    const voiceReady = online && Boolean(state.host?.asr_ready ?? state.host?.voice_ready);
    const playbackReady = online && Boolean(state.host?.tts_ready ?? state.host?.voice_ready);
    const micActive = Boolean(state.voice);
    const recording = state.voice?.phase === 'recording';
    const micWaiting = state.voice?.phase === 'permission';
    const speaking = Boolean(state.playback?.audio);
    const turn = activeTurn();
    const pendingHere = Boolean(turn);
    const working = state.stream || pendingHere || state.starting || state.settling;
    const processingVoice = state.voice?.phase === 'transcribing';
    const gpuSuspended = loggedIn && mode !== 'active' && !stopping;
    byId('connection-dot').dataset.state = !online ? 'offline' : ready || gpuSuspended ? 'ready' : 'degraded';
    let connectionLabel = 'Windows host starting';
    if (!online) connectionLabel = 'Host offline';
    else if (!loggedIn) connectionLabel = 'Pair this browser';
    else if (stopping) connectionLabel = 'Windows host stopping';
    else if (ready) connectionLabel = 'Windows host ready';
    else if (gpuSuspended || state.gpuChange) connectionLabel = 'Windows host online';
    setText('connection-label', connectionLabel);
    renderGpuControl(mode, online, stopping);

    let waveform = 'idle';
    let activity = '';
    if (!online) waveform = 'offline';
    if (online && (recording || speaking || working || processingVoice || state.playback)) waveform = 'thinking';
    if (speaking) {
        waveform = 'speaking';
        activity = 'Speaking';
    }
    if (recording) {
        waveform = 'listening';
        activity = 'Recording · tap to send';
    } else if (micWaiting) activity = 'Waiting for microphone';
    else if (processingVoice) activity = 'Transcribing';
    else if (!activity && state.playback) activity = 'Preparing audio';
    else if (!activity && (state.cancelling || turn?.cancelOnAccept)) activity = 'Stopping reply';
    else if (!activity && working) activity = pendingHere || state.starting || state.settling ? 'Generating reply' : 'Reply in another conversation';
    else if (!activity && loggedIn && !online) activity = 'Reconnecting to host';
    else if (!activity && loggedIn && state.host && !ready) {
        if (stopping) activity = 'Host is shutting down';
        else if (gpuBlocked) activity = mode === 'active' ? 'Requesting GPU pause' : (gpuViews[mode] ?? gpuViews.active).status;
        else if (state.host.gpu_available === false) activity = 'GPU unavailable';
        else activity = state.host.stage === 'inference_unavailable' ? 'Inference unavailable' : 'Model warming up';
    }
    wave.dataset.state = waveform;
    audioWave(recording ? state.voice.capture.analyser : state.playback?.audio?.analyser);
    setText('activity', activity);

    const mic = byId('microphone');
    const canRecord = Boolean(navigator.mediaDevices?.getUserMedia);
    mic.disabled = processingVoice || (!micActive && (!ready || !voiceReady || !canRecord || state.starting ||
        (state.selected && !state.thread) || (working && !pendingHere)));
    mic.setAttribute('aria-pressed', String(recording || micWaiting));
    const micLabel = recording ? 'Send voice message' : micWaiting ? 'Cancel microphone request' : 'Start recording';
    mic.setAttribute('aria-label', micLabel);
    mic.title = gpuBlocked ? 'Microphone requires an active GPU' : !canRecord ? 'Microphone requires a secure browser connection' :
        !voiceReady && !micActive ? 'Voice unavailable on host' : micLabel;
    byId('stop-audio').hidden = !state.playback;
    if (playbackReady !== replayAvailable) {
        replayAvailable = playbackReady;
        for (const article of articles.values()) article.querySelector('[data-action="play"]').disabled = !playbackReady;
    }
    byId('stop-reply').hidden = !pendingHere;
    byId('stop-reply').disabled = state.cancelling || !online || Boolean(turn?.cancelOnAccept);
    byId('send').hidden = pendingHere;
    byId('send').disabled = !ready || Boolean(working) || micActive || !prompt.value.trim() ||
        Boolean(state.selected && !state.thread) || Boolean(state.thread?.pending_action);
    byId('new-chat').disabled = state.starting;
    byId('history-toggle').disabled = !loggedIn;
    byId('cloud-control').hidden = !state.host?.cloud_available;
    byId('cloud-opt-in').disabled = !ready || Boolean(working || micActive);
    if (!state.host?.cloud_available) byId('cloud-opt-in').checked = false;
    const retry = messages.querySelector('[data-action="retry"]:not([hidden])');
    if (retry) retry.disabled = !ready || Boolean(working) || micActive || Boolean(state.thread?.pending_action);
    if (dialog.open) renderHostDetails();
}

function setOffline() {
    state.online = false;
    state.host = null;
    updateControls();
    if (!state.session) {
        setText('loading-text', 'The Windows host is unavailable. Retrying…');
        byId('connect-retry').hidden = false;
    }
}

function showAccess() {
    const session = state.session;
    const loggedIn = Boolean(session?.authenticated);
    byId('shell').hidden = !loggedIn;
    byId('access').hidden = !session || loggedIn;
    byId('loading').hidden = Boolean(session);
    if (loggedIn) {
        setText('device-label', session.device?.name || 'This browser');
    } else if (session) {
        const local = Boolean(session.local);
        byId('pairing-field').hidden = local;
        byId('pairing-code').required = !local;
        setText('access-heading', local ? 'Set up this browser' : 'Pair this browser');
        setText('access-description', local ? 'Give this browser a name to start using Prime on this PC.' : 'Enter a pairing code from VIOLETT on the Windows host.');
        byId('device-name').placeholder = local ? 'e.g. Windows desktop' : 'e.g. My Mac';
    }
    updateControls();
}

function clearPrivateView() {
    if (dialog.open) dialog.close();
    state.stream?.controller.abort();
    state.stream = null;
    closeCapture();
    stopPlayback();
    state.thread = null;
    state.selected = null;
    state.history = [];
    state.host = null;
    state.gpuChange = null;
    gpuRevision += 1;
    drafts.clear();
    liveSources.clear();
    unconfirmed.clear();
    prompt.value = '';
    rememberThread();
    showNotice();
    renderHistory();
    renderThread();
}

async function refreshConnection() {
    if (state.connecting || !navigator.onLine) return;
    state.connecting = true;
    let statusRevision;
    try {
        const session = await api('/session', { timeout: 5500 });
        const loggedIn = Boolean(session.authenticated);
        const sameDevice = loggedIn && state.session?.device?.id === session.device?.id;
        if (state.session?.authenticated && !sameDevice) clearPrivateView();
        state.session = session;
        state.online = true;
        showAccess();
        if (!loggedIn) return;
        statusRevision = gpuRevision;
        const status = await api('/status', { timeout: 5500 });
        if (statusRevision === gpuRevision && state.session?.device?.id === session.device?.id) applyHostStatus(status);
        if (!sameDevice) {
            await refreshHistory();
            const saved = rememberedThread();
            if (saved) await selectConversation(saved);
        }
    } catch (error) {
        if (statusRevision !== undefined && statusRevision !== gpuRevision && error.status !== 401) return;
        if (error.status === 401) {
            clearPrivateView();
            state.session = null;
            setTimeout(refreshConnection, 250);
            showAccess();
        } else {
            setOffline();
        }
    } finally {
        state.connecting = false;
        updateControls();
    }
}

function icon(id) {
    const namespace = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(namespace, 'svg');
    const use = document.createElementNS(namespace, 'use');
    svg.setAttribute('class', 'icon');
    svg.setAttribute('aria-hidden', 'true');
    use.setAttribute('href', `#icon-${id}`);
    svg.append(use);
    return svg;
}

function title(record) {
    return record.title || 'New conversation';
}

function renderHistory() {
    const signature = JSON.stringify([state.selected, state.history.map((item) => [item.id, item.title])]);
    if (signature !== listSignature) {
        listSignature = signature;
        const focus = document.activeElement?.dataset?.conversation;
        const list = byId('conversation-list');
        const items = document.createDocumentFragment();
        for (const item of state.history) {
            const button = document.createElement('button');
            button.className = 'conversation-link';
            button.type = 'button';
            button.dataset.conversation = item.id;
            button.title = title(item);
            if (item.id === state.selected) button.setAttribute('aria-current', 'true');
            const label = document.createElement('span');
            label.className = 'conversation-title';
            label.textContent = title(item);
            button.append(icon('chat'), label);
            items.append(button);
        }
        list.replaceChildren(items);
        if (focus) [...list.children].find((item) => item.dataset.conversation === focus)?.focus({ preventScroll: true });
    }
    byId('empty-history').hidden = state.history.length > 0;
}

async function refreshHistory() {
    if (historyRefresh) return historyRefresh;
    const session = state.session;
    if (!session?.authenticated) return;
    historyRefresh = (async () => {
        const result = await api('/conversations');
        if (state.session?.device?.id !== session.device?.id) return;
        state.history = result.conversations ?? [];
        lastHistoryPoll = Date.now();
        renderHistory();
    })();
    try {
        await historyRefresh;
    } finally {
        historyRefresh = null;
    }
}

function bottomDistance() {
    return scrollpane.scrollHeight - scrollpane.clientHeight - scrollpane.scrollTop;
}

function followLatest() {
    if (state.follow) scrollpane.scrollTop = scrollpane.scrollHeight;
    byId('jump-latest').hidden = bottomDistance() < 85;
}

function actionCard(action) {
    const card = document.createElement('section');
    card.className = 'action-card';
    card.setAttribute('aria-label', 'Approval required');
    const heading = document.createElement('h3');
    heading.textContent = 'Approval required';
    const description = document.createElement('p');
    description.textContent = action.description;
    card.append(heading, description);
    if (action.content) {
        const preview = document.createElement('pre');
        preview.tabIndex = 0;
        preview.textContent = action.content;
        card.append(preview);
    }
    for (const approved of [true, false]) {
        const button = document.createElement('button');
        button.className = approved ? 'primary-button' : 'secondary-button';
        button.type = 'button';
        button.textContent = approved ? 'Approve' : 'Cancel';
        button.addEventListener('click', () => decideAction(action, approved, card));
        card.append(button);
    }
    return card;
}

function renderSources(article, messageId) {
    const entries = liveSources.get(messageId);
    const container = article.querySelector('.message-sources');
    if (container.renderedSources === entries) return;
    container.renderedSources = entries;
    if (!entries) {
        container.replaceChildren();
        container.hidden = true;
        return;
    }
    const details = document.createElement('details');
    const title = document.createElement('summary');
    title.textContent = 'Sources';
    const list = document.createElement('ul');
    for (const entry of entries) {
        const item = document.createElement('li');
        if (entry.url) {
            const link = document.createElement('a');
            link.href = entry.url;
            link.target = '_blank';
            link.rel = 'noopener noreferrer';
            link.textContent = entry.title;
            item.append(link);
        } else {
            item.textContent = entry.title;
        }
        list.append(item);
    }
    details.append(title, list);
    container.replaceChildren(details);
    container.hidden = false;
}

function updateArticle(article, message) {
    const assistant = message.role === 'assistant';
    article.dataset.role = message.role;
    article.dataset.status = ['pending', 'queued'].includes(message.status) ? 'streaming' : message.status ?? 'complete';
    article.querySelector('.message-label').textContent = assistant ? 'VIOLETT' : 'You';
    if (article.renderedText !== message.text) {
        const content = article.querySelector('.message-content');
        if (assistant) renderMarkdown(message.text ?? '', content);
        else content.textContent = message.text ?? '';
        article.renderedText = message.text;
    }
    const label = { failed: 'Reply incomplete', interrupted: 'Reply interrupted', cancelled: 'Reply stopped' }[message.status];
    const hint = article.querySelector('.message-state');
    hint.textContent = label ?? '';
    hint.hidden = !label;
    const controls = article.querySelector('.message-tools');
    const showTextTools = Boolean(message.text) && article.dataset.status !== 'streaming';
    controls.hidden = !assistant || (!showTextTools && !message.retryable);
    controls.querySelector('[data-action="copy"]').hidden = !showTextTools;
    controls.querySelector('[data-action="retry"]').hidden = !message.retryable;
    const replay = controls.querySelector('[data-action="play"]');
    replay.disabled = !replayAvailable;
    replay.hidden = message.status !== 'complete';
    if (assistant) renderSources(article, message.id);
}

function renderThread() {
    const thread = state.thread;
    const turns = thread?.messages ?? [];
    const action = thread?.pending_action;
    byId('empty-state').hidden = Boolean(turns.length || action);
    messages.hidden = !(turns.length || action);
    const loading = Boolean(state.selected && !thread);
    setText('empty-heading', loading ? 'Loading conversation' : 'Start a conversation');
    setText('empty-description', loading ? 'Getting messages from the Windows host.' : 'Type a message or use your microphone.');
    let position = messages.firstChild;
    const visible = new Set();
    for (const message of turns) {
        let article = articles.get(message.id);
        if (!article) {
            article = byId('message-template').content.firstElementChild.cloneNode(true);
            article.dataset.message = message.id;
            articles.set(message.id, article);
        }
        visible.add(message.id);
        const snapshot = article.snapshot;
        if (!snapshot || snapshot.text !== message.text || snapshot.status !== message.status ||
            snapshot.retryable !== message.retryable || snapshot.sources !== liveSources.get(message.id)) {
            updateArticle(article, message);
            article.snapshot = { text: message.text, status: message.status, retryable: message.retryable, sources: liveSources.get(message.id) };
        }
        if (article !== position) messages.insertBefore(article, position);
        position = article.nextSibling;
    }
    for (const [id, article] of articles) {
        if (!visible.has(id)) {
            articles.delete(id);
            article.remove();
        }
    }
    if (!action || action.id !== currentAction?.id) {
        currentAction?.card.remove();
        currentAction = action ? { id: action.id, card: actionCard(action) } : null;
        if (currentAction) messages.append(currentAction.card);
    }
    followLatest();
    updateControls();
}

function queueThreadRender() {
    if (renderFrame) return;
    renderFrame = requestAnimationFrame(() => {
        renderFrame = null;
        renderThread();
    });
}

async function loadThread(id = state.selected) {
    if (!id) return;
    const visible = state.selected === id;
    const generation = visible ? ++threadLoad : threadLoad;
    const result = await api(threadPath(id));
    if (visible && generation === threadLoad && state.selected === id && state.stream?.conversation !== id) {
        state.thread = result;
        reconcileUnconfirmed(id, result);
        lastPoll = Date.now();
        renderThread();
    }
    return result;
}

async function selectConversation(id = null) {
    if (id === state.selected && state.thread) {
        if (mobile.matches) setHistoryClosed(true);
        return;
    }
    if (state.starting) return;
    drafts.set(historyKey(), prompt.value);
    stopPlayback();
    closeCapture();
    state.selected = id;
    state.thread = state.stream?.conversation === id ? state.stream.thread : null;
    state.follow = true;
    prompt.value = drafts.get(historyKey()) ?? '';
    adjustPrompt();
    showNotice();
    rememberThread();
    if (mobile.matches) setHistoryClosed(true);
    renderThread();
    renderHistory();
    if (id && !state.thread) {
        try {
            await loadThread(id);
        } catch (error) {
            if (state.selected !== id) return;
            if (error.status === 404) {
                await selectConversation(null);
                return;
            }
            showNotice(error.message, () => selectConversation(id));
        }
    }
}

function adjustPrompt() {
    prompt.style.height = '';
    prompt.style.height = `${Math.min(prompt.scrollHeight, 180)}px`;
    updateControls();
}

async function readStream(turn, onEvent) {
    let timer;
    let timedOut = false;
    let reader;
    let buffer = '';
    const decoder = new TextDecoder();
    function renewTimeout() {
        clearTimeout(timer);
        timer = setTimeout(() => {
            timedOut = true;
            turn.controller.abort();
        }, 25000);
    }

    try {
        renewTimeout();
        const response = await fetch(`${apiRoot}${threadPath(turn.conversation)}/stream`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
            credentials: 'same-origin', cache: 'no-store', signal: turn.controller.signal,
            body: JSON.stringify({ text: turn.text, request_id: turn.requestId, attempt: turn.attempt, allow_cloud: turn.allowCloud }),
        });
        if (!response.ok) {
            if (response.status === 401) queueMicrotask(refreshConnection);
            const data = await response.json().catch(() => ({}));
            throw new ApiError(typeof data.detail === 'string' ? data.detail : `Prime returned an error (${response.status}).`, response.status);
        }
        if (!response.body || !response.headers.get('Content-Type')?.includes('text/event-stream')) {
            throw new ApiError('No message stream arrived from the Windows host.');
        }
        reader = response.body.getReader();
        for (;;) {
            const { value, done } = await reader.read();
            if (done) break;
            renewTimeout();
            buffer += decoder.decode(value, { stream: true });
            let separator;
            while ((separator = /\r?\n\r?\n/.exec(buffer))) {
                const lines = buffer.slice(0, separator.index).split(/\r?\n/);
                buffer = buffer.slice(separator.index + separator[0].length);
                const event = lines.find((line) => line.startsWith('event:'))?.slice(6).trim() ?? 'message';
                const data = lines.filter((line) => line.startsWith('data:')).map((line) => line.slice(5).trimStart());
                if (data.length) onEvent(event, JSON.parse(data.join('\n')));
            }
            if (buffer.length > 256_000) throw new ApiError('Prime sent an incomplete message event.');
        }
        if (!turn.done) throw new ApiError('The reply stream disconnected.');
    } catch (error) {
        if (timedOut) throw new ApiError('The reply stream stopped responding.');
        if (error instanceof TypeError) throw new ApiError('The reply stream disconnected.');
        throw error;
    } finally {
        clearTimeout(timer);
        if (reader) {
            await reader.cancel().catch(() => {});
            reader.releaseLock();
        }
    }
}

function handleTurnEvent(turn, event, data) {
    if (state.stream !== turn) return;
    if (event === 'accepted') {
        turn.accepted = true;
        turn.attempt = data.attempt ?? turn.attempt;
        turn.thread.active_request_id = turn.requestId;
        turn.thread.active_attempt = turn.attempt;
        const olderReply = turn.thread.messages.find((message) => message.id === data.assistant_id);
        if (olderReply && (olderReply.attempt ?? 1) < turn.attempt) liveSources.delete(olderReply.id);
        const identity = { request_id: turn.requestId, attempt: turn.attempt };
        const user = { ...identity, id: data.user_id, text: turn.text, role: 'user', status: 'complete' };
        turn.reply = { ...identity, id: data.assistant_id, text: '', role: 'assistant', status: 'streaming' };
        const sameTurn = (message) => message.id === user.id || message.id === turn.reply.id;
        const index = turn.thread.messages.findIndex(sameTurn);
        const prior = turn.thread.messages.filter((message) => !sameTurn(message));
        prior.splice(index === -1 ? prior.length : index, 0, user, turn.reply);
        turn.thread.messages = prior;
        refreshHistory().catch(() => {});
        if (turn.cancelOnAccept) {
            turn.cancelOnAccept = false;
            cancelTurn(turn.conversation, turn);
        }
    } else if (event === 'delta' && turn.reply) {
        turn.reply.text += data.text;
    } else if (event === 'action') {
        turn.thread.pending_action = data;
    } else if (event === 'source' && turn.reply) {
        addSources(turn.reply.id, data);
    } else if (event === 'warning' && typeof data.message === 'string') {
        turn.warning = data.message;
    } else if (event === 'error') {
        turn.failure = data.message || 'The reply failed.';
    } else if (event === 'done') {
        turn.done = true;
        turn.thread.active_request_id = null;
        turn.thread.active_attempt = null;
        if (turn.reply) turn.reply.status = data.status;
    }
    if (state.selected === turn.conversation) {
        state.thread = turn.thread;
        queueThreadRender();
    }
}

function addSources(messageId, data) {
    const entries = [...(liveSources.get(messageId) ?? [])];
    if (data.kind === 'web_sources' && Array.isArray(data.sources)) {
        for (const item of data.sources.slice(0, 10)) {
            try {
                const url = new URL(item.url);
                if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password) continue;
                if (typeof item.title === 'string' && !entries.some((entry) => entry.url === url.href)) {
                    entries.push({ title: item.title, url: url.href });
                }
            } catch {
                // Invalid provider URLs are omitted from the source list.
            }
        }
    } else if (['open_vault_note', 'search_vault'].includes(data.kind) && typeof data.note === 'string') {
        if (!entries.some((entry) => entry.title === data.note)) entries.push({ title: data.note });
    }
    if (entries.length) liveSources.set(messageId, entries);
    if (liveSources.size > 100) liveSources.delete(liveSources.keys().next().value);
}

function clearSentText(turn) {
    if (prompt.value.trim() === turn.text && state.selected === turn.conversation) {
        prompt.value = '';
        adjustPrompt();
    }
}

function storedReply(thread, turn) {
    return thread?.messages.find((message) => message.role === 'assistant' && message.request_id === turn.requestId &&
        (message.attempt ?? 1) >= turn.attempt);
}

function reconcileUnconfirmed(id, thread) {
    const submission = unconfirmed.get(id);
    const reply = submission && storedReply(thread, submission);
    if (!reply) return;
    unconfirmed.delete(id);
    if (submission.restoredText) clearSentText(submission);
    if (noticeRequest === submission.requestId) showNotice(reply.status === 'failed' ? 'The reply was interrupted.' : '');
}

async function sendTurn({ text = prompt.value, requestId, attempt = 1, allowCloud, speak = false } = {}) {
    text = text.trim();
    if (!text || !state.session?.authenticated || !state.host?.inference_ready || state.host.accepting_requests === false || !state.online ||
        state.stream || state.starting || state.settling || activeTurn() || state.thread?.pending_action ||
        gpuBlocksInput() || state.voice || (state.selected && !state.thread)) return;
    const uncertain = unconfirmed.get(state.selected);
    if (!requestId && uncertain?.text === text) {
        ({ requestId, attempt, allowCloud } = uncertain);
    }
    const deviceId = state.session.device.id;
    if (!state.selected) {
        state.starting = true;
        updateControls();
        try {
            const conversation = await api('/conversations', { method: 'POST', json: {} });
            if (state.session?.device?.id !== deviceId) return;
            state.selected = conversation.id;
            state.thread = { ...conversation, messages: [] };
            state.history = [conversation, ...state.history.filter((item) => item.id !== conversation.id)];
            drafts.delete('');
            rememberThread();
            renderHistory();
        } catch (error) {
            showNotice(error.message, () => sendTurn({ text, requestId, attempt, allowCloud, speak }));
            return;
        } finally {
            state.starting = false;
            updateControls();
        }
    }
    if (gpuBlocksInput()) return;
    const turn = {
        conversation: state.selected,
        requestId: requestId ?? crypto.randomUUID(),
        attempt, text, allowCloud: attempt === 1 && (allowCloud ?? byId('cloud-opt-in').checked),
        thread: state.thread ?? { id: state.selected, messages: [] },
        controller: new AbortController(),
    };
    state.stream = turn;
    threadLoad += 1;
    state.follow = true;
    byId('cloud-opt-in').checked = false;
    if (attempt === 1) clearSentText(turn);
    stopPlayback();
    showNotice();
    updateControls();
    let error;
    let confirmed;
    try {
        await readStream(turn, (name, data) => handleTurnEvent(turn, name, data));
    } catch (failure) {
        error = failure;
    } finally {
        if (state.stream === turn) {
            state.stream = null;
            state.settling = true;
            updateControls();
            try {
                confirmed = storedReply(await loadThread(turn.conversation), turn);
            } catch {
                // A successful stream is already visible. The next poll restores the server state.
            } finally {
                state.settling = false;
            }
            updateControls();
        }
    }
    if (state.session?.device?.id !== deviceId) return;
    const reply = confirmed ?? (turn.done ? turn.reply : null);
    const selected = state.selected === turn.conversation;
    const rejected = error?.status >= 400 && error.status < 500 && ![408, 429].includes(error.status);
    if (reply || rejected) {
        if (unconfirmed.get(turn.conversation)?.requestId === turn.requestId) unconfirmed.delete(turn.conversation);
    } else if (error) {
        unconfirmed.set(turn.conversation, {
            conversation: turn.conversation, requestId: turn.requestId, attempt: turn.attempt, text,
            allowCloud: turn.allowCloud, speak, restoredText: selected && !turn.accepted && attempt === 1 && !prompt.value,
        });
    }
    if (!selected) return;
    if (reply?.status === 'failed') {
        showNotice(turn.failure || 'The reply was interrupted.');
    } else if (error && !reply) {
        const submission = unconfirmed.get(turn.conversation);
        if (!turn.accepted && attempt === 1 && !prompt.value) {
            prompt.value = text;
            adjustPrompt();
        }
        const resend = !rejected && !turn.accepted && submission;
        const action = resend ? () => sendTurn(submission) : loadCurrentFromNotice;
        showNotice(error.message, action, resend ? 'Retry sending' : 'Sync history', turn.requestId);
    } else {
        if (speak && reply?.status === 'complete' && reply.text) await playReply(turn.conversation, reply.id);
        if (turn.warning) showNotice(turn.warning);
    }
    refreshHistory().catch(() => {});
}

async function loadCurrentFromNotice() {
    try {
        await loadThread();
        showNotice();
    } catch (error) {
        showNotice(error.message, loadCurrentFromNotice, 'Sync history');
    }
}

function stopTurn() {
    const turn = activeTurn();
    if (!state.selected || !turn || state.cancelling) return false;
    if (turn === state.stream && !turn.accepted) {
        turn.cancelOnAccept = true;
        updateControls();
        return true;
    }
    return cancelTurn(state.selected, turn);
}

async function cancelTurn(id, turn) {
    state.cancelling = true;
    updateControls();
    try {
        await api(`${threadPath(id)}/cancel`, { method: 'POST', json: { request_id: turn.requestId, attempt: turn.attempt } });
        if (state.stream?.conversation !== id) await loadThread(id);
        return true;
    } catch (error) {
        if (state.selected === id) showNotice(error.message, stopTurn, 'Try stopping again');
        return false;
    } finally {
        state.cancelling = false;
        updateControls();
    }
}

async function decideAction(action, approved, card) {
    const id = state.selected;
    if (!id || activeTurn()) {
        showNotice('Wait for the current response to finish.');
        return;
    }
    const buttons = card.querySelectorAll('button');
    buttons.forEach((button) => { button.disabled = true; });
    try {
        const result = await api(`${threadPath(id)}/actions/${encodeURIComponent(action.id)}`, { method: 'POST', json: { approved } });
        await loadThread(id);
        if (state.selected === id) showNotice(result.message || (approved ? 'Action approved.' : 'Action cancelled.'));
    } catch (error) {
        if (error.status === 404) await loadThread(id).catch(() => {});
        if (state.selected === id) showNotice(error.message);
    } finally {
        buttons.forEach((button) => { button.disabled = false; });
    }
}

function closeCapture() {
    const voice = state.voice;
    state.voice = null;
    voice?.capture?.close();
    voice?.controller?.abort();
    updateControls();
}

function captureError(error) {
    if (error.name === 'NotAllowedError' || error.name === 'SecurityError') return 'Microphone permission was denied. Allow the microphone for this site in your browser and try again.';
    if (error.name === 'NotFoundError') return 'No microphone was found. Connect one and try again.';
    if (error.name === 'NotReadableError' || error.name === 'AbortError') return 'The microphone could not be opened. Check your audio device and try again.';
    return error.message || 'The microphone is unavailable.';
}

async function toggleCapture() {
    if (state.voice?.phase === 'recording') {
        await sendCapture();
        return;
    }
    if (state.voice) {
        closeCapture();
        return;
    }
    if (byId('microphone').disabled) return;
    const turn = activeTurn();
    const voice = { phase: 'permission', conversation: state.selected };
    state.voice = voice;
    stopPlayback();
    showNotice();
    updateControls();
    try {
        const audio = await openAudio();
        if (state.voice !== voice) return;
        if (turn && !(await stopTurn())) {
            closeCapture();
            return;
        }
        const capture = await captureMicrophone(audio, () => {
            if (state.voice === voice) sendCapture();
        }, () => {
            if (state.voice !== voice) return;
            closeCapture();
            showNotice('The microphone disconnected.');
        });
        if (state.voice !== voice) {
            capture.close();
            return;
        }
        voice.capture = capture;
        voice.phase = 'recording';
        updateControls();
    } catch (error) {
        if (state.voice !== voice) return;
        closeCapture();
        showNotice(captureError(error));
    }
}

async function sendCapture() {
    const voice = state.voice;
    if (voice?.phase !== 'recording') return;
    voice.phase = 'transcribing';
    voice.controller = new AbortController();
    updateControls();
    try {
        const pcm = await voice.capture.stop();
        if (state.voice !== voice) return;
        const transcript = await api('/transcribe', { method: 'POST', pcm, timeout: 45000, signal: voice.controller.signal });
        if (state.voice !== voice) return;
        const text = transcript.text?.trim();
        closeCapture();
        if (!text) {
            showNotice('No speech was recognized. Try recording again.');
        } else if (state.stream || state.settling || activeTurn() || state.thread?.pending_action) {
            prompt.value = prompt.value ? `${prompt.value}\n${text}` : text;
            adjustPrompt();
            showNotice('Your transcript is ready to send when the conversation is available.');
        } else {
            await sendTurn({ text, speak: true });
        }
    } catch (error) {
        if (state.voice === voice) {
            closeCapture();
            showNotice(error.message || 'The recording could not be transcribed.');
        }
    }
}

function stopPlayback() {
    const playback = state.playback;
    state.playback = null;
    playback?.controller.abort();
    playback?.audio?.stop();
    updateControls();
}

function renderHostDetails() {
    const host = state.host;
    const details = byId('host-details');
    const values = [
        ['Connection', state.online ? (state.session?.local ? 'Windows loopback' : 'Private HTTPS to Windows') : 'Host offline'],
    ];
    if (host) {
        const mode = gpuMode();
        const gpuView = gpuViews[mode];
        const inference = mode !== 'active' ? 'On hold' : host.inference_ready ? 'Ready' :
            host.stage === 'inference_unavailable' ? 'Unavailable' : 'Starting';
        values.push(
            ['Inference', inference],
            ['Model', host.model_loaded ? host.model || 'Loaded' : mode === 'paused' ? 'Released' : 'Loading'],
            ['Windows GPU', host.gpu_available ? host.gpu || 'Available' : host.gpu_available === false ? 'Unavailable' : 'Checking'],
            ['Voice', host.voice_ready ? 'Ready' : `Microphone ${host.asr_ready ? 'ready' : 'unavailable'}, playback ${host.tts_ready ? 'ready' : 'unavailable'}`],
            ['Memory', host.memory_ready ? 'Ready' : 'Unavailable'],
        );
        if (host.gpu_state && gpuView) values.splice(4, 0, ['GPU state', gpuView.status]);
    }
    const signature = JSON.stringify(values);
    if (details.signature === signature) return;
    details.signature = signature;
    const list = document.createElement('dl');
    for (const [key, value] of values) {
        const title = document.createElement('dt');
        const description = document.createElement('dd');
        title.textContent = key;
        description.textContent = value;
        list.append(title, description);
    }
    details.replaceChildren(list);
}

function clearPairing() {
    byId('issued-pairing').hidden = true;
    setText('issued-code', '');
    setText('pairing-expiry', '');
}

async function listDevices() {
    const session = state.session;
    if (!session?.authenticated || !session.local) return;
    const result = await api('/devices');
    if (state.session?.device?.id !== session.device?.id || !dialog.open) return;
    const list = document.createDocumentFragment();
    for (const device of result.devices) {
        const row = document.createElement('div');
        row.className = 'trusted-device';
        const label = document.createElement('span');
        label.textContent = `${device.name}${device.current ? ' (this browser)' : ''}`;
        row.append(label);
        if (!device.current) {
            const button = document.createElement('button');
            button.className = 'text-button';
            button.type = 'button';
            button.textContent = 'Revoke';
            button.setAttribute('aria-label', `Revoke ${device.name}`);
            button.addEventListener('click', async () => {
                if (button.textContent === 'Revoke') {
                    button.textContent = 'Confirm revoke';
                    button.setAttribute('aria-label', `Confirm revoke ${device.name}`);
                    return;
                }
                button.disabled = true;
                formError('settings-error');
                try {
                    await api(`/devices/${encodeURIComponent(device.id)}`, { method: 'DELETE' });
                    await listDevices();
                } catch (error) {
                    formError('settings-error', error.message);
                } finally {
                    button.disabled = false;
                }
            });
            row.append(button);
        }
        list.append(row);
    }
    byId('trusted-devices').replaceChildren(list);
}

async function openSettings() {
    const session = state.session;
    formError('settings-error');
    clearPairing();
    byId('device-settings').hidden = !session?.authenticated;
    byId('pairing-controls').hidden = !session?.can_pair;
    byId('trusted-devices').replaceChildren();
    setText('session-device', `Signed in as ${session?.device?.name || 'this browser'}.`);
    renderHostDetails();
    if (!dialog.open) dialog.showModal();
    if (session?.authenticated && session.local && state.online) {
        try {
            await listDevices();
        } catch (error) {
            if (dialog.open) formError('settings-error', error.message);
        }
    }
}

async function issuePairing() {
    const button = byId('create-pairing-code');
    formError('settings-error');
    button.disabled = true;
    try {
        const result = await api('/pairing-code', { method: 'POST' });
        if (!dialog.open) return;
        setText('issued-code', result.code);
        const value = result.expires_at;
        const expires = new Date(typeof value === 'number' && value < 1e12 ? value * 1000 : value);
        setText('pairing-expiry', Number.isFinite(expires.valueOf()) ? `One-use code · expires at ${expires.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}` : 'One-use code · valid for five minutes');
        byId('issued-pairing').hidden = false;
    } catch (error) {
        formError('settings-error', error.message);
    } finally {
        button.disabled = false;
    }
}

async function signOut() {
    const button = byId('sign-out');
    button.disabled = true;
    formError('settings-error');
    try {
        await api('/sign-out', { method: 'POST' });
        const local = state.session?.local;
        clearPrivateView();
        state.session = { authenticated: false, local };
        formError('access-error');
        showAccess();
        byId('device-name').focus();
    } catch (error) {
        formError('settings-error', error.message);
    } finally {
        button.disabled = false;
    }
}

async function submitAccess(event) {
    event.preventDefault();
    const button = byId('access-submit');
    const name = byId('device-name').value.trim();
    const code = byId('pairing-code').value.trim();
    const local = state.session?.local;
    if (!name || (!local && !code)) {
        formError('access-error', local ? 'Enter a device name.' : 'Enter a device name and pairing code.');
        return;
    }
    formError('access-error');
    button.disabled = true;
    try {
        await api(local ? '/local-session' : '/pair', { method: 'POST', json: local ? { name } : { name, code } });
        byId('pairing-code').value = '';
        await refreshConnection();
        if (state.session?.authenticated) prompt.focus();
    } catch (error) {
        formError('access-error', error.message);
    } finally {
        button.disabled = false;
    }
}

async function copyText(text, button, errorHandler) {
    if (!text) return;
    try {
        await navigator.clipboard.writeText(text);
        const original = button.firstChild;
        if (original) {
            const check = icon('check');
            button.replaceChildren(check);
            setTimeout(() => {
                if (button.firstChild === check) button.replaceChildren(original);
            }, 1300);
        }
    } catch {
        errorHandler('Clipboard access was denied. Select the text and copy it manually.');
    }
}

async function poll() {
    if (polling || document.hidden || !navigator.onLine) return;
    polling = true;
    try {
        const wasOnline = state.online;
        await refreshConnection();
        if (!state.online || !state.session?.authenticated) return;
        const now = Date.now();
        if (state.selected && !state.stream && !state.settling && (now - lastPoll > 3500 || !wasOnline)) {
            await loadThread().catch(() => {});
        }
        if (now - lastHistoryPoll > 11000 || !wasOnline) await refreshHistory().catch(() => {});
    } finally {
        polling = false;
    }
}

byId('access-form').addEventListener('submit', submitAccess);
byId('connect-retry').addEventListener('click', poll);
byId('history-toggle').addEventListener('click', () => setHistoryClosed(!state.historyClosed));
byId('history-backdrop').addEventListener('click', () => {
    setHistoryClosed(true);
    byId('history-toggle').focus();
});
byId('new-chat').addEventListener('click', async () => {
    await selectConversation();
    prompt.focus();
});
byId('conversation-list').addEventListener('click', (event) => {
    const item = event.target.closest('[data-conversation]');
    if (item) selectConversation(item.dataset.conversation);
});
byId('notice-dismiss').addEventListener('click', () => showNotice());
byId('notice-action').addEventListener('click', () => noticeAction?.());
byId('jump-latest').addEventListener('click', () => {
    state.follow = true;
    followLatest();
    scrollpane.focus({ preventScroll: true });
});
scrollpane.addEventListener('scroll', () => {
    const closeToBottom = bottomDistance() < 85;
    state.follow = closeToBottom;
    byId('jump-latest').hidden = closeToBottom;
}, { passive: true });

byId('composer').addEventListener('submit', (event) => {
    event.preventDefault();
    sendTurn();
});
prompt.addEventListener('input', adjustPrompt);
prompt.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && !touchKeyboard.matches) {
        event.preventDefault();
        sendTurn();
    }
});
byId('stop-reply').addEventListener('click', stopTurn);
byId('microphone').addEventListener('click', toggleCapture);
byId('stop-audio').addEventListener('click', stopPlayback);
messages.addEventListener('click', (event) => {
    const button = event.target.closest('[data-action]');
    const id = button?.closest('[data-message]')?.dataset.message;
    const message = state.thread?.messages.find((item) => item.id === id);
    if (!message) return;
    if (button.dataset.action === 'copy') copyText(message.text, button, showNotice);
    if (button.dataset.action === 'play') playReply(state.selected, message.id);
    if (button.dataset.action === 'retry' && message.retryable) {
        const user = state.thread.messages.find((item) => item.role === 'user' && item.request_id === message.request_id);
        if (user) sendTurn({ text: user.text, requestId: message.request_id, attempt: message.attempt + 1, allowCloud: false });
    }
});

byId('connection').addEventListener('click', openSettings);
byId('gpu-toggle').addEventListener('click', toggleGpu);
byId('device-button').addEventListener('click', openSettings);
byId('create-pairing-code').addEventListener('click', issuePairing);
byId('copy-code').addEventListener('click', () => {
    copyText(byId('issued-code').textContent, byId('copy-code'), (message) => formError('settings-error', message));
});
byId('sign-out').addEventListener('click', signOut);
dialog.addEventListener('close', clearPairing);
document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || dialog.open || event.defaultPrevented) return;
    if (mobile.matches && !state.historyClosed) {
        setHistoryClosed(true);
        byId('history-toggle').focus();
    } else if (state.voice) closeCapture();
    else if (state.playback) stopPlayback();
    else if (activeTurn()) stopTurn();
});
mobile.addEventListener('change', (event) => setHistoryClosed(event.matches));
window.addEventListener('online', poll);
window.addEventListener('offline', setOffline);
window.addEventListener('pagehide', () => {
    closeCapture();
    stopPlayback();
});
document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); });
updateHistoryPanel();
poll();
setInterval(poll, 4200);

async function playReply(conversation, messageId) {
    stopPlayback();
    const playback = { controller: new AbortController() };
    state.playback = playback;
    showNotice();
    updateControls();
    try {
        const context = await openAudio();
        const bytes = await api('/speech', {
            method: 'POST', json: { conversation_id: conversation, message_id: messageId },
            timeout: 65000, signal: playback.controller.signal, format: 'arrayBuffer',
        });
        if (state.playback !== playback) return;
        const audio = await playWave(context, bytes, () => {
            if (state.playback === playback) {
                state.playback = null;
                updateControls();
            }
        });
        if (state.playback !== playback) {
            audio.stop();
            return;
        }
        playback.audio = audio;
        audio.start();
        updateControls();
    } catch (error) {
        if (state.playback !== playback) return;
        stopPlayback();
        showNotice(error.message || 'The reply audio could not be played.', () => playReply(conversation, messageId), 'Play again');
    }
}
