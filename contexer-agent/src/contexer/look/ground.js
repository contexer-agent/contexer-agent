// What lies behind the texts whose ground `facts.js` cannot tell from the style sheets (`contexer.unread`), read from a
// picture of the screen: the browser has painted the page, so it knows what is on top. `ground.py` takes the picture and
// says what the numbers mean. Nothing of the page is changed here: it is scrolled to what is further down, and put back.
(page) => {
  "use strict";
  const { dom, up, frames, stirred, calmFor } = page;
  // A text is looked at piece by piece, each three to five letters, so that one that lies half on a card and half beside it
  // is told from one that lies on the card.
  const MOST_PIECES = 24, MOST_PIXELS = 2000; // of a text, and of a piece
  const ONE_SHADE = 8; // of 255, in each channel: a ground that differs by no more is one colour, as a faint gradient is
  const NO_LETTERS = 4; // ink that differs from its ground by less leaves no letters to find: `ground.py` asks who is on top
  const PICTURES = /^(?:svg|canvas|video|img|iframe|object|embed)$/;
  const UNSEEN = 0.05; // as in facts.js

  const paint = (css) => globalThis.contexer.unread.paint(css);
  const within = (outer, el) => {
    for (let n = el; n; n = up(n)) if (n === outer) return true;
    return false;
  };
  const linesOf = (node) => {
    if (!node.isConnected || !node.data.trim()) return [];
    const range = document.createRange();
    range.setStart(node, node.data.search(/\S/));
    range.setEnd(node, node.data.trimEnd().length);
    return [...range.getClientRects()].map((r) => ({ l: r.left, t: r.top, r: r.right, b: r.bottom, w: r.width, h: r.height })).filter((r) => r.w >= 1 && r.h >= 1);
  };
  const opacityOf = (el) => {
    let opacity = 1;
    for (let n = el; n; n = up(n)) opacity *= getComputedStyle(n).opacity;
    return opacity;
  };
  // How a text stands at this moment: where its lines are and what colour it is written in. `as` is all of it in one word.
  const standing = ({ el, nodes }) => {
    const s = getComputedStyle(el), opacity = opacityOf(el);
    const [r, g, b, a] = paint(s.webkitTextFillColor || s.color);
    const lines = nodes.flatMap(linesOf);
    return { lines, ink: [r, g, b, a * opacity], as: JSON.stringify([lines, r, g, b, a, opacity, s.visibility]) };
  };
  const onScreen = (r) => r.l >= -1 && r.t >= -1 && r.r <= innerWidth + 1 && r.b <= innerHeight + 1;

  let waiting = new Set(); // the numbers of the texts nobody has looked at
  let here = []; // those on the screen now, as they stood when they were asked for
  let part = null; // of the screen: what they take up of it
  let calm = ""; // what `stirred` said then
  let scrolled = 0; // when, in ms
  let places = new Map();
  let turn = 0;

  // Bring texts that wait to be read onto the screen: the part of the page to take a picture of, null when none is left.
  // `some`: wait for these from now on, "all" of them or their numbers. Those that are on the screen as it is are read
  // without scrolling.
  const nextTexts = async (some) => {
    const { texts } = globalThis.contexer.unread;
    if (some) waiting = new Set(some === "all" ? texts.keys() : some);
    if (some === "all") scrolled = 0;
    const now = ++turn;
    const marked = getSelection();
    if (marked && marked.type === "Range") return null; // what somebody marked has a ground of its own
    const inSight = () => [...waiting].map((n) => ({ n, ...standing(texts[n]) })).filter(({ lines }) => lines.length && lines.every(onScreen));
    here = some ? inSight() : [];
    while (!here.length) {
      const [n] = waiting;
      if (n === undefined) return null;
      waiting.delete(n); // it is looked at now or never
      const { el } = texts[n];
      for (let one = up(el); one; one = up(one)) if (!places.has(one)) places.set(one, [dom.left(one), dom.top(one)]);
      // A little down the screen: under a bar that stays at the top, and with room for what comes after it.
      dom.show(el, { block: "start", inline: "nearest", behavior: "instant" });
      scrollBy({ top: dom.box(el).top - innerHeight / 6, behavior: "instant" });
      scrolled = performance.now();
      await frames();
      stirred();
      if (now !== turn) return null;
      const own = standing(texts[n]);
      own.lines = own.lines.filter(onScreen); // one that is longer than the screen
      here = [...(own.lines.length ? [{ n, sought: true, ...own }] : []), ...inSight()];
    }
    calm = stirred();
    const lines = here.flatMap((one) => one.lines);
    const x = Math.max(0, Math.floor(Math.min(...lines.map((r) => r.l)))), y = Math.max(0, Math.floor(Math.min(...lines.map((r) => r.t))));
    const width = Math.min(innerWidth, Math.ceil(Math.max(...lines.map((r) => r.r)))) - x, height = Math.min(innerHeight, Math.ceil(Math.max(...lines.map((r) => r.b)))) - y;
    part = { x, y, width, height };
    return { x: x + scrollX, y: y + scrollY, width, height };
  };
  const putTextsBack = () => {
    turn++;
    here = [];
    for (const [el, [left, top]] of places) if (dom.left(el) !== left || dom.top(el) !== top) dom.scroll(el, { left, top, behavior: "instant" });
    places = new Map();
    scrollTo({ left: 0, top: 0, behavior: "instant" });
  };

  const piecesOf = (lines) => {
    const all = lines.flatMap(({ l, t, b, w, h }) => {
      const many = Math.max(1, Math.round(w / (h * 1.5)));
      return Array.from({ length: many }, (_, i) => ({ l: l + (w * i) / many, r: l + (w * (i + 1)) / many, t, b, w: w / many }));
    });
    return all.length <= MOST_PIECES ? all : Array.from({ length: MOST_PIECES }, (_, i) => all[Math.floor(((i + 0.5) * all.length) / MOST_PIECES)]);
  };

  // Whether something that shows lies over `el` at this point. What takes no clicks is not among the answers of the browser.
  const fills = (s) => s.backgroundImage !== "none" || paint(s.backgroundColor)[3] > UNSEEN;
  const shows = (el, x, y) => {
    if (opacityOf(el) <= UNSEEN) return false;
    if (PICTURES.test(dom.tag(el)) || fills(getComputedStyle(el))) return true;
    for (const part of ["::before", "::after"]) {
      const s = getComputedStyle(el, part);
      if (s.content !== "none" && s.content !== "normal" && s.display !== "none" && fills(s)) return true;
    }
    return [...dom.nodes(el)].some((n) => dom.kind(n) === 3 && linesOf(n).some((line) => line.l <= x && x <= line.r && line.t <= y && y <= line.b));
  };
  const isCovered = (el, x, y) => {
    for (let inner = el, root = dom.root(el); ; inner = root.host, root = dom.root(inner)) { // out of each shadow root it stands in
      const from = root instanceof ShadowRoot ? ShadowRoot : Document;
      let found = false;
      for (const hit of from.prototype.elementsFromPoint.call(root, x, y)) {
        if ((found = within(inner, hit) || within(hit, inner))) break;
        if (shows(hit, x, y)) return true;
      }
      if (!found) return true; // it is cut off there
      if (from === Document) return false;
    }
  };

  const opened = async (picture) => {
    const letters = atob(picture), bytes = new Uint8Array(letters.length);
    for (let i = 0; i < bytes.length; i++) bytes[i] = letters.charCodeAt(i);
    const image = await createImageBitmap(new Blob([bytes], { type: "image/png" }));
    const { width, height } = image, paper = new OffscreenCanvas(width, height);
    const brush = paper.getContext("2d", { willReadFrequently: true });
    brush.drawImage(image, 0, 0);
    return { width, height, scale: width / part.width, data: brush.getImageData(0, 0, width, height).data };
  };

  // The colour behind the letters of one piece, null when the picture does not show it: half of the piece has to be that
  // colour, there have to be letters in the ink, and all the rest has to be the edge of a letter, a mix of the two.
  const counts = [0, 1, 2].map(() => new Uint32Array(256));
  const groundOf = (piece, ink, { data, width, height, scale }) => {
    const x0 = Math.max(0, Math.ceil((piece.l - part.x) * scale)), x1 = Math.min(width, Math.floor((piece.r - part.x) * scale));
    const y0 = Math.max(0, Math.ceil((piece.t - part.y) * scale)), y1 = Math.min(height, Math.floor((piece.b - part.y) * scale));
    if (x1 - x0 < 3 || y1 - y0 < 3) return null;
    const step = Math.max(1, Math.floor(Math.sqrt(((x1 - x0) * (y1 - y0)) / MOST_PIXELS)));
    const each = (look) => {
      for (let y = y0; y < y1; y += step) for (let x = x0, at = (y * width + x0) * 4; x < x1; x += step, at += step * 4) look(data[at], data[at + 1], data[at + 2]);
    };
    for (const one of counts) one.fill(0);
    let all = 0;
    each((r, g, b) => (all++, counts[0][r]++, counts[1][g]++, counts[2][b]++));
    // The middle one of all values: with more than half of the piece in one colour, that is the colour.
    const ground = counts.map((one) => {
      for (let value = 0, sum = 0; value < 256; value++) if ((sum += one[value]) * 2 >= all) return value;
      return 255;
    });
    const front = ground.map((c, i) => c + (ink[i] - c) * ink[3]);
    const apart = ground.map((c, i) => Math.abs(front[i] - c)), most = Math.max(...apart), by = apart.indexOf(most);
    const letters = most >= NO_LETTERS;
    const shade = letters ? Math.min(ONE_SHADE, Math.floor(most / 3)) : NO_LETTERS - 1;
    const least = ground.map((c, i) => Math.min(c, front[i]) - ONE_SHADE), greatest = ground.map((c, i) => Math.max(c, front[i]) + ONE_SHADE);
    let same = 0, inked = 0, other = 0;
    each((r, g, b) => {
      if (Math.abs(r - ground[0]) <= shade && Math.abs(g - ground[1]) <= shade && Math.abs(b - ground[2]) <= shade) return void same++;
      if (r < least[0] || r > greatest[0] || g < least[1] || g > greatest[1] || b < least[2] || b > greatest[2]) return void other++;
      if (((by ? (by === 1 ? g : b) : r) - ground[by]) / (front[by] - ground[by]) >= 0.7) inked++;
    });
    if (!letters) return same / all >= 0.98 ? ground : null;
    return same / all >= 0.5 && other / all <= 0.05 && inked / all >= 0.01 ? ground : null;
  };

  // What is behind each text on the screen: `grounds`, the colours with the part of the text that stands on each. `covered`:
  // the part that something lies over. `moved`: it is not where it was when the picture was taken, or not as it was. `calm`:
  // what `stirred` said before and after the picture, "" when that was not the same, and for how many ms it was so.
  const readTexts = async (picture) => {
    const { texts } = globalThis.contexer.unread;
    const before = calm, after = stirred(), ms = Math.min(calmFor(), performance.now() - scrolled);
    const shown = await opened(picture);
    const found = [];
    for (const { n, sought, lines, ink, as } of here) {
      waiting.delete(n);
      const { el, needed } = texts[n];
      if (standing(texts[n]).as !== as) {
        found.push({ n, needed, ink, grounds: [], moved: true });
        continue;
      }
      const pieces = piecesOf(lines), wide = pieces.reduce((sum, { w }) => sum + w, 0);
      const parts = new Map();
      let covered = 0;
      for (const piece of pieces) {
        if (isCovered(el, (piece.l + piece.r) / 2, (piece.t + piece.b) / 2)) {
          covered += piece.w / wide;
          continue;
        }
        const ground = groundOf(piece, ink, shown);
        if (ground) parts.set(ground.join(), (parts.get(ground.join()) || 0) + piece.w / wide);
      }
      found.push({ n, needed, ink, grounds: [...parts].map(([colour, part]) => ({ colour: colour.split(",").map(Number), part })), covered });
      if (covered > 0.1 && !sought) waiting.add(n); // one under a bar at the edge of the screen may be free of it when it is scrolled to
    }
    return { found, calm: before === after ? after : "", ms };
  };

  // Five points in the letters of a text, as places in the page: who is on top there is asked of the browser.
  const pointsOf = (n) => {
    const one = here.find((it) => it.n === n);
    const pieces = one ? piecesOf(one.lines) : [];
    const some = pieces.length <= 5 ? pieces : [0, 1, 2, 3, 4].map((i) => pieces[Math.floor(((i + 0.5) * pieces.length) / 5)]);
    return some.map(({ l, r, t, b }) => [Math.round((l + r) / 2 + scrollX), Math.round((t + b) / 2 + scrollY)]);
  };
  const textAt = (n) => globalThis.contexer.unread.texts[n].el;
  // How texts are called. `not`: all but these, `most` of them at the most.
  const calledTexts = ({ some, not, most }) => {
    const { texts } = globalThis.contexer.unread, left = new Set(not);
    return { some: some.map((n) => texts[n].called()), others: [...texts.keys()].filter((n) => !left.has(n)).slice(0, most).map((n) => texts[n].called()) };
  };
  return { nextTexts, readTexts, putTextsBack, pointsOf, textAt, calledTexts };
}
