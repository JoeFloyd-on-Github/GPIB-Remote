"""Markdown to terminal text, for `gpibctl docs`.

Covers what the guides in docs/ use: headings, paragraphs, bullet and numbered lists (nested),
fenced code, tables, block quotes, rules, and inline code, bold, italics and links. Output is
plain ASCII wrapped to the width given; with `color` set, headings, bold text and code get ANSI
styles. Tables that don't fit the width are printed as one block per row.
"""

import re

BOLD, DIM, UL, CODE, RESET = "\x1b[1m", "\x1b[2m", "\x1b[4m", "\x1b[36m", "\x1b[0m"
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def slug(text):
    """The anchor of a heading, as the web client makes it (md.js)."""
    text = re.sub(r"<[^>]*>", "", text.lower())
    return re.sub(r"[^\w\- ]", "", text).strip().replace(" ", "-")


def visible_len(s):
    return len(_ANSI.sub("", s))


def doc_name(href):
    """'device-type-format.md#8-controls' -> 'device-type-format 8-controls'."""
    path, _, anchor = href.partition("#")
    name = re.sub(r"^(\./|\.\./docs/)", "", path)
    name = re.sub(r"\.md$", "", name)
    name = re.sub(r"^(\.\./)*(devices/)?([^/]+)/README$", r"\3", name)     # a device's notes
    return (name + (" " + anchor if anchor else "")).strip()


class Renderer:
    def __init__(self, width=80, color=False):
        self.width = max(40, width)
        self.color = color

    def style(self, code, text):
        return code + text + RESET if self.color and text else text

    # -- inline ---------------------------------------------------------------------------------
    def inline(self, text):
        out = []
        # A link whose label is code: the label stays a code span, the target follows it.
        text = re.sub(r"\[(`[^`\]]*`)\]\(([^)\s]+)\)", lambda m: self.link(m.group(1), m.group(2)), text)
        for i, part in enumerate(re.split(r"(`+[^`]*?`+)", text)):
            if i % 2:
                code = part.strip("`").strip() if part.count("`") > 2 else part.strip("`")
                # In color, code is cyan; in plain text it keeps its backticks, so `response: 1`
                # doesn't read as part of the sentence.
                out.append(self.style(CODE, code) if self.color else "`" + code + "`")
                continue
            part = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"[image: \1]", part)
            part = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", lambda m: self.link(m.group(1), m.group(2)), part)
            part = re.sub(r"\*\*(.+?)\*\*", lambda m: self.style(BOLD, m.group(1)), part)
            part = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", lambda m: self.style(UL, m.group(1)), part)
            part = re.sub(r"(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)", lambda m: self.style(UL, m.group(1)), part)
            part = part.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
            out.append(part)
        return "".join(out)

    def link(self, label, href):
        if href.startswith("#"):
            return label                                          # a section of this page
        if re.match(r"^[a-z]+:", href, re.I):
            return label if label == href else "%s <%s>" % (label, href)
        if re.search(r"\.md(#|$)", href):
            return "%s [docs %s]" % (label, doc_name(href))
        return "%s (%s)" % (label, href)

    # -- wrapping -------------------------------------------------------------------------------
    def wrap(self, text, first, rest, width=None):
        """Wrap styled text; ANSI codes don't count towards the width."""
        width = width or self.width
        room = max(1, width - len(rest))
        words = []
        for w in text.split():
            if visible_len(w) > room:                    # a word too long for any line: cut it
                w = _ANSI.sub("", w)
                words += [w[k:k + room] for k in range(0, len(w), room)]
            else:
                words.append(w)
        lines, cur, cur_len = [], first, len(first)
        start = True
        for w in words:
            n = visible_len(w)
            if not start and cur_len + 1 + n > width:
                lines.append(cur)
                cur, cur_len, start = rest, len(rest), True
            if start:
                cur += w
                cur_len += n
                start = False
            else:
                cur += " " + w
                cur_len += 1 + n
        if not start or not lines:
            lines.append(cur)
        return lines

    # -- blocks ---------------------------------------------------------------------------------
    def render(self, md):
        src = md.replace("\r\n", "\n").split("\n")
        out = []
        i = 0

        def blank():
            if out and out[-1] != "":
                out.append("")

        while i < len(src):
            line = src[i]
            if not line.strip():
                i += 1
                continue
            m = re.match(r"^(\s*)(```|~~~)", line)
            if m:
                fence, indent = m.group(2), len(m.group(1))
                i += 1
                code = []
                while i < len(src) and not src[i].strip().startswith(fence):
                    code.append(src[i][indent:] if src[i][:indent].strip() == "" else src[i])
                    i += 1
                i += 1
                blank()
                out.extend(self.style(DIM, "    " + c) if c else "" for c in code)
                out.append("")
                continue
            m = re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", line)
            if m:
                level, title = len(m.group(1)), self.inline(m.group(2))
                blank()
                lines = self.wrap(_ANSI.sub("", title.upper() if level == 1 else title), "", "")
                out += [self.style(BOLD, x) for x in lines]
                if level <= 2:
                    out.append(("=" if level == 1 else "-") * max(len(x) for x in lines))
                out.append("")
                i += 1
                continue
            if re.match(r"^\s*([-*_])(\s*\1){2,}\s*$", line):
                blank()
                out += ["-" * min(self.width, 40), ""]
                i += 1
                continue
            if line.lstrip().startswith("|"):
                rows = []
                while i < len(src) and src[i].lstrip().startswith("|"):
                    rows.append(src[i])
                    i += 1
                blank()
                out += self.table(rows)
                out.append("")
                continue
            if line.startswith(">"):
                quote = []
                while i < len(src) and src[i].startswith(">"):
                    quote.append(re.sub(r"^>\s?", "", src[i]))
                    i += 1
                blank()
                inner = Renderer(self.width - 4, self.color).render("\n".join(quote)).rstrip("\n").split("\n")
                out += ["  | " + x if x else "  |" for x in inner]
                out.append("")
                continue
            if re.match(r"^\s*([-*+]|\d+[.)])\s+", line):
                items = []
                while i < len(src):
                    s = src[i]
                    m = re.match(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$", s)
                    if m:
                        items.append([len(m.group(1)), m.group(2), m.group(3)])
                    elif s.strip() and items and (s.startswith(" ") or not re.match(r"^(#|\||>|```)", s)):
                        items[-1][2] += " " + s.strip()      # continuation line
                    else:
                        break
                    i += 1
                blank()
                out += self.items(items)
                out.append("")
                continue
            para = []
            while i < len(src) and src[i].strip() and not re.match(r"^(\s*(```|~~~)|#{1,6}\s|\s*\||>|\s*([-*+]|\d+[.)])\s+)", src[i]):
                para.append(src[i].strip())
                i += 1
            blank()
            out += self.wrap(self.inline(" ".join(para)), "", "")
            out.append("")
        while out and out[-1] == "":
            out.pop()
        return "\n".join(out) + "\n"

    def items(self, items):
        out = []
        levels = []                  # indents of the open list levels
        for indent, marker, text in items:
            while levels and indent < levels[-1]:
                levels.pop()
            if not levels or indent > levels[-1]:
                levels.append(indent)
            depth = len(levels) - 1
            bullet = ("-" if depth % 2 == 0 else "*") if marker in "-*+" else marker
            pad = "  " * depth
            first = pad + bullet + " "
            out += self.wrap(self.inline(text), first, " " * len(first))
        return out

    def table(self, rows):
        cells = []
        for r in rows:
            r = r.strip()
            if r.startswith("|"):
                r = r[1:]
            if r.endswith("|") and not r.endswith("\\|"):
                r = r[:-1]
            parts = [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", r)]
            if all(re.match(r"^:?-{2,}:?$", c) for c in parts if c):
                continue                                         # the |---| line
            cells.append([self.inline(c) for c in parts])
        if not cells:
            return []
        n = max(len(r) for r in cells)
        cells = [r + [""] * (n - len(r)) for r in cells]
        natural = [max(visible_len(r[c]) for r in cells) for c in range(n)]
        widths = list(natural)
        avail = self.width - 2 * (n - 1)
        while sum(widths) > avail:
            c = max(range(n), key=lambda k: widths[k])
            if widths[c] <= 12:
                break
            widths[c] -= 1
        head, body = cells[0], cells[1:]
        if sum(widths) > avail or any(widths[c] < min(natural[c], 12) for c in range(n)):
            # Too wide: each row as a block, "Header: value".
            out = []
            for r in body:
                for c in range(n):
                    if not r[c]:
                        continue
                    label = _ANSI.sub("", head[c]) or "-"
                    lines = self.wrap(r[c], "  " + label + ": ", "      ") if c else self.wrap(r[c], "- ", "  ")
                    out += lines
                out.append("")
            return out[:-1]
        out = []

        def emit(r, styled=False):
            wrapped = [self.wrap(r[c], "", "", widths[c]) if r[c] else [""] for c in range(n)]
            for k in range(max(len(w) for w in wrapped)):
                parts = []
                for c in range(n):
                    t = wrapped[c][k] if k < len(wrapped[c]) else ""
                    parts.append(t + " " * (widths[c] - visible_len(t)))
                line = "  ".join(parts).rstrip()
                out.append(self.style(BOLD, line) if styled else line)

        emit(head, styled=True)
        out.append("  ".join("-" * w for w in widths))
        for r in body:
            emit(r)
        return out


def render(md, width=80, color=False):
    return Renderer(width, color).render(md)


def headings(md):
    """[(level, title, anchor)] of the document's headings, outside code blocks."""
    out, fence = [], False
    for line in md.replace("\r\n", "\n").split("\n"):
        if re.match(r"^\s*(```|~~~)", line):
            fence = not fence
            continue
        m = None if fence else re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if m:
            out.append((len(m.group(1)), m.group(2), slug(m.group(2))))
    return out


def section(md, wanted):
    """The part of the document under the heading matching `wanted` (its anchor, its number,
    or words in its title), down to the next heading of the same or a higher level. None if no
    heading matches."""
    lines = md.replace("\r\n", "\n").split("\n")
    w = wanted.strip().lower()
    found, fence = None, False
    heads = []
    for n, line in enumerate(lines):
        if re.match(r"^\s*(```|~~~)", line):
            fence = not fence
            continue
        m = None if fence else re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if m:
            heads.append((n, len(m.group(1)), m.group(2)))

    def score(title):
        s, t = slug(title), title.lower()
        if w in (s, t) or s.startswith(w + "-") and re.match(r"^\d+$", w):
            return 3
        if s.startswith(slug(w)):
            return 2
        return 1 if all(x in t for x in w.split()) else 0

    best = max(heads, key=lambda h: score(h[2]), default=None)
    if best is None or score(best[2]) == 0:
        return None
    found = best
    end = len(lines)
    for n, level, _ in heads:
        if n > found[0] and level <= found[1]:
            end = n
            break
    return "\n".join(lines[found[0]:end])


