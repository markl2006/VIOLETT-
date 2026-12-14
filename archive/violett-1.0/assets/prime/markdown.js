// Model output is untrusted. Render a small Markdown subset as DOM, with no HTML sink.
const inlineToken = /(?:\\([\\`*_[\]()~])|(`+)([^`]+?)\2|(!?)\[([^\]\n]+)\]\(([^\s)]+)\)|(\*\*|__|~~)(?=\S)(.+?)\7|([*_])(?=\S)([^\n]+?)\9)/g;

function inline(text, parent, depth = 0) {
    if (depth === 5) {
        parent.append(text);
        return;
    }
    let offset = 0;
    for (const match of text.matchAll(inlineToken)) {
        const [token, escaped, backticks, code, image, label, href, emphasis, strong, italics, italic] = match;
        parent.append(text.slice(offset, match.index));
        offset = match.index + token.length;
        if (escaped) {
            parent.append(escaped);
        } else if (backticks) {
            const span = document.createElement('code');
            span.textContent = code.trim();
            parent.append(span);
        } else if (href && !image) {
            try {
                const url = new URL(href);
                if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password) throw new Error();
                const link = document.createElement('a');
                link.href = url.href;
                link.target = '_blank';
                link.rel = 'noopener noreferrer';
                inline(label, link, depth + 1);
                parent.append(link);
            } catch {
                parent.append(token);
            }
        } else if (emphasis || italics) {
            const tag = italics ? 'em' : emphasis === '~~' ? 'del' : 'strong';
            const span = document.createElement(tag);
            inline(strong || italic, span, depth + 1);
            parent.append(span);
        } else {
            parent.append(token);
        }
    }
    parent.append(text.slice(offset));
}

const fencePattern = /^\s{0,3}(`{3,}|~{3,})\s*([^`~]*)$/;
const headingPattern = /^\s{0,3}(#{1,6})\s+(.+)$/;
const listPattern = /^(\s*)([-+*]|\d{1,8}[.)])\s+(.+)$/;
const quotePattern = /^\s{0,3}> ?/;
const dividerPattern = /^\s{0,3}(?:\*\s*){3,}$|^\s{0,3}(?:-\s*){3,}$|^\s{0,3}(?:_\s*){3,}$/;

function cells(row) {
    return row.trim().replace(/^\||\|$/g, '').split(/(?<!\\)\|/).map((cell) => cell.trim().replace(/\\\|/g, '|'));
}

function isTable(lines, index) {
    if (!lines[index]?.includes('|') || !lines[index + 1]?.includes('|')) return false;
    const header = cells(lines[index]);
    const rule = cells(lines[index + 1]);
    return header.length === rule.length && rule.every((cell) => /^:?-{3,}:?$/.test(cell));
}

function addTableRow(cells, section, tag) {
    const row = section.insertRow();
    for (const value of cells) {
        const cell = document.createElement(tag);
        inline(value, cell);
        row.append(cell);
    }
}

function renderBlocks(lines, target, depth = 0) {
    if (depth === 6) {
        target.append(lines.join('\n'));
        return;
    }
    for (let index = 0; index < lines.length;) {
        const line = lines[index];
        const fence = line.match(fencePattern);
        const heading = line.match(headingPattern);
        const item = line.match(listPattern);
        if (!line.trim()) {
            index += 1;
        } else if (fence) {
            const start = ++index;
            while (index < lines.length && !lines[index].trim().startsWith(fence[1])) index += 1;
            const block = document.createElement('pre');
            const code = document.createElement('code');
            code.textContent = lines.slice(start, index).join('\n');
            block.tabIndex = 0;
            block.append(code);
            target.append(block);
            index += 1;
        } else if (heading) {
            const title = document.createElement(`h${Math.min(5, heading[1].length + 2)}`);
            inline(heading[2].replace(/\s+#+$/, ''), title);
            target.append(title);
            index += 1;
        } else if (dividerPattern.test(line)) {
            target.append(document.createElement('hr'));
            index += 1;
        } else if (quotePattern.test(line)) {
            const quote = document.createElement('blockquote');
            const quoted = [];
            while (index < lines.length && quotePattern.test(lines[index])) quoted.push(lines[index++].replace(quotePattern, ''));
            renderBlocks(quoted, quote, depth + 1);
            target.append(quote);
        } else if (isTable(lines, index)) {
            const wrap = document.createElement('div');
            const table = document.createElement('table');
            wrap.className = 'table-wrap';
            wrap.tabIndex = 0;
            const header = cells(line);
            addTableRow(header, table.createTHead(), 'th');
            const body = table.createTBody();
            index += 2;
            while (lines[index]?.includes('|') && cells(lines[index]).length === header.length) {
                addTableRow(cells(lines[index++]), body, 'td');
            }
            wrap.append(table);
            target.append(wrap);
        } else if (item) {
            const ordered = /^\d/.test(item[2]);
            const list = document.createElement(ordered ? 'ol' : 'ul');
            if (ordered) list.start = Number.parseInt(item[2], 10);
            const indent = item[1].length;
            while (index < lines.length) {
                const next = lines[index].match(listPattern);
                if (!next || next[1].length !== indent || ordered !== /^\d/.test(next[2])) break;
                index += 1;
                const entry = document.createElement('li');
                inline(next[3], entry);
                const nested = [];
                while (index < lines.length && lines[index].match(/^\s*/)[0].length > indent) {
                    nested.push(lines[index++].slice(indent + 1));
                }
                if (nested.length) renderBlocks(nested, entry, depth + 1);
                list.append(entry);
            }
            target.append(list);
        } else {
            const paragraph = document.createElement('p');
            inline(line, paragraph);
            index += 1;
            while (lines[index]?.trim() && !fencePattern.test(lines[index]) && !headingPattern.test(lines[index]) &&
                   !quotePattern.test(lines[index]) && !listPattern.test(lines[index]) &&
                   !dividerPattern.test(lines[index]) && !isTable(lines, index)) {
                paragraph.append(/ {2}$/.test(lines[index - 1]) ? document.createElement('br') : ' ');
                inline(lines[index++], paragraph);
            }
            target.append(paragraph);
        }
    }
}

export function renderMarkdown(text, target) {
    const content = document.createDocumentFragment();
    renderBlocks(text.replace(/\r\n?/g, '\n').split('\n'), content);
    target.replaceChildren(content);
}
