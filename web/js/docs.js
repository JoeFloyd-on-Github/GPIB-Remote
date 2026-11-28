// Documentation pages (the repository's docs/ folder, served by the server at /docs/), and the
// report table shared by the simulator test of a type and the check of an instrument.

import { h, clear, errText } from "./util.js";
import { renderMarkdown } from "./md.js";

// The guides, in reading order. Device notes link onwards to each instrument's page.
export const GUIDES = [
  ["adding-a-device.md", "Adding a device", "From the manual to a tested, deployed device type: the whole workflow."],
  ["device-type-format.md", "Device type format", "Every key of the YAML file, with defaults and validator messages."],
  ["simulation-and-testing.md", "Simulation and testing", "The simulator, the type test, simulated instruments, unit tests and bench checks."],
  ["devices/README.md", "Device notes", "Manuals and GPIB notes for each instrument on the bench."],
  ["api.md", "Test-script API", "Python API for experiment scripts (gpibctl.api)."],
  ["protocol.md", "Protocol", "The JSON protocol on TCP port 9000 and the WebSocket."],
  ["pi-setup.md", "Raspberry Pi setup", "How the server's Pi was built."],
  ["PLAN.md", "Design plan", "The original design and implementation plan."],
];

function dirOf(path) { return path.includes("/") ? path.slice(0, path.lastIndexOf("/") + 1) : ""; }

function resolve(base, rel) {
  const parts = (dirOf(base) + rel).split("/");
  const out = [];
  for (const p of parts) {
    if (p === "..") { if (out.length && out[out.length - 1] !== "..") out.pop(); else out.push(".."); }
    else if (p !== "." && p !== "") out.push(p);
  }
  return out.join("/");
}

// A link in a document at `page` (relative to docs/): other documents open here, anything else
// (types, manuals) as a file from the server.
export function docLink(page) {
  return (href) => {
    if (/^[a-z]+:/i.test(href)) return { href, external: true };
    const [path, anchor] = href.split("#");
    if (!path) return { href: "#/docs/" + page + "?h=" + encodeURIComponent(anchor || ""), external: false };
    const target = resolve(page, path);
    if (target.endsWith(".md") && !target.startsWith("..")) {
      return { href: "#/docs/" + target + (anchor ? "?h=" + encodeURIComponent(anchor) : ""), external: false };
    }
    const file = target.startsWith("../") ? target.slice(3) : "docs/" + target;
    return { href: file, external: true };
  };
}

export class DocsView {
  constructor(app, page) {
    this.app = app;
    this.page = page || "";
    this.el = h("section", { class: "view docs" }, h("p", { class: "muted" }, "loading…"));
    this.load();
  }

  destroy() {}

  nav() {
    return h("nav", { class: "card docs-nav" },
      h("h3", null, "Documentation"),
      h("ul", null, GUIDES.map(([p, title]) => h("li", { class: p === this.page ? "cur" : "" },
        h("a", { href: "#/docs/" + p }, title)))),
      h("p", { class: "muted small" }, "These are the files in the server's docs/ folder, so they match the software it runs."));
  }

  async load() {
    if (!this.page) {
      clear(this.el).append(h("div", { class: "docs-layout" }, this.nav(),
        h("div", { class: "card md" },
          h("h1", null, "Documentation"),
          h("p", null, "New instrument? Start with ", h("a", { href: "#/docs/adding-a-device.md" }, "Adding a device"),
            ". It walks through reading the manual, writing the type, testing it in the simulator, trying it on the instrument and deploying it."),
          h("table", { class: "grid" }, h("tbody", null, GUIDES.map(([p, title, what]) =>
            h("tr", null, h("td", null, h("a", { href: "#/docs/" + p }, title)), h("td", { class: "muted" }, what))))))));
      return;
    }
    try {
      const res = await fetch("docs/" + this.page.split("/").map(encodeURIComponent).join("/"), { cache: "no-cache" });
      if (!res.ok) throw new Error(res.status === 404 ? "no document " + this.page : "HTTP " + res.status);
      const text = await res.text();
      const body = h("div", { class: "card md" });
      body.innerHTML = renderMarkdown(text, docLink(this.page));
      clear(this.el).append(h("div", { class: "docs-layout" }, this.nav(), body));
      const title = body.querySelector("h1");
      if (title) document.title = title.textContent + " - GPIB-Remote";
      const anchor = new URLSearchParams(location.hash.split("?")[1] || "").get("h");
      const target = anchor && document.getElementById(anchor);
      if (target) target.scrollIntoView(); else this.el.scrollIntoView();
    } catch (e) {
      clear(this.el).append(h("div", { class: "docs-layout" }, this.nav(),
        h("div", { class: "card error" }, h("p", null, errText(e)))));
    }
  }
}

// A link to a guide, for help text elsewhere in the client.
export function docRef(page, label, anchor) {
  return h("a", { href: "#/docs/" + page + (anchor ? "?h=" + anchor : "") }, label);
}

// The report of types.test or dev.check: a summary, then one row per check.
export function reportView(r, title) {
  if (r.valid === false) {
    return h("div", { class: "card error" }, h("h3", null, title || "Not valid"),
      h("ul", null, r.errors.map((e) => h("li", { class: "mono" }, e))));
  }
  const mark = (ok) => ok === true ? h("span", { class: "pill good" }, "ok")
    : ok === false ? h("span", { class: "pill bad" }, "fail") : h("span", { class: "pill" }, "skip");
  const failedFirst = r.checks.slice().sort((a, b) => (a.ok === false ? 0 : a.ok === null ? 1 : 2) - (b.ok === false ? 0 : b.ok === null ? 1 : 2));
  return h("div", { class: "card report" + (r.ok ? "" : " error") },
    h("div", { class: "card-head" }, h("h3", null, title || "Test report"), h("span", { class: "spacer" }),
      h("span", { class: "pill " + (r.ok ? "good" : "bad") }, r.ok ? "passed" : "failed"),
      h("span", { class: "muted small" }, r.passed + " passed · " + r.failed + " failed · " + r.skipped + " skipped · " + (r.seconds || 0) + " s")),
    h("div", { class: "md-table" }, h("table", { class: "grid" },
      h("thead", null, h("tr", null, ["", "Check", "Key", "Result", "Commands sent"].map((x) => h("th", null, x)))),
      h("tbody", null, failedFirst.map((c) => h("tr", null,
        h("td", null, mark(c.ok)), h("td", null, c.what), h("td", { class: "mono" }, c.key),
        h("td", null, c.detail),
        h("td", { class: "mono small" }, (c.commands || []).length
          ? h("details", null, h("summary", null, c.commands[0] + (c.commands.length > 1 ? "  (+" + (c.commands.length - 1) + ")" : "")),
            h("pre", null, c.commands.join("\n"))) : "")))))));
}
