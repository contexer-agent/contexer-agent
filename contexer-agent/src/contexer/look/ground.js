// What lies behind the texts whose ground `facts.js` cannot tell from the style sheets (`contexer.unread`), read from a
// picture of the screen: the browser has painted the page, so it knows what is on top. `ground.py` takes the picture and
// says what the numbers mean. The page is scrolled to what is further down, and put back. It hears of that as it does when a
// person scrolls, so it may ask for a picture, or move something, and what moves is ended at once. Nothing is written into it.
(page) => {
  "use strict";
  const { dom, up, roots, frames, stirred, calmFor, unseen } = page;
  // A text is looked at piece by piece, each three to five letters, so that one that lies half on a card and half beside it
  // is told from one that lies on the card.
  const MOST_PIECES = 24, MOST_PIXELS = 2000; // of a text, and of a piece
  const ONE_SHADE = 8; // of 255, in each channel: a ground that differs by no more is one colour, as a faint gradient is
  const NO_LETTERS = 4; // ink that differs from its ground by less leaves no letters to find: then it has to be `on_top`
  const PICTURES = /^(?:svg|canvas|video|img|iframe|object|embed)$/;
  const UNSEEN = 0.05; // as in facts.js
  const WAITING = 0.3; // the opacity of words that are there and wait for their turn: nobody shows any to be read like that

  let asked = { texts: [], through: [] }; // the page they are asked of now, as `facts.js` left it
  const paint = (css) => asked.paint(css);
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
  // How a text stands at this moment: where its lines are and what colour it is written in. `as` is all of it in one word. null
  // when it cannot be read: that costs this text, and no other.
  const standing = (n) => {
    try {
      const { el, nodes } = asked.texts[n];
      const s = getComputedStyle(el), opacity = opacityOf(el);
      const [r, g, b, a] = paint(s.webkitTextFillColor || s.color);
      const lines = nodes.flatMap(linesOf), words = nodes.map((node) => node.data).join("\n");
      return { n, lines, words, opacity, ink: [r, g, b, a * opacity], as: JSON.stringify([words, lines, r, g, b, a, opacity, s.visibility]) };
    } catch {
      return null;
    }
  };
  const onScreen = (r) => r.l >= -1 && r.t >= -1 && r.r <= innerWidth + 1 && r.b <= innerHeight + 1;
  // Whether a text stands where a person reads it: not at the edge of the screen, but for the top of a page nobody scrolled.
  const heightOf = (lines) => (Math.min(...lines.map((r) => r.t)) + Math.max(...lines.map((r) => r.b))) / 2 / innerHeight;
  const inMiddle = (lines) => heightOf(lines) <= 0.75 && (heightOf(lines) >= 0.25 || !scrolled);
  // A layer that stays on the screen, or the page itself, often takes the colour of the part that is in the very middle of the
  // screen. So a text on such a one is hard to read when it is so there too.
  const MIDST = 0.08;
  const inMidst = (lines) => Math.abs(heightOf(lines) - 0.5) <= MIDST;

  let waiting = new Set(); // the numbers of the texts nobody has looked at
  let rest = waiting; // those, while others are looked at once more
  let middle = false; // only where a person reads them
  let here = []; // those on the screen now, as they stood when they were asked for
  let part = null; // of the screen: what they take up of it
  let calm = ""; // what `stirred` said then
  let scrolled = 0; // when it was last, in ms; 0 as long as it stands at its top
  let places = new Map();
  let turn = 0;

  // Bring texts that wait to be read onto the screen: the part of the screen to take a picture of, null when none is left.
  // `ask`: wait for these from now on (`some`: "all" of them, the "rest" of those, or their numbers), and take only those in the
  // `middle` of the screen. `page`: of which width and scheme. What is on the screen as it is is read without scrolling.
  const nextTexts = async (ask) => {
    if (ask && ask.page) asked = globalThis.contexer.unread.get(ask.page);
    const { texts } = asked;
    if (ask) {
      if (ask.some === "all") (rest = new Set([...texts.keys()].filter((n) => texts[n]))), (scrolled = 0);
      waiting = ask.some === "all" || ask.some === "rest" ? rest : new Set(ask.some);
      middle = ask.middle;
    }
    const now = ++turn;
    if (isMarked()) return null;
    here = ask ? inSight() : [];
    while (!here.length) {
      const [n] = waiting;
      if (n === undefined) return null;
      waiting.delete(n); // it is looked at now or never
      if (!standing(n)) continue;
      bring(n);
      await frames();
      stirred();
      if (now !== turn) return null;
      here = [...sought(n), ...inSight()];
    }
    return partOfThem();
  };
  const isMarked = () => {
    const marked = getSelection();
    return !!marked && marked.type === "Range"; // what somebody marked has a ground of its own
  };
  const inSight = () => [...waiting].map(standing).filter((one) => one && one.lines.length && one.lines.every(onScreen) && (!middle || (asked.texts[one.n].turns ? inMidst : inMiddle)(one.lines)));
  const sought = (n) => {
    const own = standing(n);
    if (own) own.lines = own.lines.filter(onScreen); // one that is longer than the screen
    return own && own.lines.length ? [{ sought: true, ...own }] : [];
  };
  const bring = (n) => {
    const { el, turns } = asked.texts[n];
    for (let one = up(el); one; one = up(one)) if (!places.has(one)) places.set(one, [dom.left(one), dom.top(one)]);
    // To where the middle of the screen begins (`inMiddle`): there it is read, and with room for what comes after it.
    dom.show(el, { block: "start", inline: "nearest", behavior: "instant" });
    const midst = middle && turns && standing(n);
    scrollBy({ top: midst && midst.lines.length ? (heightOf(midst.lines) - 0.5) * innerHeight : dom.box(el).top - innerHeight / 4, behavior: "instant" });
    scrolled = performance.now();
  };
  const partOfThem = () => {
    calm = stirred();
    const lines = here.flatMap((one) => one.lines);
    const x = Math.max(0, Math.floor(Math.min(...lines.map((r) => r.l)))), y = Math.max(0, Math.floor(Math.min(...lines.map((r) => r.t))));
    const width = Math.min(innerWidth, Math.ceil(Math.max(...lines.map((r) => r.r)))) - x, height = Math.min(innerHeight, Math.ceil(Math.max(...lines.map((r) => r.b)))) - y;
    return (part = { x, y, width, height });
  };

  // -- the texts that are pale on the page itself ---------------------------------------------------------------------

  // Such a page may take another background for each part of it. So each of these texts is brought to the middle of the screen,
  // and is read there only when the page answers to that with another background than the one the text was pale on.
  const AT_ONCE = 60, STOPPED = 500; // ms: when most pages have answered, and those that wait until the scrolling has stopped
  // Every background a text stands on by its styles, from itself outwards, and those of the `layers` that may come behind it: for
  // each its colour, its image and how much of it is seen.
  const standsOn = (el, layers = asked.layers) => {
    const all = [];
    for (let n = el; n; n = up(n)) all.push(getComputedStyle(n).backgroundColor, getComputedStyle(n).backgroundImage, "");
    for (const layer of layers) {
      const s = getComputedStyle(layer);
      all.push(s.backgroundColor, s.backgroundImage, s.visibility === "visible" ? s.opacity : "0");
    }
    return all;
  };
  const shadesApart = (one, other) => Math.max(...paint(one).map((part, i) => Math.abs(part - paint(other)[i]) * (i === 3 ? 255 : 1)));
  // By how much two answers of `standsOn` differ, of 255: another image is another background altogether.
  const farFrom = (now, then) => Math.max(...now.map((one, i) => (one === then[i] ? 0 : [() => shadesApart(one, then[i]), () => 255, () => Math.abs(one - then[i]) * 255][i % 3]())));
  const isOther = (now, then) => farFrom(now, then) > ONE_SHADE;
  // What they stand on while they are measured, with the page at its top.
  const keepGrounds = (page) => {
    const { texts, layers } = globalThis.contexer.unread.get(page);
    for (const one of texts) one.on = standsOn(one.el, layers);
  };
  // Whether the page answered: a text stands on something else than it `had` when the page was scrolled.
  const answered = async (el, had, ms) => {
    const now = turn;
    do {
      await frames();
      stirred();
    } while (now === turn && !isOther(standsOn(el), had) && performance.now() - scrolled < ms);
    return isOther(standsOn(el), had);
  };
  let late = false; // the page is one that waits until the scrolling has stopped
  let straight = 0; // how far down the page is known to go straight to the background of a part
  let stood = ""; // how the texts on the screen stood, and on what
  const howTheyStand = () => JSON.stringify(here.map(({ n }) => [(standing(n) || {}).as, standsOn(asked.texts[n].el)]));
  // Those that were read. The same text in the same ink on the same backgrounds can be read at another width as well.
  const legible = new WeakMap(); // by its element
  let known = []; // the numbers of such
  let soon = []; // and those that are such when the page is known to go straight to what it has behind them
  const asRead = (n) => JSON.stringify([asked.texts[n].needed, (standing(n) || {}).ink, standsOn(asked.texts[n].el)]);
  const canBeRead = (numbers) => {
    for (const n of numbers) soon.push([asked.texts[n].el, asRead(n)]);
  };

  // As `nextTexts`, for those of the texts in `ask.some` that stand on another background.
  const nextOnAnother = async (ask) => {
    const now = ++turn;
    if (ask) {
      const before = asked;
      asked = globalThis.contexer.unread.get(ask.page);
      if (asked !== before) [straight, soon] = [0, []];
      [waiting, middle, late] = [new Set(ask.some), true, ask.late];
    }
    if (isMarked()) return null;
    for (here = []; !here.length; ) {
      const [n] = waiting;
      if (n === undefined) return null;
      waiting.delete(n);
      if (!standing(n)) continue;
      const { el, on: atTop } = asked.texts[n];
      let had = standsOn(el);
      if (isOther(had, atTop)) {
        // It has the background of the part before, and from there nobody can tell a page that is late from one that keeps it. One
        // that keeps it at its top as well is not as it was measured, and tells nothing of any text.
        scrollTo({ left: 0, top: 0, behavior: "instant" });
        scrolled = performance.now();
        if (!(await answered(el, had, STOPPED)) || now !== turn) return null;
        had = standsOn(el);
      }
      bring(n);
      const other = await answered(el, had, late ? STOPPED : AT_ONCE);
      if (now !== turn) return null;
      for (const one of [...sought(n), ...inSight()]) {
        waiting.delete(one.n);
        const { el: its, on } = asked.texts[one.n];
        if (!other || !isOther(standsOn(its), on)) continue;
        if ((legible.get(its) || new Set()).has(asRead(one.n))) known.push(one.n);
        else here.push(one);
      }
    }
    stood = howTheyStand();
    return partOfThem();
  };
  // Whether they still stand as they did, two frames later.
  const stay = async () => {
    await frames();
    stirred();
    return howTheyStand() === stood;
  };
  // The same texts as they stand now.
  const onceMore = () => {
    here = here.flatMap(({ n }) => sought(n));
    stood = howTheyStand();
    return here.length ? partOfThem() : null;
  };
  const alsoKnown = () => known.splice(0);

  // Whether the page goes straight to the background of a part. One that follows the scrolling smoothly goes through those of all the
  // parts before, and a text may have been read on one of them. The way from the top to the lowest of the texts shows it for all of
  // them: there the background goes away from the one at the top, and does not come back. In frames too, for a slow machine.
  const FOLLOWED = [1000, 60], CAME = [1500, 90], AT_MOST = [2000, 120]; // ms and frames
  const goesStraight = async (numbers) => {
    const goes = await onTheWay(numbers);
    for (const [el, one] of goes ? soon : []) legible.set(el, (legible.get(el) || new Set()).add(one));
    soon = [];
    return goes;
  };
  const onTheWay = async (numbers) => {
    const now = ++turn;
    const down = (n) => dom.box(asked.texts[n].el).top + scrollY;
    const n = numbers.reduce((low, one) => (down(one) > down(low) ? one : low));
    const deep = down(n);
    if (deep <= straight) return true;
    const far = () => farFrom(standsOn(asked.texts[n].el), asked.texts[n].on);
    const watch = async ([ms, most], goesOn) => {
      scrolled = performance.now();
      for (let i = 0; now === turn && (i < most || performance.now() - scrolled < ms); i += 1) {
        await new Promise(requestAnimationFrame);
        stirred();
        if (!goesOn(far())) return false;
      }
      return now === turn;
    };
    scrollTo({ left: 0, top: 0, behavior: "instant" });
    if (!(await watch(FOLLOWED, () => true))) return false;
    if (far() > ONE_SHADE && (await watch(AT_MOST, (one) => one > ONE_SHADE))) return false; // it never has that one again
    let most = 0;
    bring(n);
    if (!(await watch(CAME, (one) => one >= (most = Math.max(most, one)) - ONE_SHADE)) || most <= ONE_SHADE) return false;
    straight = deep;
    return true;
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
  // The browser leaves out what takes no clicks when it says what lies at a point, and that covers a text as anything else does.
  // So for as long as it is asked, everything takes clicks. No script of the page can run before the sheet is gone again.
  const clickable = new CSSStyleSheet();
  clickable.replaceSync(["", "::before", "::after"].map((part) => `:not(#a#b#c)${part}{pointer-events:auto!important}`).join(""));
  const withAll = (ask) => {
    const had = roots(document).map((root) => [root, [...root.adoptedStyleSheets]]);
    for (const [root, sheets] of had) root.adoptedStyleSheets = [...sheets, clickable];
    try {
      // What says so more strongly, or is `inert`, is not found by any means. It covers whatever lies in its box.
      const missed = (el) => {
        try {
          return getComputedStyle(el).pointerEvents === "none";
        } catch {
          return false; // it cannot be read, and the others can
        }
      };
      return ask([...asked.through.filter(missed), ...document.querySelectorAll("[inert], [inert] *")].map((el) => ({ el, box: dom.box(el) })));
    } finally {
      for (const [root, sheets] of had) root.adoptedStyleSheets = sheets;
    }
  };
  let cover = null; // what `over` found last to cover a text
  // What lies over `el` at this point: "covered" by something that shows or cut off there, "under" something that does not
  // show, "" when it is on top itself.
  const over = (el, x, y, untouchable) => {
    const lost = untouchable.find(({ el: one, box }) => box.left <= x && x <= box.right && box.top <= y && y <= box.bottom && !within(one, el) && !within(el, one) && shows(one, x, y));
    cover = lost ? lost.el : null;
    if (lost) return "covered";
    let said = "";
    for (let inner = el, root = dom.root(el); ; inner = root.host, root = dom.root(inner)) { // out of each shadow root it stands in
      const from = root instanceof ShadowRoot ? ShadowRoot : Document;
      const hits = from.prototype.elementsFromPoint.call(root, x, y);
      // Something it stands in can lie over it too, with what is drawn before or after its content.
      const own = hits.findIndex((hit) => within(inner, hit)), at = own < 0 ? hits.findIndex((hit) => within(hit, inner)) : own;
      cover = at < 0 ? hits[0] : hits.slice(0, at).find((hit) => shows(hit, x, y));
      if (at < 0 || cover) return "covered";
      if (at > 0 || own < 0) said = "under";
      if (from === Document) return said;
    }
  };

  // What stays where it is on the screen: a veil that fills it, or what makes a veil of the browser's own, covers all that is
  // scrolled under it. So nobody has to scroll to more of that.
  const stays = (el) => {
    for (let n = el; n; n = up(n)) if (dom.matches(n, ":modal") || getComputedStyle(n).position === "fixed") return n;
    return null;
  };
  const veils = (one) => {
    if (!one || dom.matches(one, ":modal")) return !!one;
    const { left, top, right, bottom } = dom.box(one);
    return left <= 1 && top <= 1 && right >= innerWidth - 1 && bottom >= innerHeight - 1;
  };

  // The photos and other pictures on this part of the screen. One that lies behind a text now was not there when the page was
  // measured (`facts.js: unclear`), so the scrolling asked for it, or nobody saw it yet: it is on its way, and what shows in its
  // place is not the ground of the text. An image that has loaded and is hidden all the same is not on its way.
  const COMES = /^(?:canvas|video|img|image|iframe|object|embed)$/;
  const loads = (s) => asked.photo(s) || /url\(/.test(s.content + s.maskImage);
  const drawsOne = (s) => s.content !== "none" && s.content !== "normal" && s.display !== "none" && loads(s) && !(parseFloat(s.height) <= 8); // no underline
  const picturesHere = () => {
    const found = [];
    for (const root of roots(document)) for (const el of root.querySelectorAll("*")) {
      const { left: l, top: t, right: r, bottom: b } = dom.box(el);
      if (r <= part.x || l >= part.x + part.width || b <= part.y || t >= part.y + part.height) continue;
      const idle = dom.tag(el) === "img" && el.complete && el.naturalWidth > 0 && (opacityOf(el) <= UNSEEN || unseen(getComputedStyle(el)));
      if (!idle && (COMES.test(dom.tag(el)) || loads(getComputedStyle(el)) || ["::before", "::after"].some((which) => drawsOne(getComputedStyle(el, which))))) found.push({ el, l, t, r, b });
    }
    return found;
  };
  const isBehind = (picture, { el, ground }, lines) =>
    lines.some((line) => Math.min(picture.r, line.r) - Math.max(picture.l, line.l) > 2 && Math.min(picture.b, line.b) - Math.max(picture.t, line.t) > 2) &&
    (picture.el === el || !within(el, picture.el)) && (!ground || within(ground, picture.el));

  const opened = async (picture) => {
    const letters = atob(picture), bytes = new Uint8Array(letters.length);
    for (let i = 0; i < bytes.length; i++) bytes[i] = letters.charCodeAt(i);
    const image = await createImageBitmap(new Blob([bytes], { type: "image/png" }));
    const { width, height } = image, paper = new OffscreenCanvas(width, height);
    const brush = paper.getContext("2d", { willReadFrequently: true });
    brush.drawImage(image, 0, 0);
    return { width, height, scale: width / part.width, data: brush.getImageData(0, 0, width, height).data };
  };

  // The colour behind the letters of one piece, null when the picture does not show it. Half of the piece has to be that colour,
  // there have to be letters in the ink, and all the rest has to be the edge of a letter, a mix of the two.
  // Bold and narrow letters leave less than half of it free, and on Linux those of many a usual text do. Then the ground is the
  // one exact colour there is most of, and no other lies flat beside it but the ink: a band that ends under the words has one
  // more. In 43 000 pieces of usual text, on Windows and on Linux, fewer than one of a thousand had less ground than `FLAT`, and
  // none had a colour of its edges with more than `SECOND`.
  const FLAT = 0.3, SECOND = 0.12;
  const counts = [0, 1, 2].map(() => new Uint32Array(256));
  const groundOf = (piece, ink, { data, width, height, scale }) => {
    const x0 = Math.max(0, Math.ceil((piece.l - part.x) * scale)), x1 = Math.min(width, Math.floor((piece.r - part.x) * scale));
    const y0 = Math.max(0, Math.ceil((piece.t - part.y) * scale)), y1 = Math.min(height, Math.floor((piece.b - part.y) * scale));
    if (x1 - x0 < 3 || y1 - y0 < 3) return null;
    const step = Math.max(1, Math.floor(Math.sqrt(((x1 - x0) * (y1 - y0)) / MOST_PIXELS)));
    const each = (look) => {
      for (let y = y0; y < y1; y += step) for (let x = x0, at = (y * width + x0) * 4; x < x1; x += step, at += step * 4) look(data[at], data[at + 1], data[at + 2], y);
    };
    for (const one of counts) one.fill(0);
    let all = 0;
    each((r, g, b) => (all++, counts[0][r]++, counts[1][g]++, counts[2][b]++));
    const inkOn = (ground) => ground.map((c, i) => c + (ink[i] - c) * ink[3]);
    // How much of the piece is `ground`, in the ink, and neither of them nor between them.
    const seenOn = (ground) => {
      const front = inkOn(ground), apart = ground.map((c, i) => Math.abs(front[i] - c)), most = Math.max(...apart), by = apart.indexOf(most);
      const letters = most >= NO_LETTERS;
      const shade = letters ? Math.min(ONE_SHADE, Math.floor(most / 3)) : NO_LETTERS - 1;
      const least = ground.map((c, i) => Math.min(c, front[i]) - ONE_SHADE), greatest = ground.map((c, i) => Math.max(c, front[i]) + ONE_SHADE);
      let same = 0, inked = 0, other = 0;
      each((r, g, b) => {
        if (Math.abs(r - ground[0]) <= shade && Math.abs(g - ground[1]) <= shade && Math.abs(b - ground[2]) <= shade) return void same++;
        if (r < least[0] || r > greatest[0] || g < least[1] || g > greatest[1] || b < least[2] || b > greatest[2]) return void other++;
        if (((by ? (by === 1 ? g : b) : r) - ground[by]) / (front[by] - ground[by]) >= 0.7) inked++;
      });
      return { letters, same: same / all, inked: inked / all, other: other / all };
    };
    // The middle one of all values: with more than half of the piece in one colour, that is the colour.
    const middle = counts.map((one) => {
      for (let value = 0, sum = 0; value < 256; value++) if ((sum += one[value]) * 2 >= all) return value;
      return 255;
    });
    const seen = seenOn(middle);
    if (!seen.letters) return seen.same >= 0.98 ? middle : null;
    if (seen.same >= 0.5) return seen.other <= 0.05 && seen.inked >= 0.01 ? middle : null;
    const flat = flatGround(each, all, inkOn);
    if (!flat) return null;
    const { letters, inked, other } = seenOn(flat);
    return letters && other <= 0.05 && inked >= 0.01 && behindAll(each, flat, inkOn(flat)) ? flat : null;
  };
  // Whether `ground` lies behind the whole piece and not behind a part of it. How much there is of it does not tell where a band
  // fades out, or ends in the colour of the words. Its rows do: one of them, above the letters or below them, is nearly all
  // ground, few at the top or at the bottom have none of it, and few between those are all ink, as a line under the words is.
  const FEW = 0.1; // or one row
  const behindAll = (each, ground, front) => {
    const rows = new Map();
    each((r, g, b, y) => {
      if (!rows.has(y)) rows.set(y, { all: 0, ground: 0, ink: 0 });
      const row = rows.get(y), is = (colour) => Math.abs(r - colour[0]) <= ONE_SHADE && Math.abs(g - colour[1]) <= ONE_SHADE && Math.abs(b - colour[2]) <= ONE_SHADE;
      row.all++;
      if (is(ground)) row.ground++;
      else if (is(front)) row.ink++;
    });
    const all = [...rows.values()], few = Math.max(1, all.length * FEW), has = (row) => row.ground > 0;
    const first = all.findIndex(has), end = all.findLastIndex(has) + 1;
    if (first > few || all.length - end > few) return false;
    return all.some((row) => row.ground >= row.all * (1 - FEW)) && all.slice(first, end).filter((row) => row.ink === row.all).length <= few;
  };
  const flatGround = (each, all, inkOn) => {
    const many = new Map();
    each((r, g, b) => {
      const colour = (r << 16) | (g << 8) | b;
      many.set(colour, (many.get(colour) || 0) + 1);
    });
    const [[ground, most], ...others] = [...many].sort((one, other) => other[1] - one[1]).map(([rgb, n]) => [[rgb >> 16, (rgb >> 8) & 255, rgb & 255], n / all]);
    if (most < FLAT) return null;
    const front = inkOn(ground), second = others.find(([colour]) => colour.some((c, i) => Math.abs(c - front[i]) > ONE_SHADE));
    return second && second[1] > SECOND ? null : ground;
  };

  // What is behind each text on the screen: `grounds`, the colours with the part of the text that stands on each. `covered`:
  // the part that something lies over; `on_top`: nothing does, nor anything that does not show. `middle`: it was read where a
  // person reads it, or as near to that as the page lets it. `moved`: it is not where it was when the picture was taken, or not
  // as it was; or it is not the text that was measured any more: it has other words, they have faded, or a picture is to come
  // behind them. `coming`: they are clearer than they were, and not whole yet, or wait for it. `calm`: what `stirred` said before and after the picture, "" when that was not the same, and for how many ms.
  const readTexts = async (picture) => {
    const { texts } = asked;
    const before = calm, after = stirred(), ms = Math.min(calmFor(), performance.now() - scrolled);
    const shown = await opened(picture), pictures = picturesHere();
    const found = withAll((untouchable) => here.map(({ n, sought, lines, ink, opacity, as }) => {
      waiting.delete(n);
      const { el, needed, words, seen, turns } = texts[n], where = { n, needed, ink, turns, middle: !!sought || inMiddle(lines), coming: (ink[3] > seen + 0.02 && ink[3] < 0.98) || opacity < WAITING };
      const now = standing(n), faded = ink[3] < seen - 0.02;
      if (faded && !sought) waiting.add(n); // it may come when it is scrolled to
      if (!now || now.as !== as || now.words !== words || faded || pictures.some((one) => isBehind(one, texts[n], lines))) return { ...where, grounds: [], moved: true };
      const pieces = piecesOf(lines), wide = pieces.reduce((sum, { w }) => sum + w, 0);
      const parts = new Map();
      let covered = 0, onTop = true, veil = null;
      for (const piece of pieces) {
        const above = over(el, (piece.l + piece.r) / 2, (piece.t + piece.b) / 2, untouchable);
        onTop &&= !above;
        const ground = above === "covered" ? null : groundOf(piece, ink, shown);
        if (above === "covered") (covered += piece.w / wide), (veil = stays(cover));
        if (ground) parts.set(ground.join(), (parts.get(ground.join()) || 0) + piece.w / wide);
      }
      if (covered > 0.1 && !sought) waiting.add(n); // one under a bar at the edge of the screen may be free of it when it is scrolled to
      if (covered > 0.1 && !stays(el) && veils(veil)) for (const other of waiting) if (!stays(texts[other].el)) waiting.delete(other);
      return { ...where, grounds: [...parts].map(([colour, part]) => ({ colour: colour.split(",").map(Number), part })), covered, on_top: onTop };
    }));
    return { found, calm: before === after ? after : "", ms };
  };
  return { nextTexts, readTexts, putTextsBack, keepGrounds, nextOnAnother, stay, onceMore, canBeRead, alsoKnown, goesStraight };
}
