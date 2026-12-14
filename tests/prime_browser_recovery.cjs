// Isolated browser regression for interrupted requests. The HTTP fixture uses no model or live Prime state.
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
const conversation = { id: 'isolated-recovery', title: 'Recovery check' };
const root = `/api/prime/conversations/${conversation.id}`;
const turnText = 'Isolated recovery prompt';
const sendBodies = [];
const stopBodies = [];
let durable;
let skipRecoveryRead = false;
let awaitingAcceptance;
let admittedResponse;
let signalRetry;
const receivedRetry = new Promise((resolve) => { signalRetry = resolve; });

function json(response, status, data) {
    response.writeHead(status, { 'Content-Type': 'application/json' });
    response.end(JSON.stringify(data));
}

function sse(response, name, data) {
    response.write(`event: ${name}\ndata: ${JSON.stringify(data)}\n\n`);
}

function accept(response) {
    response.writeHead(200, { 'Content-Type': 'text/event-stream' });
    sse(response, 'accepted', { request_id: durable.request_id, attempt: durable.attempt, user_id: 'user-1', assistant_id: 'assistant-1' });
}

function messages() {
    if (!durable) return [];
    const identity = { request_id: durable.request_id, attempt: durable.attempt };
    const failed = durable.status === 'failed';
    return [
        { ...identity, id: 'user-1', role: 'user', status: 'complete', text: turnText },
        { ...identity, id: 'assistant-1', role: 'assistant', status: durable.status, text: failed ? 'Archived partial reply.' : '', retryable: failed },
    ];
}

async function parsed(request) {
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    return JSON.parse(Buffer.concat(chunks).toString('utf8'));
}

async function route(request, response) {
    if (request.url === '/api/prime/session') {
        return json(response, 200, { authenticated: true, local: true, device: { id: 'local-fixture', name: 'Test browser' } });
    }
    if (request.url === '/api/prime/status') return json(response, 200, { inference_ready: true });
    if (request.url === '/api/prime/conversations') return json(response, 200, { conversations: [conversation] });
    if (request.url === root) {
        if (skipRecoveryRead) {
            skipRecoveryRead = false;
            return json(response, 503, { detail: 'Host temporarily restarting.' });
        }
        const active = durable?.status === 'streaming';
        return json(response, 200, {
            ...conversation, messages: messages(),
            active_request_id: active ? durable.request_id : null, active_attempt: active ? durable.attempt : null,
        });
    }
    if (request.url === `${root}/stream`) {
        const body = await parsed(request);
        sendBodies.push(body);
        if (!durable) {
            durable = { request_id: body.request_id, attempt: 1, status: 'failed' };
            skipRecoveryRead = true;
            // Durable admission happened before the connection dropped, with no `accepted` event delivered.
            response.writeHead(200, { 'Content-Type': 'text/event-stream' });
            response.write(': keep-alive\n\n', () => response.destroy());
            return;
        }
        assert.equal(body.request_id, durable.request_id);
        if (body.attempt === 1) {
            accept(response);
            sse(response, 'delta', { text: 'Archived partial reply.' });
            sse(response, 'done', { attempt: 1, status: 'failed' });
            response.end();
        } else {
            assert.equal(body.attempt, 2);
            durable = { ...durable, attempt: 2, status: 'streaming' };
            awaitingAcceptance = response;
            signalRetry();
        }
        return;
    }
    if (request.url === `${root}/cancel`) {
        stopBodies.push(await parsed(request));
        assert.ok(admittedResponse, 'No cancel before the browser receives acceptance');
        durable.status = 'cancelled';
        sse(admittedResponse, 'done', { attempt: 2, status: 'cancelled' });
        admittedResponse.end();
        return json(response, 200, { status: 'cancelling' });
    }
    const asset = request.url === '/' ? 'index.html' : request.url.match(/^\/prime-assets\/([a-z.-]+)$/)?.[1];
    const media = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.webmanifest': 'application/manifest+json' };
    if (!asset || !media[path.extname(asset)]) return json(response, 404, {});
    const content = await readFile(path.join(assets, asset));
    response.writeHead(200, { 'Content-Type': media[path.extname(asset)] });
    response.end(content);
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
            const page = await browser.newPage();
            page.setDefaultTimeout(8_000);
            const errors = [];
            page.on('pageerror', (error) => errors.push(error.message));
            await page.goto(`http://127.0.0.1:${server.address().port}`);
            await page.getByRole('button', { name: conversation.title }).click();
            await page.getByRole('heading', { name: 'Start a conversation' }).waitFor();
            const prompt = page.getByRole('textbox', { name: 'Message VIOLETT' });
            await prompt.fill(turnText);
            await prompt.press('Enter');
            await page.getByRole('button', { name: 'Retry sending' }).waitFor();
            assert.equal(await prompt.inputValue(), turnText);
            await prompt.press('Enter');
            await page.getByRole('button', { name: 'Retry reply' }).waitFor();
            assert.deepEqual(sendBodies[1], sendBodies[0], 'Enter reuses the unconfirmed request identity');
            await page.reload();
            await page.getByRole('button', { name: 'Retry reply' }).waitFor();

            await page.getByRole('button', { name: 'Retry reply' }).click();
            await page.getByRole('button', { name: 'Stop reply' }).click();
            await page.getByText('Stopping reply', { exact: true }).waitFor();
            // The browser deliberately holds its Stop while the fixture owns the acceptance boundary.
            await Promise.race([receivedRetry, new Promise((_, reject) => {
                setTimeout(() => reject(new Error('Retry never reached the fixture')), 3000).unref();
            })]);
            assert.equal(stopBodies.length, 0);
            assert.ok(awaitingAcceptance);
            assert.equal(sendBodies[2].request_id, sendBodies[0].request_id);
            assert.equal(sendBodies[2].attempt, 2);
            assert.equal(sendBodies[2].allow_cloud, false);
            admittedResponse = awaitingAcceptance;
            accept(admittedResponse);
            await page.getByText('Reply stopped', { exact: true }).waitFor();
            assert.deepEqual(stopBodies, [{ request_id: sendBodies[0].request_id, attempt: 2 }]);
            await page.reload();
            await page.getByText('Reply stopped', { exact: true }).waitFor();
            assert.deepEqual(await page.locator('.message[data-role=user] .message-content').allTextContents(), [turnText]);
            assert.deepEqual(errors, []);
            console.log('PASS browser fixture: ambiguous Enter retry deduplicated, failed turn retried in place, early Stop sent only for accepted attempt 2, one user message after reload');
        } finally {
            await browser.close();
        }
    } finally {
        server.closeAllConnections();
        await new Promise((resolve) => server.close(resolve));
    }
}

run().catch((error) => { console.error(error); process.exitCode = 1; });
