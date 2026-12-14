(() => {
    "use strict";

    const $ = id => document.getElementById(id);
    const number = new Intl.NumberFormat(undefined, {maximumFractionDigits: 2});
    const views = [...document.querySelectorAll("[data-view]")];
    const pages = [...document.querySelectorAll("#nav a")];
    const unavailable = "—";
    const dbSeconds = value => new Date(value * 1000);
    const fmt = value => Number.isFinite(value) ? number.format(value) : unavailable;
    const pct = value => Number.isFinite(value) ? fmt(value * 100) + "%" : unavailable;
    const ms = value => Number.isFinite(value) ? fmt(value) + " ms" : unavailable;
    const duration = seconds => Number.isFinite(seconds) ?
        (seconds < 60 ? fmt(Math.floor(seconds)) + " s" : fmt(Math.floor(seconds / 60)) + " min") : unavailable;
    const when = value => Number.isFinite(value) && value > 0 ? dbSeconds(value).toLocaleString() : unavailable;
    const pretty = value => String(value || unavailable).replaceAll("_", " ").replace(/^./, ch => ch.toUpperCase());
    const sameId = (a, b) => a != null && b != null && String(a) === String(b);
    const renderedKeys = new Map();
    let data, token, pairingRequired=false, busy = false, online = false, refreshing = false, pendingControl;
    let page = "overview", campaignId = null, selectedVariant = null;
    let detail, detailStamp, detailRequest = 0, memoryRequest = 0, memoryStamp, memoryRows = [];
    let searchTimer, sessionAt = 0;
    const samples = [];
    const endpoint = "/api/genesis";

    function el(tag, content, cls) {
        const element = document.createElement(tag);
        if (content != null) element.textContent = String(content);
        if (cls) element.className = cls;
        return element;
    }
    function badge(value) {
        const result = el("span", pretty(value), "badge");
        const key = String(value || "").toLowerCase();
        if (["completed", "elite", "validated", "approved", "deployed"].includes(key)) result.dataset.tone = "good";
        if (["running", "working", "promising", "evaluating", "planning", "implementing"].includes(key)) result.dataset.tone = "work";
        if (["failed", "rejected", "emergency", "cancelled"].includes(key)) result.dataset.tone = "warn";
        return result;
    }
    function empty(message) { return el("p", message, "empty"); }
    function metrics(items) {
        const list = el("dl", null, "kv");
        for (const [label, value] of items) {
            const item = el("div");
            item.append(el("dt", label), el("dd", value ?? unavailable));
            list.append(item);
        }
        return list;
    }
    function fold(label, contents) {
        const d = el("details");
        d.append(el("summary", label), contents);
        return d;
    }
    function raw(value) { return el("pre", typeof value === "string" ? value : JSON.stringify(value, null, 2)); }
    function table(headers, rows) {
        const wrap = el("div", null, "table-scroll"), body = el("tbody"), t = el("table"), head = el("thead"), top = el("tr");
        for (const title of headers) { const th = el("th", title); th.scope = "col"; top.append(th); }
        head.append(top);
        for (const fields of rows) {
            const row = el("tr");
            for (const field of fields) {
                const cell = el("td");
                if (field instanceof Node) cell.append(field);
                else cell.textContent = field ?? unavailable;
                row.append(cell);
            }
            body.append(row);
        }
        t.append(head, body);
        wrap.append(t);
        return wrap;
    }
    // Leave disclosures, keyboard focus and selection alone when a poll repeats the same records.
    function update(id, source, paint) {
        const stamp = JSON.stringify(source);
        if (renderedKeys.get(id) === stamp) return;
        renderedKeys.set(id, stamp);
        const box = $(id);
        const open = new Set([...box.querySelectorAll("details[open] > summary")].map(s => s.textContent));
        const focus = box.contains(document.activeElement) ? document.activeElement.dataset.focus : undefined;
        box.replaceChildren(...[].concat(paint()));
        for (const d of box.querySelectorAll("details")) if (open.has(d.firstElementChild.textContent)) d.open = true;
        if (focus) [...box.querySelectorAll("[data-focus]")].find(x => x.dataset.focus === focus)?.focus({preventScroll: true});
    }
    async function request(url, options = {}) {
        const res = await fetch(url, {cache: "no-store", credentials: "same-origin", ...options});
        if (!res.ok) {
            const payload = await res.json().catch(() => ({}));
            const error = new Error(typeof payload.detail === "string" ? payload.detail : "Request failed (" + res.status + ").");
            error.status = res.status;
            throw error;
        }
        return res.json();
    }
    function alertError(message) {
        $("error").textContent = message;
        $("error").hidden = !message;
    }
    function currentCampaign() { return data?.campaigns?.find(c => sameId(c.id, campaignId)); }
    function currentVariants() { return (data?.variants || []).filter(v => sameId(v.campaign_id, campaignId)); }
    function activeCampaign(c) { return ["queued", "running", "paused"].includes(c.status); }
    function option(value, label) { const opt = el("option", label); opt.value = String(value); return opt; }
    function card(title, ...children) {
        const article = el("article", null, "card"), head = el("header", null, "card-heading");
        head.append(el("h3", title)); article.append(head, ...children); return article;
    }
    function goToVariant(v) {
        campaignId = v.campaign_id;
        selectedVariant = v.id;
        if (location.hash === "#evolution") render();
        else location.hash = "evolution";
    }
    function variantButton(v) {
        const button = el("button", v.name, "link");
        button.type = "button"; button.dataset.focus = "v-" + v.id;
        button.addEventListener("click", () => goToVariant(v));
        return button;
    }
    function variantList(rows) {
        const list = el("ul", null, "list");
        for (const v of rows) {
            const item = el("li"), top = el("div", null, "list-head");
            top.append(variantButton(v), badge(v.classification || v.status));
            item.append(top);
            if (v.reason || v.hypothesis) item.append(el("p", v.reason || v.hypothesis));
            list.append(item);
        }
        return list;
    }
    function changePage() {
        const next = location.hash.slice(1);
        page = views.some(v => v.dataset.view === next) ? next : "overview";
        for (const view of views) view.hidden = view.dataset.view !== page;
        for (const link of pages) {
            const active = link.hash === "#" + page;
            if (active) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
            if (active) $("view-title").textContent = link.textContent;
        }
        $("page-select").value = page;
        document.title = $("view-title").textContent + " · VIOLETT Genesis";
        render();
    }
    function syncPickers() {
        const campaigns = data.campaigns || [];
        if (!currentCampaign()) { campaignId = campaigns[0]?.id ?? null; selectedVariant = null; }
        for (const id of ["line-campaign","research-campaign","fitness-campaign"]) {
            const picker = $(id), signature = campaigns.map(c => c.id + "-" + c.title).join("|");
            if (picker.dataset.signature !== signature) {
                picker.replaceChildren(...(campaigns.length ? campaigns.map(c => option(c.id, "#" + c.id + " · " + c.title)) : [option("", "No campaigns")]));
                picker.dataset.signature = signature;
            }
            picker.disabled = campaigns.length <= 1;
            picker.value = String(campaignId ?? "");
        }
    }
    function controls() {
        const current = data?.control?.mode, can = online && Boolean(token) && !busy;
        const actions = {running: ["pause", "Pause campaign"], paused: ["resume", "Resume campaign"],
            emergency: ["rearm", "Rearm Genesis"]};
        const [action, name] = actions[current] || ["start", "Start campaign"];
        $("primary").textContent = name;
        $("primary").dataset.action = action;
        $("primary").disabled = !can;
        $("stop").hidden = !["running","paused"].includes(current);
        $("stop").disabled = !can;
        $("emergency").disabled = !can || current === "emergency";
        $("mode-label").hidden = action !== "start";
        const qwen = $("campaign-mode").querySelector("[value=qwen]");
        qwen.disabled = !data?.inference?.model_available;
        if (qwen.disabled && $("campaign-mode").value === "qwen") $("campaign-mode").value = "reference";
        $("campaign-mode").disabled = !can;
        $("pairing").hidden = !online || !pairingRequired;
        $("control-message").textContent = !online ? "" : !token ? "Controls require a local operator session." :
            busy ? "Updating the supervisor…" : "";
    }
    async function session() {
        sessionAt = Date.now();
        try { token = (await request(endpoint + "/session", {headers: {"X-Genesis-Client":"control-center"}})).token; pairingRequired=false; }
        catch (err) { token = null; pairingRequired=err.status===401; }
        controls();
    }
    async function control(action) {
        if (busy || !online || !token) return;
        busy = true; controls();
        const body = {action};
        if (action === "start") body.mode = $("campaign-mode").value;
        let issue;
        try {
            await request(endpoint + "/control", {method:"POST", headers:{"Content-Type":"application/json","X-Genesis-Token":token}, body: JSON.stringify(body)});
            alertError("");
        } catch (err) {
            issue = err.message;
            if (err.status === 403) await session();
        } finally {
            busy = false;
            await refresh();
            if (issue) alertError(issue);
            controls();
        }
    }
    function ask(action) {
        const desc = {
            stop: ["Stop this campaign?", "The supervisor will cancel its remaining work and keep completed evidence.", "Stop campaign"],
            emergency_stop: ["Stop all Genesis work?", "Workers will be stopped and new campaigns blocked until you rearm Genesis.", "Emergency stop"],
            rearm: ["Rearm Genesis?", "Allow a new manual campaign after the emergency stop. Completed and cancelled runs remain in history.", "Rearm Genesis"],
        }[action];
        if (!desc) { control(action); return; }
        pendingControl = action;
        $("confirm-title").textContent = desc[0]; $("confirm-body").textContent = desc[1]; $("confirm-action").textContent = desc[2];
        $("confirm").returnValue = ""; $("confirm").showModal();
    }
    function hardware(gpu) {
        if (!gpu || gpu.error) return empty("GPU telemetry unavailable.");
        const usage = Number.isFinite(gpu.used_vram_mb) && Number.isFinite(gpu.total_vram_mb)
            ? fmt(gpu.used_vram_mb / 1024) + " / " + fmt(gpu.total_vram_mb / 1024) + " GiB" : unavailable;
        return metrics([["Utilization", Number.isFinite(gpu.gpu_util_pct) ? fmt(gpu.gpu_util_pct) + "%" : unavailable],
            ["VRAM", usage], ["Temperature", Number.isFinite(gpu.temp_c) ? fmt(gpu.temp_c) + " °C" : unavailable]]);
    }
    function overview() {
        const {campaigns = [], variants = [], totals = {}, control = {}, baseline} = data;
        const active = campaigns.filter(activeCampaign);
        $("mode").textContent = pretty(control.mode);
        $("mode").dataset.tone = badge(control.mode).dataset.tone || "";
        update("current", [active[0], control.mode], () => {
            const c = active[0];
            if (c) return [el("h4", c.title), el("p", c.objective, "objective")];
            const title = control.mode === "emergency" ? "Emergency stop engaged" : "Ready for a research campaign";
            return [el("h4", title), el("p", control.mode === "emergency" ? "Rearm Genesis to accept new work." :
                "Compare retrieval implementations on a fictional Obsidian vault.", "objective")];
        });
        const activeRows = variants.filter(v => active.some(c => sameId(c.id, v.campaign_id)));
        const gen = activeRows.filter(v => v.started != null).map(v => v.generation).filter(Number.isFinite);
        const releaseCandidates = (data.releases || []).filter(r => !["deployed","rolled_back","rejected"].includes(r.stage));
        const activeBranches = activeRows.filter(v => v.arm === "evolution" && ["queued","working"].includes(v.status) &&
            !activeRows.some(child => sameId(child.parent_id,v.id)));
        const counts = [["Active campaigns", active.length], ["Experiments recorded", totals.variants],
            ["Current generation", gen.length ? Math.max(...gen) : null], ["Active lineages", activeBranches.length],
            ["Validated discoveries", totals.discoveries], ["Release candidates", releaseCandidates.length]];
        update("totals", counts, () => counts.map(([label, value]) => {
            const dl = el("dl", null, "stat"); dl.append(el("dt", label), el("dd", fmt(value))); return dl;
        }));
        const latest = [...variants].sort((a,b) => (b.finished || b.started || 0) - (a.finished || a.started || 0)).filter(v => v.started || v.finished).slice(0, 3);
        update("latest", latest, () => latest.length ? variantList(latest) : empty("Experiment results will appear here after the first run."));
        update("quick-compute", data.gpu, () => hardware(data.gpu));
        update("baseline", baseline, () => {
            if (!baseline || !Object.keys(baseline).length) return empty("A production baseline has not been recorded.");
            return baselineView(baseline);
        });
    }
    function eventList(events) {
        if (!events?.length) return empty("No activity recorded.");
        const list = el("ul", null, "list");
        for (const e of events) {
            const li = el("li");
            li.append(el("time", when(e.at)), el("p", e.message));
            list.append(li);
        }
        return list;
    }
    function workers() {
        const rows = data.workers || [], variants = data.variants || [];
        $("worker-count").textContent = fmt(rows.length) + " active";
        update("workers", rows, () => rows.length ? rows.map(w => {
            const v = variants.find(v => sameId(v.id, w.variant_id)), c = data.campaigns.find(c => sameId(c.id,w.campaign_id));
            const box = el("div", null, "worker");
            if (v) box.append(variantButton(v)); else box.append(el("h4",w.name));
            if (c) box.append(el("p",c.objective,"body-text"));
            box.append(metrics([["Stage",w.stage], ["Elapsed",duration(w.elapsed_seconds)], ["Parent",v?.parent_id ? "#" + v.parent_id : "Baseline"], ["Resource usage", w.resource_usage ?? unavailable]]));
            if (v?.hypothesis) box.append(el("p",v.hypothesis,"body-text"));
            return box;
        }) : empty("No workers are executing an experiment."));
        update("events", data.events, () => eventList(data.events));
    }
    function research() {
        const c = currentCampaign(), rows = currentVariants();
        update("research", [c, rows], () => {
            if (!c) return card("Research campaigns", empty("No research campaigns have started."));
            const budget = c.budget || {};
            const info = [el("p", c.objective, "body-text"),metrics([["Mode",pretty(c.mode)],["Status",pretty(c.status)],["Started",when(c.started)],["Seed",fmt(c.seed)]])];
            if (c.summary) info.push(el("p", c.summary,"body-text"));
            const spending = ["evolution","control"].filter(arm => c.usage?.[arm] && (arm !== "control" || c.mode === "qwen")).map(arm => {
                const u = c.usage[arm];
                function remaining(key, unresolved) {
                    return [budget[key],u[key],u[unresolved]].every(Number.isFinite)
                        ? Math.max(0, budget[key] - u[key] - u[unresolved]) : null;
                }
                return [pretty(arm), fmt(remaining("prompt_tokens","unresolved_prompt_tokens")), fmt(remaining("output_tokens","unresolved_output_tokens")),
                    duration(remaining("inference_ms","unresolved_inference_ms") == null ? null : remaining("inference_ms","unresolved_inference_ms") / 1000)];
            });
            const budgetView = metrics([["Wall time limit",duration(budget.wall_seconds)],["Generation limit",fmt(budget.generations)],
                ["Worker limit",fmt(budget.workers)],["API budget", Number.isFinite(budget.api_cents) ? "$" + fmt(budget.api_cents/100) : unavailable]]);
            const list = [card(c.title,...info),card("Acceptance criteria", el("p", c.criteria || "No criteria recorded.","body-text")),
                card("Hypotheses",rows.length ? variantList(rows) : empty("No variants yet."))];
            list.push(card("Research budget", budgetView, ...(spending.length ? [table(["Arm","Prompt tokens left","Output tokens left","Inference time left"],spending)] : [])));
            return list;
        });
    }
    function baselineView(b) {
        const fields = [];
        const prime = "prime_source_sha256" in b ? b.prime_source_sha256 : b.production_source_sha256 || b.source_sha256;
        fields.push(["Prime source SHA-256", prime || "Not captured"]);
        if (b.source_commit) fields.push(["Sanitized research commit", b.source_commit]);
        if (b.python) fields.push(["Python", b.python]);
        if (b.status) fields.push(["Status", pretty(b.status)]);
        if (b.available === false) return empty(b.reason || "A production baseline has not been captured.");
        return [...(fields.length ? [metrics(fields)] : []),fold("Baseline manifest", raw(b))];
    }
    async function refresh() {
        if (refreshing) return;
        refreshing = true;
        try {
            data = await request(endpoint);
            if (data.gpu && !data.gpu.error && Number.isFinite(data.gpu.gpu_util_pct)) {
                samples.push([Date.now(), data.gpu.gpu_util_pct]);
            }
            while (samples.length && samples[0][0] < Date.now() - 60000) samples.shift();
            if (!online) alertError("");
            online = true; $("connection").dataset.ok = "true"; $("connection").textContent = "Connected";
            render();
        } catch {
            online = false; $("connection").dataset.ok = "false"; $("connection").textContent = "Disconnected";
            alertError(data ? "Connection lost. Showing the last received measurements." : "Couldn’t reach the Genesis supervisor.");
        } finally {
            refreshing = false; controls();
        }
    }

    function drawTreeLines() {
        if (page !== "evolution") return;
        const tree = document.querySelector(".tree"), svg = tree?.querySelector("svg");
        if (!tree || !svg) return;
        const bounds = tree.getBoundingClientRect(), nodes = new Map();
        for (const n of tree.querySelectorAll(".tree-node")) nodes.set(n.dataset.id,n);
        svg.setAttribute("width", String(tree.scrollWidth)); svg.setAttribute("height", String(tree.scrollHeight));
        svg.replaceChildren();
        for (const node of nodes.values()) {
            const parent = nodes.get(node.dataset.parent);
            if (!parent) continue;
            const src = parent.getBoundingClientRect(), dst = node.getBoundingClientRect();
            const x = src.right - bounds.left, y = src.top + src.height / 2 - bounds.top;
            const x2 = dst.left - bounds.left, y2 = dst.top + dst.height / 2 - bounds.top;
            const mid = (x+x2)/2, edge = graphic("path", {d:`M${x},${y} C${mid},${y} ${mid},${y2} ${x2},${y2}`,
                stroke: node.getAttribute("aria-pressed") === "true" ? "#cbb9fa" : "#595368", fill:"none", "stroke-width":1.5});
            svg.append(edge);
        }
    }
    function graphic(tag, attrs) {
        const node = document.createElementNS("http://www.w3.org/2000/svg",tag);
        for (const [key,val] of Object.entries(attrs)) node.setAttribute(key,String(val));
        return node;
    }
    function buildTree(rows) {
        if (!rows.length) return empty("The campaign’s parent and child implementations will appear here.");
        const wrap = el("div",null,"line-scroll"), tree = el("div",null,"tree");
        const edges = graphic("svg", {"aria-hidden":"true",class:"tree-edge"});
        tree.append(edges);
        const generations = [...new Set(rows.map(v => v.generation))].sort((a,b) => a-b);
        for (const gen of generations) {
            const col = el("div",null,"tree-column");
            col.append(el("h4","Generation " + fmt(gen)));
            for (const v of rows.filter(row => row.generation === gen)) {
                const button = el("button",null,"tree-node");
                button.type = "button"; button.dataset.id = String(v.id); button.dataset.parent = String(v.parent_id ?? "");
                button.dataset.focus = "tree-" + v.id; button.setAttribute("aria-pressed", String(sameId(v.id,selectedVariant)));
                button.append(el("span",v.name),el("small",pretty(v.classification || v.status)));
                if (Number.isFinite(v.metrics?.accuracy)) button.append(el("small",pct(v.metrics.accuracy) + " grounded"));
                if (Number.isFinite(v.metrics?.research_score)) button.append(el("small",fmt(v.metrics.research_score) + " research fitness"));
                button.addEventListener("click", () => { selectedVariant=v.id; evolution(); });
                col.append(button);
            }
            tree.append(col);
        }
        wrap.append(tree); requestAnimationFrame(drawTreeLines);
        return wrap;
    }
    function evolution() {
        const rows = currentVariants();
        if (!rows.some(v => sameId(v.id,selectedVariant))) selectedVariant = rows[0]?.id ?? null;
        const chosen = rows.find(v => sameId(v.id,selectedVariant));
        $("lineage-count").textContent = rows.length ? rows.length + (rows.length === 1 ? " implementation" : " implementations") : "";
        const scroll = $("lineage").querySelector(".line-scroll")?.scrollLeft ?? 0;
        update("lineage", [rows,selectedVariant], () => buildTree(rows));
        if (scroll && $("lineage").firstElementChild) $("lineage").firstElementChild.scrollLeft = scroll;
        $("variant-panel").hidden = !chosen;
        if (!chosen) { detail=null; detailStamp=null; ++detailRequest; return; }
        $("variant-name").textContent = chosen.name;
        const label = badge(chosen.classification || chosen.status);
        $("variant-badge").textContent = label.textContent; $("variant-badge").dataset.tone = label.dataset.tone || "";
        if (!sameId(detail?.id,chosen.id)) detail = null;
        const stamp = JSON.stringify([chosen.id,chosen.stage,chosen.status,chosen.finished,chosen.source_hash,chosen.classification]);
        if (detailStamp !== stamp) {
            detailStamp = stamp;
            const seq = ++detailRequest;
            request(endpoint + "/variants/" + encodeURIComponent(chosen.id)).then(row => {
                if (seq !== detailRequest || !sameId(chosen.id,selectedVariant)) return;
                detail = row;
                if (page === "evolution") evolution();
            }).catch(err => {
                if (seq !== detailRequest) return;
                detail = {id:chosen.id,error:err.message}; detailStamp = null;
                if (page === "evolution") paintVariant(chosen);
            });
        }
        paintVariant(chosen);
    }
    function paintVariant(v) {
        update("variant-detail",[v,detail], () => {
            const result = [el("p",v.hypothesis,"body-text"),metrics([["Arm",pretty(v.arm)],["Generation",fmt(v.generation)],
                ["Parent",v.parent_id != null ? "#" + v.parent_id : "Baseline root"],["Grounded accuracy",pct(v.metrics?.accuracy)],
                ["p95 lookup",ms(v.metrics?.p95_ms)],["Research fitness",fmt(v.metrics?.research_score)],["Release fitness",fmt(detail?.receipt?.fitness)]])];
            if (v.reason) result.push(el("p",v.reason,"body-text"));
            if (v.comparison?.message) result.push(el("p",v.comparison.message,"body-text"));
            if (detail?.error) result.push(empty("Couldn’t load the evidence. " + detail.error));
            else if (!detail) result.push(el("p","Loading evidence…","table-note"));
            else {
                const gates = {...detail.receipt?.gates,...v.comparison?.gates};
                if (Object.keys(gates).length) result.push(fold("Evaluation gates",table(["Gate","Result"],Object.entries(gates).map(([k,x]) => [pretty(k),x === true ? "Passed" : x === false ? "Failed" : "Unverified"]))));
                if (detail.diff) result.push(fold("Implementation diff",raw(detail.diff)));
                if (detail.program) result.push(fold("Implementation",raw(detail.program)));
                if (detail.receipt) result.push(fold("Evaluation receipt",raw(detail.receipt)));
                if (detail.confirmation) result.push(fold("Independent confirmation",raw(detail.confirmation)));
                if (detail.events?.length) result.push(fold("Variant log",eventList(detail.events)));
            }
            return result;
        });
    }
    const charts = {
        accuracy: {name:"Grounded top-one accuracy", unit:pct},
        research_score: {name:"Research fitness", unit:fmt},
        source_grounding: {name:"Supporting evidence accuracy", unit:pct},
        task_completion: {name:"Task completion", unit:pct},
        fitness: {name:"Release fitness", unit:fmt},
        regression: {name:"Variants with a regression", unit:pct, rate:true},
        success: {name:"Variants passing improvement gates", unit:pct, rate:true},
        p95_ms: {name:"p95 lookup time", unit:ms, lower:true},
        lookup_ms: {name:"Total lookup time per evaluation", unit:ms, lower:true},
        program_bytes: {name:"Implementation size", unit:v => fmt(v) + " B", lower:true},
    };
    function trend(rows,key) {
        const config = charts[key], gens = [...new Set(rows.map(r => r.generation))].sort((a,b) => a-b);
        const scored = rows.filter(r => r.status === "completed"), base = scored.find(r => r.arm === "baseline")?.metrics?.[key];
        const series = config.rate ? [["Evaluated variants","#c4acfa"]] :
            [["Best in generation","#c4acfa"],["Generation average","#89cdb7"],["Baseline","#a9a3b9"]];
        const points = gens.map(gen => {
            const trials = scored.filter(r => r.generation === gen && r.arm === "evolution");
            if (config.rate) {
                const compared = trials.filter(r => typeof r.comparison?.improved === "boolean" && Number.isFinite(r.comparison.lost));
                const count = compared.filter(r => key === "regression" ? r.comparison.lost > 0 : r.comparison.improved).length;
                return [gen,compared.length ? count/compared.length : null];
            }
            const vals = trials.map(r => r.metrics?.[key]).filter(Number.isFinite);
            return [gen,vals.length ? (config.lower ? Math.min(...vals) : Math.max(...vals)) : null,
                vals.length ? vals.reduce((sum,x) => sum+x,0)/vals.length : null, base];
        });
        const values = points.flatMap(p => p.slice(1)).filter(Number.isFinite);
        if (!values.length) return empty(key === "fitness" ? "Weighted fitness is unavailable until all required gates have independent results." : "No comparable measurements for this metric yet.");
        const width=640, height=165, left=60, right=615, top=10, bottom=130;
        const ceiling = config.unit === pct ? 1 : Math.max(...values, 0.0001);
        const x = i => points.length === 1 ? (left+right)/2 : left+(right-left)*i/(points.length-1);
        const y = v => bottom - (bottom-top)*Math.min(ceiling,Math.max(0,v))/ceiling;
        const svg = graphic("svg",{viewBox:`0 0 ${width} ${height}`,class:"chart",role:"img","aria-label":config.name + " by generation"});
        for (const factor of [0,.5,1]) {
            const v=ceiling*factor, t=graphic("text",{x:left-8,y:y(v)+4,"text-anchor":"end"});
            t.textContent=config.unit(v);
            svg.append(graphic("line",{x1:left,x2:right,y1:y(v),y2:y(v),stroke:"#373541"}),t);
        }
        series.forEach(([label,color],j) => {
            let path="";
            points.forEach((row,i) => {
                const v=row[j+1]; if (!Number.isFinite(v)) return;
                path += (i>0 && Number.isFinite(points[i-1][j+1]) ? " L" : " M") + x(i) + " " + y(v);
            });
            svg.append(graphic("path",{d:path,fill:"none",stroke:color,"stroke-width":2,"stroke-dasharray":j===2?"4 4":"none"}));
            points.forEach((row,i) => {
                if (!Number.isFinite(row[j+1])) return;
                const dot=graphic("circle",{cx:x(i),cy:y(row[j+1]),r:3.3,fill:color}), title=graphic("title",{});
                title.textContent=label+" · Generation "+row[0]+" · "+config.unit(row[j+1]);
                dot.append(title); svg.append(dot);
            });
        });
        points.forEach((p,i) => {
            if (points.length>10 && i%Math.ceil(points.length/8) && i!==points.length-1) return;
            const t=graphic("text",{x:x(i),y:153,"text-anchor":"middle"}); t.textContent="G"+p[0]; svg.append(t);
        });
        const legend=el("div",null,"legend");
        series.forEach(([name,color]) => { const item=el("span"), swatch=el("i");swatch.style.setProperty("--key",color);item.append(swatch,name);legend.append(item); });
        const exact=table(["Generation",...series.map(s=>s[0])],points.map(([g,...n])=>[fmt(g),...n.map(z=>Number.isFinite(z)?config.unit(z):unavailable)]));
        return [svg, legend,fold("Generation measurements",exact)];
    }
    function performance() {
        const rows=currentVariants(), key=$("plot-metric").value;
        $("plot-title").textContent=charts[key].name+" by generation";
        update("plot",[key,rows],()=>trend(rows,key));
        update("comparison",rows,()=> rows.length ? table(["Implementation","Gen.","Arm","Grounded","p95 lookup","Gained / lost"],
            rows.map(v=>[variantButton(v),fmt(v.generation),pretty(v.arm),pct(v.metrics?.accuracy),ms(v.metrics?.p95_ms),
                v.comparison ? fmt(v.comparison.gained)+" / "+fmt(v.comparison.lost) : unavailable])) : empty("No implementations have been recorded."));
    }
    function paintGpu() {
        if (page!=="compute") return;
        const c=$("gpu-chart"), box=c.getBoundingClientRect(), scale=window.devicePixelRatio || 1;
        if (!box.width || !box.height) return;
        c.width=Math.round(box.width*scale); c.height=Math.round(box.height*scale);
        const ctx=c.getContext("2d"); if (!ctx) return;
        ctx.scale(scale,scale);
        ctx.strokeStyle="#36343e"; ctx.lineWidth=1;
        for (const f of [0,.5,1]) { const y=(box.height-1)*f+.5;ctx.beginPath();ctx.moveTo(0,y);ctx.lineTo(box.width,y);ctx.stroke(); }
        ctx.strokeStyle="#c4acfa"; ctx.fillStyle="#c4acfa"; ctx.lineWidth=2;
        const now=Date.now();
        let last=null;
        for (const [t,v] of samples) {
            const x=box.width*(1-(now-t)/60000), y=box.height-2-(box.height-4)*v/100;
            if (x<0) continue;
            if (last && t-last.t<9000) { ctx.beginPath();ctx.moveTo(last.x,last.y);ctx.lineTo(x,y);ctx.stroke(); }
            ctx.beginPath();ctx.arc(x,y,2,0,2*Math.PI);ctx.fill();last={t,x,y};
        }
    }
    function compute() {
        const inf=data.inference || {};
        $("gpu-title").textContent=data.gpu?.name || "GPU";
        update("gpu-info",data.gpu,()=>hardware(data.gpu)); paintGpu();
        update("inference",inf,()=>[table(["Lane","Calls","Generated tokens","Inference time","p95 queue wait"],
            [["Prime",inf.prime],["Genesis",inf.genesis]].map(([name,r])=>[name,fmt(r?.calls),fmt(r?.tokens),
                ms(r?.inference_ms),ms(r?.queue_ms_p95)])), el("p","Counters since service startup.","table-note")]);
        const campaign=currentCampaign(), live=data.campaigns.find(activeCampaign);
        const c=live || campaign;
        update("scheduling",[inf,c?.budget,c?.usage],()=>{
            const api=c?.usage ? Object.values(c.usage).map(x=>x.api_cents) : [];
            const fields=[["Qwen research",typeof inf.model_available==="boolean" ? (inf.model_available ? "Available" : "Unavailable") : unavailable],
                ["Campaign worker limit",fmt(c?.budget?.workers)],["GPU slots",fmt(inf.limits?.gpu_slots)],["Active model lane",inf.queue?.active ?? unavailable],
                ["Prime requests queued",fmt(inf.queue?.prime_waiting)],["Genesis requests queued",fmt(inf.queue?.genesis_waiting)],
                ["Lab preemptions",fmt(inf.genesis?.preemptions)],["Speech end to playback · p50",ms(inf.voice?.p50_ms)],
                ["Speech end to playback · p95",ms(inf.voice?.p95_ms)],["Measured voice turns",fmt(inf.voice?.samples)],
                ["VRAM reserve",Number.isFinite(inf.limits?.min_free_vram_mb) ? fmt(inf.limits.min_free_vram_mb)+" MiB" : unavailable],
                ["Temperature limit",Number.isFinite(inf.limits?.max_temperature_c) ? fmt(inf.limits.max_temperature_c)+" °C" : unavailable],
                ["Campaign API spend",api.length && api.every(Number.isFinite) ? "$"+fmt(api.reduce((a,b)=>a+b,0)/100) : unavailable]];
            return [metrics(fields), ...(Object.keys(inf).length ? [fold("Scheduler measurements",raw(inf))] : [])];
        });
    }
    function showMemory() {
        const order=$("memory-order").value, items=[...memoryRows].sort((a,b)=>order==="title" ? a.title.localeCompare(b.title) :
            order==="old" ? a.at-b.at : b.at-a.at);
        $("memory-count").textContent=fmt(items.length)+" shown";
        update("memory-items",[order,items,$("memory-query").value],()=>{
            if (!items.length) return empty($("memory-query").value ? "No engineering records match this search." : "No engineering records yet.");
            const list=el("ul",null,"list");
            for (const r of items) {
                const li=el("li"), top=el("div",null,"list-head"), v=data?.variants.find(v=>sameId(v.id,r.variant_id));
                top.append(el("h4",r.title),el("small",when(r.at),"subtle"));li.append(top,el("p",r.body),el("p",pretty(r.kind),"subtle"));
                if (v) li.append(variantButton(v)); list.append(li);
            }
            return list;
        });
    }
    async function memory(force=false) {
        const q=$("memory-query").value.trim(), sig=[q,data?.events?.[0]?.id,data?.totals?.completed].join("|");
        if (!force && sig===memoryStamp) return;
        memoryStamp=sig;
        const n=++memoryRequest;
        try {
            const result=await request(endpoint+"/memory?q="+encodeURIComponent(q));
            if (n!==memoryRequest || q!==$("memory-query").value.trim()) return;
            memoryRows=result.items || []; showMemory();
        } catch(err) {
            if (n!==memoryRequest) return;
            memoryStamp=null; renderedKeys.delete("memory-items");
            $("memory-count").textContent=""; $("memory-items").replaceChildren(empty("Couldn’t load engineering records. "+err.message));
        }
    }
    function release() {
        const rows=data.releases || [], deploymentStages=["deployed","rolled_back"];
        const historic=rows.filter(r=>deploymentStages.includes(r.stage)), pending=rows.filter(r=>!deploymentStages.includes(r.stage));
        function renderRows(records,fallback) {
            if (!records.length) return empty(fallback);
            return records.map(r=>{
                const box=el("div"), v=data.variants.find(v=>sameId(v.id,r.variant_id));
                if (v) box.append(variantButton(v));
                box.append(metrics([["Stage",pretty(r.stage)],["Recorded",when(r.at)],["Approval",r.approval || unavailable]]));
                if (r.summary) box.append(el("p",r.summary,"body-text"));
                box.append(fold("Release record",raw(r)));return box;
            });
        }
        update("release-list",pending,()=>renderRows(pending,"No variants have entered release review. Independent validation, staging and operator approval precede deployment."));
        update("deployments",historic,()=>renderRows(historic,"No deployments or rollbacks have been recorded."));
    }
    function render() {
        if (!data) return;
        syncPickers();
        ({overview,evolution,campaigns:research,performance,workers,compute,memory,release})[page]();
        controls();
    }
    for (const l of pages) $("page-select").append(option(l.hash.slice(1),l.textContent));
    for (const [key,val] of Object.entries(charts)) $("plot-metric").append(option(key,val.name));
    $("memory-query").maxLength=240;
    $("pairing").addEventListener("submit",async event=>{
        event.preventDefault();
        const code=$("pair-code").value.trim(); if (!code || busy) return;
        busy=true; controls();
        try {
            await request(endpoint+"/session",{method:"POST",headers:{"X-Genesis-Client":"control-center","Content-Type":"application/json"},
                body:JSON.stringify({code})});
            alertError(""); await session();
        } catch(err) { alertError("Couldn’t unlock controls. "+err.message); }
        finally { $("pair-code").value=""; busy=false; controls(); }
    });
    $("plot-metric").addEventListener("change",performance);
    $("page-select").addEventListener("change",()=>{location.hash=$("page-select").value;});
    for (const id of ["line-campaign","research-campaign","fitness-campaign"]) $(id).addEventListener("change",()=>{
        campaignId=$(id).value;selectedVariant=null;render();
    });
    $("primary").addEventListener("click",()=>ask($("primary").dataset.action));
    $("stop").addEventListener("click",()=>ask("stop"));
    $("emergency").addEventListener("click",()=>ask("emergency_stop"));
    $("confirm").addEventListener("close",()=>{if ($("confirm").returnValue==="confirm") control(pendingControl);pendingControl=null;});
    $("memory-query").addEventListener("input",()=>{clearTimeout(searchTimer); searchTimer=setTimeout(()=>memory(true),180);});
    $("memory-order").addEventListener("change",showMemory);
    window.addEventListener("hashchange",changePage);
    window.addEventListener("resize",()=>{drawTreeLines();paintGpu();});
    changePage();
    async function poll() {
        await refresh();
        if (online && (!sessionAt || (!token && Date.now()-sessionAt>60000))) await session();
        setTimeout(poll,document.hidden ? 12000 : 3000);
    }
    poll();
})();
