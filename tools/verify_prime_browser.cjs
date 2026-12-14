// Windows Edge smoke test against an already running Prime host.
// VIOLETT_BROWSER_VOICE_FIXTURE optionally names a mono WAV saying “What color is the sky?”.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');

const { chromium } = require(process.env.VIOLETT_TEST_PLAYWRIGHT || path.join(
    process.env.USERPROFILE, '.cache', 'codex-runtimes', 'codex-primary-runtime',
    'dependencies', 'node', 'node_modules', 'playwright',
));
const edge = process.env.VIOLETT_TEST_EDGE || 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
const origin = new URL(process.env.VIOLETT_TEST_ORIGIN || 'http://127.0.0.1:8765').origin;
const evidence = path.resolve(__dirname, '../docs/violett/prime_host_5h/evidence');
const safePrompt = 'Explain in three short bullet points why a prism separates white light into colors.';
const fixture = process.env.VIOLETT_BROWSER_VOICE_FIXTURE;
const restartCheck = process.argv.includes('--restart');

async function setUp(browser) {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' });
    await context.grantPermissions(['microphone'], { origin });
    const page = await context.newPage();
    page.setDefaultTimeout(20_000);
    assert.equal((await page.goto(origin)).status(), 200);
    await page.getByLabel('Device name').fill('Commissioning check');
    await page.getByRole('button', { name: 'Connect', exact: true }).click();
    await page.getByRole('button', { name: 'Windows host ready' }).waitFor();
    return { context, page };
}

async function signOut(page) {
    await page.getByRole('button', { name: 'Windows host ready' }).click();
    await page.getByRole('button', { name: 'Sign out of this browser' }).click();
    await page.getByRole('heading', { name: 'Set up this browser' }).waitFor();
}

async function makeTurn(page, text) {
    const prompt = page.getByRole('textbox', { name: 'Message VIOLETT' });
    await prompt.fill(text);
    await prompt.press('Enter');
}

async function checkStream(page) {
    await page.evaluate(() => {
        globalThis.primeStreamSnapshots = [];
        const start = performance.now();
        new MutationObserver(() => {
            const message = document.querySelector('.message[data-role=assistant]');
            const length = message?.querySelector('.message-content').textContent.length;
            if (message && globalThis.primeStreamSnapshots.at(-1)?.length !== length) {
                globalThis.primeStreamSnapshots.push({ length, state: message.dataset.status, elapsed: performance.now() - start });
            }
        }).observe(document.querySelector('#messages'), { subtree: true, childList: true, characterData: true });
    });
    await makeTurn(page, safePrompt);
    const reply = page.locator('.message[data-role=assistant][data-status=complete]');
    await reply.waitFor({ timeout: 60_000 });
    const answer = await reply.locator('.message-content').innerText();
    const stream = await page.evaluate(() => globalThis.primeStreamSnapshots);
    const deltas = stream.filter((sample) => sample.state === 'streaming' && sample.length > 0);
    assert.ok(deltas.length > 1, 'Multiple nonempty incremental browser renders');
    assert.ok(answer.length > 70, 'Complete answer from Prime');
    console.log('PASS stream', {
        renderedUpdates: deltas.length, firstTextMs: Math.round(deltas[0].elapsed),
        lastRenderMs: Math.round(stream.at(-1).elapsed), renderedCharacters: answer.length,
    });
    return { reply, answer };
}

async function checkReload(page, reply, answer) {
    await page.reload();
    await page.getByRole('button', { name: 'Windows host ready' }).waitFor();
    await reply.waitFor();
    assert.equal(await reply.locator('.message-content').innerText(), answer);
    assert.equal(await page.locator('.message[data-role=user]').count(), 1);
}

async function checkViewports(page) {
    await fs.mkdir(evidence, { recursive: true });
    // Keep only the commissioning title in the evidence. The running UI keeps full history.
    await page.evaluate(() => {
        const list = document.querySelector('#conversation-list');
        const hide = () => list.querySelectorAll('button:not([aria-current="true"])').forEach((item) => { item.hidden = true; });
        globalThis.primeScreenshotObserver = new MutationObserver(hide);
        globalThis.primeScreenshotObserver.observe(list, { childList: true });
        hide();
    });
    try {
        await page.screenshot({ path: path.join(evidence, 'windows-web-desktop.png') });
    } finally {
        await page.evaluate(() => {
            globalThis.primeScreenshotObserver.disconnect();
            document.querySelectorAll('#conversation-list button[hidden]').forEach((item) => { item.hidden = false; });
        });
    }
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForFunction(() => document.querySelector('#history-toggle').getAttribute('aria-expanded') === 'false');
    assert.deepEqual(await page.evaluate(() => ({
        noOverflow: document.documentElement.scrollWidth <= innerWidth,
        adjacentWaveform: document.querySelector('.brand span').nextElementSibling === document.querySelector('#waveform'),
        avatarPresent: Boolean(document.querySelector('.avatar, .orb')),
    })), { noOverflow: true, adjacentWaveform: true, avatarPresent: false });
    await page.screenshot({ path: path.join(evidence, 'windows-web-mobile-390x844.png') });
    console.log('PASS desktop and narrow layouts, 1440×900 and 390×844');
}

async function checkManifest(context, page) {
    const manifest = await page.evaluate(async () => {
        const response = await fetch(document.querySelector('link[rel=manifest]').href);
        const data = await response.json();
        return { status: response.status, mode: data.display, scope: data.scope };
    });
    assert.deepEqual(manifest, { status: 200, mode: 'standalone', scope: '/' });
    const devtools = await context.newCDPSession(page);
    const errors = await devtools.send('Page.getInstallabilityErrors');
    console.log('Manifest installability in Edge', errors.installabilityErrors.map((error) => error.errorId));
    await devtools.detach();
}

async function checkMarkdown(page) {
    const rendered = await page.evaluate(async () => {
        const { renderMarkdown } = await import('/prime-assets/markdown.js');
        const target = document.createElement('div');
        renderMarkdown([
            '## Sample', '', '**Bold** and *emphasis* with `code`', '', '```html', '<tag>', '```', '',
            '| Stage | Result |', '| --- | --- |', '| Render | Safe |', '',
            '<img src=x onerror=alert(1)> [discard](javascript:alert)', '',
            '[Read more](https://example.com/page)',
        ].join('\n'), target);
        return {
            heading: target.querySelector('h4').textContent,
            bold: target.querySelector('strong').textContent,
            emphasis: target.querySelector('em').textContent,
            code: target.querySelector('pre code').textContent,
            table: target.querySelector('td').textContent,
            images: target.querySelectorAll('img').length,
            links: [...target.querySelectorAll('a')].map((link) => link.href),
        };
    });
    assert.deepEqual(rendered, {
        heading: 'Sample', bold: 'Bold', emphasis: 'emphasis', code: '<tag>', table: 'Render', images: 0,
        links: ['https://example.com/page'],
    });
    console.log('PASS Markdown DOM rendering fixture, including literal HTML and blocked unsafe link');
}

async function checkOffline(context, page, reply, answer) {
    await context.setOffline(true);
    await page.getByRole('button', { name: 'Host offline' }).waitFor();
    await context.setOffline(false);
    await page.getByRole('button', { name: 'Windows host ready' }).waitFor();
    assert.equal(await reply.locator('.message-content').innerText(), answer);
    console.log('PASS reconnect after browser-emulated network outage');
}

async function checkHardwareMic(page) {
    let track;
    try {
        track = await page.evaluate(async () => {
            const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
            try {
                const microphone = stream.getAudioTracks()[0];
                return { live: microphone.readyState === 'live', muted: microphone.muted, device: microphone.label };
            } finally {
                stream.getTracks().forEach((track) => track.stop());
            }
        });
    } catch (error) {
        console.log('BLOCKED real browser microphone permission or hardware', error.message);
        return;
    }
    assert.ok(track.live && !track.muted);
    let transcribeRequests = 0;
    const onRequest = (request) => { if (request.url().endsWith('/api/prime/transcribe')) transcribeRequests += 1; };
    page.on('request', onRequest);
    await page.getByRole('button', { name: 'Start recording' }).click();
    await page.locator('#waveform[data-state=listening]').waitFor();
    await page.keyboard.press('Escape');
    await page.locator('#waveform[data-state=idle]').waitFor();
    assert.equal(transcribeRequests, 0);
    page.off('request', onRequest);
    console.log('PASS real microphone track and recording cancellation without uploading audio', track.device);
}

async function checkPlayback(page, reply) {
    const started = performance.now();
    await reply.getByRole('button', { name: 'Play assistant reply' }).click();
    await page.locator('#waveform[data-state=speaking]').waitFor({ timeout: 65_000 });
    const startMs = Math.round(performance.now() - started);
    await page.waitForFunction(() => [...document.querySelector('#waveform').children].some((bar) => Number(bar.style.getPropertyValue('--height')) > .17));
    await page.getByRole('button', { name: 'Stop audio playback' }).click();
    await page.locator('#waveform[data-state=idle]').waitFor();
    console.log('PASS real Kokoro WAV decoded and measured in Web Audio. Playback stopped on request.', { startMs });
}

async function checkCancel(page) {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.getByRole('button', { name: 'New conversation' }).click();
    await makeTurn(page, 'Write a long reference list of arithmetic facts, with at least one hundred entries.');
    await page.locator('.message[data-role=assistant][data-status=streaming]').waitFor();
    await page.getByRole('button', { name: 'Stop reply' }).click();
    await page.getByText('Reply stopped', { exact: true }).waitFor();
    await page.reload();
    await page.getByText('Reply stopped', { exact: true }).waitFor();
    assert.equal(await page.locator('.message[data-role=user]').count(), 1);
    console.log('PASS visible Stop button cancelled generation and persisted its state');
}

async function checkRestart(page, reply, answer) {
    const readPid = () => page.evaluate(async () => (await (await fetch('/health/live')).json()).pid);
    const before = await readPid();
    console.log('OBSERVING', before, 'Stop the host, wait at least 12 seconds, and start it again.');
    await page.getByRole('button', { name: 'Host offline' }).waitFor({ timeout: 150_000 });
    assert.equal(await reply.locator('.message-content').innerText(), answer);
    console.log('PASS browser observed host offline with the existing conversation still visible');
    await page.getByRole('button', { name: 'Windows host ready' }).waitFor({ timeout: 150_000 });
    const after = await readPid();
    assert.notEqual(after, before);
    await checkReload(page, reply, answer);
    console.log('PASS browser reconnected to new host PID and reloaded the same history', { before, after });
}

async function checkVoiceFixture() {
    if (!fixture) return;
    const browser = await chromium.launch({
        executablePath: edge, headless: true,
        args: ['--use-fake-device-for-media-stream', `--use-file-for-fake-audio-capture=${path.resolve(fixture)}`],
    });
    try {
        const { page } = await setUp(browser);
        await page.getByRole('button', { name: 'Start recording' }).click();
        await page.locator('#waveform[data-state=listening]').waitFor();
        await page.waitForTimeout(2600);
        const transcription = page.waitForResponse((response) => response.url().endsWith('/api/prime/transcribe'));
        const started = performance.now();
        await page.getByRole('button', { name: 'Send voice message' }).click();
        const response = await transcription;
        const transcriptionMs = Math.round(performance.now() - started);
        assert.equal(response.status(), 200);
        const { text } = await response.json();
        assert.match(text, /sky/i, 'Whisper transcribed the known browser fixture');
        await page.locator('.message[data-role=user]').getByText(text).waitFor();
        await page.locator('.message[data-role=assistant][data-status=complete]').waitFor({ timeout: 65_000 });
        await page.locator('#waveform[data-state=speaking]').waitFor({ timeout: 65_000 });
        const autoPlaybackMs = Math.round(performance.now() - started);
        await page.getByRole('button', { name: 'Stop audio playback' }).click();
        await signOut(page);
        console.log('PASS fixture-fed browser AudioWorklet → Whisper → Qwen → Kokoro → Web Audio', { characters: text.length, transcriptionMs, autoPlaybackMs });
    } finally {
        await browser.close();
    }
}

async function run() {
    assert.match(origin, /^http:\/\/(?:127\.0\.0\.1|localhost):\d+$/);
    const browser = await chromium.launch({ executablePath: edge, headless: true });
    try {
        const { context, page } = await setUp(browser);
        const errors = [];
        page.on('pageerror', (error) => errors.push(error.message));
        const { reply, answer } = await checkStream(page);
        if (restartCheck) {
            await checkRestart(page, reply, answer);
        } else {
            await checkViewports(page);
            await checkReload(page, reply, answer);
            console.log('PASS reload restored exactly one prompt and identical reply');
            await checkManifest(context, page);
            await checkMarkdown(page);
            await checkOffline(context, page, reply, answer);
            await checkHardwareMic(page);
            await checkPlayback(page, reply);
            await checkCancel(page);
        }
        await signOut(page);
        assert.deepEqual(errors, []);
    } finally {
        await browser.close();
    }
    if (!restartCheck) await checkVoiceFixture();
}

run().catch((error) => { console.error(error); process.exitCode = 1; });
