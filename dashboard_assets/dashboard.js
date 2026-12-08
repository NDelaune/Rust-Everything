"use strict";

const get = (id) => document.getElementById(id);
const workspace = get("workspace");
const language = workspace.dataset.language;
const limit = Number(workspace.dataset.limit);
const token = workspace.dataset.token;
const source = get("source");
const output = get("output");
const convert = get("convert");
const copy = get("copy");
const download = get("download");
const reportButton = get("report");
const encoder = new TextEncoder();
let result = null;
let revision = 0;
let busy = false;

function reportStatus(message, kind = "") {
    const status = get("status");
    status.textContent = message;
    status.dataset.kind = kind;
}

function controls() {
    const bytes = encoder.encode(source.value).byteLength;
    const over = bytes > limit;
    get("size").textContent = `${bytes.toLocaleString()} bytes / 256 KiB`;
    source.setAttribute("aria-invalid", String(over));
    convert.disabled = busy || over || !source.value.trim();
    copy.disabled = download.disabled = !result?.rust;
    reportButton.disabled = !result?.report;
    return over;
}

function setSource(text) {
    source.value = text;
    onInput();
    source.focus();
}

function onInput() {
    revision += 1;
    result = null;
    output.value = "";
    get("findings").hidden = true;
    const over = controls();
    reportStatus(over ? "Remove some code. The limit is 256 KiB per file." : "Ready to convert.",
        over ? "error" : "");
}

function showFindings(items = []) {
    const list = get("diagnostics");
    list.replaceChildren();
    for (const issue of items) {
        const item = document.createElement("li");
        const heading = document.createElement("strong");
        heading.textContent = `Line ${issue.line}, column ${issue.column}: ${issue.message}`;
        item.append(heading);
        if (issue.excerpt) {
            const code = document.createElement("code");
            code.textContent = issue.excerpt;
            item.append(code);
        }
        if (issue.suggested_manual_action) {
            const advice = document.createElement("p");
            advice.textContent = issue.suggested_manual_action;
            item.append(advice);
        }
        list.append(item);
    }
    get("findings").hidden = items.length === 0;
}

function save(content, type, filename) {
    const url = URL.createObjectURL(new Blob([content], {type}));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
}

source.addEventListener("input", onInput);
get("example").addEventListener("click", async () => {
    if (source.value && !window.confirm("Replace the current editor text with an example?")) return;
    const snapshot = revision;
    try {
        const response = await fetch(`/sample/${language}`);
        if (!response.ok) throw new Error("Example unavailable.");
        const example = await response.json();
        if (snapshot === revision) {
            setSource(example.source);
            reportStatus("Sample loaded. Choose Convert to Rust.");
        }
    } catch (error) {
        reportStatus(error.message, "error");
    }
});

get("file").addEventListener("change", async (event) => {
    const file = event.target.files[0];
    event.target.value = "";
    if (!file) return;
    if (file.size > limit) {
        reportStatus("That file is larger than 256 KiB. No code was changed.", "error");
        return;
    }
    if (source.value && !window.confirm("Replace the current editor text with this file?")) return;
    const snapshot = revision;
    try {
        const text = new TextDecoder("utf-8", {fatal: true}).decode(await file.arrayBuffer());
        if (snapshot === revision) {
            setSource(text);
            reportStatus("File loaded. Choose Convert to Rust.");
        }
    } catch {
        reportStatus("Could not read that file as UTF-8. No code was changed.", "error");
    }
});

convert.addEventListener("click", async () => {
    if (busy || controls() || !source.value.trim()) return;
    const snapshot = revision;
    busy = true;
    result = null;
    output.value = "";
    showFindings();
    controls();
    reportStatus("Converting locally…");
    try {
        const response = await fetch("/api/convert", {
            method: "POST",
            headers: {"Content-Type": "application/json", "X-Dashboard-Token": token},
            body: JSON.stringify({language, source: source.value})
        });
        const answer = await response.json();
        if (snapshot !== revision) return;
        if (!response.ok && response.status !== 422) throw new Error(answer.error || "Conversion failed.");
        result = answer;
        if (answer.rust) {
            output.value = answer.rust;
            reportStatus("Rust generated. It has not been compiled or tested.", "success");
        } else {
            showFindings(answer.report.diagnostics);
            reportStatus("This source needs a manual rewrite. See the details below.", "error");
        }
    } catch (error) {
        if (snapshot === revision) reportStatus(error.message || "The local dashboard is not responding.", "error");
    } finally {
        busy = false;
        controls();
    }
});
copy.addEventListener("click", async () => {
    if (!result?.rust) return;
    try {
        await navigator.clipboard.writeText(result.rust);
        reportStatus("Rust copied.", "success");
    } catch {
        output.focus();
        output.select();
        reportStatus("Output selected. Press Ctrl+C or Command+C to copy.");
    }
});
download.addEventListener("click", () => {
    if (result?.rust) save(result.rust, "text/plain", `${language}_converted.rs`);
});
reportButton.addEventListener("click", () => {
    if (result?.report) save(JSON.stringify(result.report, null, 2) + "\n",
        "application/json", `${language}_report.json`);
});
controls();
