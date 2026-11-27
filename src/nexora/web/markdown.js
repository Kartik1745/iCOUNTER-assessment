// Safe, dependency-free markdown renderer for assistant answers.
// Everything is HTML-escaped before any markup is produced; only http(s)/mailto links are emitted.
// Supports: paragraphs + line breaks, headings, lists (nested, ordered with start), GFM tables (alignment,
// escaped pipes, ragged rows), fenced code (also unclosed, for streaming), blockquotes, rules, inline code,
// bold/italic/strike, links, and citation keys [doc:...] / [tool:...] rendered as numbered source markers.
// All regexes are linear-time (no nested quantifiers) so large or adversarial answers render quickly.

const TEXT_ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;" };
const ATTR_ESC = { ...TEXT_ESC, '"': "&quot;", "'": "&#39;" };
export const escapeText = (s) => String(s).replace(/[&<>]/g, (c) => TEXT_ESC[c]);
export const escapeAttr = (s) => String(s).replace(/[&<>"']/g, (c) => ATTR_ESC[c]);

const CITE = /\[((?:doc|tool):[^\[\]\n]{1,400}?)\]/g;
const CITE_SEP = /\s*[;,]\s*(?=(?:doc|tool):)/;
const LIST = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
const FENCE = /^\s{0,3}(```|~~~)\s*([\w+#.-]*)\s*$/;
const DELIM = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;

const TOOL_SYSTEMS = { tickets: "Ticket system", projects: "Projects", teams: "Directory", employees: "Directory",
  services: "Service catalog", products: "Service catalog", incidents: "Incidents", customers: "Customers",
  infra: "Infrastructure", graph: "Knowledge graph", docs: "Documents", memory: "Your memory" };
const DOC_SYSTEMS = { runbooks: "Runbooks", policies: "Policies", architecture: "Architecture", incidents: "Incident reports",
  services: "Service docs", teams: "Team docs", projects: "Project docs", customers: "Customer docs", products: "Product docs",
  company: "Company", security: "Security" };

/** Registry that numbers citation keys in order of first appearance. */
export function createCitations() {
  const keys = [];
  const index = new Map();
  return {
    keys,
    ref(key) {
      if (!index.has(key)) {
        keys.push(key);
        index.set(key, keys.length);
      }
      return index.get(key);
    },
  };
}

/** Human-readable parts of a citation key. */
export function describeSource(key) {
  if (key.startsWith("doc:")) {
    const [path, section = ""] = key.slice(4).split("#");
    const parts = path.split("/");
    const dir = parts.length > 1 ? parts[0] : "";
    return { system: DOC_SYSTEMS[dir] || "Documents", title: parts.slice(parts.length > 1 ? 1 : 0).join("/"), detail: section };
  }
  if (key.startsWith("tool:")) {
    const body = key.slice(5);
    const c = body.indexOf(":");
    const tool = c < 0 ? body : body.slice(0, c);
    const id = c < 0 ? "" : body.slice(c + 1);
    return { system: TOOL_SYSTEMS[tool.split("_")[0]] || "Tools", title: tool, detail: id === "all" ? "" : id };
  }
  return { system: "Source", title: key, detail: "" };
}

/** Plain-language name of the system behind a tool, e.g. "tickets_get" -> "Ticket system". */
export function toolSystem(tool) {
  return TOOL_SYSTEMS[String(tool).split("_")[0]] || "Tools";
}

export function sourceLabel(key) {
  const d = describeSource(key);
  return `${d.system}: ${d.title}${d.detail ? ` › ${d.detail}` : ""}`;
}

function marker(key, ctx) {
  const label = escapeAttr(sourceLabel(key));
  if (!ctx.citations) {
    const d = describeSource(key);
    return `<span class="cite" title="${label}">${escapeText(d.detail || d.title)}</span>`;
  }
  const n = ctx.citations.ref(key);
  return `<sup><a class="cite" href="#${escapeAttr(ctx.prefix || "src")}-${n}" data-cite="${n}" title="${label}" aria-label="Source ${n}: ${label}">${n}</a></sup>`;
}

function emphasis(s) {
  return s
    .replace(/\*\*(?=\S)([^*\n]*?\S)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^\w])__(?=\S)([^_\n]*?\S)__(?!\w)/g, "$1<strong>$2</strong>")
    .replace(/(^|[^\w*])\*(?=[^\s*])([^*\n]*?[^\s*])?\*(?!\*)/g, (m, pre, body) => (body === undefined ? m : `${pre}<em>${body}</em>`))
    .replace(/(^|[^\w])_(?=\S)([^_\n]*?\S)_(?!\w)/g, "$1<em>$2</em>")
    .replace(/~~(?=\S)([^~\n]*?\S)~~/g, "<del>$1</del>");
}

function inline(text, ctx) {
  const slots = [];
  const hold = (html) => `\u0000${slots.push(html) - 1}\u0000`;
  let s = String(text);
  s = s.replace(/`([^`\n]+)`/g, (_, code) => hold(`<code>${escapeText(code)}</code>`));
  s = s.replace(CITE, (_, inner) => hold(inner.split(CITE_SEP).map((k) => k.trim()).filter(Boolean).map((k) => marker(k, ctx)).join("")));
  s = s.replace(/\[([^\[\]\n]{1,300})\]\(((?:https?:\/\/|mailto:)[^\s()<>]{1,2000})\)/g,
    (_, label, url) => hold(`<a href="${escapeAttr(url)}" target="_blank" rel="noopener noreferrer">${escapeText(label)}</a>`));
  s = emphasis(escapeText(s));
  return s.replace(/\u0000(\d+)\u0000/g, (_, i) => slots[Number(i)]);
}

function splitRow(row) {
  let r = row.trim();
  if (r.startsWith("|")) r = r.slice(1);
  if (r.endsWith("|") && !r.endsWith("\\|")) r = r.slice(0, -1);
  const cells = [];
  let cur = "";
  for (let k = 0; k < r.length; k++) {
    if (r[k] === "\\" && r[k + 1] === "|") {
      cur += "|";
      k++;
    } else if (r[k] === "|") {
      cells.push(cur.trim());
      cur = "";
    } else {
      cur += r[k];
    }
  }
  cells.push(cur.trim());
  return cells;
}

function table(lines, start, ctx) {
  const header = splitRow(lines[start]);
  const aligns = splitRow(lines[start + 1]).map((c) => {
    const l = c.startsWith(":"), r = c.endsWith(":");
    return l && r ? "center" : r ? "right" : l ? "left" : "";
  });
  const style = (j) => (aligns[j] ? ` style="text-align:${aligns[j]}"` : "");
  let i = start + 2;
  const rows = [];
  while (i < lines.length && lines[i].trim() && lines[i].includes("|")) rows.push(splitRow(lines[i++]));
  const head = header.map((c, j) => `<th${style(j)}>${inline(c, ctx)}</th>`).join("");
  const body = rows.map((cells) => `<tr>${header.map((_, j) => `<td${style(j)}>${inline(cells[j] ?? "", ctx)}</td>`).join("")}</tr>`).join("");
  return [`<div class="table-wrap" role="region" aria-label="Table" tabindex="0"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`, i];
}

const indentOf = (l) => l.replace(/\t/g, "    ").match(/^ */)[0].length;

function list(lines, start, ctx) {
  const items = [];
  const firstOrdered = /\d/.test(lines[start].match(LIST)[2]);
  let i = start;
  while (i < lines.length) {
    const l = lines[i];
    const m = l.match(LIST);
    if (m) {
      items.push({ indent: indentOf(m[1]), ordered: /\d/.test(m[2]), num: parseInt(m[2], 10), lines: [m[3]] });
      i++;
    } else if (!l.trim()) {
      let j = i + 1;
      while (j < lines.length && !lines[j].trim()) j++;
      const next = j < lines.length ? lines[j].match(LIST) : null;
      if (next && (indentOf(next[1]) > 0 || /\d/.test(next[2]) === firstOrdered)) i = j;
      else break;
    } else if (indentOf(l) >= 2 && items.length) {
      items[items.length - 1].lines.push(l.trim());
      i++;
    } else {
      break;
    }
  }
  let idx = 0;
  const level = (base) => {
    const first = items[idx];
    const tag = first.ordered ? "ol" : "ul";
    let s = `<${tag}${first.ordered && first.num !== 1 ? ` start="${first.num}"` : ""}>`;
    while (idx < items.length && items[idx].indent >= base) {
      const it = items[idx++];
      let li = it.lines.map((t) => inline(t, ctx)).join("<br>");
      if (idx < items.length && items[idx].indent > it.indent) li += level(items[idx].indent);
      s += `<li>${li}</li>`;
      if (idx < items.length && items[idx].indent === base && items[idx].ordered !== first.ordered) break;
    }
    return `${s}</${tag}>`;
  };
  let html = "";
  while (idx < items.length) html += level(items[idx].indent);
  return [html, i];
}

function blocks(lines, ctx) {
  const out = [];
  let para = [];
  const flush = () => {
    if (para.length) out.push(`<p>${para.map((l) => inline(l.trim(), ctx)).join("<br>")}</p>`);
    para = [];
  };
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    let m = line.match(FENCE);
    if (m) {
      flush();
      const buf = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith(m[1])) buf.push(lines[i++]);
      i++;
      out.push(`<pre${m[2] ? ` data-lang="${escapeAttr(m[2])}"` : ""}><code>${escapeText(buf.join("\n"))}</code></pre>`);
      continue;
    }
    if (!line.trim()) {
      flush();
      i++;
      continue;
    }
    if (line.includes("|") && i + 1 < lines.length && lines[i + 1].includes("|") && lines[i + 1].includes("-") && DELIM.test(lines[i + 1])) {
      flush();
      let html;
      [html, i] = table(lines, i, ctx);
      out.push(html);
      continue;
    }
    m = line.match(/^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$/);
    if (m) {
      flush();
      const level = m[1].length <= 2 ? 3 : Math.min(6, m[1].length + 1);
      out.push(`<h${level}>${inline(m[2], ctx)}</h${level}>`);
      i++;
      continue;
    }
    if (/^\s{0,3}([-*_])(?:\s*\1){2,}\s*$/.test(line)) {
      flush();
      out.push("<hr>");
      i++;
      continue;
    }
    if (/^\s{0,3}>/.test(line)) {
      flush();
      const buf = [];
      while (i < lines.length && /^\s{0,3}>/.test(lines[i])) buf.push(lines[i++].replace(/^\s{0,3}>\s?/, ""));
      out.push(`<blockquote>${blocks(buf, ctx)}</blockquote>`);
      continue;
    }
    if (LIST.test(line)) {
      flush();
      let html;
      [html, i] = list(lines, i, ctx);
      out.push(html);
      continue;
    }
    para.push(line);
    i++;
  }
  flush();
  return out.join("");
}

/**
 * Render markdown to safe HTML.
 * @param {string} src
 * @param {{citations?: ReturnType<typeof createCitations>, prefix?: string}} [opts]
 */
export function renderMarkdown(src, opts = {}) {
  if (!src) return "";
  const lines = String(src).replace(/\u0000/g, "").replace(/\r\n?/g, "\n").split("\n");
  return blocks(lines, { citations: opts.citations, prefix: opts.prefix });
}
