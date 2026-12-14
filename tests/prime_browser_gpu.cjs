// Isolated Edge checks for GPU controls. No live Prime state, model, or GPU operations are used.
const assert = require('node:assert/strict');
const { createServer } = require('node:http');
const { readFile } = require('node:fs/promises');
const path = require('node:path');

const { chromium } = require(process.env.VIOLETT_TEST_PLAYWRIGHT || path.join(
    process.env.USERPROFILE, '.cache', 'codex-runtimes', 'codex-primary-runtime',
    'dependencies', 'node', 'node_modules', 'playwright',
));
const edge = process.env.VIOLETT_TEST_EDGE || 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
const assets = path.resolve(__dirname, '../assets/prime');
const chat = { id: 'test-chat', title: 'GPU control check' };
const chatPath = `/api/prime/conversations/${chat.id}`;
const replyText = 'Reply completed during pause.';
const draftText = 'This remains an unsent draft during the GPU pause.';
const commands = [];
const prompts = [];
const replays = [];
let mode = 'active';
let ongoing;
let completed;

function json(response, status, data) {
    response.writeHead(status, { 'Content-Type': 'application/json' });
    response.end(JSON.stringify(data));
}

async function parsed(request) {
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    return JSON.parse(Buffer.concat(chunks).toString('utf8'));
}

function status(local) {
    const active = mode === 'active';
    return { gpu_control: local, gpu_state: mode, inference_ready: active, asr_ready: active, tts_ready: true, accepting_requests: true };
}

function sse(response, name, data) {
    response.write(`event: ${name}\ndata: ${JSON.stringify(data)}\n\n`);
}

function finishReply() {
    assert.ok(ongoing);
    const { response, body } = ongoing;
    completed = body;
    ongoing = null;
    sse(response, 'delta', { text: replyText });
    sse(response, 'done', { status: 'complete' });
    response.end();
}

function waveFixture() {
    const rate = 24000;
    const samples = rate * 2;
    const data = Buffer.alloc(44 + 2 * samples);
    data.write('RIFF', 0);
    data.writeUInt32LE(data.length - 8, 4);
    data.write('WAVEfmt ', 8);
    data.writeUInt32LE(16, 16);
    data.writeUInt16LE(1, 20);
    data.writeUInt16LE(1, 22);
    data.writeUInt32LE(rate, 24);
    data.writeUInt32LE(rate * 2, 28);
    data.writeUInt16LE(2, 32);
    data.writeUInt16LE(16, 34);
    data.write('data', 36);
    data.writeUInt32LE(samples * 2, 40);
    for (let index = 0; index < samples; index += 1) {
        data.writeInt16LE(Math.round(500 * Math.sin(index * 0.058)), 44 + index * 2);
    }
    return data;
}

async function route(request, response) {
    const local = request.headers['x-prime-fixture-device'] !== 'remote';
    if (request.url === '/api/prime/session') {
        const name = local ? 'Windows fixture' : 'Remote fixture';
        return json(response, 200, { authenticated: true, local, device: { id: name, name } });
    }
    if (request.url === '/api/prime/status') return json(response, 200, status(local));
    if (request.url === '/api/prime/gpu' && request.method === 'POST') {
        assert.ok(local, 'The remote browser does not submit a GPU operation');
        const body = await parsed(request);
        commands.push(body);
        mode = body.paused ? 'pausing' : 'resuming';
        return json(response, 202, status(local));
    }
    if (request.url === '/api/prime/conversations') return json(response, 200, { conversations: [chat] });
    if (request.url === chatPath) {
        const messages = [];
        if (completed) {
            messages.push({ id: 'user-1', request_id: completed.request_id, role: 'user', text: completed.text, status: 'complete' });
            messages.push({ id: 'assistant-1', request_id: completed.request_id, role: 'assistant', text: replyText, status: 'complete' });
        }
        return json(response, 200, { ...chat, messages });
    }
    if (request.url === `${chatPath}/stream`) {
        const body = await parsed(request);
        prompts.push(body);
        assert.equal(mode, 'active');
        ongoing = { response, body };
        response.writeHead(200, { 'Content-Type': 'text/event-stream' });
        sse(response, 'accepted', { request_id: body.request_id, user_id: 'user-1', assistant_id: 'assistant-1' });
        return;
    }
    if (request.url === '/api/prime/speech') {
        replays.push(await parsed(request));
        response.writeHead(200, { 'Content-Type': 'audio/wav' });
        response.end(waveFixture());
        return;
    }
    const asset = request.url === '/' ? 'index.html' : request.url.match(/^\/prime-assets\/([a-z.-]+)$/)?.[1];
    const media = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.webmanifest': 'application/manifest+json' };
    if (!asset || !media[path.extname(asset)]) return json(response, 404, {});
    const content = await readFile(path.join(assets, asset));
    response.writeHead(200, { 'Content-Type': media[path.extname(asset)] });
    response.end(content);
}

async function showMode(page, nextMode) {
    mode = nextMode;
    await page.evaluate(() => window.dispatchEvent(new Event('online')));
    await page.locator(`#gpu-status[data-state=${nextMode}]`).waitFor({ state: 'attached' });
}

async function run() {
    const server = createServer((request, response) => {
        route(request, response).catch((error) => {
            console.error(error);
            if (!response.headersSent) json(response, 500, { detail: 'Fixture error' });
            else response.destroy(error);
        });
    });
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
    try {
        const browser = await chromium.launch({ executablePath: edge, headless: true });
        try {
            const origin = `http://127.0.0.1:${server.address().port}`;
            const local = await browser.newPage({ viewport: { width: 1440, height: 900 } });
            local.setDefaultTimeout(10_000);
            const errors = [];
            local.on('pageerror', (error) => errors.push(error.message));
            await local.goto(origin);
            await local.getByRole('button', { name: chat.title }).click();
            await local.getByRole('heading', { name: 'Start a conversation' }).waitFor();
            const prompt = local.getByRole('textbox', { name: 'Message VIOLETT' });
            await prompt.fill('Finish this reply while pausing.');
            await prompt.press('Enter');
            await local.locator('.message[data-role=assistant][data-status=streaming]').waitFor();
            await local.getByRole('button', { name: 'Pause GPU' }).click();
            await local.locator('#gpu-status[data-state=pausing]').waitFor();
            assert.ok(await local.getByRole('button', { name: 'Pausing GPU…' }).isDisabled());
            assert.ok(await local.getByRole('button', { name: 'Start recording' }).isDisabled());
            assert.ok(await local.getByRole('button', { name: 'Stop reply' }).isEnabled());
            finishReply();
            await local.getByText(replyText).waitFor();
            await showMode(local, 'paused');
            await local.getByRole('button', { name: 'Windows host online' }).waitFor();
            await prompt.fill(draftText);
            await prompt.press('Enter');
            assert.ok(await local.getByRole('button', { name: 'Send message' }).isDisabled());
            assert.ok(await local.getByRole('button', { name: 'Start recording' }).isDisabled());
            assert.equal(prompts.length, 1);
            assert.equal(await prompt.inputValue(), draftText);

            await local.getByRole('button', { name: 'Play assistant reply' }).click();
            await local.locator('#waveform[data-state=speaking]').waitFor();
            assert.deepEqual(replays, [{ conversation_id: chat.id, message_id: 'assistant-1' }]);
            await local.getByRole('button', { name: 'Stop audio playback' }).click();
            const remote = await browser.newPage({ extraHTTPHeaders: { 'x-prime-fixture-device': 'remote' } });
            await remote.goto(origin);
            await remote.getByRole('button', { name: 'Windows host online' }).waitFor();
            assert.ok(await remote.locator('#gpu-panel').isHidden());
            await remote.getByRole('button', { name: chat.title }).click();
            await remote.getByText(replyText).waitFor();
            assert.ok(await remote.getByRole('button', { name: 'Play assistant reply' }).isEnabled());
            await remote.close();

            await local.setViewportSize({ width: 320, height: 720 });
            await local.getByRole('button', { name: 'Resume GPU' }).waitFor();
            assert.ok(await local.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
            await local.getByRole('button', { name: 'Resume GPU' }).click();
            assert.ok(await local.getByRole('button', { name: 'Resuming GPU…' }).isDisabled());
            assert.ok(await local.getByRole('button', { name: 'Send message' }).isDisabled());
            await showMode(local, 'active');
            assert.equal(await prompt.inputValue(), draftText);
            assert.ok(await local.getByRole('button', { name: 'Send message' }).isEnabled());
            assert.ok(await local.getByRole('button', { name: 'Start recording' }).isEnabled());

            await local.getByRole('button', { name: 'Pause GPU' }).click();
            await local.locator('#gpu-status[data-state=pausing]').waitFor({ state: 'attached' });
            await showMode(local, 'pause_failed');
            assert.ok(await local.getByRole('button', { name: 'Send message' }).isDisabled());
            await local.getByRole('button', { name: 'Retry GPU pause' }).click();
            await local.locator('#gpu-status[data-state=pausing]').waitFor({ state: 'attached' });
            assert.deepEqual(commands, [{ paused: true }, { paused: false }, { paused: true }, { paused: true }]);
            assert.deepEqual(errors, []);
            console.log('PASS isolated browser GPU controls: local only, responsive, transitions and retry, no offline confusion, draft and live reply retained, replay works while paused');
        } finally {
            await browser.close();
        }
    } finally {
        server.closeAllConnections();
        await new Promise((resolve) => server.close(resolve));
    }
}

run().catch((error) => { console.error(error); process.exitCode = 1; });
