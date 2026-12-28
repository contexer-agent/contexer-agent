// What a page looks like right now, as numbers and names: the shape of `PageFacts` in models.py.
//
// `measure.py` runs this in an isolated world, so a page that replaced the browser's own functions cannot lie to it.
// It changes nothing in the page but scroll positions, and puts those back. It has no opinion: `rules.py` and
// `compare.py` decide what is worth a word. A problem is reported only when somebody using the page could notice it,
// so in doubt this says nothing: a false alarm costs more than a miss.
//
// `options.framed`: the document is that of a frame. Then its size is that of the frame, and that it scrolls is no problem.
// `options.states`: say also which elements the pointer and the keyboard change; `options.pointed`: read those again.
//
// Text of the page is returned whole (up to `options.text` characters), because a secret can only be masked whole;
// `measure.py` masks it and then cuts it. What somebody typed into a field is never read.
async (options) => {
  "use strict";
  // A form answers `form.id` with its field of that name, in this world too. So one is read through a stand-in that has
  // only what every form has. `childrenOf`, `up` and `topmost` give it; whatever else comes straight from the browser and
  // may be a form goes through `plain`.
  const standIns = new Map(), behind = new Map();
  const plain = (it) => {
    if (!(it instanceof HTMLFormElement)) return it;
    if (!standIns.has(it)) {
      const get = (_, name) => {
        const value = Reflect.get(Object.getPrototypeOf(it), name, it);
        return typeof value === "function" ? value.bind(it) : value;
      };
      standIns.set(it, new Proxy({}, { get }));
      behind.set(standIns.get(it), it);
    }
    return standIns.get(it);
  };
  const real = (el) => behind.get(el) || el;
  const computed = (el, which) => getComputedStyle(real(el), which);
  const root = document.documentElement;
  const body = document.body;
  const facts = { width: options.width, height: options.height, elements: 0, truncated: false, unknown_contrast: 0, frames_left_out: 0, own_frames: 0, problems: [], used: [], decor: [], texts: [], unread: [], open_items: [] };
  if (!root || !body) return facts;
  const FRAME = 24; // px: a smaller one, or one nobody sees, holds nothing for a person
  if (options.framed) {
    const holder = window.frameElement; // null when it is of another origin
    if (innerWidth < FRAME || innerHeight < FRAME || (holder && !holder.checkVisibility({ visibilityProperty: true, opacityProperty: true }))) return null;
  }

  // Not the app's own: what a dev server or a query devtool lays over the page.
  const FOREIGN = "nextjs-portal, vite-error-overlay, astro-dev-toolbar, #webpack-dev-server-client-overlay, .tsqd-parent-container, [data-nextjs-toast]";
  const NOTHING_TO_SEE = new Set(["script", "style", "noscript", "template", "link", "meta", "head", "title", "base", "param", "source", "track", "datalist"]);
  // What is inside these is not laid out as the page's own elements, or is what somebody typed or chose.
  const CLOSED = new Set(["svg", "canvas", "video", "audio", "iframe", "object", "embed", "img", "math", "select", "textarea", "input", "br", "hr"]);
  const PICTURES = new Set(["svg", "canvas", "video", "img", "iframe", "object", "embed"]);
  const CONTROL =
    "a[href], button, input:not([type=hidden]), select, textarea, summary, [role=button], [role=link], [role=checkbox], [role=radio], [role=switch], " +
    "[role=tab], [role=menuitem], [role=menuitemcheckbox], [role=menuitemradio], [role=combobox], [contenteditable]:not([contenteditable=false])";
  const HEADING = "h1, h2, h3, h4, h5, h6, [role=heading]";
  const POPUP = "dialog, [popover], [role=dialog], [role=alertdialog], [aria-modal=true], [role=menu], [role=listbox], [role=tooltip]";
  // Only these keep a person from the page behind them. A cookie bar is often called a dialog and keeps nobody.
  const MODAL = "dialog:modal, [aria-modal=true]";
  const TYPED = "input, textarea, select, selectedcontent, [role=textbox], [role=searchbox]"; // holds what somebody typed or chose
  // A page with more of one thing is made that way, and one more says nothing new. compare.py knows the first number.
  const MOST_PER_RULE = 100;
  const MOST_PER_KIND = 200;
  const MOST_COVERED = 80; // each may be scrolled to, and the page is laid out again for it
  const MOST_STOPS = 8, MOST_SHADOWS = 4; // a picture can be drawn out of thousands of either; a design has 2 or 3
  const UNSEEN = 0.05; // an opacity or alpha nobody sees anything at
  // Boxes are laid out in parts of a pixel, so two that meet can be up to 1 px apart: the 1 in the comparisons below.

  // -- reading one element ----------------------------------------------------------------------------------------

  const memo = (make) => {
    const known = new Map();
    return (key) => {
      if (!known.has(key)) known.set(key, make(key));
      return known.get(key);
    };
  };
  const styleOf = memo((el) => computed(el));
  const sides = (r) => ({ l: r.left, t: r.top, r: r.right, b: r.bottom, w: r.width, h: r.height });
  // Valid until the page is scrolled, which only the last rule does.
  const boxOf = memo((el) => sides(el.getBoundingClientRect()));
  // The parent as the page is drawn: a slotted element is in its slot, a shadow root in its host.
  const up = (el) => plain(el.assignedSlot || el.parentElement || (el.parentNode && el.parentNode.host) || null);
  const within = (outer, el) => {
    for (let n = el; n; n = up(n)) if (n === outer) return true;
    return false;
  };
  const closest = (el, selector) => {
    for (let n = el; n; n = up(n)) if (n.matches(selector)) return n;
    return null;
  };
  const tagOf = (el) => el.localName.toLowerCase();
  const px = (value) => parseFloat(value) || 0;
  const short = (n) => String(Math.round(n * 100) / 100);
  const flat = (text) => (text || "").replace(/\s+/g, " ").trim();
  const readable = (text) => /[\p{L}\p{N}]/u.test(text);

  // Any CSS colour as [r, g, b, a] in sRGB; null when it is none. What a page wrote in oklch, lab or color() is
  // painted on one pixel and read back. The alpha is read from the text: a pixel keeps a pale colour only roughly.
  const paper = document.createElement("canvas");
  paper.width = paper.height = 1;
  const brush = paper.getContext("2d", { willReadFrequently: true });
  const colourOf = memo((css) => {
    const plain = /^rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)(?:[,\s/]+([\d.]+))?\s*\)$/.exec(css);
    if (plain) return [Math.round(plain[1]), Math.round(plain[2]), Math.round(plain[3]), plain[4] === undefined ? 1 : Math.round(plain[4] * 1000) / 1000];
    if (!css || !CSS.supports("color", css) || /currentcolor/i.test(css)) return null;
    if (css === "transparent") return [0, 0, 0, 0];
    const alpha = /\/\s*([\d.]+)(%?)\s*\)$/.exec(css);
    brush.clearRect(0, 0, 1, 1);
    brush.fillStyle = "#000";
    brush.fillStyle = alpha ? css.replace(/\s*\/\s*[\d.]+%?\s*\)$/, ")") : css;
    brush.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = brush.getImageData(0, 0, 1, 1).data;
    return [r, g, b, Math.round((alpha ? alpha[1] / (alpha[2] ? 100 : 1) : a / 255) * 1000) / 1000];
  });
  const clear = [0, 0, 0, 0];
  const paint = (css) => colourOf(css) || clear;
  const hex = (c) => "#" + c.slice(0, 3).map((n) => n.toString(16).padStart(2, "0")).join("");

  // `a, b(c, d), e` -> ["a", "b(c, d)", "e"]
  const listed = (css) => {
    const parts = [];
    let depth = 0, from = 0;
    for (let i = 0; i < css.length; i++) {
      if (css[i] === "\\") i++; // `.cols-\[1fr\,2fr\]`: a comma in the name of a class
      else if (css[i] === "(") depth++;
      else if (css[i] === ")") depth--;
      else if (css[i] === "," && !depth) {
        parts.push(css.slice(from, i).trim());
        from = i + 1;
      }
    }
    parts.push(css.slice(from).trim());
    return parts.filter(Boolean);
  };

  // -- what cuts an element's box ---------------------------------------------------------------------------------

  // The page itself scrolls or cuts by what is written on <html>, or on <body> when <html> says nothing.
  const rootStyle = styleOf(root);
  const fromBody = rootStyle.overflowX === "visible" && rootStyle.overflowY === "visible";
  const cuts = (value) => value === "hidden" || value === "clip";
  const pageCuts = cuts(fromBody ? styleOf(body).overflowX : rootStyle.overflowX);
  const scroller = document.scrollingElement || root;
  const width = document.compatMode === "BackCompat" ? body.clientWidth : root.clientWidth;
  const height = document.compatMode === "BackCompat" ? body.clientHeight : root.clientHeight;
  const screen = { l: 0, t: 0, r: width, b: height, w: width, h: height };
  const PAGE = { el: null, box: screen, x: pageCuts ? "cut" : "scroll", y: "scroll", shut: false, next: null };
  const GLASS = { el: null, box: screen, x: "cut", y: "cut", shut: false, next: null }; // for what is fixed to the screen

  const anchorsFixed = (s) =>
    s.transform !== "none" || s.translate !== "none" || s.scale !== "none" || s.rotate !== "none" || s.perspective !== "none" || s.filter !== "none" ||
    (s.backdropFilter || "none") !== "none" || /transform|perspective|filter/.test(s.willChange) || /paint|layout|strict|content/.test(s.contain);

  // The chain of what cuts or scrolls the content of `el`, from the inside out, the way CSS does it: an absolute box
  // is cut by the element it is placed in, not by the ones between. `x` and `y`: "cut", "scroll" (there is something
  // to scroll to) or "". `shut`: one of them is folded to nothing, so nothing in it is seen.
  const cutInside = memo((el) => {
    if (el === root || (el === body && fromBody)) return PAGE;
    const s = styleOf(el);
    const rest = cutAround(el);
    if (s.display === "inline" || s.display === "contents") return rest;
    const how = (value, content, room) => (cuts(value) ? "cut" : value === "visible" || content <= room + 1 ? "" : "scroll");
    const x = how(s.overflowX, el.scrollWidth, el.clientWidth);
    const y = how(s.overflowY, el.scrollHeight, el.clientHeight);
    if (!x && !y) return rest;
    const outer = boxOf(el);
    const scale = el.offsetWidth ? outer.w / el.offsetWidth : 1;
    const l = outer.l + el.clientLeft * scale, t = outer.t + el.clientTop * scale;
    const box = { l, t, r: l + el.clientWidth * scale, b: t + el.clientHeight * scale, w: el.clientWidth * scale, h: el.clientHeight * scale };
    return { el, box, x, y, shut: rest.shut || (x === "cut" && box.w <= 1) || (y === "cut" && box.h <= 1), next: rest };
  });
  const cutAround = memo((el) => {
    if (el === root) return PAGE;
    const { position } = styleOf(el);
    // An open dialog or popover is drawn over the page, and what its ancestors cut does not cut it.
    const onTop = (n) => n.matches(":modal, :popover-open");
    if (onTop(el)) return position === "fixed" ? GLASS : PAGE;
    for (let n = up(el); n; n = up(n)) {
      const s = styleOf(n);
      if (position === "fixed" && onTop(n) && !anchorsFixed(s)) return GLASS;
      if (position === "fixed" ? anchorsFixed(s) && n !== root : position !== "absolute" || s.position !== "static" || anchorsFixed(s)) return cutInside(n);
    }
    return position === "fixed" ? GLASS : PAGE;
  });

  // Whether anything of `box` can be seen, now or after scrolling to it.
  const reachable = (box, chain) => {
    let x = true, y = true;
    for (let k = chain; k; k = k.next) {
      if (k.shut) return false;
      if (k.x === "cut" && x && (box.r <= k.box.l + 1 || box.l >= k.box.r - 1)) return false;
      if (k.y === "cut" && y && (box.b <= k.box.t + 1 || box.t >= k.box.b - 1)) return false;
      if (k === PAGE && (y && box.b <= 1)) return false; // above the page: nobody scrolls there
      if (k.x === "scroll") x = false;
      if (k.y === "scroll") y = false;
    }
    return true;
  };
  // The part of `box` that is drawn, with what scrolls taken as a cut too.
  const drawn = (box, chain) => {
    let { l, t, r, b } = box;
    for (let k = chain; k; k = k.next) {
      if (k.x && k !== PAGE) (l = Math.max(l, k.box.l)), (r = Math.min(r, k.box.r));
      if (k.y && k !== PAGE) (t = Math.max(t, k.box.t)), (b = Math.min(b, k.box.b));
    }
    return { l, t, r, b, w: r - l, h: b - t };
  };

  // -- the elements that are seen ---------------------------------------------------------------------------------

  // The usual ways to keep something for screen readers only: a box of one pixel, or one that is clipped away.
  const clippedAway = (el, s) => {
    if (s.clip !== "auto" && (s.position === "absolute" || s.position === "fixed")) {
      const [t, r, b, l] = (s.clip.match(/-?[\d.]+/g) || []).map(Number);
      if (!((r - l) * (b - t) > 1)) return true;
    }
    if (/^inset\((?:[5-9]\d|100)(?:\.\d+)?%/.test(s.clipPath) || /^circle\(0(?:px|%)?[ )]/.test(s.clipPath)) return true;
    const box = boxOf(el);
    return s.display !== "inline" && s.display !== "contents" && ((cuts(s.overflowX) && box.w <= 1) || (cuts(s.overflowY) && box.h <= 1));
  };

  const childrenOf = (el) => {
    if (el.shadowRoot) return [...el.shadowRoot.children].map(plain);
    const given = el.localName === "slot" ? el.assignedElements() : [];
    return (given.length ? given : [...el.children]).map(plain);
  };
  const textNodesOf = (el) => {
    if (el.shadowRoot || CLOSED.has(tagOf(el))) return [];
    const given = el.localName === "slot" ? el.assignedNodes() : [];
    return [...(given.length ? given : el.childNodes)].filter((n) => n.nodeType === 3 && n.data.trim());
  };
  const ranged = document.createRange();
  const linesOf = (node) => {
    ranged.setStart(node, node.data.search(/\S/));
    ranged.setEnd(node, node.data.trimEnd().length);
    return [...ranged.getClientRects()].map((r) => ({ ...sides(r), node })).filter((r) => r.w >= 1 && r.h >= 1);
  };

  const seen = []; // in the order of the document
  let sieve = false; // the pointer goes through something, seen or not
  const entryOf = new Map();
  {
    let visited = 0;
    const waiting = [[root, { opacity: 1, murky: false, hidden: false, off: false, moving: false }]];
    while (waiting.length) {
      if (seen.length >= options.elements || ++visited > options.elements * 5) { // hidden ones cost less, and still something
        facts.truncated = true;
        break;
      }
      const [el, above] = waiting.pop();
      const tag = tagOf(el);
      if (NOTHING_TO_SEE.has(tag) || el.matches(FOREIGN)) continue;
      const s = styleOf(el);
      sieve ||= s.pointerEvents === "none";
      // Not laid out at all: `display: none`, or the inside of a closed <details>.
      if (s.display === "none" || (s.display !== "contents" && !el.checkVisibility())) continue;
      if (clippedAway(el, s)) continue;
      const own = {
        opacity: above.opacity * s.opacity,
        // Its colours are changed on the way to the screen, so nobody can tell its contrast.
        murky: above.murky || s.filter !== "none" || s.mixBlendMode !== "normal",
        hidden: above.hidden || el.getAttribute("aria-hidden") === "true" || el.hasAttribute("inert"),
        off: above.off || el.matches(":disabled, [aria-disabled=true]") || (tag === "label" && !!el.control && el.control.matches(":disabled")),
        moving: above.moving || (s.animationName !== "none" && /infinite/.test(s.animationIterationCount)) || tag === "marquee",
      };
      const kept = { el, tag, s, ...own, lines: [], text: "" };
      if (s.visibility === "visible" && own.opacity > UNSEEN && !cutAround(el).shut) {
        const nodes = textNodesOf(el);
        for (const node of nodes) kept.lines.push(...linesOf(node));
        if (kept.lines.length) kept.text = flat(nodes.map((n) => n.data).join(" "));
        const box = boxOf(el);
        if ((box.w >= 1 && box.h >= 1) || kept.lines.length) {
          seen.push(kept);
          entryOf.set(el, kept);
        }
      }
      if (!CLOSED.has(tag)) {
        const inside = childrenOf(el);
        for (let i = inside.length - 1; i >= 0; i--) waiting.push([inside[i], own]);
      }
    }
  }
  facts.elements = seen.length;
  // The elements seen in `el`: they stand after it, one behind the other.
  const placeIn = new Map(seen.map((e, i) => [e.el, i]));
  const seenIn = (el) => {
    let end = placeIn.get(el) + 1;
    while (end < seen.length && within(el, seen[end].el)) end++;
    return seen.slice(placeIn.get(el) + 1, end);
  };
  for (const { el, tag } of seen) {
    if (tag !== "iframe" || boxOf(el).w < FRAME || boxOf(el).h < FRAME || !reachable(boxOf(el), cutAround(el))) continue;
    // The browser shows the inside of a frame of this very site only. What is written into the page itself is the app's.
    if (el.contentDocument || el.hasAttribute("srcdoc")) facts.own_frames++;
    else facts.frames_left_out++;
  }

  // -- what an element is called ----------------------------------------------------------------------------------

  const typedInto = (el) => el.isContentEditable || !!closest(el, TYPED);
  // What stands on the page to read, but for what somebody typed: `compare.py` asks whether the page says what it said.
  facts.texts = [...new Set(seen.filter((e) => e.lines.length && readable(e.text) && !typedInto(e.el)).map((e) => e.text.slice(0, options.text)))].slice(0, options.texts);
  // The words that are shown in `el`, without anything a person typed or chose.
  const wordsIn = (el) => {
    if (typedInto(el)) return "";
    let words = "";
    const read = (n) => {
      if (words.length > options.text) return;
      if (n.nodeType === 3) words += n.data;
      if (n.nodeType !== 1 || NOTHING_TO_SEE.has(tagOf(n)) || CLOSED.has(tagOf(n)) || n.isContentEditable || n.matches(TYPED)) return;
      const s = styleOf(n);
      if (s.display === "none" || s.visibility !== "visible") return;
      const apart = s.display.startsWith("inline") || s.display === "contents" ? "" : " ";
      words += apart;
      const given = n.localName === "slot" ? n.assignedNodes() : [];
      for (const inside of given.length ? given : (n.shadowRoot || n).childNodes) read(plain(inside));
      words += apart;
    };
    read(el);
    return flat(words);
  };
  const roleOf = (el) => {
    const given = (el.getAttribute("role") || "").trim().toLowerCase().split(/\s+/)[0];
    if (/^[a-z]{2,30}$/.test(given)) return given;
    const tag = tagOf(el);
    if (tag === "a") return el.hasAttribute("href") ? "link" : "";
    if (tag === "button" || tag === "summary") return "button";
    if (tag === "select") return el.multiple || el.size > 1 ? "listbox" : "combobox";
    if (tag === "textarea") return "textbox";
    if (/^h[1-6]$/.test(tag)) return "heading";
    if (tag !== "input") return "";
    const kinds = { checkbox: "checkbox", radio: "radio", button: "button", submit: "button", reset: "button", image: "button", range: "slider", number: "spinbutton", search: "searchbox" };
    return kinds[el.type] || "textbox";
  };
  const nameOf = (el) => {
    const label = flat(el.getAttribute("aria-label"));
    if (label) return label;
    const ids = (el.getAttribute("aria-labelledby") || "").split(/\s+/).filter(Boolean);
    const by = flat(ids.map((id) => el.getRootNode().getElementById?.(id)).filter(Boolean).map(wordsIn).join(" "));
    if (by) return by;
    const labels = el.labels && el.labels.length ? flat([...el.labels].map(wordsIn).join(" ")) : "";
    const said = labels || flat(el.getAttribute("alt")) || flat(el.getAttribute("title")) || flat(el.getAttribute("placeholder"));
    if (said || typedInto(el)) return said;
    const kept = entryOf.get(el);
    return (kept && kept.text) || el.matches(CONTROL) || el.matches(HEADING) ? wordsIn(el) : "";
  };
  // An id a library made up is another one the next time the page is built.
  const madeUp = (id) =>
    /[:«»]|^(?:radix|headlessui|react-aria|mui|mantine|chakra|downshift|floating-ui|ember|ext-gen|yui|cdk|base-ui)\b|^_r_|\d{5}|^\d+$/i.test(id) ||
    /[0-9a-f]{8}-[0-9a-f]{4}/i.test(id) || /(?:^|[-_])(?=[a-f]*\d)[0-9a-f]{8,}(?:$|[-_])/i.test(id);
  const describe = memo((given) => {
    // A <slot> and other boxes that are not drawn are called by the element they stand in.
    let el = given;
    while (styleOf(el).display === "contents" && up(el)) el = up(el);
    const id = [el.getAttribute("data-testid"), el.id].find((one) => one && !madeUp(one)) || "";
    return {
      tag: tagOf(el).slice(0, options.text),
      role: roleOf(el),
      name: nameOf(el).slice(0, options.text),
      id: flat(id).slice(0, options.text),
      classes: [...el.classList].slice(0, 8).map((one) => one.slice(0, options.text)),
      framed: !!options.framed,
    };
  });

  const counted = {};
  const problem = (rule, el, found = "", needed = "", colours = [], more = {}) => {
    counted[rule] = (counted[rule] || 0) + 1;
    if (counted[rule] <= MOST_PER_RULE) facts.problems.push({ rule, element: describe(el), found, needed, colours, ...more });
  };

  // -- hidden on purpose ------------------------------------------------------------------------------------------

  const moved = (el, s) => {
    if (s.translate !== "none") return true;
    if (s.transform !== "none") {
      const m = new DOMMatrixReadOnly(s.transform);
      if (Math.abs(m.m41) > 1 || Math.abs(m.m42) > 1) return true;
    }
    if (px(s.marginLeft) < 0 || px(s.marginRight) < 0) return true;
    if (s.position === "static") return false;
    // What was written, not where it ended: `right: -300px` parks a drawer, `left: 700px` is a mistake.
    const written = el.computedStyleMap();
    return ["left", "right"].some((side) => {
      const value = written.get(side);
      if (value instanceof CSSUnitValue) return value.value < 0 || (value.unit === "percent" && value.value >= 100);
      return value !== undefined && !(value instanceof CSSKeywordValue) && /-/.test(String(value));
    });
  };
  // A closed drawer: it, or what it is in, was moved until all of it is outside `edge`.
  const parked = (el, edge) => {
    for (let n = el; n && n !== edge.el && n !== body; n = up(n)) {
      const box = boxOf(n);
      if ((box.r <= edge.box.l + 1 || box.l >= edge.box.r - 1) && moved(n, styleOf(n))) return true;
    }
    return false;
  };
  // One of several boxes alike that lie side by side in what `edge` cuts: the slides of a carousel. Rows of buttons
  // and the cells of a table are not: those are lower than a slide (60 px is more than a button and less than a card),
  // or belong to the row they are cut from. Alike is at one height, give or take a border or a shadow (4 px), and as
  // wide to a tenth. Two are a carousel only when each fills it: two boxes beside each other are any two columns.
  const slide = (el, edge) => {
    for (let n = el; n && n !== edge.el && n !== body; n = up(n)) {
      const own = boxOf(n);
      const track = up(n);
      if (!track || own.h < 60 || styleOf(n).display === "table-cell") continue;
      const alike = childrenOf(track).map(boxOf).filter((b) => b.w >= 1 && Math.abs(b.t - own.t) <= 4 && Math.abs(b.w - own.w) <= Math.max(2, own.w * 0.1));
      alike.sort((a, b) => a.l - b.l);
      if (alike.some((b, i) => i && b.l < alike[i - 1].r - 1)) continue;
      if (alike.length >= 3 || (alike.length === 2 && own.w >= edge.box.w * 0.9)) return true;
    }
    return false;
  };

  // Whether a script moves what `edge` cuts at the side, so that the rest of it can be reached: the row is moved by a
  // transform (tabs, a ticker), or it moves with a box right above or below it that scrolls (the head of a table).
  const BAR = 20; // a scroll bar is up to 17 px wide, and only one of such two boxes has it
  const scrollers = seen.filter((e) => /auto|scroll/.test(e.s.overflowX) && e.el.scrollWidth > e.el.clientWidth + 1);
  const scrolledByScript = (el, edge) => {
    if (!edge.el) return false;
    for (let n = el; n && n !== edge.el; n = up(n)) {
      const s = styleOf(n);
      const moves = s.transform !== "none" || s.translate !== "none" || /transform/.test(s.willChange);
      if (moves && Math.max(boxOf(n).w, n.scrollWidth) > edge.box.w + 1) return true;
    }
    return scrollers.some(({ el: other }) => {
      const box = boxOf(other);
      if (Math.abs(box.l - edge.box.l) > 2 || Math.abs(box.w - edge.box.w) > BAR || Math.abs(other.scrollWidth - edge.el.scrollWidth) > BAR) return false;
      return Math.min(Math.abs(box.t - edge.box.b), Math.abs(edge.box.t - box.b)) <= 8; // they touch, but for a border or a small gap
    });
  };

  // The box whose lines the text of `el` is on: only that box can end them with an ellipsis.
  const lineBox = (el) => {
    let n = el;
    while (n && /^(inline|contents)$/.test(styleOf(n).display)) n = up(n);
    return n;
  };
  const endsWithDots = (el, box) => !!box && lineBox(el) === box && styleOf(box).textOverflow !== "clip" && !/flex|grid/.test(styleOf(box).display);

  const usable = (e) => e.el.matches(CONTROL) && !e.hidden && !e.off && e.s.pointerEvents !== "none" && !(e.el.isContentEditable && up(e.el)?.isContentEditable);
  const controls = seen.filter(usable);

  // -- the contrast of a text -------------------------------------------------------------------------------------

  const layersBehind = memo((el) =>
    ["::before", "::after"].map((which) => computed(el, which)).filter((s) => s.content !== "none" && s.content !== "normal" && s.display !== "none" && s.opacity > 0),
  );
  const light = ([r, g, b]) => {
    const part = (n) => (n / 255 <= 0.04045 ? n / 255 / 12.92 : ((n / 255 + 0.055) / 1.055) ** 2.4);
    return 0.2126 * part(r) + 0.7152 * part(g) + 0.0722 * part(b);
  };
  // One see-through colour on another, and an element with everything in it made paler.
  const over = (top, below) => {
    const alpha = top[3] + below[3] * (1 - top[3]);
    return alpha ? [...[0, 1, 2].map((i) => (top[i] * top[3] + below[i] * below[3] * (1 - top[3])) / alpha), alpha] : clear;
  };
  const faded = (c, opacity) => [c[0], c[1], c[2], c[3] * opacity];
  // By 2 px or less is no more than how far a letter reaches out of its line.
  const meets = (a, b, by = 0) => Math.min(a.r, b.r) - Math.max(a.l, b.l) > by && Math.min(a.b, b.b) - Math.max(a.t, b.t) > by;
  const holds = (outer, box) => outer.l <= box.l + 2 && outer.r >= box.r - 2 && outer.t <= box.t + 2 && outer.b >= box.b - 2;
  const laidOver = (s) => s.position === "absolute" || s.position === "fixed";
  // One that is as thin as an underline or a bar beside the text is not behind it.
  const wide = (l, e) => px(l.width) > 4 && px(l.height) > e.lines[0].h * 0.4;
  const fills = (s) => s.backgroundImage !== "none" || paint(s.backgroundColor)[3] > 0;
  // The colours of one gradient, part by part: null for a part that is none (a direction, or one that cannot be read).
  const partsOf = memo((layer) => {
    const found = /^(?:-webkit-)?(?:repeating-)?(?:linear|radial|conic)-gradient\((.*)\)$/s.exec(layer);
    return (found ? listed(found[1]) : []).map((part) => {
      const colour = /^(?:[a-z-]+\((?:[^()]|\([^()]*\))*\)|#[0-9a-f]+|[a-z]+)/i.exec(part);
      return colour && colourOf(colour[0]);
    });
  });
  const WHOLE = /^(?:auto|cover|100%)(?: (?:auto|100%))?$/; // the size of a layer that fills its box
  // The one colour a box is filled with; null when it is a picture, or a gradient that changes. `linear-gradient(#fff,
  // #fff)` over the whole box is a colour as well: it is how one is laid over a picture or another colour.
  const fillOf = (s) => {
    const colour = paint(s.backgroundColor);
    if (s.backgroundImage === "none") return colour;
    if (!listed(s.backgroundSize).every((size) => WHOLE.test(size))) return null;
    const flats = listed(s.backgroundImage).map((layer) => {
      const [first, ...rest] = partsOf(layer);
      return rest.length && rest.every((c) => c && String(c) === String(rest[0])) && (!first || String(first) === String(rest[0])) ? rest[0] : null;
    });
    return flats.every(Boolean) ? flats.reduceRight((below, layer) => over(layer, below), colour) : null;
  };
  // Whether nothing shines through what fills a box, whichever colours it has.
  const opaque = (s) =>
    paint(s.backgroundColor)[3] >= 0.999 ||
    (s.backgroundImage !== "none" && listed(s.backgroundSize).every((size) => WHOLE.test(size)) && listed(s.backgroundImage).some((layer) => {
      const [first, ...rest] = partsOf(layer);
      return rest.length > 0 && [first || rest[0], ...rest].every((c) => c && c[3] >= 0.999);
    }));
  // These boxes are of the page at its top, and what stays on the screen while it is scrolled lies behind other parts of it then.
  // One that covers the middle of the screen, where a text is read, is taken to be as long as the page, or, when it only sticks,
  // as what it stands in. A bar or a button at an edge is no ground of the texts that pass under it.
  const staysIn = memo((el) => {
    for (let n = el; n; n = up(n)) if (/fixed|sticky/.test(styleOf(n).position)) return n;
    return null;
  });
  const scrolledOver = (el) => {
    const box = boxOf(el), stays = staysIn(el);
    if (!stays) return box;
    if (styleOf(stays).position === "fixed") return cutAround(stays) === GLASS && box.t <= height / 4 && box.b >= height * 0.75 ? { ...box, t: -Infinity, b: Infinity } : box;
    const all = boxOf(up(stays) || root);
    return box.h >= height / 2 ? { ...box, t: Math.min(box.t, all.t), b: Math.max(box.b, all.b) } : box;
  };
  // What could lie between a text and the colour behind it: every picture and every filled box that is not around it.
  // Also one that is not positioned: a header is laid over the box after it, and two boxes can share a cell of a grid.
  const painters = seen
    .filter((e) => PICTURES.has(e.tag) || fills(e.s))
    .map((e) => ({ el: e.el, tag: e.tag, murky: e.murky, opacity: e.opacity, box: boxOf(e.el), stays: staysIn(e.el), scrolledOver: scrolledOver(e.el) }));
  const boxBehind = (p, e) => (p.stays && !within(p.stays, e.el) ? p.scrolledOver : p.box);
  const union = (boxes) => {
    const l = Math.min(...boxes.map((b) => b.l)), t = Math.min(...boxes.map((b) => b.t));
    const r = Math.max(...boxes.map((b) => b.r)), b = Math.max(...boxes.map((x) => x.b));
    return { l, t, r, b, w: r - l, h: b - t };
  };
  const WHITE = [255, 255, 255, 1];
  // The colour that `el` stands on; null when it is a picture.
  const ground = (el) => {
    let n = up(el);
    while (n && !fills(styleOf(n))) n = up(n);
    return n ? fillOf(styleOf(n)) : WHITE;
  };
  const isPage = (el) => el === root || (el === body && !fills(rootStyle)); // its background is the whole screen's
  // The colour of the text of `e` and the one behind it, as they are on the screen, and the `ground` that has that one, null for
  // the browser's own page; null when that is a picture, a gradient or something nobody can tell. An opacity fades an element
  // and all that is in it, the text and the box it stands on alike, so both colours are carried outwards together.
  const onScreen = (e, ink) => {
    if (e.murky) return null;
    const text = union(e.lines);
    let front = ink, back = clear;
    let around = e.opacity; // of the elements from `n` outwards
    let ground = null;
    for (let n = e.el; n; n = up(n)) {
      const s = styleOf(n);
      const everywhere = isPage(n);
      if (s.backgroundClip === "text" || s.webkitBackgroundClip === "text") return null;
      if (layersBehind(n).some((l) => laidOver(l) && fills(l) && wide(l, e))) return null;
      const fade = () => {
        if (s.opacity < 1) (front = faded(front, +s.opacity)), (back = faded(back, +s.opacity)), (around /= s.opacity);
      };
      if (everywhere) fade(); // the page's background is the screen's, and no opacity of the page's reaches it
      if (fills(s)) {
        if (everywhere || holds(boxOf(n), text)) {
          const colour = fillOf(s);
          if (!colour) return null;
          (front = over(front, colour)), (back = over(back, colour));
        } else if (e.lines.some((line) => meets(boxOf(n), line))) return null; // partly on it
      }
      if (!everywhere) fade();
      if (back[3] >= 0.999 && around >= 0.999) { // nothing shines through any more; 0.999 for what rounding leaves
        ground = n;
        break;
      }
    }
    // Under everything is the browser's own page: white, but not in a page that asks for its dark colours.
    if (!ground && /dark/.test(rootStyle.colorScheme)) return null;
    for (const p of painters) {
      const box = boxBehind(p, e);
      if (!meets(box, text, 2) || p.el === e.el || !e.lines.some((line) => meets(box, line, 2))) continue;
      if (within(p.el, e.el) || within(e.el, p.el) || (ground && !within(ground, p.el))) continue;
      return null;
    }
    return { colours: [over(front, WHITE), over(back, WHITE)], ground };
  };
  // What is to be done about a text that `onScreen` cannot tell the ground of. An object: a picture of the page shows it
  // (`ground.js`), and nothing outside its `ground` matters; with `turns` the text is scrolled over a part of that, a layer that
  // stays on the screen or the page itself, which may take another colour for each part of the page. "fine": it can be read on every colour that lies there, whichever
  // is on top, so nobody has to ask. "": not even a picture tells, because a photo may lie behind it, which can still be on its
  // way or not come at all, or because the letters are not painted in the colour the style names.
  const LOADED = /url\(/;
  const photo = (s) => s.backgroundImage !== "none" && !listed(s.backgroundImage).every((layer) => layer === "none" || /^[a-z-]*gradient\(/.test(layer));
  // In a drawing: a photo or a drawing of another file in it, or what no style tells of.
  const MOVES = 'image, foreignObject, animate, animateTransform, animateMotion, set, use:not([*|href^="#"])';
  const unclear = (e) => {
    const ink = paint(e.s.webkitTextFillColor || e.s.color);
    if (e.murky || ink[3] <= UNSEEN || e.s.textShadow !== "none" || px(e.s.webkitTextStrokeWidth) > 0) return "";
    const text = union(e.lines);
    const below = (box) => e.lines.some((line) => meets(box, line));
    const colours = []; // every one that may lie behind it
    let known = !/dark/.test(rootStyle.colorScheme); // whether those are all
    const add = (s) => {
      if (paint(s.backgroundColor)[3] > 0) colours.push(paint(s.backgroundColor));
      for (const layer of s.backgroundImage === "none" ? [] : listed(s.backgroundImage)) {
        const parts = partsOf(layer);
        known &&= parts.length > 1 && parts.slice(1).every(Boolean) && !/ in (?:ok|lab|lch|hsl|hwb|xyz|srgb-linear|display|a98|pro|rec)/.test(layer);
        colours.push(...parts.filter(Boolean));
      }
    };
    let around = e.opacity, filled = false, fades = null, ground = null;
    let turns = false, covered = scroller.scrollHeight <= height + 1; // whether the page itself cannot be seen behind it, or does not scroll
    const covers = (s, w, h) => opaque(s) && w >= text.w - 4 && h >= text.h - 4 && h <= height; // what is higher may turn as the page does
    for (let n = e.el; n && !ground; n = up(n)) {
      const s = styleOf(n);
      const everywhere = isPage(n);
      if (s.backgroundClip === "text" || s.webkitBackgroundClip === "text" || (s.maskImage || s.webkitMaskImage || "none") !== "none") return "";
      for (const l of layersBehind(n)) {
        if (LOADED.test(l.content) || LOADED.test(l.maskImage)) return "";
        if (!laidOver(l) || !fills(l) || !wide(l, e)) continue;
        if (photo(l)) return "";
        add(l);
        covered ||= around >= 0.999 && l.opacity >= 0.999 && covers(l, px(l.width), px(l.height));
        known &&= l.filter === "none" && l.mixBlendMode === "normal";
      }
      if (fills(s) && (everywhere || below(boxOf(n)))) {
        if (photo(s)) return "";
        filled = true;
        add(s);
        covered ||= !everywhere && around >= 0.999 && holds(boxOf(n), text) && covers(s, boxOf(n).w, boxOf(n).h);
      }
      if (!/^(?:none|blur\([^)]*\))$/.test(s.backdropFilter || "none")) known = false;
      if (s.opacity < 1) {
        if (filled) return ""; // what fills it is faded with the text, and its own colour is not on the screen
        (fades = n), (around /= s.opacity);
      }
      const colour = (everywhere || holds(boxOf(n), text)) && fills(s) ? fillOf(s) : null;
      if (colour && colour[3] >= 0.999 && around >= 0.999) ground = n;
    }
    if (!ground) colours.push(WHITE);
    for (const p of painters) {
      if (p.el === e.el || !below(boxBehind(p, e)) || within(p.el, e.el) || within(e.el, p.el) || (ground && !within(ground, p.el))) continue;
      const s = styleOf(p.el), drawing = PICTURES.has(p.tag);
      if (photo(s) || LOADED.test(s.maskImage) || (drawing && (p.tag !== "svg" || p.el.querySelector(MOVES))) || (fades && within(fades, p.el))) return "";
      add(s);
      known &&= !drawing && !p.murky && (s.backdropFilter || "none") === "none";
      if (p.stays && !within(p.stays, e.el)) turns = true;
      else covered ||= !drawing && !p.murky && p.opacity >= 0.999 && holds(p.box, text) && covers(s, p.box.w, p.box.h);
    }
    const ask = { ground: ground && real(ground), turns: turns || !covered };
    if (!known) return ask;
    // Whatever is mixed of them is no darker than the darkest of each channel and no lighter than the lightest.
    const darkest = [0, 1, 2].map((i) => Math.min(...colours.map((c) => c[i]))), lightest = [0, 1, 2].map((i) => Math.max(...colours.map((c) => c[i])));
    const apart = [darkest, lightest].map((c) => {
      const letters = light(over(faded(ink, e.opacity), [...c, 1])), behind = light(c);
      return letters < behind ? (behind + 0.05) / (letters + 0.05) : -(letters + 0.05) / (behind + 0.05);
    });
    return apart[0] * apart[1] > 0 && Math.min(...apart.map(Math.abs)) >= neededFor(e.s) ? "fine" : ask;
  };
  // WCAG 1.4.3: large is 18 pt, or 14 pt and bold.
  const neededFor = (s) => (px(s.fontSize) >= 24 || (px(s.fontSize) >= 18.66 && s.fontWeight >= 700) ? 3 : 4.5);
  // How well the text of `e` can be read: null when nobody has to read it, "unknown", or its contrast and the least one.
  const contrastOf = (e) => {
    if (!e.lines.length || e.hidden || e.off || !readable(e.text)) return null;
    if (e.opacity < 1 && e.s.pointerEvents === "none") return null; // disabled, by its looks and in fact, if not by name
    if (!e.lines.some((line) => reachable(line, cutInside(e.el)))) return null;
    const ink = paint(e.s.webkitTextFillColor || e.s.color);
    const shown = onScreen(e, ink);
    if (!shown) return "unknown";
    if (ink[3] <= UNSEEN) return null; // it is not shown
    const { colours, ground } = shown;
    const [a, b] = colours.map(light);
    const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    const needed = neededFor(e.s);
    // Rounded down: 4.499 is not 4.5.
    const said = { found: `${(Math.floor(ratio * 100 + 1e-9) / 100).toFixed(2)}:1`, needed: `${needed}:1`, colours: colours.map((c) => hex(c.map(Math.round))) };
    return { low: ratio < needed - 1e-9, ratio, ground, back: colours[1], ...said };
  };

  // Where an element was put by its own style. When the pointer changes that, the element moves.
  const placeOf = (el) => {
    const s = computed(el);
    return [s.transform, s.translate, s.scale, s.rotate, s.position === "static" ? "" : `${s.top} ${s.right} ${s.bottom} ${s.left}`, s.marginTop, s.marginLeft, s.zoom].join();
  };

  // -- under the pointer: nothing but this, when `states` below was asked for and the pointer is said to be there -------
  if (options.pointed) {
    const { hover, cards } = globalThis.contexer.kept;
    // Less than WCAG asks of any text, whatever the size of this one: the words were read before the pointer came to them.
    // Buttons that get a shade lighter end between 3 and 4.5 (`hover:bg-blue-600/90` at 4.3), and nobody loses a word there.
    const FAINT = 3;
    const low = [];
    for (const i of options.pointed.hover) {
      // The worst text of a control stands for all of it. One that could be read before is one the pointer made pale.
      const worst = hover[i].texts.map((el) => entryOf.get(el)).filter(Boolean).map(contrastOf).filter((one) => one && one.low && one.ratio < FAINT).sort((a, b) => a.ratio - b.ratio)[0];
      if (worst) low.push({ i, found: worst.found, needed: worst.needed, colours: worst.colours });
    }
    const lifted = [];
    for (const i of options.pointed.cards) {
      const { el, box, place } = cards[i];
      const now = sides(el.getBoundingClientRect());
      const by = Math.max(...["l", "t", "r", "b"].map((side) => Math.abs(now[side] - box[side])));
      // Its own move, and not that of a neighbour that grew.
      if (by >= 0.5 && placeOf(el) !== place) lifted.push({ i, size: Math.round(by * 10) / 10 });
    }
    return { low, lifted };
  }

  // -- sideways-scroll --------------------------------------------------------------------------------------------
  let widest = null; // the element that is said to make the page wide
  if (!options.framed) { // a frame has a size of its own, and one that is narrower than what is in it is made to scroll
    const ownScroll = !fromBody && /auto|scroll/.test(styleOf(body).overflowX) ? body.scrollWidth - body.clientWidth : 0;
    const wider = Math.max(pageCuts ? 0 : scroller.scrollWidth - width, ownScroll);
    if (wider > 1) {
      const passes = (box, e) => {
        const chain = cutAround(e.el);
        for (let k = chain; k; k = k.next) if (k === GLASS) return false;
        const { l, r } = drawn(box, chain);
        return r > screen.r + 1 || (rootStyle.direction === "rtl" && l < screen.l - 1);
      };
      const inside = seen.filter((e) => e.el !== root && e.el !== body);
      const outside = inside.filter((e) => passes(boxOf(e.el), e));
      // One wide thing in a grid or a column stretches its neighbours with it, and the first of those is only a victim.
      // So what cannot get narrower is named before what was made wide: a least width of its own, then a picture, a
      // table or a line that may not break (the inner one of each), then what was placed or moved past the edge.
      const leastWidth = ({ s }) =>
        !s.minWidth.endsWith("px") ? 0
        : s.boxSizing === "border-box" ? px(s.minWidth)
        : px(s.minWidth) + px(s.paddingLeft) + px(s.paddingRight) + px(s.borderLeftWidth) + px(s.borderRightWidth);
      // A search box that fills its row, a picture of `width: 100%` and a short heading that may not wrap are as wide as
      // the page was made by something else.
      const filled = ({ el, s }) => px(s.flexGrow) > 0 || el.computedStyleMap().get("width")?.unit === "percent";
      const oneLine = ({ s, lines }) => /^(nowrap|pre)$/.test(s.whiteSpace) && (!lines.length || lines.some((line) => line.w > width));
      const unbreakable = (e) => boxOf(e.el).w > width && (/^(table|pre)$/.test(e.tag) || (/^(img|video|canvas|iframe|svg|input)$/.test(e.tag) ? !filled(e) : oneLine(e)));
      const inner = (some) => some.find((e) => !some.some((other) => other !== e && within(e.el, other.el)));
      // Something absolute is as wide as what it is laid over: then that one is wide, not this.
      const placed = (e) => (e.s.position === "absolute" || moved(e.el, e.s)) && !outside.some((other) => other !== e && within(other.el, e.el));
      const cause =
        inner(outside.filter((e) => leastWidth(e) > width)) || inner(outside.filter(unbreakable)) || outside.find(placed) || outside[0] ||
        inside.find((e) => e.lines.some((line) => passes(line, e)));
      widest = cause ? cause.el : body;
      problem("sideways-scroll", widest, `${Math.round(wider)} px wider than the screen`);
    }
  }

  // -- cut-off-control --------------------------------------------------------------------------------------------

  // What cuts away more than half of a control's width with no way to scroll to it; null when it can be reached.
  const cutOff = (el) => {
    const box = boxOf(el);
    for (let k = cutAround(el); k; k = k.next) {
      if (k.x === "scroll") {
        // The page scrolls to what is on its right, and never to what lies before its start.
        return k === PAGE && rootStyle.direction === "ltr" && (box.l + box.r) / 2 < 0 ? k : null;
      }
      if (k.x === "cut" && Math.min(box.r, k.box.r) - Math.max(box.l, k.box.l) < box.w / 2) return k;
    }
    return null;
  };
  // How many px below the screen a control ends that nobody can scroll to, else 0: the page does not scroll, or a box as
  // high as the screen cuts there, and nothing on the way scrolls. In a page of that kind scripts often move or show
  // what is below, so whatever hints at one is left alone: a transform on the way, a part as high as the screen (one of
  // several pages), something placed there by itself (a sheet), and an open dialog or menu that holds the page still.
  const heldStill = cuts(fromBody ? styleOf(body).overflowY : rootStyle.overflowY);
  const lids = seen.filter((e) =>
    e.el.matches(MODAL) || (e.s.position === "fixed" && !(e.s.zIndex < 0) && boxOf(e.el).w >= width / 2 && boxOf(e.el).h >= height / 2));
  const belowScreen = (e) => {
    const box = boxOf(e.el);
    if (e.moving || box.t < screen.b - 1) return 0;
    let edge = null;
    for (let k = cutAround(e.el); k && !edge; k = k.next) {
      if (k === GLASS || (k === PAGE ? !heldStill : k.y === "scroll")) return 0;
      if (k === PAGE) edge = k;
      else if (k.y === "cut" && box.t >= k.box.b - 1) {
        if (Math.abs(k.box.b - screen.b) > 2) return 0; // a box of its own folds it away
        if (k.box.h >= height - 2) edge = k;
      }
    }
    if (!edge || lids.some((lid) => !within(lid.el, e.el))) return 0;
    for (let n = e.el; n && n !== edge.el; n = up(n)) {
      const s = styleOf(n), own = boxOf(n);
      if (s.transform !== "none" || s.translate !== "none") return 0;
      if (own.t >= screen.b - 1 && (own.h >= height * 0.9 || laidOver(s))) return 0;
    }
    return box.b - screen.b;
  };
  const lost = new Set(); // not judged further: what cannot be seen is not too small as well
  for (const e of controls) {
    const edge = cutOff(e.el);
    if (!edge) {
      const below = belowScreen(e);
      if (!below) continue;
      lost.add(e);
      problem("cut-off-control", e.el, `${Math.round(below)} px below the screen`);
      continue;
    }
    lost.add(e);
    if (e.moving || parked(e.el, edge) || slide(e.el, edge) || scrolledByScript(e.el, edge)) continue;
    // A link that is a piece of a line goes with the line's words, and the ellipsis says so. A button does not.
    if (e.tag === "a" && e.s.display === "inline" && endsWithDots(e.el, edge.el)) continue;
    const box = boxOf(e.el);
    problem("cut-off-control", e.el, `${Math.round(Math.max(box.r - edge.box.r, edge.box.l - box.l))} px past the edge`);
  }

  // -- clipped-text -----------------------------------------------------------------------------------------------

  // Whether a straight gradient gets so solid at that side of its box that what is under it goes, and lets it be seen
  // before: a fade. A bar of colour is solid all over, and a sheen, stripes or a round light are nowhere.
  const solidAt = (image, side, opacity) =>
    listed(image).some((layer) => {
      const found = /^(-webkit-)?linear-gradient\((?:(?:to )?((?:left|right|top|bottom)[a-z ]*)|(-?[\d.e-]+)deg)?/.exec(layer);
      if (!found) return layer.startsWith("-webkit-gradient(linear");
      // The browser leaves the direction out where it is the usual one, downwards. With the prefix a side is where it
      // starts, and an angle turns the other way round from the right.
      const [, old, sides = "", angle = old ? "-90" : "180"] = found;
      const turned = ((old ? 90 - angle : +angle) * Math.PI) / 180;
      const way = (one, other) => (old ? -1 : 1) * (sides.includes(one) - sides.includes(other));
      const x = sides ? way("right", "left") : Math.sin(turned), y = sides ? way("bottom", "top") : -Math.cos(turned);
      const towards = { right: x, left: -x, bottom: y, top: -y }[side];
      const solid = partsOf(layer).filter(Boolean).map((colour) => colour[3] * opacity);
      return Math.abs(towards) > 0.3 && Math.min(...solid) <= 0.4 && solid[towards > 0 ? solid.length - 1 : 0] >= 0.6;
    });
  // Every gradient that can lie over something, with its box and how solid it is as a whole. Looked for only when a text is
  // cut. What is drawn before or after an element is placed in the first box around it that is positioned.
  let laid = null;
  const veils = () =>
    (laid ||= seen.flatMap((e) => {
      const drawn = layersBehind(e.el).filter((l) => laidOver(l) && l.backgroundImage !== "none" && !(l.zIndex < 0));
      const own = e.s.position !== "static" && e.s.backgroundImage !== "none" ? [{ el: e.el, box: boxOf(e.el), image: e.s.backgroundImage, opacity: e.opacity }] : [];
      if (!drawn.length) return own;
      let n = e.el;
      while (up(n) && styleOf(n).position === "static" && styleOf(n).transform === "none") n = up(n);
      const around = boxOf(n);
      const placed = (l) => ({ l: around.l + px(l.left), t: around.t + px(l.top), r: around.r - px(l.right), b: around.b - px(l.bottom) });
      return own.concat(drawn.map((l) => ({ box: placed(l), image: l.backgroundImage, opacity: e.opacity * l.opacity, inside: e.el })));
    }));
  // A preview that fades out where it is cut is cut on purpose. The fade is in the box or laid over it from beside it.
  const fades = (e, { edge, side, line }) => {
    const { el, box } = edge;
    const s = styleOf(el);
    if ((s.maskImage || s.webkitMaskImage || "none") !== "none") return true;
    const shown = (of) => ({ l: Math.max(of.l, box.l), t: Math.max(of.t, box.t), r: Math.min(of.r, box.r), b: Math.min(of.b, box.b) });
    const fadesAt = (which, part) =>
      veils().some((veil) => {
        if (veil.el && within(veil.el, e.el)) return false; // the ground the text stands on
        const past = which === "right" || which === "bottom" ? veil.box[which[0]] - box[which[0]] : box[which[0]] - veil.box[which[0]];
        if (past < -2 || (past > 4 && !within(el, veil.el || veil.inside))) return false; // it ends elsewhere, so that is where it is solid
        const down = Math.min(veil.box.b, part.b) - Math.max(veil.box.t, part.t), along = Math.min(veil.box.r, part.r) - Math.max(veil.box.l, part.l);
        const over = which === "right" || which === "left" ? down > (part.b - part.t) * 0.4 && along > 0 : along > (part.r - part.l) * 0.4 && down > 0;
        return over && solidAt(veil.image, which, veil.opacity);
      });
    // Lines that keep their breaks, as those of a piece of code: where the box goes on below and fades out there, it is
    // a preview as a whole, and nobody reads the end of a long line of it either.
    return fadesAt(side, shown(line)) || (e.s.whiteSpace.startsWith("pre") && el.scrollHeight > el.clientHeight + 1 && fadesAt("bottom", { ...box, t: box.b - 1 }));
  };
  const clampedIn = (el, edge) => {
    for (let n = el; n; n = up(n)) {
      if ((styleOf(n).webkitLineClamp || "none") !== "none") return true;
      if (n === edge) return false;
    }
    return false;
  };
  const cutText = (e) => {
    const spacing = Math.max(0, px(e.s.letterSpacing));
    let worst = null;
    for (const line of e.lines) {
      let { l, r } = line;
      let x = true, y = true;
      for (let k = cutInside(e.el); k && (x || y); k = k.next) {
        if (k.shut || (k.x === "cut" && x && (r <= k.box.l + 1 || l >= k.box.r - 1)) || (k.y === "cut" && y && (line.b <= k.box.t + 1 || line.t >= k.box.b - 1))) break; // all of it is away
        if (k.x === "cut" && x) {
          const right = r - spacing - k.box.r, over = Math.max(right, k.box.l - l);
          if (over > 2) { // a letter may reach 1 or 2 px out of its line, as an italic f does
            if (endsWithDots(e.el, k.el)) (l = Math.max(l, k.box.l)), (r = Math.min(r, k.box.r));
            else if (!worst || over > worst.over) worst = { over, edge: k, line, side: over === right ? "right" : "left", found: `${Math.round(over)} px of a line cut off` };
          }
        }
        if (k.y === "cut" && y && k.el) {
          const below = line.b - k.box.b, over = Math.max(below, k.box.t - line.t);
          // A line is higher than its letters: up to a third can go before one is touched. Less than a fifth left is
          // the blank top of the next line, not a line cut through.
          if (over > line.h / 3 && line.h - over > line.h / 5 && !clampedIn(e.el, k.el) && (!worst || over > worst.over)) {
            worst = { over, edge: k, line, side: over === below ? "bottom" : "top", found: `a line ${Math.round(line.h)} px high cut to ${Math.round(line.h - over)} px` };
          }
        }
        if (k.x === "scroll") x = false;
        if (k.y === "scroll") y = false;
      }
    }
    return worst;
  };
  const cutShort = new Set(); // the elements whose text is said to be cut
  for (const e of seen) {
    // What is hidden from a screen reader and shown is a drawing, such as a piece of the product on its front page.
    if (!e.lines.length || e.moving || e.hidden || !readable(e.text)) continue;
    const cut = cutText(e);
    if (!cut || (cut.edge.el && fades(e, cut)) || parked(e.el, cut.edge) || slide(e.el, cut.edge)) continue;
    if (!/top|bottom/.test(cut.side) && scrolledByScript(e.el, cut.edge)) continue;
    cutShort.add(e.el);
    problem("clipped-text", e.el, cut.found);
  }

  // -- low-contrast -----------------------------------------------------------------------------------------------

  const legible = new Set(); // the elements whose text can be read as the page stands
  // Every text the styles do not tell enough of has a name in `facts.unread`. One that a picture of the page may tell of
  // (`ground.js`) is asked about later, under the same number, so one without a name never is. With it goes what it was now:
  // its `words`, and how well they are `seen`, 0 to 1.
  const asked = [];
  // A page may take another background for each part of it, and here it has that of its top. So one that is pale on the page
  // itself is brought to the middle of the screen `again` (`ground.js`: `turned`), and until then it is pale. As it was measured is
  // what a person reads before the page is scrolled, what is longer than the screen, and what stays there whatever is scrolled.
  const again = [], pageScrolls = !options.framed && scroller.scrollHeight > height + 1;
  const mayTurn = (e, ground) => {
    const text = union(e.lines), stays = staysIn(e.el);
    return pageScrolls && (!ground || isPage(ground) || boxOf(ground).h > height) && text.b > height && text.h <= height && !(stays && styleOf(stays).position === "fixed");
  };
  for (const e of seen) {
    const read = contrastOf(e);
    if (read === "unknown") {
      const what = unclear(e);
      if (what === "fine") continue;
      facts.unknown_contrast++;
      if (facts.unread.length === options.texts) continue;
      facts.unread.push(describe(e.el));
      const nodes = textNodesOf(e.el), words = nodes.map((node) => node.data).join("\n");
      asked.push(what ? { el: real(e.el), nodes, words, seen: paint(e.s.webkitTextFillColor || e.s.color)[3] * e.opacity, needed: neededFor(e.s), ...what } : null);
    } else if (read && read.low) {
      const turns = again.length < MOST_PER_RULE && mayTurn(e, read.ground);
      problem("low-contrast", e.el, read.found, read.needed, read.colours, turns ? { again: again.length } : {});
      if (turns) again.push({ el: real(e.el), nodes: textNodesOf(e.el), on: read.back, needed: neededFor(e.s) });
    } else if (read) legible.add(e.el);
  }
  const through = seen.filter((e) => e.s.pointerEvents === "none").map((e) => real(e.el));
  const key = `${facts.width} ${options.scheme}`;
  globalThis.contexer.unread.set(key, { texts: asked, paint, photo, through });
  globalThis.contexer.unread.set(`${key} again`, { texts: again, paint, photo, through, sieve, over, light });
  facts.cut_short = asked.some(Boolean); // until somebody has looked

  // -- small-target -----------------------------------------------------------------------------------------------
  {
    const LEAST = 24; // WCAG 2.5.8
    const hrefOf = memo((el) => el.href); // read each time, it is resolved each time: seconds in a list of a thousand links
    const tooSmall = (box) => box.w < LEAST - 0.05 || box.h < LEAST - 0.05;
    // As the browser draws it: nobody chose this size (WCAG 2.5.8, "user agent control"). The numbers are those of
    // Chromium's own style sheet, half a px either way for what it rounds, and a height that is not the content's (by
    // more than 3 px, as the box of a line and the text in it are not quite one height) was chosen.
    const asDrawnByBrowser = (e) => {
      const { el, s, tag } = e;
      const near = (value, wanted) => Math.abs(px(value) - wanted) <= 0.5;
      const pads = (y, x) => near(s.paddingTop, y) && near(s.paddingBottom, y) && near(s.paddingLeft, x) && near(s.paddingRight, x);
      const edges = (w) => near(s.borderTopWidth, w) && near(s.borderLeftWidth, w);
      const small = near(s.fontSize, 13.333);
      const natural = () => {
        ranged.selectNodeContents(el);
        return Math.abs(ranged.getBoundingClientRect().height - (el.clientHeight - px(s.paddingTop) - px(s.paddingBottom))) <= 3;
      };
      const kind = tag === "input" ? el.type : tag;
      const box = boxOf(el);
      if (kind === "checkbox" || kind === "radio") return s.appearance !== "none" && near(box.w, 13) && near(box.h, 13);
      if (kind === "range") return s.appearance !== "none" && near(box.h, 16);
      if (tag === "button") return small && pads(1, 6) && edges(2) && natural();
      if (/^(button|submit|reset)$/.test(kind)) return small && pads(1, 6) && edges(2) && box.h > 18;
      if (tag === "select") return small && pads(0, 0) && edges(1) && box.h > 17;
      if (kind === "file") return small && box.h > 18;
      if (tag === "input") return small && near(s.paddingTop, 1) && edges(2) && box.h > 18;
      if (tag === "a" || tag === "summary") return pads(0, 0) && edges(0) && near(s.fontSize, 16) && s.lineHeight === "normal" && !/block|flex|grid/.test(tag === "a" ? s.display : "") && natural();
      return false;
    };
    // Where a click counts: the control, its label for a box to tick, and a larger area laid over it.
    const targetOf = (e) => {
      const box = boxOf(e.el);
      const boxes = [box];
      if (e.el.matches("input[type=checkbox], input[type=radio]")) for (const label of e.el.labels) if (entryOf.has(label)) boxes.push(boxOf(label));
      const all = union(boxes);
      if (!tooSmall(all)) return all;
      for (const l of layersBehind(e.el)) {
        const w = px(l.width), h = px(l.height);
        if (laidOver(l) && w > all.w && h > all.h) return { ...all, l: (all.l + all.r - w) / 2, r: (all.l + all.r + w) / 2, t: (all.t + all.b - h) / 2, b: (all.t + all.b + h) / 2, w, h };
      }
      return all;
    };
    // A link in a sentence is as high as its line.
    const inSentence = (e) => {
      if (!/^inline/.test(e.s.display)) return false;
      const block = lineBox(up(e.el));
      if (!block) return false;
      let words = "";
      const read = (n) => {
        for (const c of [...n.childNodes].map(plain)) {
          if (c.nodeType === 3) words += c.data + " ";
          else if (c.nodeType === 1 && !c.matches(CONTROL) && /^(inline|contents)$/.test(styleOf(c).display)) read(c);
        }
      };
      read(block);
      return /\p{L}{2}/u.test(words);
    };
    // Things in front of each other are not beside each other: a dialog's button and the page under it.
    const layerOf = (el) => {
      for (let n = el; n; n = up(n)) if (/fixed|sticky/.test(styleOf(n).position) || n.matches(POPUP)) return n;
      return null;
    };
    // A link with nothing in it to see: a blank, or a layer over a card that has a link of its own.
    const blank = (e) => {
      const drawnIn = (el) => PICTURES.has(tagOf(el)) || fills(styleOf(el)) || layersBehind(el).length > 0 || childrenOf(el).some(drawnIn);
      return e.tag === "a" && !wordsIn(e.el) && !drawnIn(e.el);
    };
    const targets = controls.filter((e) => !lost.has(e) && !blank(e) && reachable(boxOf(e.el), cutAround(e.el))).map((e) => ({ e, box: targetOf(e), layer: layerOf(e.el) }));
    const away = (x, y, box) => Math.hypot(Math.max(box.l - x, 0, x - box.r), Math.max(box.t - y, 0, y - box.b));
    for (const one of targets) {
      const { e, box } = one;
      if (!tooSmall(box) || asDrawnByBrowser(e) || inSentence(e)) continue;
      // One link in pieces, because another stands in it: only its longest piece is looked at.
      const line = e.tag === "a" && lineBox(e.el);
      if (line && targets.some((other) => other !== one && other.e.tag === "a" && hrefOf(other.e.el) === hrefOf(e.el) && other.box.w > box.w && lineBox(other.e.el) === line)) continue;
      const x = (box.l + box.r) / 2, y = (box.t + box.b) / 2;
      const crowded = targets.some((other) => {
        if (other.box.t - y > LEAST * 2 || y - other.box.b > LEAST * 2) return false; // far above or below: most of a long list
        if (e.tag === "a" && other.e.tag === "a" && hrefOf(other.e.el) === hrefOf(e.el)) return false; // the wrong one does the same
        if (other === one || other.layer !== one.layer || within(other.e.el, e.el) || within(e.el, other.e.el)) return false;
        if (away(x, y, other.box) < LEAST / 2 - 0.5) return true;
        return tooSmall(other.box) && Math.hypot(x - (other.box.l + other.box.r) / 2, y - (other.box.t + other.box.b) / 2) < LEAST - 0.5;
      });
      // 0.05 more, so that 23.96 is not called 23 where 24 is asked for.
      if (crowded) problem("small-target", e.el, `${Math.floor(box.w + 0.05)} x ${Math.floor(box.h + 0.05)} px`, `${LEAST} x ${LEAST} px`);
    }
  }

  // -- broken-image -----------------------------------------------------------------------------------------------
  {
    const suspects = seen.filter((e) => e.tag === "img" && (e.el.currentSrc || e.el.getAttribute("src")) && e.el.complete && e.el.naturalWidth === 0 && reachable(boxOf(e.el), cutAround(e.el)));
    // A drawing with no size of its own has no natural width either, and it did load: `decode` tells them apart.
    // One that neither loads nor fails in a second (it is lazy, or slow) is still under way.
    const failed = await Promise.all(
      suspects.map((e) => Promise.race([e.el.decode().then(() => false, () => true), new Promise((done) => setTimeout(done, 1000, false))])),
    );
    suspects.forEach((e, i) => failed[i] && problem("broken-image", e.el, "it did not load"));
  }

  // -- the values the page uses -----------------------------------------------------------------------------------

  // The control being used is drawn in a state (its focus ring), which no page has when it opens.
  const inUse = new Set();
  {
    let active = plain(document.activeElement);
    while (active && active.shadowRoot && active.shadowRoot.activeElement) active = active.shadowRoot.activeElement;
    if (active && active !== body && active !== root) {
      inUse.add(active);
      const own = boxOf(active);
      // The ring may be drawn by the box around a field, which is little larger than the field.
      for (let n = up(active), i = 0; n && i < 2; n = up(n), i++) if (boxOf(n).h <= own.h * 2 && boxOf(n).w <= own.w * 1.5) inUse.add(n);
    }
  }
  const SIDES = ["Top", "Right", "Bottom", "Left"];
  const borderOf = memo((el) => {
    const s = styleOf(el);
    return SIDES.map((side) => {
      const shown = !/none|hidden/.test(s[`border${side}Style`]) && px(s[`border${side}Width`]) > 0;
      const colour = paint(s[`border${side}Color`]);
      return { width: shown && colour[3] > 0 ? px(s[`border${side}Width`]) : 0, colour };
    });
  });
  // One shadow as numbers, from what the browser computed: `rgba(0, 0, 0, 0.1) 0px 1px 2px 0px inset`.
  const shadowsOf = memo((css) =>
    css === "none" ? [] : listed(css).flatMap((layer) => {
      const inset = /\binset\b/.test(layer);
      const lengths = /((?:-?[\d.]+(?:e-?\d+)?px\s*){2,4})(?:inset)?\s*$/.exec(layer);
      if (!lengths) return [];
      const [x, y, blur = 0, spread = 0] = lengths[1].trim().split(/\s+/).map(parseFloat);
      const colour = paint(layer.replace(/\binset\b/, "").replace(lengths[1].trim(), "").trim());
      return colour[3] > 0 && (x || y || blur || spread) ? [{ x, y, blur, spread, colour, inset }] : [];
    }).slice(0, MOST_SHADOWS),
  );
  const shadowText = (l) => `${l.inset ? "inset " : ""}${[l.x, l.y, l.blur, l.spread].map((n) => `${short(n)}px`).join(" ")} rgba(${l.colour.join(",")})`;
  const GENERIC = /^(?:serif|sans-serif|monospace|cursive|fantasy|system-ui|ui-serif|ui-sans-serif|ui-monospace|ui-rounded|math|emoji)$/i;
  const lengthIn = memo((font) => {
    brush.font = font;
    return brush.measureText("mmmmmmmmmmlliWQ@&01").width;
  });
  // The font a person sees: the first of the stack that this browser has. `check` answers only for a font the page
  // loads itself, and "yes" for a name nobody has, so one that is installed is told by its letters: they are wider or
  // narrower than those of at least one of the two fonts that would stand in for it.
  const fontOf = memo((stack) => {
    const named = listed(stack).map((one) => one.replace(/^["']|["']$/g, ""));
    const has = (one) => {
      const quoted = `"${one.replace(/["\\]/g, "\\$&")}"`;
      try {
        return document.fonts.check(`16px ${quoted}`) && ["serif", "monospace"].some((other) => lengthIn(`72px ${quoted}, ${other}`) !== lengthIn(`72px ${other}`));
      } catch {
        return false;
      }
    };
    return named.find((one) => GENERIC.test(one) || has(one)) || named[named.length - 1] || "";
  });
  const cornerOf = memo((el) => {
    const s = styleOf(el);
    const box = boxOf(el);
    const all = ["TopLeft", "TopRight", "BottomRight", "BottomLeft"].map((corner) => {
      const [value] = s[`border${corner}Radius`].split(" ");
      return value.endsWith("%") ? (px(value) / 100) * Math.min(box.w, box.h) : px(value);
    });
    return Math.max(...all);
  });
  {
    const values = new Map();
    // What Chromium's own style sheet gives a control that nobody styled. An app has it on its pages without having chosen
    // it: a guide to its style that named it would have the next button look like a forgotten one.
    const CONTROLS = new Set(["button", "input", "select", "textarea"]);
    const system = (...names) => new Set(names.map((name) => hex(paint(name))));
    const FACES = system("buttonface", "field"), INKS = system("buttontext", "fieldtext");
    const fromBrowser = (prop, value, { el, s, tag }, role) => {
      if (!CONTROLS.has(tag)) return false;
      const around = up(el) && styleOf(up(el));
      const small = short(px(s.fontSize)) === "13.33";
      if (prop === "size") return small;
      if (prop === "font") return small && !!around && s.fontFamily !== around.fontFamily;
      if (role === "surface") return FACES.has(value);
      if (role === "border") return /inset|outset/.test(s.borderTopStyle) || (tag === "select" && value === "#767676");
      return role === "text" && INKS.has(value) && !!around && s.color !== around.color;
    };
    const note = (prop, value, e, role = "") => {
      const key = `${prop} ${value}`;
      if (!values.has(key)) values.set(key, { prop, value, elements: new Set(), roles: {}, el: e.el, by_browser: true });
      const one = values.get(key);
      one.by_browser &&= fromBrowser(prop, value, e, role);
      one.elements.add(e.el);
      one.roles[role] = (one.roles[role] || 0) + 1;
    };
    for (const e of seen) {
      if (PICTURES.has(e.tag)) continue;
      const { el, s } = e;
      const state = inUse.has(el);
      if (e.lines.length && readable(e.text)) {
        const ink = paint(s.webkitTextFillColor || s.color);
        // A colour more than half see-through is a shade of what is behind it, and no colour of the app's own.
        if (ink[3] >= 0.5 && !state) note("colour", hex(ink), e, "text");
        note("font", fontOf(s.fontFamily).slice(0, options.text), e);
        note("size", `${short(px(s.fontSize))}px`, e);
      }
      if (s.display === "contents") continue;
      const fill = paint(s.backgroundColor);
      const edges = borderOf(el).filter((side) => side.width);
      const shadows = shadowsOf(s.boxShadow);
      if (!state) {
        if (fill[3] >= 0.5) note("colour", hex(fill), e, "surface");
        for (const colour of new Set(edges.filter((side) => side.colour[3] >= 0.5).map((side) => hex(side.colour)))) note("colour", colour, e, "border");
        if (shadows.length) note("shadow", shadows.map(shadowText).join(", "), e);
      }
      // A square corner is no value of its own: an app without rounded corners has none in this list.
      const corner = cornerOf(el);
      const { w, h } = boxOf(el);
      if (corner > 0 && (fills(s) || edges.length || (shadows.length && !state))) note("radius", corner >= 999 || corner >= Math.min(w, h) / 2 ? "pill" : `${short(corner)}px`, e);
    }
    facts.used = [...values.values()]
      .map(({ prop, value, elements, roles, el, by_browser }) => ({
        prop,
        value,
        by_browser,
        count: elements.size,
        role: ["text", "surface", "border", ""].reduce((most, role) => ((roles[role] || 0) > (roles[most] || 0) ? role : most), "text"),
        el,
      }))
      .map((one) => (one.prop === "colour" ? one : { ...one, role: "" }))
      .sort((a, b) => (a.prop < b.prop ? -1 : a.prop > b.prop ? 1 : b.count - a.count || (a.value < b.value ? -1 : 1)))
      .slice(0, 400) // ten times what an app has that keeps to its style
      .map(({ el, ...one }) => ({ ...one, element: describe(el) }));
  }

  // -- sticks-out: here, because what a card is needs the borders and shadows as they are read above ---------------

  // A box that is a card: an edge or a shadow of its own, and round or filled. Not a control and not a chip, which is
  // lower than 40 px or narrower than 80.
  const boxed = (el) => {
    const { w, h } = boxOf(el);
    return w >= 80 && h >= 40 && /block|flex|grid|list-item|flow-root/.test(styleOf(el).display) && !el.matches("html, body, pre, code, hr, fieldset");
  };
  const hasShadow = (el) => shadowsOf(styleOf(el).boxShadow).some((l) => !l.inset);
  const edged = (el) => (borderOf(el).filter((side) => side.width).length >= 3 || hasShadow(el)) && (cornerOf(el) >= 1 || fills(styleOf(el)));
  const isCard = memo((el) => boxed(el) && !el.matches(CONTROL) && edged(el));
  {
    const SLIGHT = 2; // px: what rounding leaves, and more than anybody sees
    const LINES = 10; // that end in blanks and are read again: each costs some forty ranges
    const ENDS = ["upper", "right", "lower", "left"]; // in the order of SIDES
    const past = (box, card, side) => ({ upper: card.t - box.t, right: box.r - card.r, lower: box.b - card.b, left: card.l - box.l })[side];
    const isRtl = (el) => styleOf(el).direction === "rtl";

    // A card may be told by its fill alone, grey on white or white on grey: by 8 of 255, and not by a shade nobody sees.
    const toldByFill = memo((el) => {
      const fill = fillOf(styleOf(el)), below = fill && ground(el);
      if (!below || cornerOf(el) < 1) return false;
      const page = over(below, WHITE);
      return over(fill, page).some((part, i) => i < 3 && Math.abs(part - page[i]) >= 8);
    });
    // And it may be a link or a button as a whole, when it is higher than one that is no card.
    const holdsThings = memo((el) => entryOf.has(el) && boxed(el) && (!el.matches(CONTROL) || boxOf(el).h >= 60) && (edged(el) || toldByFill(el)));
    // The sides of a card where a person sees it end.
    const edgesOf = memo((el) => {
      const all = hasShadow(el) || toldByFill(el);
      return Object.fromEntries(borderOf(el).map((side, i) => [ENDS[i], all || (side.width > 0 && side.colour[3] > UNSEEN)]));
    });
    const inCard = memo((el) => holdsThings(el) || (!!up(el) && inCard(up(el))));
    // Nothing of what is in it is drawn outside of it.
    const keepsIn = (s) => s.clipPath !== "none" || (s.maskImage || "none") !== "none" || /paint|strict|content/.test(s.contain) || s.contentVisibility === "auto";

    const sizeOf = (el) => [el.offsetWidth ?? boxOf(el).w, el.offsetHeight ?? boxOf(el).h]; // a drawing has only the second
    // How far a transform moves each side of an element outwards, in px of the page; null when it turns it, or when nobody
    // can tell. What an animation leaves behind moves nothing.
    const movedBy = (el, s) => {
      if (s.transform === "none" && s.translate === "none" && s.scale === "none" && s.rotate === "none") return [0, 0, 0, 0];
      const m = new DOMMatrixReadOnly(s.transform === "none" ? "" : s.transform);
      if (!/^(?:none|0deg)$/.test(s.rotate) || !m.is2D || m.b || m.c || /calc/.test(s.translate)) return null;
      const [left, top = "0"] = s.translate === "none" ? ["0"] : s.translate.split(" ");
      const [wide, high = wide] = s.scale === "none" ? [1] : s.scale.split(" ").map(Number);
      const [x, y] = s.transformOrigin.split(" ").map(px);
      const ends = (size, by, times, origin, moves, scales) => {
        const at = (from) => origin + px(by) * (by.endsWith("%") ? size / 100 : 1) + times * (scales * (from - origin) + moves);
        return [-Math.min(at(0), at(size)), Math.max(at(0), at(size)) - size];
      };
      const [w, h] = sizeOf(el);
      const [l, r] = ends(w, left, wide, x, m.e, m.a), [t, b] = ends(h, top, high, y, m.f, m.d);
      return [t, r, b, l];
    };
    // Pulled over the edge by the margins of what stands before it.
    const drawnAlong = memo((parent) => {
      const kids = childrenOf(parent).map(styleOf), rest = kids.slice(0, -1);
      const most = (some, side) => Math.max(0, ...some.map((s) => -px(s[side])));
      const [start, end] = isRtl(parent) ? ["marginRight", "marginLeft"] : ["marginLeft", "marginRight"];
      return { up: Math.max(most(kids, "marginTop"), most(rest, "marginBottom")), back: Math.max(most(kids, start), most(rest, end)) };
    });
    // Whether somebody wrote it larger than what it stands in: `200%`, `calc(100% + 40px)`, as an entry over two days of a
    // calendar has it. `width: 100%` that its padding makes too wide is a mistake.
    const larger = (el, ...names) =>
      names.some((name) => {
        const written = String(el.computedStyleMap().get(name) || "");
        return /100% \+|\+ 100%/.test(written) || (written.match(/[\d.]+(?=%)/g) || []).some((n) => +n > 100);
      });
    const asWideAsTheWindow = (el) => el.offsetWidth >= screen.r - screen.l && boxOf(up(el)).w < screen.r - screen.l;
    // How many px of what is past each side somebody put there. `all`: it moves with all that is in it. `box`: only its own
    // box gets larger, and what runs out of that would be where it is without it. So a row that is pulled to the edges of
    // its card (`margin: 0 -8px`) says nothing about the button that does not fit into the row.
    const pullsOf = memo((el) => {
      const s = styleOf(el), parent = up(el);
      const moves = movedBy(el, s);
      if (!moves) return { all: [Infinity, Infinity, Infinity, Infinity], box: [0, 0, 0, 0] };
      const [t, r, b, l] = moves;
      const [down, on] = s.position === "relative" ? [px(s.top), px(s.left)] : [0, 0];
      // Moved to one side, as a slider is, it is out at the other one as well.
      const all = [t - down, r + on, b + down, l - on].map((by, i, ends) => Math.max(0, by < 0 ? ends[(i + 2) % 4] : by));
      const box = [0, 0, 0, 0];
      const { up: raised, back } = drawnAlong(parent), [start, end] = isRtl(parent) ? [1, 3] : [3, 1];
      all[0] += raised;
      all[start] += back;
      all[2] += Math.max(0, -px(s.marginBottom));
      box[end] += Math.max(0, -px(s[`margin${SIDES[end]}`]));
      const around = styleOf(parent);
      if (larger(el, "width", "min-width") || (all[start] > SLIGHT && asWideAsTheWindow(el))) {
        const more = Math.max(0, sizeOf(el)[0] - parent.clientWidth + px(around.paddingLeft) + px(around.paddingRight));
        (box[1] += more), (box[3] += more);
      }
      if (larger(el, "height", "min-height")) box[2] += Math.max(0, sizeOf(el)[1] - parent.clientHeight + px(around.paddingTop) + px(around.paddingBottom));
      // A row that was given no height is there to have what is in it on a line, or on an edge.
      const none = (name) => el.computedStyleMap().get(name)?.value === 0;
      if (none("height")) all[0] = all[2] = Infinity;
      if (none("width")) all[1] = all[3] = Infinity;
      return { all, box };
    });
    const pulled = (from, card, side, part) => {
      const i = ENDS.indexOf(side);
      let by = 0;
      for (let n = from; n !== card; n = up(n)) {
        const { all, box } = pullsOf(n);
        by += all[i] + (past(part, boxOf(n), side) <= SLIGHT ? box[i] : 0);
      }
      return by * (card.offsetWidth ? boxOf(card).w / card.offsetWidth : 1);
    };

    // What a person sees of `box` past the edge of `card`. What scrolls the card with all that is in it cuts nothing: one
    // scrolls to it. What scrolls in the card does.
    const besides = (box, chain, card) => {
      const around = cutAround(card);
      let { l, t, r, b } = box;
      let inside = true, x = true, y = true;
      for (let k = chain; k && k !== PAGE; k = k.next) {
        inside &&= k !== around;
        if (x && (k.x === "cut" || (k.x && inside))) (l = Math.max(l, k.box.l)), (r = Math.min(r, k.box.r));
        if (y && (k.y === "cut" || (k.y && inside))) (t = Math.max(t, k.box.t)), (b = Math.min(b, k.box.b));
        if (!inside && k.x === "scroll") x = false;
        if (!inside && k.y === "scroll") y = false;
      }
      return { l, t, r, b, w: r - l, h: b - t };
    };
    // Nobody scrolls to what lies before the start of what scrolls.
    const beforeAll = (box, chain) => {
      for (let k = chain; k; k = k.next) if (k.x === "scroll") return !isRtl(k.el || root) && box.r <= (k.el ? k.box.l - k.el.scrollLeft : -scrollX) + 1;
      return false;
    };
    const shown = (box, chain, card) => {
      const part = besides(box, chain, card);
      return part.w >= 1 && part.h >= 1 && reachable(part, chain) && !beforeAll(part, chain) ? part : null;
    };

    // Where spaces are kept, a line can end in blanks that nobody sees. The words of the line that `line` is a part of,
    // null when it has none. Its first and its last letter are found by halving: a range for each word of a log takes seconds.
    const keepsBlanks = (s) => /^(?:pre|pre-wrap|break-spaces)$/.test(s.whiteSpace);
    const wordsOn = ({ node, t }) => {
      const range = (from, to) => (ranged.setStart(node, from), ranged.setEnd(node, to), ranged.getBoundingClientRect());
      const first = (isPast) => {
        let from = 0, to = node.data.length;
        while (from < to) {
          const at = (from + to) >> 1;
          if (isPast(range(at, at + 1).top)) to = at;
          else from = at + 1;
        }
        return from;
      };
      const from = first((top) => top > t - 1), to = first((top) => top > t + 1);
      const words = node.data.slice(from, to), before = words.search(/\S/);
      return before < 0 ? null : sides(range(from + before, from + words.trimEnd().length));
    };
    // The line of a text that is furthest past that side of the card.
    const furthestLine = (e, card, side) => {
      const chain = cutInside(e.el), spacing = Math.max(0, px(e.s.letterSpacing));
      const sideways = side === "right" || side === "left";
      const least = (line) => (sideways ? SLIGHT : line.h / 3); // a line is higher than its letters
      const box = boxOf(card);
      const by = (line) => past(line, box, side) - (side === "right" ? spacing : 0);
      let most = null, read = 0;
      for (const line of e.lines.filter((one) => by(one) > least(one)).sort((a, b) => by(b) - by(a))) {
        if (most && by(line) <= most.by) break;
        if (keepsBlanks(e.s) && ++read > LINES) break;
        const words = keepsBlanks(e.s) ? wordsOn(line) : line;
        const part = words && shown({ ...words, r: words.r - spacing }, chain, card);
        const its = part ? past(part, box, side) : 0;
        if (part && its > least(line) && (!most || its > most.by)) most = { by: its, part, least: least(line) };
      }
      return most;
    };
    // All that is drawn of a control.
    const itsBox = (e, card, side) => {
      const box = boxOf(card);
      if (past(boxOf(e.el), box, side) <= SLIGHT) return null;
      const part = shown(boxOf(e.el), cutAround(e.el), card);
      return part && { by: past(part, box, side), part, least: SLIGHT };
    };
    // A field with no edge and no fill is drawn by the box around it.
    const isDrawn = (e) =>
      PICTURES.has(e.tag) || (e.tag === "input" && /^(?:checkbox|radio|range|color|file)$/.test(e.el.type)) ||
      fills(e.s) || borderOf(e.el).some((side) => side.width) || shadowsOf(e.s.boxShadow).length > 0;

    const found = [];
    for (const e of seen) {
      if (e.moving || e.hidden || cutShort.has(e.el) || !inCard(e.el)) continue;
      const nearest = closest(e.el, CONTROL);
      if (nearest && lost.has(entryOf.get(nearest))) continue;
      for (let n = e.el, out = false; n && !out && !keepsIn(styleOf(n)); n = up(n)) {
        if (holdsThings(n)) {
          const control = nearest && nearest !== n && within(n, nearest) ? nearest : null; // of the card's own
          // A round button in a low bar, a logo that hangs from a header: higher than what it stands in is no mistake
          // while its words are in it.
          const higher = control && Math.max(boxOf(control).h, boxOf(e.el).h) > boxOf(n).h;
          for (const side of ENDS) {
            if (!edgesOf(n)[side]) continue;
            const ways = [];
            if (control || readable(e.text)) ways.push(furthestLine(e, n, side));
            if (control && isDrawn(e) && !(higher && /upper|lower/.test(side))) ways.push(itsBox(e, n, side));
            for (const way of ways) {
              if (!way || way.by <= way.least + pulled(e.el, n, side, way.part)) continue;
              const wide = way.part.r > screen.r + 1 || (isRtl(root) && way.part.l < -1);
              found.push({ card: n, side, by: way.by, el: control || e.el, wide });
              out = true; // and so perhaps out of the card around this one: once is enough
            }
          }
        }
        if (laidOver(styleOf(n)) || n.matches(POPUP)) break;
      }
    }
    // Where the page scrolls sideways because of one of them, that says it of each card with something past the screen.
    const scrolls = !!widest && found.some((one) => one.wide && widest !== one.card && within(one.card, widest) && (within(widest, one.el) || within(one.el, widest)));
    const furthest = new Map(); // of each card one for each side
    for (const one of found) {
      if (!furthest.has(one.card)) furthest.set(one.card, {});
      const most = furthest.get(one.card);
      if (!most[one.side] || one.by > most[one.side].by) most[one.side] = one;
    }
    for (const [card, most] of furthest) {
      const named = new Set(); // what is out at two sides is one thing
      for (const { el, by, side, wide } of Object.values(most).sort((a, b) => b.by - a.by)) {
        if (!named.has(el)) problem("sticks-out", el, `${Math.round(by)} px past the ${side} edge`, "", [], { card: describe(card), scrolls: scrolls && wide });
        named.add(el);
      }
    }
  }

  // -- touching-text ----------------------------------------------------------------------------------------------

  // A button a person sees the edge of, and beside it in the same line the letters of a text that is not its own. What is
  // joined on purpose is no fault: a chip with its button, a unit in a box of its own, a button in a sentence.
  {
    const ROOM = 3; // px: less than the blank between two words of the smallest text there is
    const FAINT = 8; // of 255: a shade nobody sees
    const NO_BLANKS = /[\p{scx=Han}\p{scx=Hira}\p{scx=Kana}\p{scx=Thai}\p{scx=Khmr}\p{scx=Laoo}\p{scx=Mymr}]$/u; // scripts that write none between words
    const BUTTON_ROW = 24; // px that a chip is higher than the button in it, at most
    const differs = (colour, below) => colour[3] > UNSEEN && (!below || over(colour, below).some((part, i) => i < 3 && Math.abs(part - below[i]) >= FAINT));
    const endsAt = (el, side) => {
      const s = styleOf(el), own = fillOf(s), behind = ground(el);
      const below = behind && over(behind, WHITE), edge = borderOf(el)[side];
      return !own || differs(own, below) || (edge.width > 0 && differs(edge.colour, below));
    };
    // Without an edge that nobody sees and that is not filled either.
    const paintedBox = (el) => {
      const s = styleOf(el), { l, t, r, b } = boxOf(el);
      if (listed(s.backgroundClip).includes("border-box")) return boxOf(el);
      const [top, right, bottom, left] = SIDES.map((side, i) => (borderOf(el)[i].width ? 0 : px(s[`border${side}Width`])));
      return { l: l + left, t: t + top, r: r - right, b: b - bottom, w: r - l - left - right, h: b - t - top - bottom };
    };
    const placed = (s) => laidOver(s) || s.transform !== "none" || s.translate !== "none";
    // The name of a picture in a font of pictures is no word.
    const pictured = (e) => /icon|symbol|awesome/i.test(`${e.s.fontFamily} ${e.el.getAttribute("class")}`);
    const texts = seen.filter((e) => e.lines.length && readable(e.text) && !e.hidden && !closest(e.el, CONTROL) && !typedInto(e.el) && !pictured(e));
    const lines = texts.flatMap((e) => e.lines.map((line) => ({ e, line })));

    // Whether one of the boxes between the two, or a chip around both, says that they belong together.
    const joined = (button, text, side) => {
      let around = up(button);
      while (around && !within(around, text)) around = up(around);
      if (!around) return true;
      for (let n = button; n !== around; n = up(n)) if (placed(styleOf(n))) return true;
      for (let n = text; n !== around; n = up(n)) if (placed(styleOf(n)) || (styleOf(n).display !== "contents" && (fills(styleOf(n)) || hasShadow(n) || borderOf(n)[(side + 2) % 4].width))) return true;
      if (boxOf(around).h > boxOf(button).h + BUTTON_ROW) return false;
      return hasShadow(around) || borderOf(around).filter((one) => one.width).length === 4 || (cornerOf(around) >= 4 && fills(styleOf(around)));
    };
    const buttons = controls.filter((e) => {
      const { w, h } = boxOf(e.el);
      return /^(?:button|link)$/.test(roleOf(e.el)) && w >= 24 && h >= 20 && h <= 80 && !/^(?:inline|contents)$/.test(e.s.display) && /\p{L}{2}/u.test(wordsIn(e.el));
    });
    for (const { el, s } of buttons.slice(0, MOST_PER_RULE * 2)) {
      const box = paintedBox(el), flows = /^inline/.test(s.display) && lineBox(up(el));
      let least = ROOM;
      for (const { e, line } of lines) {
        if (Math.min(line.b, box.b) - Math.max(line.t, box.t) < line.h / 2) continue;
        const after = line.l - box.r, before = box.l - line.r;
        const gap = Math.max(after, before), side = after > before ? 1 : 3;
        if (gap <= -1 || gap >= least || !endsAt(el, side)) continue;
        const said = line.node.data.trim();
        // In a sentence there is a blank before it or a sign, "(" or "/", or neither: "your <button>file</button>s", and
        // Chinese and Japanese have none. There it stands among the very words of the sentence.
        if (flows && flows === lineBox(e.el) && (gap > 1 || (within(e.el, el) && (side === 1 || NO_BLANKS.test(said))))) continue;
        if (side === 1 ? !/^[\p{L}\p{N}]/u.test(said) : flows && /[^\p{L}\p{N}]$/u.test(said)) continue;
        const shown = drawn(line, cutAround(e.el));
        if (Math.abs(shown.l - line.l) > 1 || Math.abs(shown.r - line.r) > 1 || joined(el, e.el, side)) continue;
        least = gap;
      }
      if (least < ROOM) problem("touching-text", el, `${Math.max(0, Math.round(least))} px from the text beside it`);
    }
  }

  // -- decoration -------------------------------------------------------------------------------------------------
  {
    const kinds = {};
    const add = (kind, el, more) => {
      kinds[kind] = (kinds[kind] || 0) + 1;
      if (kinds[kind] > MOST_PER_KIND) return;
      const { w, h } = boxOf(el);
      facts.decor.push({ kind, element: describe(el), area: Math.round(w * h), ...more });
    };
    // The colours of the first gradient that has more than one, or of the first: `linear-gradient(to right, red 10%, blue)`.
    // Of many, a few from end to end.
    const stopsOf = memo((css) => {
      const all = listed(css).map((layer) => partsOf(layer).filter(Boolean)).filter((stops) => stops.length >= 2);
      const stops = all.find((some) => new Set(some.map(String)).size > 1) || all[0] || [];
      if (stops.length <= MOST_STOPS) return stops;
      return Array.from({ length: MOST_STOPS }, (_, i) => stops[Math.round((i * (stops.length - 1)) / (MOST_STOPS - 1))]);
    });

    const EMOJI = "(?:\\p{Emoji_Presentation}|\\p{Extended_Pictographic}\\uFE0F)(?:\\p{Emoji_Modifier}|\\uFE0F|\\u200D(?:\\p{Emoji_Presentation}|\\p{Extended_Pictographic}\\uFE0F?))*";
    const FLAG = /\p{RI}/u; // the flag of a language is what it says
    const onlyEmoji = new RegExp(`^${EMOJI}(?:\\s*${EMOJI})?$`, "u");
    const startsWithEmoji = new RegExp(`^${EMOJI}\\s*[^\\s]`, "u");
    const emojiOnly = (text) => onlyEmoji.test(text) && !FLAG.test(text);
    const icons = [];

    const cardDepth = memo((el) => {
      let outer = up(el);
      while (outer && !isCard(outer)) outer = up(outer);
      return 1 + (outer ? cardDepth(outer) : 0);
    });

    // An icon in a box of its own, about square, beside or above a heading. Under 32 px it is the icon itself, over
    // 128 px a picture; a heading more than 64 px away belongs to something else.
    const isTile = (e) => {
      const { el, s } = e;
      const { w, h } = boxOf(el);
      if (Math.max(w, h) < 32 || Math.max(w, h) > 128 || w / h < 0.7 || w / h > 1.4 || PICTURES.has(e.tag) || closest(el, CONTROL)) return false;
      if (!cornerOf(el) || !(fills(s) || borderOf(el).some((side) => side.width))) return false;
      const words = wordsIn(el);
      if (words ? !emojiOnly(words) : !el.querySelector("svg, img, i, [class*=icon]")) return false;
      for (let n = el, i = 0; n && i < 3; n = up(n), i++) {
        const beside = plain(n.nextElementSibling);
        if (!beside) continue;
        const heading = beside.matches(HEADING) ? beside : beside.querySelector(HEADING);
        if (!heading || !entryOf.has(heading)) return false;
        const own = boxOf(el), its = boxOf(heading);
        const above = its.t >= own.b - 4 && its.t - own.b <= 64 && Math.min(own.r, its.r) > Math.max(own.l, its.l);
        const next = its.l >= own.r - 4 && its.l - own.r <= 64 && Math.min(own.b, its.b) > Math.max(own.t, its.t);
        return above || next;
      }
      return false;
    };
    const tiles = [];
    // The mark of where one is in a menu or a list, on the link itself or on the item around it.
    const isCurrent = (el) => [el, ...childrenOf(el)].some((n) => n.matches("[aria-current]:not([aria-current=false]), [aria-selected=true]"));

    for (const e of seen) {
      const { el, s } = e;
      if (e.tag === "svg" || s.display === "contents") continue;
      const own = stopsOf(s.backgroundImage);
      if (own.length) add("gradient", el, { stops: own, clips_text: s.backgroundClip === "text" || s.webkitBackgroundClip === "text" });
      else {
        const layer = layersBehind(el).find((l) => stopsOf(l.backgroundImage).length);
        if (layer) add("gradient", el, { stops: stopsOf(layer.backgroundImage), area: Math.round(px(layer.width) * px(layer.height)) });
      }
      if (!inUse.has(el)) {
        for (const css of [s.boxShadow, e.lines.length ? s.textShadow : "none"]) {
          const [largest] = shadowsOf(css).filter((l) => !l.inset).sort((a, b) => b.blur + b.spread - a.blur - a.spread);
          if (largest) add("shadow", el, { colour: largest.colour, blur: largest.blur, spread: largest.spread, offset: Math.max(Math.abs(largest.x), Math.abs(largest.y)) });
        }
        const edges = [...borderOf(el)].sort((a, b) => b.width - a.width);
        // One edge that stands out from the others, on a box that is round: a square one is a line between two things.
        if (edges[0].width >= 2 && edges[1].width <= 1 && edges[1].width <= edges[0].width / 2 && cornerOf(el) >= 4 && !isCurrent(el)) add("stripe", el, { colour: edges[0].colour, size: edges[0].width });
      }
      const glass = /blur\(([\d.]+)px\)/.exec(s.backdropFilter || "");
      if (glass && +glass[1] > 0) add("glass", el, { blur: +glass[1], alpha: paint(s.backgroundColor)[3] });
      // One without words in it is a part of a drawing.
      if (isCard(el) && cardDepth(el) > 1 && readable(wordsIn(el))) add("nested-card", el, { group: cardDepth(el) });
      if (isTile(e)) tiles.push(e);

      if (e.text && !FLAG.test(e.text) && !closest(el, "td, th")) { // a mark in a table is what the table says
        // Alone beside words, as an icon would stand, or in front of the words of a control, a heading or an item.
        // One in a sentence, or at its end, is a word like any other.
        const alone = emojiOnly(e.text) && [up(el), up(el) && up(up(el))].some((n) => n && n !== body && n !== root && readable(wordsIn(n)));
        if (alone || (startsWithEmoji.test(e.text) && !emojiOnly(e.text) && closest(el, `button, a, li, ${HEADING}, [role=button], [role=link], [role=tab], [role=menuitem]`))) icons.push(e);
      }
    }
    const together = (el) => closest(el, "nav, ul, ol, menu, section, table, form, [role=list], [role=navigation], main") || root;
    const homes = icons.map((e) => together(e.el));
    icons.forEach((e, i) => add("emoji-icon", e.el, { group: homes.filter((home) => home === homes[i]).length }));
    for (const e of tiles) {
      // How many of them stand in a row or a grid: the children of one ancestor that each hold one of about this size.
      // Five steps up is out of the tile, its card and what wraps each; further up is another part of the page.
      const size = Math.max(boxOf(e.el).w, boxOf(e.el).h);
      const alike = tiles.filter((other) => Math.abs(Math.max(boxOf(other.el).w, boxOf(other.el).h) - size) <= 4);
      let group = 1;
      for (let n = up(e.el), i = 0; n && i < 5; n = up(n), i++) group = Math.max(group, childrenOf(n).filter((child) => alike.some((other) => within(child, other.el))).length);
      add("icon-tile", e.el, { size: short(size) * 1, group });
    }

    // A button, or a link drawn as one, with a colour of its own: not the browser's, and not the one it stands on.
    const inkOfNobody = hex(paint("buttonface"));
    const filled = [];
    for (const e of seen) {
      const { el, s, tag } = e;
      if (e.off || !/^(?:button|link)$/.test(roleOf(el)) || !el.matches(CONTROL)) continue;
      const { w, h } = boxOf(el);
      if (w < 24 || h < 20 || h > 80) continue; // the dots of a carousel, and a card that is a link
      if (roleOf(el) === "link" && (s.display === "inline" || px(s.paddingLeft) < 8 || closest(el, "p, li p") || el.querySelector(HEADING))) continue;
      const fill = fillOf(s);
      if (!fill || fill[3] < 0.9 || (tag !== "a" && hex(fill) === inkOfNobody)) continue;
      const below = ground(el);
      if (below && hex(below) === hex(fill)) continue;
      filled.push({ el, fill });
    }
    const shared = {};
    for (const { fill } of filled) shared[hex(fill)] = (shared[hex(fill)] || 0) + 1;
    for (const { el, fill } of filled) add("filled-control", el, { colour: fill, group: shared[hex(fill)] });

    // Three or more things alike, side by side: a small drawing, a heading and a sentence. Not what an app lists: things
    // with a picture, a number, a field or a button, and rows below each other.
    const RUN = "nav, footer, table, form, menu, [role=navigation], [role=menu], [role=table], [role=grid], [role=tablist]";
    const isFeature = memo((el) => {
      const { w, h } = boxOf(el);
      if (w < 120 || h < 80 || !entryOf.has(el)) return false;
      const own = seenIn(el);
      const headings = own.filter((e) => e.el.matches(HEADING));
      if (headings.length !== 1 || own.some((e) => e.el.matches(CONTROL) && e.tag !== "a") || own.filter((e) => e.el.matches(CONTROL)).length > 1) return false;
      const [heading] = headings;
      const large = (e) => (PICTURES.has(e.tag) || /url\(/.test(e.s.backgroundImage)) && Math.min(boxOf(e.el).w, boxOf(e.el).h) > 96;
      if (own.some(large)) return false;
      const small = (e) => Math.max(boxOf(e.el).w, boxOf(e.el).h) <= 96;
      const drawing = (e) =>
        (e.tag === "svg" && small(e)) || (e.text && emojiOnly(e.text)) || (e.tag === "i" && !e.text && small(e)) ||
        (e.tag === "img" && small(e) && /\.svg(?:[?#]|$)|^data:image\/svg/i.test(e.el.currentSrc || e.el.src));
      const icon = own.find(drawing);
      if (!icon || (own.indexOf(icon) > own.indexOf(heading) && !within(heading.el, icon.el))) return false;
      const texts = own.filter((e) => e.text && !within(heading.el, e.el) && !emojiOnly(e.text));
      if (texts.some((e) => !/\p{L}{2}/u.test(e.text) && /\d/.test(e.text))) return false; // the number is what it is about
      const words = texts.map((e) => e.text).join(" ");
      return words.length >= 20 && words.length <= 260 && (words.match(/\p{L}{2,}/gu) || []).length >= 4;
    });
    const features = new Map(); // the element, and how many stand together
    const looked = new Set();
    for (const { el } of seen.filter((e) => e.el.matches(HEADING))) {
      for (let n = el, i = 0; n && i < 5; n = up(n), i++) {
        const row = up(n);
        if (!row || looked.has(row)) continue;
        looked.add(row);
        const alike = childrenOf(row).filter((child) => child.localName === n.localName && entryOf.has(child));
        if (alike.length < 3 || alike.length > 12 || closest(row, RUN)) continue; // more of them are a list
        const cards = alike.filter(isFeature);
        const beside = (a) => cards.some((b) => b !== a && Math.abs(boxOf(a).t - boxOf(b).t) <= 4 && Math.abs(boxOf(a).w - boxOf(b).w) <= boxOf(a).w * 0.1);
        if (cards.length >= 3 && cards.some(beside)) for (const card of cards) if (!features.has(card)) features.set(card, cards.length);
      }
    }
    for (const [el, group] of features) add("feature-card", el, { group });

    // A small pill of text right over the first heading of the page. One of several is a tag, and a way back is a control.
    const title = seen.find((e) => e.tag === "h1" && readable(wordsIn(e.el)));
    if (title) {
      const its = boxOf(title.el);
      const pills = seen.slice(0, seen.indexOf(title)).filter((e) => {
        const { w, h, b } = boxOf(e.el);
        if (h < 16 || h > 48 || w < 40 || w > 440 || w > width * 0.95 || b > its.t + 4 || its.t - b > 64 || cornerOf(e.el) < h / 2 - 1) return false;
        if (!fills(e.s) && !borderOf(e.el).some((side) => side.width)) return false;
        return !PICTURES.has(e.tag) && readable(wordsIn(e.el));
      });
      const outer = pills.filter((e) => !pills.some((other) => other !== e && within(other.el, e.el)));
      if (outer.length === 1) {
        const [{ el, s }] = outer;
        const words = wordsIn(el);
        const says = (words.match(/[\p{L}\p{N}]+/gu) || []).length >= 2 || (startsWithEmoji.test(words) && !FLAG.test(words)) || !!el.querySelector("svg");
        const leads = !el.matches(CONTROL) || (el.localName === "a" && !/^(?:[\u2190\u2039\u00ab<]|back\b)/i.test(words));
        const inList = closest(el, "nav, ul, ol, table, [role=navigation], [role=tablist]");
        // Over the title of an article stands what kind it is ("Food and drink"). So does a link to more of that kind,
        // whichever of the two is drawn as the pill: there only the words can say that it is no such thing. A link that is
        // only a part of its words leads on from a slogan.
        const ARTICLE = "article, [role=article]", isKind = closest(el, ARTICLE) || closest(title.el, ARTICLE);
        const isLink = !!(up(el) && closest(up(el), "a[href]")) || [...el.querySelectorAll("a[href]")].some((link) => wordsIn(link) === words);
        const lines = [title, ...seenIn(title.el)].filter((e) => e.lines.length);
        const fill = fillOf(s);
        // Whether it stands in the middle over the words of the heading. Where both begin at the same edge it does not, also
        // when they happen to be equally wide.
        const pill = boxOf(el), text = union(lines.flatMap((e) => e.lines)), NEAR = 8;
        const centred = Math.abs(pill.l + pill.r - text.l - text.r) / 2 <= NEAR && Math.abs(pill.l - text.l) > NEAR && Math.abs(pill.r - text.r) > NEAR;
        if (says && leads && !inList && !isKind && words.length <= 80) {
          add("eyebrow", el, { colour: fill && fill[3] > UNSEEN ? fill : null, size: Math.max(0, ...lines.map((e) => px(e.s.fontSize))), aside: !centred || isLink });
        }
      }
    }
  }

  // -- the open item of a menu ------------------------------------------------------------------------------------

  // `aria-current` tells a screen reader which page is open. Whoever looks at the page has to see it: that item is not to
  // look the same as another one beside it. How each item looks is told, as a number; `compare.py` asks whether it stood out
  // before because it was open.
  {
    const OPEN = "[aria-current=page], [aria-current=true], [aria-current=step], [aria-current=location], [role=tab][aria-selected=true]";
    const ENTRY = `a[href], button, [role=tab], [role=menuitem], [role=link], ${OPEN}`;
    const MOST_MENUS = 60, MOST_ITEMS = 40, MOST_TOLD = 300, STEPS = 4; // from a link to its menu: an item, a wrapper or two
    const entries = seen.filter((e) => e.el.matches(ENTRY));
    const heldBy = new Map(); // an ancestor -> the entries in it
    for (const { el } of entries) {
      for (let n = up(el), i = 0; n && n !== root && i < STEPS; n = up(n), i++) heldBy.has(n) ? heldBy.get(n).push(el) : heldBy.set(n, [el]);
    }
    // The child of `n` that an entry is in. Of one with very many children nobody asks.
    const itemsOf = memo((n) => {
      const held = heldBy.get(n), items = new Map();
      if (held.length > MOST_ITEMS * 4) return [];
      for (const el of held) {
        let item = el;
        while (up(item) !== n) item = up(item);
        items.has(item) ? items.get(item).push(el) : items.set(item, [el]);
      }
      return [...items].map(([item, those]) => ({ item, held: those }));
    });
    const menuOf = new Map(); // an entry -> its menu: the nearest ancestor with another item
    for (const { el } of entries) {
      for (let n = up(el), i = 0; n && n !== root && i < STEPS; n = up(n), i++) {
        const held = heldBy.get(n);
        if (held.length === 1 || (held.length <= MOST_ITEMS * 4 && itemsOf(n).length < 2)) continue;
        menuOf.set(el, n);
        break;
      }
    }
    const opensHere = ({ held }) => held.find((el) => el.matches(OPEN));
    // The last part of the way to a page is that page, however it looks.
    const isWay = (menu) => [menu, up(menu), up(menu) && up(up(menu))].some((n) => n && /crumb/i.test(`${n.id} ${n.getAttribute("class")} ${n.getAttribute("aria-label")}`));

    const visible = (colour) => paint(colour)[3] > UNSEEN;
    const lined = (s) => SIDES.map((side) => (/none|hidden/.test(s[`border${side}Style`]) || !px(s[`border${side}Width`]) || !visible(s[`border${side}Color`]) ? "" : `${s[`border${side}Width`]} ${s[`border${side}Color`]}`)).join();
    const filled = (s) => (visible(s.backgroundColor) ? s.backgroundColor : "") + (s.backgroundImage === "none" ? "" : s.backgroundImage + s.backgroundSize);
    // Turned or scaled, not moved: by how much is a matter of how long its words are.
    const turned = (s) => {
      if (s.transform === "none") return s.scale;
      const m = new DOMMatrixReadOnly(s.transform);
      return [m.a, m.b, m.c, m.d].map(short).join() + s.scale;
    };
    // What is drawn of a box: "" when nothing is. Not how large it is, which the words decide.
    const drawnOf = (s) => {
      const parts = [filled(s), lined(s).replace(/^,+$/, ""), s.boxShadow === "none" ? "" : s.boxShadow];
      if (s.outlineStyle !== "none" && px(s.outlineWidth) && visible(s.outlineColor)) parts.push(`${s.outlineWidth} ${s.outlineColor}`);
      return parts.some(Boolean) ? [...parts, s.borderRadius].join("|") : "";
    };
    const inkOf = (s) => [s.color, s.fontWeight, s.fontStyle, s.fontSize, s.fontFamily, s.fontVariationSettings, s.textTransform, s.letterSpacing, s.textShadow].join("|");
    const layerOf = (el) =>
      layersBehind(el)
        .map((s) => {
          const words = s.content.replace(/^["']|["']$/g, "").trim();
          const box = px(s.width) > 0 && px(s.height) > 0 ? drawnOf(s) : "";
          return words || box ? [words, words && inkOf(s), box, box && s.height, turned(s), s.opacity].join("|") : "";
        })
        .join();
    // The signs around its words: a dot, an arrow. A drawing is another one for each item.
    const signs = (text) => ((/^[^\p{L}\p{N}\p{Extended_Pictographic}]+/u.exec(text) || [""])[0] + "|" + (/[^\p{L}\p{N}\p{Extended_Pictographic}]+$/u.exec(text) || [""])[0]).replace(/\s+/g, "");
    const partsOfItem = memo((item) =>
      [entryOf.get(item), ...(placeIn.has(item) ? seenIn(item) : [])]
        .filter(Boolean)
        .map((e) => {
          const { el, s } = e;
          let underline = "";
          if (e.lines.length) for (let n = el; n; n = n === item ? null : up(n)) if (styleOf(n).textDecorationLine !== "none") underline += styleOf(n).textDecorationLine + styleOf(n).textDecorationColor;
          const words = e.lines.length ? [inkOf(s), underline, signs(e.text)].join("|") : "";
          const picture = PICTURES.has(e.tag) ? [e.tag, s.color, s.fill, s.stroke, s.strokeWidth].join("|") : "";
          const all = [words, picture, drawnOf(s), layerOf(el)];
          return all.some((part) => part.replace(/,/g, "")) ? [...all, short(e.opacity), s.transform, s.translate, s.scale, s.filter].join("/") : "";
        })
        .filter(Boolean),
    );
    // What its pictures show, which is another thing for each item: only the same item is compared by it.
    const drawingOf = (item) => (placeIn.has(item) ? [entryOf.get(item), ...seenIn(item)] : []).filter((e) => PICTURES.has(e.tag)).map((e) => (e.tag === "img" ? e.el.currentSrc : e.el.innerHTML).slice(0, 4000)).join();
    // How many there are in it beside its words: a dot, a number, a picture. Not one around all of the words.
    const elementsIn = (item) => (placeIn.has(item) ? seenIn(item).filter((e) => e.el.textContent.trim() !== item.textContent.trim()).length : 0);
    // A number made from it. The look of an item is long, and holds what the page wrote.
    const short32 = (text) => {
      let n = 2166136261;
      for (let i = 0; i < text.length; i++) n = Math.imul(n ^ text.charCodeAt(i), 16777619);
      return (n >>> 0).toString(36);
    };
    const lookOf = memo((item) => partsOfItem(item).join("\n"));
    // One mark for the whole menu, laid under or behind the open item by a script: it stands in no item.
    const slidesTo = (menu, items) => {
      const around = up(menu) && up(menu) !== root ? up(menu) : menu;
      const marks = (placeIn.has(around) ? seenIn(around) : []).filter((e) => !e.lines.length && drawnOf(e.s) && !items.some(({ item }) => within(item, e.el) || within(e.el, item))).map((e) => boxOf(e.el));
      const near = ({ item }) => {
        const own = boxOf(item);
        return marks.some((b) => {
          const x = (b.l + b.r) / 2, y = (b.t + b.b) / 2;
          return b.w <= own.w * 1.6 && b.h <= own.h * 1.6 && x >= own.l && x <= own.r && y >= own.t - 12 && y <= own.b + 12;
        });
      };
      const under = items.filter(near);
      return under.length < items.length ? under : []; // what every item has marks none
    };
    // Something drawn by the menu itself on a part of it can be the mark, and nobody can say of which item.
    const drawsOnItself = (menu) =>
      [menu, up(menu)].some((n) => {
        if (!n || n === root || n === body) return false;
        const s = styleOf(n), { w, h } = boxOf(n);
        const layers = layersBehind(n).some((l) => laidOver(l) && drawnOf(l) && px(l.width) < w * 0.9 && px(l.height) <= h);
        return layers || (s.backgroundImage !== "none" && !listed(s.backgroundSize).every((size) => WHOLE.test(size)));
      });

    const all = [...new Set(menuOf.values())].map((menu) => [menu, itemsOf(menu)]).filter(([menu, items]) => items.length > 1 && items.length <= MOST_ITEMS && !isWay(menu));
    const ordered = [...all.filter(([, items]) => items.some(opensHere)), ...all.filter(([, items]) => !items.some(opensHere))].slice(0, MOST_MENUS);
    for (const [menu, items] of ordered) {
      const under = slidesTo(menu, items), itself = drawsOnItself(menu);
      const told = [];
      for (const one of items) {
        const open = opensHere(one), entry = open || one.held[0];
        if (menuOf.get(entry) !== menu) continue; // a whole menu, beside something else
        const others = items.filter((other) => other !== one && !opensHere(other));
        if (!others.length) continue;
        const shown = itself || under.includes(one) || others.every((other) => lookOf(other.item) !== lookOf(one.item));
        // Two others that look the same and are built as it is say how an item looks that is not open.
        const built = others.filter((other) => elementsIn(other.item) === elementsIn(one.item)).map((other) => lookOf(other.item));
        const look = lookOf(one.item) + (under.includes(one) ? "\nunder a mark" : "");
        told.push({ entry, said: !!open, shown, alike: new Set(built).size < built.length, look: short32(look), drawing: short32(drawingOf(one.item)) });
      }
      if (told.some((one) => one.said || one.shown)) for (const { entry, ...one } of told.slice(0, MOST_TOLD - facts.open_items.length)) facts.open_items.push({ element: describe(entry), ...one });
    }
  }

  // -- what the pointer and the keyboard change -------------------------------------------------------------------
  //
  // Which elements are worth asking about, from the page's own rules: a control or a card that some rule with `:hover`
  // is about, and a control that some rule takes the browser's focus ring from. `states.py` puts them in that state.
  if (options.states) {
    const MOST_RULES = 30000, MOST_TRIED = 24, MOST_CARDS = 8;
    const STATE = /(?<!\\):(?:hover|active|focus-visible|focus-within|focus)(?![\w-])/g;
    const PAINTS = /color|background|opacity|fill|filter|blend|display|visibility|content|width|height|inset|transform|scale|clip|--/;
    const MOVES = /transform|translate|scale|rotate|zoom|margin|inset|(?:^|[^-\w])(?:top|right|bottom|left)\s*:/;
    // The same selector for an element that is not in the state yet: `:is(*)` holds for each.
    const strip = (selector) => selector.replace(/:not\(\s*:(?:hover|active|focus-visible|focus-within|focus)\s*\)/g, ":is(*)").replace(STATE, ":is(*)");
    // The parts of a selector from its start to the end of each compound: `a:hover > b` -> ["a:hover", "a:hover > b"].
    const heads = (selector) => {
      const found = [];
      let depth = 0;
      for (let i = 0; i <= selector.length; i++) {
        const c = selector[i];
        if (c === "\\") i++;
        else if (c === "(" || c === "[") depth++;
        else if (c === ")" || c === "]") depth--;
        else if ((c === undefined || (!depth && /[\s>+~]/.test(c))) && i && !/[\s>+~]/.test(selector[i - 1])) found.push(selector.slice(0, i));
      }
      return found;
    };
    // What has to be under the pointer for a selector to hold: `.group` of `:where(.group):hover *`, `li a` of `li a:hover + b`.
    const pointedIn = (selector) => {
      const whole = selector.replace(/:not\(\s*:hover\s*\)/g, ":hover");
      return [...whole.matchAll(/(?<!\\):hover(?![\w-])/g)].map(({ index }) => {
        let from = index, to = index + 6;
        for (let depth = 0; from > 0; from--) {
          const c = whole[from - 2] === "\\" ? "" : whole[from - 1];
          if (c === ")") depth++;
          else if (!depth && (c === "(" || c === ",")) break;
          else if (c === "(") depth--;
        }
        for (let depth = 0; to < whole.length; to++) {
          const c = whole[to];
          if (c === "\\") to++;
          else if (c === "(") depth++;
          else if (!depth && /[\s>+~,)]/.test(c)) break;
          else if (c === ")") depth--;
        }
        return strip(whole.slice(from, to).trim());
      });
    };
    // The element whose `:hover` a rule needs, for the rules that change a colour and for those that move something.
    const hovers = new Set(), moves = new Set(), ringless = new Set();
    let read = 0, unread = false;
    // The states that are not looked at to the end, because there is more to try than there is time for.
    const cut = new Set();
    const first = (some, most, state) => {
      if (some.length > most) cut.add(state);
      return some.slice(0, most);
    };
    const atRoot = (selector) => {
      try {
        return !/^(?:html|body|:root)$/.test(selector) && (root.matches(strip(selector)) || body.matches(strip(selector)));
      } catch {
        return false;
      }
    };
    const invisible = (s) =>
      /^(?:none|unset|initial)$/.test(s.outlineStyle) || /^0/.test(s.outlineWidth) || (!!s.outlineColor && paint(s.outlineColor)[3] === 0) || /var\(/.test(s.getPropertyValue("outline"));
    const note = (selectors, rule) => {
      const named = listed(selectors);
      if (named.some((one) => one.includes(":hover"))) {
        const does = rule.cssText.slice(rule.cssText.indexOf("{"));
        for (const [some, kind] of [[hovers, PAINTS], [moves, MOVES]]) {
          if (!kind.test(does)) continue;
          for (const one of named) for (const pointed of pointedIn(one)) some.add(pointed);
        }
      }
      if (rule.style && invisible(rule.style)) {
        for (const one of named) {
          // A page that takes the ring away while a mouse is used writes so on <html> or <body>, and a script of it
          // knows when the keyboard is: nobody can tell from here what it does then.
          if (/(?<!\\):focus/.test(one) && heads(one).slice(0, -1).some(atRoot)) continue;
          ringless.add(strip(one));
        }
      }
    };
    const walk = (rules, outer) => {
      for (const rule of rules) {
        if (++read > MOST_RULES) return;
        if (rule.media && rule.media.mediaText && !matchMedia(rule.media.mediaText).matches) continue;
        if (rule.styleSheet) walk(rule.styleSheet.cssRules, outer);
        let own = outer;
        if (rule.selectorText !== undefined) {
          own = !outer ? rule.selectorText : /&/.test(rule.selectorText) ? rule.selectorText.replace(/&/g, `:is(${outer})`) : listed(rule.selectorText).map((one) => `:is(${outer}) ${one}`).join(", ");
          note(own, rule);
        } else if (outer && rule.style) note(outer, rule);
        if (rule.cssRules && rule.cssRules.length) walk(rule.cssRules, own);
      }
    };
    const trees = new Set([document, ...seen.map((e) => e.el.getRootNode())]);
    for (const tree of trees) for (const sheet of [...tree.styleSheets, ...tree.adoptedStyleSheets]) {
      try {
        if (!sheet.disabled && (!sheet.media.mediaText || matchMedia(sheet.media.mediaText).matches)) walk(sheet.cssRules, "");
      } catch {
        unread = true; // of another site: what it says is not to be read, so what it may be about is tried
      }
    }
    if (read > MOST_RULES) cut.add("hover").add("focus");
    // `:is()` passes over what it cannot read, so that one odd selector does not hide the others.
    const anyOf = (some) => (some.size ? `:is(${[...some].join(", ")})` : ":not(*)");
    const colouring = anyOf(hovers), moving = anyOf(moves), bare = anyOf(ringless);
    // `el` and what is around it that has a rule for a pointer: it is on all of them at once.
    const underPointer = (el, selector) => {
      const chain = [];
      for (let n = el, i = 0; n && n !== root; n = up(n), i++) if (n.matches(selector) || (unread && i < 3)) chain.push(n);
      return chain;
    };

    const modals = seen.filter((e) => e.el.matches(MODAL));
    const open = controls.filter((e) => !lost.has(e) && !e.moving && !inUse.has(e.el) && reachable(boxOf(e.el), cutAround(e.el)) && (!modals.length || modals.some((m) => within(m.el, e.el))));
    // Two that look alike do alike: the same tag, classes and role, in the same colours, and in the same part of the page,
    // because a link of the footer often has rules of its own.
    const PART = "header, nav, main, aside, footer, dialog, table, [role=navigation], [role=dialog]";
    const kindOf = ({ el, tag, s }) => [tag, [...el.classList].sort().join("."), roleOf(el), el.type || "", s.color, s.backgroundColor, s.borderTopColor, s.fontSize, closest(el, PART)?.localName].join();
    const oneOfEach = (some) => {
      const kinds = new Map();
      for (const e of some) if (!kinds.has(kindOf(e))) kinds.set(kindOf(e), e);
      return [...kinds.values()];
    };

    const textsOf = new Map();
    for (const el of legible) {
      const control = closest(el, CONTROL);
      if (control) textsOf.set(control, [...(textsOf.get(control) || []), el]);
    }
    const pointable = (hovers.size || unread ? oneOfEach(open.filter((e) => textsOf.has(e.el))) : [])
      .map((e) => ({ el: e.el, texts: textsOf.get(e.el), chain: underPointer(e.el, colouring) }))
      .filter((one) => one.chain.length);
    const hover = first(pointable, MOST_TRIED, "hover");

    // A card, or a link that is one: something of its own size with an edge, a shadow or a fill. Not a button.
    const isCardLike = (e) => {
      const { w, h } = boxOf(e.el);
      if (w < 120 || h < 60 || w > width * 0.9 || e.moving || !/block|flex|grid|list-item|flow-root/.test(e.s.display) || !reachable(boxOf(e.el), cutAround(e.el))) return false;
      if (e.el.matches(CONTROL) && !(e.tag === "a" && h >= 80)) return false;
      if (closest(e.el, "button, [role=button]") || e.el.matches("html, body, main, header, footer, form, fieldset")) return false;
      const edged = borderOf(e.el).filter((side) => side.width).length >= 3 || shadowsOf(e.s.boxShadow).some((l) => !l.inset);
      const below = up(e.el) && styleOf(up(e.el)).backgroundColor;
      return edged || (fills(e.s) && cornerOf(e.el) >= 4 && e.s.backgroundColor !== below);
    };
    const cardLike = moves.size || unread ? seen.filter(isCardLike) : [];
    const movable = oneOfEach(cardLike)
      .map((e) => ({ el: e.el, box: boxOf(e.el), place: placeOf(e.el), alike: cardLike.filter((other) => kindOf(other) === kindOf(e)), chain: underPointer(e.el, moving) }))
      .filter((one) => one.chain.length);
    const cards = first(movable, MOST_CARDS, "hover");

    // A field shows its caret, so the keyboard is seen to be on it. What the browser draws is asked about only where a
    // rule took the ring away. A box to tick that nobody sees is drawn by its label.
    const HAS_CARET = "textarea, [contenteditable], input:not([type=checkbox], [type=radio], [type=button], [type=submit], [type=reset], [type=file], [type=range], [type=image])";
    const drawnByLabel = [...document.querySelectorAll("input[type=checkbox], input[type=radio], input[type=file]")]
      .filter((el) => !entryOf.has(el) && el.checkVisibility() && [...el.labels].some((label) => entryOf.has(label) && reachable(boxOf(label), cutAround(label))))
      .map((el) => ({ el, tag: "input", s: styleOf(el) }))
      .filter(({ el, s }) => s.visibility === "visible" && !el.disabled && !closest(el, "[inert], [aria-hidden=true]") && (!modals.length || modals.some((m) => within(m.el, el))));
    // What is around the control in use is drawn in its state already (`:focus-within`), and what shares it cannot be told.
    const inUseAround = new Set();
    for (const el of inUse) for (let n = up(el); n && n !== body && n !== root; n = up(n)) if (n.matches(":focus-within")) inUseAround.add(n);
    const focused = (el) => {
      for (let n = up(el), i = 0; n && i < 3; n = up(n), i++) if (inUseAround.has(n)) return true;
      return false;
    };
    const lacksRing = (el) => unread || el.matches(bare) || invisible(el.style);
    const ringed = oneOfEach([...open.filter((e) => lacksRing(e.el)), ...drawnByLabel].filter(({ el }) => el.tabIndex >= 0 && !el.matches(HAS_CARET) && !inUse.has(el) && !focused(el)));
    const focus = first(ringed, MOST_TRIED, "focus").map((e) => e.el);

    // The elements themselves: the browser is asked about them, and does not know a form by its stand-in.
    const real = (el) => behind.get(el) || el;
    const nodes = [...new Set([...hover, ...cards].flatMap((one) => one.chain).concat(focus).map(real))];
    const shadowed = nodes.some((el) => plain(el).getRootNode() !== document);
    if (!shadowed) nodes.sort((a, b) => (plain(a).compareDocumentPosition(b) & 4 ? -1 : 1));
    const numberOf = (el) => nodes.indexOf(real(el));
    // Each as steps from the page down, for the browser to find it by: `html>body>:nth-child(2)`.
    const steps = (el) => {
      const way = [];
      for (let n = plain(el), parent; n !== root; n = parent) {
        parent = plain(n.parentElement);
        way.push(`:nth-child(${[...parent.children].map(plain).indexOf(n) + 1})`);
      }
      return [":root", ...way.reverse()].join(">");
    };
    globalThis.contexer.kept = { nodes, hover, cards, focus };
    facts.states = {
      cut: [...cut],
      nodes: nodes.length,
      selector: shadowed ? "" : nodes.map(steps).join(","),
      hover: hover.map(({ el, chain }) => ({ nodes: chain.map(numberOf), element: describe(el) })),
      cards: cards.map(({ chain, alike }) => ({ nodes: chain.map(numberOf), alike: alike.slice(0, MOST_PER_KIND).map((e) => ({ element: describe(e.el), area: Math.round(boxOf(e.el).w * boxOf(e.el).h) })), group: alike.length })),
      focus: focus.map((el) => ({ node: numberOf(el), element: describe(el) })),
    };
  }

  // -- covered-control: last, because it scrolls ------------------------------------------------------------------
  {
    const start = [scrollX, scrollY];
    const shifted = new Map();
    const topmost = (x, y) => {
      let hit = plain(document.elementFromPoint(x, y));
      while (hit && hit.shadowRoot) {
        const inner = plain(hit.shadowRoot.elementFromPoint(x, y));
        if (!inner || inner === hit) break;
        hit = inner;
      }
      return hit;
    };
    // Something that is meant to lie on top: it is stuck to the screen, or it is an open menu, list or dialog.
    const onPurpose = (hit, el) => {
      let shown = 1;
      for (let n = hit; n && !within(n, el); n = up(n)) {
        const s = styleOf(n);
        // The browser's own field, unseen over the one that is drawn, takes the click for it.
        if ((shown *= s.opacity) <= UNSEEN && hit.matches("input, select")) return true;
        if (/fixed|sticky/.test(s.position) || n.matches(POPUP) || n.matches(FOREIGN)) return true;
        if (s.position === "absolute" && s.zIndex >= 1 && n.querySelector(`${CONTROL}, li`)) return true;
      }
      return false;
    };
    const centre = (el) => {
      for (let n = up(el); n; n = up(n)) if (!shifted.has(n)) shifted.set(n, [n.scrollLeft, n.scrollTop]);
      el.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" });
    };
    // How much of `el` lies under something else, in percent: 0 unless its middle and half of it do. Asked at 25 points,
    // which is a step of 4% and of a few px on a button.
    const coveredPart = (el) => {
      // Only the part that is drawn: beside what a box cuts off, a point hits whatever lies there.
      let { l, t, r, b } = sides(el.getBoundingClientRect());
      for (let k = cutAround(el); k; k = k.next) {
        if (!k.el) continue;
        const cut = k.el.getBoundingClientRect();
        if (k.x) (l = Math.max(l, cut.left)), (r = Math.min(r, cut.right));
        if (k.y) (t = Math.max(t, cut.top)), (b = Math.min(b, cut.bottom));
      }
      (l = Math.max(l, 0)), (t = Math.max(t, 0)), (r = Math.min(r, screen.r)), (b = Math.min(b, screen.b));
      if (r - l < 2 || b - t < 2) return 0; // too little of it is on the screen to ask about
      const labels = el.labels ? [...el.labels] : [];
      const covered = (x, y) => {
        const hit = topmost(x, y);
        return !!hit && !within(el, hit) && !within(hit, el) && !labels.some((label) => within(label, hit)) && !onPurpose(hit, el);
      };
      if (!covered((l + r) / 2, (t + b) / 2)) return 0;
      let hits = 0;
      for (let i = 0; i < 25; i++) if (covered(l + ((r - l) * ((i % 5) + 0.5)) / 5, t + ((b - t) * (Math.floor(i / 5) + 0.5)) / 5)) hits++;
      return hits * 2 >= 25 ? hits * 4 : 0;
    };
    const suspects = [];
    const modals = seen.filter((e) => e.el.matches(MODAL));
    let looked = 0;
    for (const e of controls) {
      const { el } = e;
      if (lost.has(e) || (modals.length && !modals.some((m) => within(m.el, el)))) continue;
      if (++looked > MOST_COVERED) break;
      const box = sides(el.getBoundingClientRect());
      if (box.l < 0 || box.t < 0 || box.r > screen.r || box.b > screen.b || cutAround(el).el) centre(el);
      if (coveredPart(el)) suspects.push(el);
    }
    // What moves with the scroll (an animation on a scroll timeline, a header that a script folds) is put in its place
    // when the next frame is drawn, and none was drawn since the first scroll. So each suspect is asked about again
    // where a person would see it: scrolled to, and drawn. A page that draws no frame in half a second, fifteen times
    // what two take, is not waited for twice.
    let drawing = true;
    const frames = async () => {
      if (!drawing) return;
      drawing = await Promise.race([
        new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => done(true)))),
        new Promise((done) => setTimeout(done, 500, false)),
      ]);
    };
    for (const el of suspects) {
      centre(el);
      await frames();
      centre(el); // it may have moved with the rest
      const part = coveredPart(el);
      if (part) problem("covered-control", el, `${part}% of it is under something else`);
    }
    for (const [el, [left, top]] of shifted) if (el.scrollLeft !== left || el.scrollTop !== top) el.scrollTo({ left, top, behavior: "instant" });
    scrollTo({ left: start[0], top: start[1], behavior: "instant" });
  }
  return facts;
}
