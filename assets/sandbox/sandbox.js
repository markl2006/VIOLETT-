"use strict";

(() => {
    if (!document.getElementById("feature-sandbox")) {
        // Older, cached HTML references the former page scripts.
        if (!location.search.includes("view=features")) {
            const url = new URL(location.href);
            url.searchParams.set("view", "features");
            location.replace(url);
        }
        return;
    }

    const get = id => document.getElementById(id);
    const endpoint = "/api/sandbox/evolution";
    const more = get("more-variants");
    const back = el("button", "Back to latest", "text-button");
    const historyError = el("p", "", "notice");
    back.type = "button";
    back.hidden = historyError.hidden = true;
    historyError.setAttribute("role", "alert");
    more.after(back, historyError);
    const cards = new Map();
    const graph = get("gpu-history");
    const samples = [];
    const bars = Array.from({length: 40}, () => graph.appendChild(document.createElement("span")));
    const num = new Intl.NumberFormat(undefined, {maximumFractionDigits: 1});
    const stageLabels = {designing: "Designing a feature", building: "Building the copy", testing: "Testing the copy"};
    const resultLabels = {improved: "Improved", mixed: "Mixed results", regressed: "Regressed", tied: "Tied",
        failed: "Failed", duplicate: "Already tested", inactive: "Didn’t activate",
        completed: "Complete", archived: "Archived"};
    let latest = null;
    let historyPage = null;
    let requestNumber = 0;
    let timer;

    function el(tag, text, className) {
        const node = document.createElement(tag);
        if (text !== undefined) node.textContent = text;
        if (className) node.className = className;
        return node;
    }

    function showText(id, text) {
        const node = get(id);
        text = text || "";
        if (node.textContent !== text) node.textContent = text;
        node.hidden = !text;
    }

    function asText(value) {
        if (value == null) return "";
        return typeof value === "string" ? value : JSON.stringify(value, null, 2);
    }

    function conversationText(value) {
        if (!Array.isArray(value) || !value.every(turn => turn && typeof turn.content === "string")) return asText(value);
        const speakers = {user: "Mark", assistant: "Violett", system: "System"};
        return value.map(turn => (speakers[turn.role] || turn.role) + " · " + turn.content).join("\n\n");
    }

    function duration(ms) {
        if (!Number.isFinite(ms)) return "—";
        if (ms < 60000) return num.format(ms / 1000) + " s";
        if (ms < 3600000) return num.format(ms / 60000) + " min";
        return num.format(ms / 3600000) + " h";
    }

    function statusLabel(variant) {
        return resultLabels[variant.outcome] || stageLabels[variant.status] || resultLabels[variant.status] || "Queued";
    }

    function tone(variant) {
        if (variant.outcome === "improved") return "good";
        if (["regressed", "failed", "mixed"].includes(variant.outcome) || variant.status === "failed") return "warning";
        return stageLabels[variant.status] ? "working" : "";
    }

    function renderActivity(lab) {
        const featureLab = lab.feature_lab;
        const active = featureLab?.active;
        const phase = lab.phase || "";
        let state = "Ready to explore";
        let indicator = "waiting";
        if (lab.archived) {
            state = "Archived · read-only";
        } else if (!lab.enabled) {
            state = "Paused";
            indicator = "paused";
        } else if (!featureLab) {
            state = "Waiting for the feature lab";
        } else if (/waiting for (?:GPU|conversation)|retrying after|rechecking available/i.test(phase)) {
            state = phase;
        } else if (active) {
            state = stageLabels[active.status] || active.phase || "Running an experiment";
            indicator = "running";
        } else if (phase && !/^(between |checking |continuing |ready|paused)/i.test(phase)) {
            state = phase;
        }

        showText("lab-state", state);
        get("lab-state").dataset.state = indicator;
        const name = active?.status === "designing" && active.name === active.phase ? "" : active?.name;
        showText("lab-name", name);
        const slot = lab.enabled && lab.inference?.feature_variant_id === active?.id ? lab.inference?.phase : "";
        const detail = slot || active?.phase;
        const description = detail && detail !== state && detail !== active?.name ? detail : "";
        showText("lab-description", description);
        const total = active?.total || 0;
        const done = active?.done || 0;
        get("lab-progress").hidden = !total || active.status !== "testing";
        if (total) {
            get("test-progress").max = total;
            get("test-progress").value = done;
            showText("test-count", num.format(done) + " / " + num.format(total));
        }
    }

    function renderCompute(lab) {
        const gpu = lab.gpu || {};
        const hasReading = !gpu.error && Number.isFinite(gpu.gpu_util_pct);
        showText("gpu-load", hasReading ? num.format(gpu.gpu_util_pct) + "%" : "—");
        const info = [gpu.name];
        if (Number.isFinite(gpu.used_vram_mb) && Number.isFinite(gpu.total_vram_mb)) {
            info.push(num.format(gpu.used_vram_mb / 1024) + " / " + num.format(gpu.total_vram_mb / 1024) + " GiB");
        }
        if (Number.isFinite(gpu.temp_c)) info.push(num.format(gpu.temp_c) + " °C");
        showText("gpu-spec", hasReading ? info.filter(Boolean).join(" · ") : "GPU telemetry unavailable");

        const now = Date.now();
        if (hasReading) samples.push({at: now, load: gpu.gpu_util_pct});
        while (samples.length && samples[0].at <= now - 60000) samples.shift();
        const buckets = Array(bars.length).fill(null);
        for (const sample of samples) {
            const index = bars.length - 1 - Math.floor((now - sample.at) / 1500);
            if (index >= 0) buckets[index] = sample.load;
        }
        bars.forEach((bar, i) => {
            const load = buckets[i];
            bar.style.height = load == null ? "0" : Math.max(2, Math.min(100, load)) + "%";
        });
        const work = lab.recent_work || {};
        showText("compute-window", work.window_seconds ? "Last " + num.format(work.window_seconds / 60) + " min" : "Last 5 min");
        showText("model-calls", Number.isFinite(work.calls) ? num.format(work.calls) : "—");
        showText("output-tokens", Number.isFinite(work.tokens) ? num.format(work.tokens) : "—");
        showText("inference-time", duration(work.compute_ms));
        const total = Number.isFinite(lab.compute_ms) && Number.isFinite(lab.tokens)
            ? "All feature experiments · " + (Number.isFinite(lab.calls) ? num.format(lab.calls) + " calls · " : "") +
              duration(lab.compute_ms) + " inference · " + num.format(lab.tokens) + " tokens" : "";
        showText("compute-total", total);
    }

    function disclosure(title) {
        const item = el("details", undefined, "disclosure");
        item.append(el("summary", title));
        return item;
    }

    function scoreLine(variant) {
        if (!variant.done || !Number.isFinite(variant.base_passed) || !Number.isFinite(variant.variant_passed)) return "";
        return "Passed " + variant.base_passed + " / " + variant.done + " with the base and " +
            variant.variant_passed + " / " + variant.done + " with the copy.";
    }

    function renderEvidence(result) {
        const section = el("details");
        const verdict = result.passed_variant
            ? (result.passed_base ? "Both passed" : "Improved") : (result.passed_base ? "Regressed" : "Both missed");
        const split = result.split ? " · " + String(result.split).replaceAll("_", " ") : "";
        section.append(el("summary", (result.label || "Test case") + " · " + verdict + split));
        section.append(el("p", "Input", "detail-label"), el("p", conversationText(result.input), "case-text"));
        section.append(el("p", "Expected", "detail-label"), el("p", asText(result.expected), "case-text"));
        const pair = el("div", undefined, "answer-pair");
        for (const [label, value] of [["Base output", result.base_output], ["Variant output", result.variant_output]]) {
            const col = el("div");
            col.append(el("p", label, "detail-label"), el("p", asText(value) || "No output", "case-text"));
            pair.append(col);
        }
        section.append(pair);
        if (result.reused) section.append(el("p", "Both produced the same model input and shared one answer.", "meta"));
        return section;
    }

    function renderDetail(card, data) {
        const score = scoreLine(data);
        card.scores.textContent = score;
        card.scores.hidden = !score;
        const results = data.results || [];
        const openCases = new Set([...card.cases.querySelectorAll("details[open]")].map(item => item.dataset.index));
        card.evidence.hidden = !results.length;
        card.evidence.firstElementChild.textContent = "Test results (" + results.length + ")";
        card.cases.replaceChildren(...results.map((result, i) => {
            const row = el("li");
            const detail = renderEvidence(result);
            detail.dataset.index = String(i);
            detail.open = openCases.has(String(i));
            row.append(detail);
            return row;
        }));
        card.source.hidden = !data.source && !data.base_source;
        card.copy.textContent = asText(data.source);
        card.original.textContent = asText(data.base_source);
        card.copyPanel.hidden = !card.copy.textContent;
        card.originalPanel.hidden = !card.original.textContent;
    }

    function detailKey(variant) {
        return [variant.status, variant.done, variant.updated].join("|");
    }

    async function loadDetail(card) {
        if (!card.row.open || !card.variant) return;
        const key = detailKey(card.variant);
        if (key === card.loaded || card.pending) return;
        card.pending = true;
        card.message.hidden = Boolean(card.loaded);
        card.message.textContent = "Loading details…";
        try {
            const response = await fetch("/api/sandbox/variants/" + encodeURIComponent(card.variant.id), {cache: "no-store"});
            if (!response.ok) throw new Error("The experiment details are unavailable.");
            const detail = await response.json();
            renderDetail(card, detail);
            card.loaded = key;
            card.message.hidden = true;
        } catch (error) {
            card.message.textContent = error.message;
            card.message.hidden = false;
        } finally {
            card.pending = false;
        }
    }

    function createCard() {
        const row = el("details", undefined, "variant");
        const summary = el("summary");
        const top = el("span", undefined, "variant-head");
        const name = el("strong", undefined, "variant-name");
        const outcome = el("span", undefined, "outcome");
        const line = el("span", undefined, "variant-summary");
        top.append(name, outcome);
        summary.append(top, line);
        const body = el("div", undefined, "variant-body");
        const idea = el("p", undefined, "variant-description");
        const scores = el("p", undefined, "scores");
        const message = el("p", undefined, "meta");
        const evidence = disclosure("Test results");
        const cases = el("ol", undefined, "case-list");
        evidence.append(cases);
        const source = disclosure("Feature source");
        const copyPanel = el("div");
        const originalPanel = el("div");
        const copy = el("pre");
        const original = el("pre");
        copyPanel.append(el("p", "Experiment copy", "detail-label"), copy);
        originalPanel.append(el("p", "Base", "detail-label"), original);
        source.append(copyPanel, originalPanel);
        scores.hidden = evidence.hidden = source.hidden = true;
        body.append(idea, scores, evidence, source, message);
        row.append(summary, body);
        const card = {row, name, outcome, line, idea, scores, message, evidence, cases, source, copy, original,
            copyPanel, originalPanel};
        row.addEventListener("toggle", () => loadDetail(card));
        return card;
    }

    function renderVariants(featureLab) {
        const recent = featureLab?.variants || [];
        const total = featureLab?.total ?? recent.length;
        // History stays anchored while the lab starts new experiments. Refresh a
        // visible row's progress without jumping away from the user's selection.
        const all = historyPage ? new Map(historyPage.rows) : new Map();
        for (const variant of recent.slice(0, 6)) {
            if (!historyPage || historyPage.rows.has(variant.id)) {
                all.set(variant.id, variant);
                if (historyPage) historyPage.rows.set(variant.id, variant);
            }
        }
        for (const [id, card] of cards) {
            if (card.row.open && !all.has(id)) all.set(id, card.variant);
        }
        const visible = [...all.values()].sort((a, b) => b.id - a.id);
        showText("variant-count", total ? num.format(total) + (total === 1 ? " experiment" : " experiments") : "");
        showText("variant-empty", visible.length ? "" : featureLab ? "No variants yet." : "Connecting to the lab…");
        more.hidden = historyPage ? historyPage.next == null : total <= 6;
        more.disabled = Boolean(historyPage?.loading);
        more.textContent = more.disabled ? "Loading…" : "Load earlier variants";
        back.hidden = !historyPage;
        const wanted = new Set(visible.map(v => v.id));
        for (const [id, card] of cards) {
            if (!wanted.has(id)) {
                card.row.remove();
                cards.delete(id);
            }
        }
        const container = get("variants");
        for (const [index, variant] of visible.entries()) {
            const card = cards.get(variant.id) || createCard();
            cards.set(variant.id, card);
            card.variant = variant;
            card.name.textContent = variant.name || "Designing a feature";
            card.outcome.textContent = statusLabel(variant);
            card.outcome.dataset.tone = tone(variant);
            const short = variant.summary || variant.idea || variant.phase || "";
            card.line.textContent = short;
            card.line.hidden = !short;
            card.idea.textContent = short === variant.idea ? "" : variant.idea || "";
            card.idea.hidden = !card.idea.textContent;
            if (container.children[index] !== card.row) {
                container.insertBefore(card.row, container.children[index] || null);
            }
            if (card.row.open) loadDetail(card);
        }
    }

    async function refresh() {
        clearTimeout(timer);
        const current = ++requestNumber;
        try {
            const response = await fetch(endpoint, {cache: "no-store"});
            if (!response.ok) throw new Error("The local lab is unavailable.");
            const next = await response.json();
            if (current !== requestNumber) return;
            latest = next;
            showText("connection-error", "");
            renderActivity(next);
            renderCompute(next);
            renderVariants(next.feature_lab);
        } catch {
            if (current !== requestNumber) return;
            showText("connection-error", "Connection lost. Reconnecting to the lab…");
            showText("lab-state", "Disconnected");
            get("lab-state").dataset.state = "paused";
        } finally {
            if (current === requestNumber) timer = setTimeout(refresh, 1500);
        }
    }

    more.addEventListener("click", async () => {
        const recent = latest?.feature_lab?.variants?.slice(0, 6) || [];
        if (!recent.length || historyPage?.loading) return;
        if (!historyPage) {
            historyPage = {rows: new Map(recent.map(v => [v.id, v])), next: recent[recent.length - 1].id};
        }
        const page = historyPage;
        if (page.next == null) return;
        page.loading = true;
        historyError.hidden = true;
        renderVariants(latest.feature_lab);
        try {
            const response = await fetch("/api/sandbox/variants?before=" + encodeURIComponent(page.next), {cache: "no-store"});
            if (!response.ok) throw new Error();
            const data = await response.json();
            if (historyPage !== page) return;
            for (const variant of data.variants) page.rows.set(variant.id, variant);
            page.next = data.next_before;
        } catch {
            if (historyPage === page) {
                historyError.textContent = "Couldn’t load earlier variants. Try again.";
                historyError.hidden = false;
            }
        } finally {
            page.loading = false;
            if (historyPage === page) renderVariants(latest.feature_lab);
        }
    });
    back.addEventListener("click", () => {
        historyPage = null;
        historyError.hidden = true;
        renderVariants(latest.feature_lab);
    });
    refresh();
})();
