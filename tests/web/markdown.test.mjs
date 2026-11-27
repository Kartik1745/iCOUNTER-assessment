// Markdown renderer tests. Run: node --test tests/web/
import { test } from "node:test";
import assert from "node:assert/strict";
import { createCitations, describeSource, renderMarkdown } from "../../src/nexora/web/markdown.js";

const USER_EXAMPLE = `Nexora has four projects, and all four are In progress [tool:projects_list:all].

| Project | Status | Primary team | Technical owner |
|---|---|---|---|
| Project Apollo | In progress | Customer Experience | Mei Wong [doc:projects/project-apollo.md] |
| Project Atlas | In progress | Core Platform | Sofia Alvarez [doc:projects/project-atlas.md] |
| Project Mercury | In progress | Payments Engineering | Marcus Chen [doc:projects/project-mercury.md] |
| Project Orion | In progress | Identity Platform | Daniel Ortiz [doc:projects/project-orion.md] |

I can look into any of them in more detail.`;

const count = (html, re) => (html.match(re) || []).length;

test("renders the reported table as a real table with citations in cells", () => {
  const citations = createCitations();
  const html = renderMarkdown(USER_EXAMPLE, { citations });
  assert.equal(count(html, /<table/g), 1);
  assert.equal(count(html, /<th[ >]/g), 4);
  assert.equal(count(html, /<tr>/g), 5); // header + 4 rows
  assert.ok(!html.includes("|---"), "separator row must not leak");
  assert.ok(!/\|\s*Project Apollo/.test(html), "no raw pipes");
  assert.deepEqual(citations.keys, ["tool:projects_list:all", "doc:projects/project-apollo.md", "doc:projects/project-atlas.md",
    "doc:projects/project-mercury.md", "doc:projects/project-orion.md"]);
  assert.match(html, /<td>Mei Wong\s*<sup><a class="cite"[^>]*data-cite="2"/);
  assert.match(html, /<div class="table-wrap"[^>]*><table>/);
});

test("table alignment, escaped pipes, missing outer pipes and ragged rows", () => {
  const html = renderMarkdown("a | b | c\n:-- | :-: | --:\nx \\| y | 2\nlong | row | with | extra");
  assert.match(html, /<th style="text-align:left">a<\/th>/);
  assert.match(html, /<th style="text-align:center">b<\/th>/);
  assert.match(html, /<td style="text-align:right"><\/td>/); // padded missing cell
  assert.match(html, /<td style="text-align:left">x \| y<\/td>/);
  assert.equal(count(html, /<td/g), 6); // extra cell dropped
});

test("a pipe in prose is not a table", () => {
  assert.ok(!renderMarkdown("Status: open | blocked").includes("<table"));
});

test("escapes HTML and refuses unsafe links", () => {
  const html = renderMarkdown('<img src=x onerror="alert(1)"> [click](javascript:alert(1)) [ok](https://nexora.example/a?b=1&c=2)');
  assert.ok(!html.includes("<img"));
  assert.ok(html.includes("&lt;img"));
  assert.ok(!html.includes('href="javascript'));
  assert.match(html, /<a href="https:\/\/nexora\.example\/a\?b=1&amp;c=2" target="_blank" rel="noopener noreferrer">ok<\/a>/);
});

test("code fences: language, escaping, unclosed fence while streaming", () => {
  const html = renderMarkdown("```python\nif a < b:\n    print('**x**')\n```\nafter");
  assert.match(html, /<pre data-lang="python"><code>if a &lt; b:\n {4}print\('\*\*x\*\*'\)<\/code><\/pre>/);
  assert.match(html, /<p>after<\/p>/);
  const partial = renderMarkdown("text\n```bash\nmake up");
  assert.match(partial, /<pre data-lang="bash"><code>make up<\/code><\/pre>/);
});

test("lists: nested, ordered with start, continuation lines", () => {
  const html = renderMarkdown("- one\n  - one.a\n  - one.b\n- two\n\n3. third\n4. fourth\n   continued");
  assert.match(html, /<ul><li>one<ul><li>one\.a<\/li><li>one\.b<\/li><\/ul><\/li><li>two<\/li><\/ul>/);
  assert.match(html, /<ol start="3"><li>third<\/li><li>fourth<br>continued<\/li><\/ol>/);
});

test("headings, rules, quotes, paragraphs and line breaks", () => {
  const html = renderMarkdown("## Impact\nline one\nline two\n\n---\n> quoted **bold**\n\n#### Small");
  assert.match(html, /<h3>Impact<\/h3>/); // h1/h2 are demoted inside messages
  assert.match(html, /<p>line one<br>line two<\/p>/);
  assert.match(html, /<hr>/);
  assert.match(html, /<blockquote><p>quoted <strong>bold<\/strong><\/p><\/blockquote>/);
  assert.match(html, /<h5>Small<\/h5>/); // #### -> h5 (## -> h3, ### -> h4)
});

test("inline formatting leaves snake_case identifiers and code spans alone", () => {
  const html = renderMarkdown("Use tickets_get and docs_search, *emphasis*, _also_, ~~old~~ and `[doc:x.md]` code.");
  assert.ok(html.includes("tickets_get and docs_search"));
  assert.match(html, /<em>emphasis<\/em>/);
  assert.match(html, /<em>also<\/em>/);
  assert.match(html, /<del>old<\/del>/);
  assert.match(html, /<code>\[doc:x\.md\]<\/code>/);
  assert.ok(!html.includes('class="cite"'));
});

test("citations: reuse keeps the number, multi-key brackets split, no registry means plain chips", () => {
  const citations = createCitations();
  const html = renderMarkdown("A [doc:a.md#S]. B [tool:t:1; doc:a.md#S]. C [doc:a.md#S, tool:t:2].", { citations });
  assert.deepEqual(citations.keys, ["doc:a.md#S", "tool:t:1", "tool:t:2"]);
  assert.equal(count(html, /data-cite="1"/g), 3);
  const plain = renderMarkdown("x [doc:a.md#S]");
  assert.match(plain, /class="cite"/);
});

test("empty and missing input", () => {
  assert.equal(renderMarkdown(""), "");
  assert.equal(renderMarkdown(undefined), "");
});

test("describeSource gives readable labels", () => {
  assert.deepEqual(describeSource("doc:runbooks/payment-database-failure.md#Initial response"),
    { system: "Runbooks", title: "payment-database-failure.md", detail: "Initial response" });
  assert.deepEqual(describeSource("tool:tickets_get:TCK-1013"), { system: "Ticket system", title: "tickets_get", detail: "TCK-1013" });
  assert.deepEqual(describeSource("tool:graph_blast_radius:Identity Service"),
    { system: "Knowledge graph", title: "graph_blast_radius", detail: "Identity Service" });
});

test("stays fast on large, adversarial input", () => {
  const big = ("| a | b |\n|---|---|\n" + "| x **y** [doc:z.md#q] | `c` |\n".repeat(2000)) + "*".repeat(5000) + "_".repeat(5000) + "[".repeat(5000);
  const t0 = performance.now();
  renderMarkdown(big, { citations: createCitations() });
  assert.ok(performance.now() - t0 < 300, "render took too long");
});
