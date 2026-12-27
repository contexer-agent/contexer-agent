// What `world.py` puts beside `facts.js` into the JavaScript world of its own that it makes in a page: how to wait until
// the page stands still, how to tell that it is as it was, and how to tell what a state (the keyboard on a control, a dark
// screen) changed. Everything here only reads. What it does to the page is to scroll it, to end what moves, and, with a
// style sheet of its own, to hold what shows only while it is scrolled to and to switch transitions off while states are
// looked at.
//
// The world stays as long as the document, so what is kept here is there for the next call. The page cannot see it.
(facts, ground) => {
  "use strict";
  if (globalThis.contexer) return;

  const NOTHING_TO_SEE = new Set(["script", "style", "noscript", "template", "link", "meta", "head", "title", "base", "param", "source", "track", "datalist"]);
  // What a dev server or a query devtool lays over the page: as in facts.js, it is not the app's.
  const FOREIGN = "nextjs-portal, vite-error-overlay, astro-dev-toolbar, #webpack-dev-server-client-overlay, .tsqd-parent-container, [data-nextjs-toast]";
  const MOST = 6000; // elements, as measure.py: MAX_ELEMENTS

  // A form answers `form.children` with its field of that name, in this world too, and a loop over its parents that comes to
  // a field in it never ends. So an element that may be a form is not asked itself: the browser's own functions are called on
  // it. That is every element but one that was found by its name, and the root and the body of a page.
  const asks = (kind, name) => {
    const { get, value } = Object.getOwnPropertyDescriptor(kind.prototype, name);
    return get ? (el) => get.call(el) : (el, ...given) => value.apply(el, given);
  };
  const dom = {
    kind: asks(Node, "nodeType"), page: asks(Node, "ownerDocument"), text: asks(Node, "textContent"), holds: asks(Node, "contains"),
    parent: asks(Node, "parentElement"), above: asks(Node, "parentNode"), root: asks(Node, "getRootNode"), nodes: asks(Node, "childNodes"),
    tag: asks(Element, "localName"), attribute: asks(Element, "getAttribute"), attributes: asks(Element, "attributes"),
    matches: asks(Element, "matches"), find: asks(Element, "querySelector"), shadow: asks(Element, "shadowRoot"), slot: asks(Element, "assignedSlot"),
    children: asks(Element, "children"), next: asks(Element, "nextElementSibling"), previous: asks(Element, "previousElementSibling"),
    box: asks(Element, "getBoundingClientRect"), left: asks(Element, "scrollLeft"), top: asks(Element, "scrollTop"),
    scroll: asks(Element, "scrollTo"), show: asks(Element, "scrollIntoView"),
  };

  const wait = (ms) => new Promise((done) => setTimeout(done, ms));
  // Two frames: in the first the page's scripts hear of a new size, in the second what they made of it is there. A page
  // may never draw one, so it ends by itself.
  const frames = () => Promise.race([new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))), wait(500)]);
  const roots = (from) => [from, ...[...from.querySelectorAll("*")].flatMap((el) => (dom.shadow(el) ? roots(dom.shadow(el)) : []))];

  // -- what happens in the page ---------------------------------------------------------------------------------------

  // Everything a script writes into the page, and what loads: counted, so that a page in which nothing happened is not
  // waited for. Capturing, because a picture that has loaded tells nobody but itself.
  let happened = 0;
  const count = () => void happened++;
  const eyes = new MutationObserver(count);
  const watched = new WeakSet();
  const watch = () => {
    for (const root of roots(document)) {
      if (watched.has(root)) continue;
      watched.add(root);
      eyes.observe(root, { subtree: true, childList: true, attributes: true, characterData: true });
    }
  };
  for (const type of ["load", "error"]) document.addEventListener(type, count, true);
  document.fonts.addEventListener("loadingdone", count);
  // A rule that a script adds to a style sheet is no change of an element.
  const rules = () => {
    let all = 0;
    for (const sheet of [...document.styleSheets, ...document.adoptedStyleSheets]) {
      try {
        all += sheet.disabled ? 0 : 1 + sheet.cssRules.length;
      } catch { /* of another site: nobody adds to it from here */ }
    }
    return all;
  };
  const height = () => (document.scrollingElement || document.documentElement).scrollHeight;
  let then = { happened: 0, rules: 0, height: 0, state: "", at: 0, done: 0 };

  // Ends what moves: an animation that ends is ended, one that never does is taken off, as Playwright does for a
  // screenshot. How many there were.
  const still = () => {
    let ended = 0;
    for (const root of roots(document)) for (const moving of root.getAnimations()) {
      try {
        if (!(moving.timeline instanceof DocumentTimeline)) {
          // It follows the scroll, not the clock, so it stands still. One that hides a part until somebody scrolls to it is
          // taken off: a browser that does not know of such animations shows that part.
          const el = moving.timeline && moving.effect && moving.effect.target;
          if (el && unseen(getComputedStyle(el)) && furtherDown(el)) moving.cancel(), ended++;
          continue;
        }
        if (Number.isFinite(moving.effect.getComputedTiming().endTime)) moving.finish();
        else moving.cancel();
        ended++;
      } catch { /* its element is gone, or it cannot be ended: it is measured as it is */ }
    }
    return ended;
  };

  // -- what waits until somebody scrolls to it ------------------------------------------------------------------------

  // Many pages show a part only when it is scrolled to. From the top such a page is one screen and then nothing, and
  // most of it would never be measured. So what is there, further down, and cannot be seen is scrolled to once. A page
  // that has nothing of the kind is not scrolled.
  const REVEAL_MS = 3000, MOST_STEPS = 60, MOST_ROUNDS = 5; // for all widths together; a step takes 60 ms
  const unseen = (s) => s.visibility !== "visible" || s.opacity < 0.1 || /^inset\([^)]*\b100%/.test(s.clipPath);
  const up = (el) => dom.slot(el) || dom.parent(el) || (dom.above(el) && dom.above(el).host) || null; // with no parent, what is above is no element
  const furtherDown = (el) => {
    const box = dom.box(el);
    return box.width > 8 && box.height > 8 && box.bottom > innerHeight && box.left < innerWidth && box.right > 0;
  };
  const waiting = () => {
    const found = [];
    const look = (root) => {
      const walk = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
      const past = () => {
        for (;;) {
          const next = walk.nextSibling();
          if (next || !walk.parentNode()) return next;
        }
      };
      for (let el = walk.nextNode(), n = 0; el && n < MOST; n++) {
        const s = getComputedStyle(el), tag = dom.tag(el);
        let inside = s.display !== "none" && s.position !== "fixed" && tag !== "svg" && !NOTHING_TO_SEE.has(tag) && !dom.matches(el, FOREIGN);
        if (inside && unseen(s)) {
          inside = false;
          if (furtherDown(el) && (dom.text(el).trim() || dom.find(el, "img, svg, canvas, video, input, button"))) found.push(el);
        }
        if (inside && dom.shadow(el)) look(dom.shadow(el));
        el = inside ? walk.nextNode() : past();
      }
    };
    // Behind an open dialog nothing is to be seen, and to scroll there may close it.
    if (document.body && !document.querySelector(":modal")) look(document.body);
    return found;
  };
  const PINNED = ["opacity", "visibility", "transform", "translate", "scale", "clip-path", "filter"];
  // Shown is shown: a script that fades a part in may have been caught on the way, and no text is called pale for that.
  const heldAs = (looks) => PINNED.map((name, i) => `${name}:${name === "opacity" ? 1 : looks[i]}!important`).join(";");
  const looksOf = (el) => PINNED.map((name) => getComputedStyle(el).getPropertyValue(name));
  const scrolledTo = new WeakSet();
  let revealing = 0; // ms it took so far
  let unfinished = false; // some of them were not scrolled to
  let pins = null;
  // One that goes again as soon as it is off the screen is held as it was on it, by a style sheet no script hears of.
  const pin = (shown) => {
    const rules = [];
    for (const [el, looks] of shown) {
      if (dom.root(el) !== document || !unseen(getComputedStyle(el))) continue;
      const way = [];
      for (let n = el; n !== document.documentElement; n = dom.parent(n)) way.push(`:nth-child(${[...dom.children(dom.parent(n))].indexOf(n) + 1})`);
      rules.push(`${[":root", ...way.reverse()].join(">")}{${heldAs(looks)};transition:none!important;animation:none!important}`);
    }
    if (!rules.length) return;
    pins = pins || new CSSStyleSheet();
    pins.replaceSync([...pins.cssRules].map((rule) => rule.cssText).concat(rules).join("\n"));
    if (!document.adoptedStyleSheets.includes(pins)) document.adoptedStyleSheets = [...document.adoptedStyleSheets, pins];
  };
  // Whether anything had to be scrolled to. The page is at its top before and after.
  const reveal = async () => {
    const began = performance.now();
    const late = () => revealing + performance.now() - began > REVEAL_MS;
    const places = new Map(), shown = new Map();
    let steps = 0;
    for (let round = 0; ; round++) {
      // What was shown may hold more that waits, further down in it.
      let some = waiting().filter((el) => !scrolledTo.has(el));
      if (!some.length) break;
      if (round === MOST_ROUNDS || steps === MOST_STEPS || late()) {
        unfinished = true;
        break;
      }
      while (some.length && steps < MOST_STEPS && !late()) {
        steps++;
        for (let n = up(some[0]); n; n = up(n)) if (!places.has(n)) places.set(n, [dom.left(n), dom.top(n)]);
        dom.show(some[0], { block: "center", inline: "nearest", behavior: "instant" });
        await frames();
        still();
        const here = some.filter((el, i) => {
          const box = dom.box(el);
          return !i || (box.top >= innerHeight * 0.1 && box.bottom <= innerHeight * 0.85);
        });
        // What a script draws step by step is there when three frames show the same.
        for (let before = "", same = 0, tries = 0; tries < 60; tries++) {
          const now = here.map(looksOf).join();
          same = now === before ? same + 1 : 0;
          if (same === 2) break;
          before = now;
          await Promise.race([new Promise((done) => requestAnimationFrame(done)), wait(100)]);
          still();
        }
        for (const el of here) {
          scrolledTo.add(el);
          if (!unseen(getComputedStyle(el))) shown.set(el, looksOf(el));
        }
        some = some.filter((el) => !scrolledTo.has(el));
      }
      for (const [el, [left, top]] of places) if (dom.left(el) !== left || dom.top(el) !== top) dom.scroll(el, { left, top, behavior: "instant" });
      scrollTo({ left: 0, top: 0, behavior: "instant" });
      // Some come one after the other, by a clock: until nothing is written into the page any more.
      for (let i = 0, seen = -1; i < 8 && seen !== happened; i++) {
        seen = happened;
        await wait(130);
        still();
      }
      pin(shown);
    }
    if (steps) revealing += performance.now() - began;
    return steps > 0;
  };

  // Wait until the page stands still, and make it. A page in which nothing moves, loads or is written has been waited for
  // when it has drawn two frames; any other gets the time in which a script has answered a new size, and is stilled again.
  // `whole`: that time whatever happened, for a page that did move after all. Whether it took it.
  const settle = async (whole) => {
    const at = performance.now();
    scrollTo({ left: 0, top: 0, behavior: "instant" });
    const before = happened + eyes.takeRecords().length;
    watch();
    let loading = document.fonts.status === "loading";
    if (loading) await Promise.race([document.fonts.ready, wait(1500)]);
    await frames();
    if (document.fonts.status === "loading") {
      loading = true;
      await Promise.race([document.fonts.ready, wait(1500)]);
    }
    let moving = still();
    if (await reveal()) moving++;
    // One that waits until somebody scrolls to it is not on its way.
    const pictures = [...document.images].some((one) => !one.complete && one.loading !== "lazy");
    const slow = whole || loading || pictures || moving > 0 || happened + eyes.takeRecords().length > before;
    if (slow) {
      await wait(100);
      still();
      await frames();
      still();
    }
    eyes.takeRecords();
    then = { happened, rules: rules(), height: height(), state: state(false), at, done: performance.now() };
    return slow;
  };

  // Another number each time something was written, loaded or moved since it was asked before. What moved is ended.
  let quiet = { as: "", since: 0 };
  const stirred = () => {
    happened += still() + eyes.takeRecords().length;
    const as = `${happened} ${rules()}`;
    if (as !== quiet.as) quiet = { as, since: as === `${then.happened} ${then.rules}` ? then.done : performance.now() };
    return as;
  };
  // For how many ms nothing did.
  const calmFor = () => (stirred(), performance.now() - quiet.since);

  // Whether the page is another one than `settle` left: nothing that was measured since counts then. It is asked `after`
  // that many ms since the page was given its size, because some answer late.
  const moved = async (after) => {
    await wait(Math.max(0, after - (performance.now() - then.at)));
    const ended = still();
    if (!ended && !eyes.takeRecords().length && happened === then.happened && rules() === then.rules && height() === then.height) return false;
    const now = state(false);
    return !now || now !== then.state;
  };

  // -- the state of a page, in one short text ------------------------------------------------------------------------

  // An id that a library counts up is another one in the same page a moment later, and names nothing (facts.js: madeUp).
  const madeUp = /[:«»]|^(?:radix|headlessui|react-aria|mui|mantine|chakra|downshift|floating-ui|ember|ext-gen|yui|cdk|base-ui)\b|^_r_|\d{5}|^\d+$|[0-9a-f]{8}-[0-9a-f]{4}/i;
  const NOT_READ = new Set(["value", "nonce", "integrity"]);
  // What a canvas shows is in no element: 32 x 32 px of it.
  const drawnIn = (canvas) => {
    const small = document.createElement("canvas");
    small.width = small.height = 32;
    const brush = small.getContext("2d", { willReadFrequently: true });
    try {
      brush.drawImage(canvas, 0, 0, 32, 32);
      return brush.getImageData(0, 0, 32, 32).data.join();
    } catch {
      return String(Math.random()); // nobody can tell, so it is like no other
    }
  };

  // Two pages with the same text here look alike: the same elements in the same places with the same words and colours.
  //
  // Every word and number counts: "3 left" and "12 left" break their lines at other places, and a name in a finding is one
  // of them. Left out is what neither the facts nor a picture has: an id that a library counted up, a hidden field, a
  // script, a comment, how far the page was scrolled. What somebody typed is not read here either, only how long it is.
  //
  // `whole`: with the attributes of every element and with what is not shown, because another width may show it. Two
  // checks may end in the same page for one screen and not for another. '' for a page with too many elements to say.
  const state = (whole) => {
    let a = 0xdeadbeef, b = 0x41c6ce57, length = 0, visited = 0;
    const add = (text) => {
      for (let i = 0; i < text.length; i++) {
        const code = text.charCodeAt(i);
        a = Math.imul(a ^ code, 2654435761);
        b = Math.imul(b ^ code, 1597334677);
      }
      a = Math.imul(a ^ 31, 2654435761); // so that "ab", "c" is not "a", "bc"
      length += text.length + 1;
    };
    const round = (n) => Math.round(n * 10);
    const waiting = [[document.documentElement, true]];
    while (waiting.length) {
      const [el, above] = waiting.pop();
      const kind = dom.kind(el);
      if (kind === 3) {
        const text = el.data.trim();
        if (text) add(text);
        continue;
      }
      if (kind !== 1) continue;
      const tag = dom.tag(el);
      if (NOTHING_TO_SEE.has(tag) || dom.matches(el, FOREIGN) || (tag === "input" && el.type === "hidden")) continue;
      if (++visited > MOST) return "";
      const s = above ? getComputedStyle(el) : null;
      const shown = above && s.display !== "none";
      if (!shown && !whole) continue;
      add(shown ? `<${tag}` : `<-${tag}`);
      if (whole) {
        for (const { name, value } of dom.attributes(el)) {
          if (NOT_READ.has(name) || (name === "class" && !value.trim())) continue;
          add(`${name}=${name !== "class" && name !== "style" && !/^(?:href|src)/.test(name) && madeUp.test(value) ? "~" : value}`);
        }
      }
      if (shown) {
        const box = dom.box(el);
        add([round(box.left + scrollX), round(box.top + scrollY), round(box.width), round(box.height), s.color, s.backgroundColor, s.backgroundImage, s.borderTopColor, s.opacity, s.visibility, s.boxShadow, s.fontSize].join());
      }
      if (/^(?:input|textarea|select)$/.test(tag)) add(`${el.checked} ${el.indeterminate} ${el.selectedIndex} ${(el.value || "").length}`);
      if (tag === "img") add(`${el.currentSrc} ${el.complete && el.naturalWidth}`);
      if (tag === "dialog") add(`${el.matches(":modal")}`);
      if (tag === "canvas" && shown) add(drawnIn(el));
      // What the app's own frames show is in the facts too. One that is shut off (`sandbox`) is measured all the same, and
      // cannot be read from here: nobody can tell, so it is like no other.
      if (whole && tag === "iframe" && shown) {
        const root = el.contentDocument && el.contentDocument.documentElement;
        if (root) waiting.push([root, true]);
        else if (el.hasAttribute("srcdoc")) add(String(Math.random()));
      }
      if (el === dom.page(el).activeElement) add("active");
      const root = dom.shadow(el);
      const inside = tag === "svg" || tag === "textarea" ? [] : (root ? [...root.childNodes, ...dom.nodes(el)] : dom.nodes(el));
      if (tag === "svg" && whole) add(el.innerHTML);
      for (let i = inside.length - 1; i >= 0; i--) waiting.push([inside[i], shown]);
    }
    a = Math.imul(a ^ (a >>> 16), 2246822507) ^ Math.imul(b ^ (b >>> 13), 3266489909);
    b = Math.imul(b ^ (b >>> 16), 2246822507) ^ Math.imul(a ^ (a >>> 13), 3266489909);
    return `${innerWidth}x${innerHeight} ${length} ${(a >>> 0).toString(36)} ${(b >>> 0).toString(36)}`;
  };
  // The page as a check left it, before anything is done to it but ending what moves and showing what waits to be scrolled
  // to: how far a check had scrolled is no other state of the page.
  const found = async () => {
    scrollTo({ left: 0, top: 0, behavior: "instant" });
    watch();
    still();
    await reveal();
    return state(true);
  };

  // -- another state of the page: a pointer on it, the keyboard, a dark screen --------------------------------------

  // Without transitions a state is there as soon as it is asked for, and no script of the page hears of one. A sheet of
  // this kind is in no element, so no script hears of it either. A page that insists on its own is stilled where it is read.
  let calm = null;
  const calmed = new Set();
  const withoutTransitions = (on) => {
    if (!calm) {
      calm = new CSSStyleSheet();
      calm.replaceSync("*,::before,::after{transition:none!important}");
    }
    for (const root of on ? roots(document) : calmed) {
      const others = root.adoptedStyleSheets.filter((sheet) => sheet !== calm);
      root.adoptedStyleSheets = on ? [...others, calm] : others;
    }
    if (on) for (const root of roots(document)) calmed.add(root);
    else calmed.clear();
  };
  // What a page that insists tells its scripts of a transition stops here.
  let deaf = false;
  const calmly = (on) => {
    // The page goes back to how it stood while transitions are still held. When the state it was drawn in and what holds
    // them go in one step, the way back is a transition of the page's own.
    if (!on) void document.documentElement.getBoundingClientRect();
    deaf = on;
    withoutTransitions(on);
  };
  const swallow = (event) => void (deaf && event.stopImmediatePropagation());
  for (const type of ["transitionrun", "transitionstart", "transitionend", "transitioncancel"]) addEventListener(type, swallow, true);

  // The colours of the page once nothing in it moves, by the place of each element: `/html1/body1/main1`. A page that is
  // drawn anew for a dark screen has other elements in the same places, and one more at its end is no other colour.
  const colours = () => {
    still();
    const found = new Map(), places = new Map(), alike = new Map();
    const all = document.body ? [document.documentElement, document.body, ...document.body.querySelectorAll("*")].slice(0, 1500) : [];
    for (const el of all) {
      const kind = `${places.get(dom.parent(el)) || ""}/${dom.tag(el)}`, nth = (alike.get(kind) || 0) + 1, place = kind + nth;
      alike.set(kind, nth);
      places.set(el, place);
      const s = getComputedStyle(el);
      found.set(place, `${s.color}${s.backgroundColor}${s.borderTopColor}${s.backgroundImage === "none" ? "" : s.backgroundImage}${s.filter === "none" ? "" : s.filter}`);
    }
    return found;
  };
  let light = new Map(), dark = null; // `dark`: of those places alone that have other colours in it
  const asLight = () => {
    withoutTransitions(true);
    [light, dark] = [colours(), null];
  };
  // Whether the page has colours of its own for a dark screen. It is asked when the page was told of the dark, once more when
  // it was told of the light again, and of the dark again (states.py: answers_dark): what changes by itself, a title that
  // goes through the colours, is not as it was then. A script is told of it in the frame after the styles were read anew.
  const answersDark = async () => {
    void getComputedStyle(document.documentElement).color;
    if (document.scripts.length) await Promise.race([new Promise((done) => requestAnimationFrame(() => setTimeout(done))), wait(500)]);
    const isDark = matchMedia("(prefers-color-scheme: dark)").matches, now = colours();
    if (dark) dark = new Map([...dark].filter(([place, had]) => now.get(place) === (isDark ? had : light.get(place))));
    else dark = new Map([...now].filter(([place, has]) => isDark && light.has(place) && light.get(place) !== has));
    return dark.size > 0;
  };

  // -- the keyboard on a control ---------------------------------------------------------------------------------------

  // What is painted of an element and what lies on it. An outline or a shadow in no colour is none, which is how a page
  // takes the browser's ring away and thinks of who set colours of their own (`outline: 2px solid transparent`).
  const none = (css) => !css || css === "none" || /^(?:rgba\([^)]*,\s*0\)|[a-z]+\([^)]*\/\s*0\)|transparent)/.test(css); // `rgb(0, 0, 0)` is black
  const shadow = (css) => {
    const layers = css === "none" ? [] : css.split(/,\s*(?=(?:rgb|hsl|color|ok|lab|lch|#|inset))/);
    return layers.filter((layer) => !none(layer) && /[1-9]/.test(layer.replace(/^(?:inset\s+)?[a-z]+\([^)]*\)/, ""))).join();
  };
  // What moves with the keyboard on it shows that it is there. The movement itself was ended (`still`), and a short one is
  // over by now, so what counts is that the styles ask for another one than before. One that takes no time is none.
  const moves = (s) => (s.animationName === "none" || !/[1-9]/.test(s.animationDuration) ? "" : `${s.animationName} ${s.animationDuration} ${s.animationPlayState}`);
  const painted = (s) =>
    [
      moves(s),
      s.outlineStyle === "none" || parseFloat(s.outlineWidth) === 0 || none(s.outlineColor) ? "" : `${s.outlineStyle} ${s.outlineWidth} ${s.outlineColor} ${s.outlineOffset}`,
      shadow(s.boxShadow), shadow(s.textShadow), s.backgroundColor, s.backgroundImage, s.backgroundPosition, s.backgroundSize, s.color, s.webkitTextFillColor, s.fill, s.stroke, s.strokeWidth,
      ...["Top", "Right", "Bottom", "Left"].map((side) => (s[`border${side}Style`] === "none" ? "" : `${s[`border${side}Style`]} ${s[`border${side}Width`]} ${s[`border${side}Color`]}`)),
      s.textDecorationLine === "none" ? "" : `${s.textDecorationLine} ${s.textDecorationColor} ${s.textDecorationThickness} ${s.textUnderlineOffset}`,
      s.opacity, s.visibility, s.display, s.transform, s.translate, s.scale, s.rotate, s.filter, s.fontWeight, s.fontStyle, s.fontSize, s.letterSpacing, s.clipPath, s.borderRadius, s.width, s.height, s.content,
    ].join("|");
  const labelsOf = (el) => (dom.tag(el) === "form" ? [] : el.labels || []); // a form has none, but maybe a field of that name
  // `el` with everything in it, what is around it up to the page, and what stands beside it: `input:focus + .box`,
  // `.field:focus-within`, the label of a box to tick. Not another control that is tried at the same time, nor its parts.
  const around = (el, others) => {
    const near = new Set();
    const take = (one, most, room = 120) => {
      if (near.size > room || others.some((other) => other !== el && other !== one && dom.holds(other, one)) || (one !== el && others.includes(one))) return;
      near.add(one);
      const root = dom.shadow(one);
      for (const inside of [...(root ? root.children : dom.children(one))].slice(0, most)) if (!others.includes(inside) || inside === el) take(inside, most, room);
    };
    take(el, 40);
    for (const label of labelsOf(el)) take(label, 20);
    for (let n = el, i = 0; n && n !== document.body && n !== document.documentElement; n = up(n), i++) {
      near.add(n);
      if (i < 3) for (let next = dom.next(n), j = 0; next && j < 6; next = dom.next(next), j++) take(next, 10);
    }
    // What stands before it is lit by the box around both: `.field:focus-within .mark`. It has room of its own, so that
    // nothing named above is left out for it. What holds another control that is tried is lit by that one.
    for (let n = el, i = 0; i < 3 && n && n !== document.body; n = up(n), i++) {
      for (let one = dom.previous(n), j = 0; one && j < 6; one = dom.previous(one), j++) {
        if (!others.some((other) => dom.holds(one, other))) take(one, 10, 160);
      }
    }
    // What the browser draws around a box to tick that nobody sees is not seen either.
    const box = dom.box(el), s = getComputedStyle(el);
    if (s.opacity < 0.05 || box.width < 3 || box.height < 3 || /^rect\(/.test(s.clip) || /^inset\((?:50|100)%/.test(s.clipPath)) near.delete(el);
    return [...near];
  };
  const pictureOf = (some) => some.map((el) => [null, "::before", "::after"].map((part) => painted(getComputedStyle(el, part))).join("/")).join("\n");

  let tried = []; // the controls the keyboard is said to be on, each with what is near it and how that looked
  const beforeFocus = () => {
    const some = globalThis.contexer.kept.focus;
    tried = some.map((el) => ({ el, near: around(el, some) }));
    for (const one of tried) one.looked = pictureOf(one.near);
  };
  // Which of them look as they did. One that the browser did not take for one with the keyboard on it is not among them.
  const lookTheSame = () => {
    still();
    return tried.flatMap((one, i) => (dom.matches(one.el, ":focus-visible") && pictureOf(one.near) === one.looked ? [i] : []));
  };

  // Where each of them stands as steps from <html>, for the page's own world: -1 leads into a shadow root.
  const waysTo = (some) => some.map((i) => {
    const steps = [];
    for (let n = tried[i].el; n !== document.documentElement; ) {
      const parent = dom.parent(n), root = parent ? null : dom.above(n);
      if (!parent && !(root && root.host)) return null;
      steps.push([...(parent ? dom.children(parent) : root.children)].indexOf(n));
      if (!parent) steps.push(-1);
      n = parent || root.host;
    }
    return steps.reverse();
  });

  // The controls of `wanted` that are on the screen now, with the part of the screen that is looked at for each: the
  // control, its labels and what stands beside it, and 12 px more, which is further out than a ring is drawn. When none is,
  // the first of them is scrolled to.
  const onScreen = (wanted) => {
    const seen = () =>
      wanted.flatMap((i) => {
        const { el } = tried[i];
        const boxes = [el, ...labelsOf(el), dom.next(el)].filter(Boolean).map((one) => dom.box(one));
        const own = boxes[0];
        const near = boxes.filter((box) => box.width && box.height && Math.abs(box.top - own.top) < 60 && box.left - own.right < 60 && own.left - box.right < 60 && box.width < 900);
        const l = Math.min(own.left, ...near.map((box) => box.left)) - 12, t = Math.min(own.top, ...near.map((box) => box.top)) - 12;
        const r = Math.max(own.right, ...near.map((box) => box.right)) + 12, b = Math.max(own.bottom, ...near.map((box) => box.bottom)) + 12;
        if (own.left < 0 || own.top < 0 || own.right > innerWidth || own.bottom > innerHeight) return [];
        const x = Math.max(0, Math.floor(l)), y = Math.max(0, Math.floor(t));
        return [{ i, x, y, w: Math.min(innerWidth, Math.ceil(r)) - x, h: Math.min(innerHeight, Math.ceil(b)) - y }];
      });
    const now = seen();
    if (now.length || !wanted.length) return now;
    dom.show(tried[wanted[0]].el, { block: "center", inline: "center", behavior: "instant" });
    return seen();
  };
  // Of which `parts` two pictures of the screen show the same, to the last pixel.
  const samePixels = async ({ before, after, parts }) => {
    const read = async (picture) => {
      const bytes = Uint8Array.from(atob(picture), (one) => one.charCodeAt(0));
      const image = await createImageBitmap(new Blob([bytes], { type: "image/png" }));
      const paper = new OffscreenCanvas(image.width, image.height);
      const brush = paper.getContext("2d", { willReadFrequently: true });
      brush.drawImage(image, 0, 0);
      return { brush, scale: image.width / innerWidth };
    };
    const [one, two] = [await read(before), await read(after)];
    return parts.filter(({ x, y, w, h }) => {
      const data = ({ brush, scale }) => new Uint32Array(brush.getImageData(x * scale, y * scale, Math.max(1, w * scale), Math.max(1, h * scale)).data.buffer);
      const first = data(one), second = data(two);
      return first.every((pixel, i) => pixel === second[i]);
    }).map(({ i }) => i);
  };

  // -- where the page leads ----------------------------------------------------------------------------------------------

  // Every link with what it is called, those that are shown first. `acts`: it is written as more than a way to a page. A
  // script or a library answers the click (`onclick`, htmx, Rails, Turbo, Livewire, Alpine and their like), it is a file, it
  // opens another window, or it is what sends the form it stands in.
  const ACTS = /^on|^(?:data-)?hx-|^@|(?:^|[-:])(?:click|submit|method|confirm|remote|ajax|action|disable-with)(?:[.:]|$)/;
  const sends = (el) => {
    const form = el.closest("form");
    if (!form) return false;
    // A page can be one form, with its links in it: ASP.NET writes such pages. What sends that is a button.
    const to = dom.attribute(form, "action"), post = dom.attribute(form, "method");
    if (to !== null && URL.canParse(to, document.baseURI) && new URL(to, document.baseURI).href === el.href) return true;
    return /^\s*post\s*$/i.test(post || "") && !dom.find(form, "button:not([type=button], [type=reset]), input[type=submit], input[type=image]");
  };
  const links = () => {
    const base = document.querySelector("base[target]");
    const elsewhere = (el) => !/^(?:_self|_top|_parent)?$/i.test(el.getAttribute("target") ?? (base ? base.getAttribute("target") : ""));
    const said = (el) => ["aria-label", "title", "alt"].map((name) => dom.attribute(el, name) || "").join(" ");
    const read = (el) => ({
      href: String(el.href || "").slice(0, 2000),
      name: [el.textContent, said(el), ...[...el.querySelectorAll("[aria-label], [title], [alt]")].slice(0, 20).map(said)].join(" ").replace(/\s+/g, " ").trim().slice(0, 400),
      acts: el.hasAttribute("download") || elsewhere(el) || sends(el) || [...el.attributes].some(({ name }) => ACTS.test(name)),
    });
    const all = roots(document).flatMap((root) => [...root.querySelectorAll("a[href], area[href]")]).filter((el) => typeof el.href === "string").slice(0, 2000);
    const shown = all.filter((el) => el.checkVisibility());
    return [...shown, ...all.filter((el) => !el.checkVisibility())].map(read);
  };

  // What scrolls around the frames of the page: a control in one is scrolled to, and that moves the page as well.
  let places = [];
  const keepPlaces = () => {
    places = [];
    for (const frame of document.querySelectorAll("iframe, frame")) for (let n = up(frame); n; n = up(n)) places.push([n, dom.left(n), dom.top(n)]);
  };
  const putBack = () => {
    for (const [el, left, top] of places) if (dom.left(el) !== left || dom.top(el) !== top) dom.scroll(el, { left, top, behavior: "instant" });
  };

  globalThis.contexer = {
    unread: new Map(), // by width and scheme: the texts `facts.js` could not judge (`ground.js`)
    settle, moved, found, still, links, keepPlaces, putBack,
    asLight, answersDark, calm: calmly, beforeFocus, lookTheSame, waysTo, onScreen, samePixels,
    ...ground({ dom, up, roots, frames, stirred, calmFor, unseen }),
    stirred,
    facts,
    look: async ({ whole, ...options }) => ({ slow: await settle(whole), seen: await facts(options), unfinished, scrolled: revealing > 0 }),
  };
}
