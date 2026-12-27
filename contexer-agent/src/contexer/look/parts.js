// What a page is made of: its headings, the font of its text, the colours large things stand on, and its pictures.
// Run by parts.py in a world of our own (world.py). See-through is not hidden here: a part that fades in when somebody
// scrolls to it is laid out already, in the size and the colours it will have. `dom` is from parts.py: a form answers
// `form.id` with its field of that name.
([most, letters]) => {
  const MOST_ELEMENTS = 20000;
  const CONTROL = "button, input, select, textarea, [role=button], [contenteditable]";
  const PICTURES = ["img", "canvas", "video", "svg"];
  const wide = Math.max(document.documentElement.scrollWidth, innerWidth);
  const high = Math.max(document.documentElement.scrollHeight, innerHeight);

  const all = [];
  const gather = (root) => {
    for (const el of root.querySelectorAll("*")) {
      if (all.length >= MOST_ELEMENTS) return;
      all.push(el);
      if (dom.shadow(el)) gather(dom.shadow(el));
    }
  };
  gather(document);

  const kept = new Map();
  const of = (el) => {
    if (!kept.has(el)) kept.set(el, { style: getComputedStyle(el), box: dom.box(el) });
    return kept.get(el);
  };
  const shown = (el) => {
    const { box } = of(el);
    return box.width >= 2 && box.height >= 2 && box.right + scrollX > 0 && box.bottom + scrollY > 0 && box.left + scrollX < wide
      && dom.visible(el, { visibilityProperty: true });
  };

  // Whatever way a colour is written (oklch, color(), a name), the canvas knows its red, green, blue and alpha.
  const brush = Object.assign(document.createElement("canvas"), { width: 1, height: 1 }).getContext("2d", { willReadFrequently: true });
  const colours = new Map();
  const painted = (value) => {
    if (!colours.has(value)) {
      brush.clearRect(0, 0, 1, 1);
      brush.fillStyle = "rgba(0, 0, 0, 0)";
      brush.fillStyle = value;
      brush.fillRect(0, 0, 1, 1);
      colours.set(value, [...brush.getImageData(0, 0, 1, 1).data]);
    }
    return colours.get(value);
  };
  const hex = (rgba) => "#" + rgba.slice(0, 3).map((one) => one.toString(16).padStart(2, "0")).join("");
  const opaque = (el) => { const rgba = painted(of(el).style.backgroundColor); return rgba[3] >= 230 ? hex(rgba) : ""; };
  const flat = (text) => (text || "").replace(/\s+/g, " ").trim();
  // An id a library made up is another one the next time the page is built. As in facts.js: an item is known by it.
  const madeUp = (id) =>
    /[:«»]|^(?:radix|headlessui|react-aria|mui|mantine|chakra|downshift|floating-ui|ember|ext-gen|yui|cdk|base-ui)\b|^_r_|\d{5}|^\d+$/i.test(id) ||
    /[0-9a-f]{8}-[0-9a-f]{4}/i.test(id) || /(?:^|[-_])(?=[a-f]*\d)[0-9a-f]{8,}(?:$|[-_])/i.test(id);
  const named = (el) => flat([dom.attribute(el, "data-testid"), dom.attribute(el, "id")].find((one) => one && !madeUp(one))).slice(0, letters);
  const describe = (el) => ({
    tag: dom.tag(el),
    role: flat(dom.attribute(el, "role")).slice(0, letters),
    name: flat(dom.attribute(el, "aria-label") || dom.attribute(el, "alt")).slice(0, letters),
    id: named(el),
    classes: [...dom.classes(el)].slice(0, 8).map((one) => one.slice(0, letters)),
  });

  // -- the page ---------------------------------------------------------------------------------------------------
  const root = document.documentElement, body = document.body;
  const plain = (el) => of(el).style.backgroundImage === "none";
  // What the root has fills the window; without it, what the body has.
  const sheet = [root, body].find((el) => el && (!plain(el) || painted(of(el).style.backgroundColor)[3] > 0));
  let page = !sheet ? (/dark/.test(of(root).style.colorScheme) ? "" : "#ffffff") : plain(sheet) ? opaque(sheet) : "";
  const whole = new Set([root, body]);
  for (const el of all) {
    if (whole.has(el) || !shown(el)) continue;
    const { box } = of(el);
    if (box.width * box.height < 0.9 * wide * high) continue;
    whole.add(el);  // a wrapper around everything is the page too
    if (!plain(el)) page = "";
    else if (opaque(el)) page = opaque(el);
  }

  // -- pictures ---------------------------------------------------------------------------------------------------
  const fades = (image) => /transparent|rgba\([^)]*,\s*0\)|\/\s*0\)/.test(image);
  // A shape somebody sees: not a blurred spot of light, and not a gradient that fades out into what is behind it.
  const shape = (el) => {
    const { style, box } = of(el);
    if (box.width < 2 || box.height < 2 || /blur/.test(style.filter) || PICTURES.includes(dom.tag(el))) return false;
    if (painted(style.backgroundColor)[3] >= 10) return true;
    if (/gradient/.test(style.backgroundImage) && !fades(style.backgroundImage)) return true;
    return ["Top", "Right", "Bottom", "Left"].some((side) => parseFloat(style[`border${side}Width`]) >= 1 && painted(style[`border${side}Color`])[3] >= 10);
  };
  const drawn = (el) => {
    const { box } = of(el);
    if (box.width < 100 || box.height < 100 || whole.has(el) || flat(dom.text(el)) || dom.matches(el, CONTROL)) return false;
    if (dom.inside(el, `a[href], iframe, ${CONTROL}`).length) return false;
    return [...dom.inside(el, "*")].filter((one) => !dom.closest(one, "svg") && shape(one)).length >= 3;
  };
  const pictures = [], drawings = new Set();
  const within = (el, some) => { for (let at = el; at; at = dom.parent(at)) if (some.has(at)) return true; return false; };
  for (const el of all) {
    if (pictures.length >= most) break;
    if (!shown(el) || dom.closest(el, CONTROL) || within(dom.parent(el), drawings)) continue;
    const { style, box } = of(el);
    const tag = dom.tag(el), least = tag === "svg" ? 48 : 24;
    let kind = PICTURES.includes(tag) ? tag : "";
    if (kind && (box.width < least || box.height < least)) kind = "";
    if (!kind && /url\(/.test(style.backgroundImage) && box.width >= 100 && box.height >= 100 && !whole.has(el)) kind = "img";
    if (!kind && !dom.closest(el, "svg") && drawn(el)) kind = "drawn";
    if (!kind) continue;
    drawings.add(el);
    pictures.push({ kind, width: Math.round(box.width), height: Math.round(box.height), element: describe(el) });
  }

  // -- grounds ----------------------------------------------------------------------------------------------------
  const grounds = new Map(), panels = new Set(), soft = new Set();
  const behind = (el) => {
    for (let at = dom.parent(el); at && !whole.has(at); at = dom.parent(at)) {
      if (!plain(at)) return "";
      if (opaque(at)) return opaque(at);
    }
    return page;
  };
  for (const el of all) {
    if (/blur/.test(of(el).style.filter)) soft.add(el);  // a spot of light, with all that is in it
    if (whole.has(el) || !shown(el) || dom.closest(el, "svg") || (dom.parent(el) && dom.closest(dom.parent(el), CONTROL)) || within(el, drawings) || within(el, soft)) continue;
    const { box } = of(el), colour = opaque(el), size = box.width * box.height, control = dom.matches(el, CONTROL);
    if (!colour || size < (control ? 8000 : 2000)) continue;
    const kind = control ? "low" : box.width >= 0.9 * innerWidth && box.height >= 40 ? "section" : size >= 8000 && box.height >= 60 ? "panel" : "low";
    const nested = kind === "panel" && within(dom.parent(el), panels);
    if (kind === "panel") panels.add(el);
    const key = [colour, kind, nested, behind(el), named(el), dom.tag(el), ...[...dom.classes(el)].slice(0, 8)].join(" ");
    const one = grounds.get(key) || { colour, kind, nested, behind: behind(el), area: 0, count: 0, element: describe(el) };
    one.area += Math.round(box.width * box.height);
    one.count += 1;
    grounds.set(key, one);
  }

  // -- boxes ------------------------------------------------------------------------------------------------------
  // What a person sees as a box: it has a fill, a shadow or an edge around it. No box is a line under something, a spot of
  // light that fades out into what is behind it, or a gradient that only letters are painted in.
  const NOTHING = /rgba\([^)]*,\s*0\)|\binset\b/;
  const edged = (el) => {
    const { style } = of(el);
    if (within(el, soft)) return false;
    if (!/text/.test(style.backgroundClip) && (painted(style.backgroundColor)[3] >= 10 || (!plain(el) && !fades(style.backgroundImage)))) return true;
    if (style.boxShadow !== "none" && style.boxShadow.split(/,(?![^(]*\))/).some((one) => !NOTHING.test(one))) return true;
    return ["Top", "Right", "Bottom", "Left"].filter((side) => parseFloat(style[`border${side}Width`]) >= 1 && painted(style[`border${side}Color`])[3] >= 10).length >= 3;
  };
  // The largest of the four. A value that is worked out from the size of the box is another one in a lower box: not read.
  const cornerOf = (el) => {
    const { style, box } = of(el), shorter = Math.min(box.width, box.height);
    let most = null;
    for (const at of ["TopLeft", "TopRight", "BottomRight", "BottomLeft"]) {
      const [, number, unit] = /^([\d.]+(?:e\+?\d+)?)(px|%)(?: |$)/.exec(style[`border${at}Radius`]) || [];
      if (!unit) return null;
      const size = Math.round(Number(number) * 10) / 10, radius = unit === "%" ? (size * shorter) / 100 : size;
      if (!most || radius > most.radius) most = { corner: size >= (unit === "%" ? 50 : 200) ? "pill" : `${size}${unit}`, radius };
    }
    const round = most.radius > 0 && most.radius >= shorter / 2 - 1;
    return { corner: most.corner, radius: Math.round(Math.min(most.radius, shorter / 2) * 10) / 10, round };
  };
  // Its text as a number: enough to find the box again, and no text that has to be masked.
  const says = (el) => {
    const words = flat(dom.text(el));
    let sum = 0x811c9dc5;
    for (let at = 0; at < words.length; at += 1) sum = Math.imul(sum ^ words.charCodeAt(at), 0x01000193) >>> 0;
    return words && `${words.length}-${sum.toString(36)}`;
  };
  const boxes = [];
  for (const el of all) {
    if (whole.has(el) || !shown(el) || dom.closest(el, "svg") || dom.closest(el, CONTROL) || within(el, drawings)) continue;
    const { box } = of(el);
    if (box.width >= 0.9 * innerWidth || box.width * box.height < 8000 || box.height < 40 || PICTURES.includes(dom.tag(el)) || !edged(el)) continue;
    const corner = cornerOf(el);
    if (corner) boxes.push({ el, area: Math.round(box.width * box.height), ...corner });
  }
  const largest = boxes.sort((one, other) => other.area - one.area).slice(0, most);

  // -- letters ----------------------------------------------------------------------------------------------------
  const HEADING = "h1, h2, h3, h4, h5, h6, [role=heading]";
  const headings = [], fonts = new Map();
  for (const el of all) {
    const heads = dom.matches(el, HEADING);
    const own = [...dom.kids(el)].filter((one) => one.nodeType === 3).map((one) => one.data).join("");
    if ((!heads && !own.trim()) || /^(script|style|noscript|template|title|option|pre|code)$/.test(dom.tag(el)) || !shown(el)) continue;
    const { style } = of(el);
    if (heads) {
      const words = flat(dom.text(el));
      if (words && headings.length < most) headings.push({ words: words.slice(0, letters), font: style.fontFamily.slice(0, letters), size: Math.round(parseFloat(style.fontSize) * 10) / 10 });
    } else if (!dom.closest(el, HEADING)) {
      fonts.set(style.fontFamily, (fonts.get(style.fontFamily) || 0) + flat(own).length);
    }
  }
  const [text] = [...fonts].sort((one, other) => other[1] - one[1]);

  const standing = [...grounds.values()].sort((one, other) => other.area - one.area);
  return {
    headings,
    text_font: text ? text[0].slice(0, letters) : "",
    page,
    grounds: standing.filter((one) => one.kind !== "low").slice(0, most),
    low: standing.filter((one) => one.kind === "low").slice(0, most).map((one) => ({ ...one, kind: "panel" })),
    boxes: largest.map(({ el, ...one }) => ({ ...one, says: says(el), element: describe(el) })),
    pictures,
  };
}
