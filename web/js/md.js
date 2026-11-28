// A small Markdown renderer for the documentation pages: headings (with GitHub-style ids),
// paragraphs, nested lists, fenced code, tables, block quotes, rules, and inline code, bold,
// italic and links. `link(href)` rewrites each link target: {href, external}.

const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

export function slug(text) {
  return text.toLowerCase().replace(/<[^>]*>/g, "").replace(/[^\w\- ]/g, "").trim().replace(/ /g, "-");
}

function inline(text, link) {
  // Code spans first: nothing inside them is formatted.
  return text.split(/(`+[^`]*?`+)/).map((part, i) => {
    if (i % 2) return "<code>" + esc(part.replace(/^`+|`+$/g, "")) + "</code>";
    let s = esc(part);
    s = s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (m, label, href) => {
      const l = link(href.replace(/&amp;/g, "&"));
      return '<a href="' + esc(l.href) + '"' + (l.external ? ' target="_blank" rel="noopener"' : "") + ">" + label + "</a>";
    });
    s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/(^|[\s(])\*([^*\s][^*]*?)\*(?=[\s.,;:)!?]|$)/g, "$1<em>$2</em>");
    s = s.replace(/(^|[\s(])_([^_\s][^_]*?)_(?=[\s.,;:)!?]|$)/g, "$1<em>$2</em>");
    return s;
  }).join("");
}

const LIST = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;

function cells(line) {
  return line.trim().replace(/^\|/, "").replace(/\|$/, "").split(/(?<!\\)\|/).map((c) => c.trim().replace(/\\\|/g, "|"));
}

export function renderMarkdown(text, link = (href) => ({ href, external: /^https?:/.test(href) })) {
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  const out = [];
  const ids = new Map();
  let para = [];
  const flush = () => {
    if (para.length) out.push("<p>" + inline(para.join(" "), link) + "</p>");
    para = [];
  };
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    let m;
    if (/^\s*```/.test(line)) {                              // fenced code
      flush();
      const indent = line.match(/^\s*/)[0].length;
      const body = [];
      i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) body.push(lines[i++].slice(indent));
      i++;
      out.push("<pre><code>" + esc(body.join("\n")) + "</code></pre>");
      continue;
    }
    if (!line.trim()) { flush(); i++; continue; }
    if ((m = line.match(/^(#{1,6})\s+(.*?)\s*#*$/))) {         // heading
      flush();
      const html = inline(m[2], link);
      let id = slug(m[2]);
      const n = ids.get(id) || 0;
      ids.set(id, n + 1);
      if (n) id += "-" + n;
      out.push("<h" + m[1].length + ' id="' + esc(id) + '">' + html + "</h" + m[1].length + ">");
      i++;
      continue;
    }
    if (/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)) { flush(); out.push("<hr>"); i++; continue; }
    if (/^\s*\|/.test(line) && i + 1 < lines.length && /^\s*\|?\s*:?-{3,}/.test(lines[i + 1])) {   // table
      flush();
      const head = cells(line);
      i += 2;
      const rows = [];
      while (i < lines.length && /^\s*\|/.test(lines[i])) rows.push(cells(lines[i++]));
      out.push('<div class="md-table"><table class="grid"><thead><tr>' + head.map((c) => "<th>" + inline(c, link) + "</th>").join("") +
        "</tr></thead><tbody>" + rows.map((r) => "<tr>" + r.map((c) => "<td>" + inline(c, link) + "</td>").join("") + "</tr>").join("") +
        "</tbody></table></div>");
      continue;
    }
    if (/^\s*>/.test(line)) {                                 // block quote
      flush();
      const body = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) body.push(lines[i++].replace(/^\s*>\s?/, ""));
      out.push("<blockquote>" + renderMarkdown(body.join("\n"), link) + "</blockquote>");
      continue;
    }
    if (LIST.test(line)) {                                    // list (nested by indentation)
      flush();
      const items = [];
      while (i < lines.length) {
        const l = lines[i];
        const lm = l.match(LIST);
        if (lm) {
          items.push({ indent: lm[1].length, ordered: /\d/.test(lm[2]), text: [lm[3]], start: parseInt(lm[2], 10) });
          i++;
        } else if (l.trim() && /^\s+/.test(l) && items.length) {
          items[items.length - 1].text.push(l.trim());      // continuation of the item
          i++;
        } else if (!l.trim() && i + 1 < lines.length && (LIST.test(lines[i + 1]) || /^\s{2,}\S/.test(lines[i + 1])) && items.length) {
          i++;                                              // a blank line inside the list
        } else break;
      }
      const build = (from, indent) => {
        let html = "";
        let k = from;
        const tag = items[from].ordered ? "ol" : "ul";
        const start = items[from].ordered && items[from].start !== 1 ? ' start="' + items[from].start + '"' : "";
        while (k < items.length && items[k].indent >= indent) {
          if (items[k].indent > indent) {                    // deeper: a sub-list of the previous item
            const [sub, next] = build(k, items[k].indent);
            html = html.replace(/<\/li>$/, sub + "</li>");
            k = next;
            continue;
          }
          html += "<li>" + inline(items[k].text.join(" "), link) + "</li>";
          k++;
        }
        return ["<" + tag + start + ">" + html + "</" + tag + ">", k];
      };
      let k = 0;
      while (k < items.length) {
        const [html, next] = build(k, items[k].indent);
        out.push(html);
        k = next;
      }
      continue;
    }
    para.push(line.trim());
    i++;
  }
  flush();
  return out.join("\n");
}
