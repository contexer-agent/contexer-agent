// Which block of a page is "the row called X under the heading Y", and what on the page belongs to it.
//
// A selector engine for Playwright; `rows.py` registers it and asks it. Every question has three answers: yes, no, and
// "the page does not tell". The third is given when the page can be read in two ways, because a check that is told
// where a row is must be told the truth: another row's value would prove a change that never happened.
//
// A list is one block drawn again and again, so a row is known by the blocks like it beside it. From that follows what
// each answer needs:
//
//  one      One heading in sight says Y, and it is the last one before the row, with nothing between them that may begin
//           another list. X is the first thing the row says, labels aside. Behind another name it is a detail ("Ann Lee",
//           whose manager is "Bo Chan"), and behind a title the block is a group that has only this row ("Day 1", and in
//           it "Squats"). No second row may say X.
//  yes      The target is in the smallest block around X that has another beside it which MAY be a row.
//  no       The target is in a block that SURELY is another row, and nothing but rows is in that list. After a step: in a block
//           that was one before it, when the list still has the same names and no other block.
//  missing  The list is there, all of it, no row of it may hold rows itself, no line of it says X, and no control beside it
//           may bring more rows.
//
// The answer "one" comes with what its list said then. A caller that gives it back asks what became of that row, and the
// other rows tell: all of them are there, it is not, and the controls are set as they were (missing), or a form that shows
// what the row said stands where it stood (one).
//
// Everything else is not told. Nothing here depends on where things are on the screen or on the language of the page,
// and nothing is written to it.
(() => {
  const ITEM = "li,tr,article,[role=listitem],[role=row],[role=article],[role=treeitem]";
  const CELL = "td,th,[role=cell],[role=gridcell],[role=columnheader],[role=rowheader]";
  const BLOCK =
    "section,aside,nav,main,dialog,details,fieldset,[role=region],[role=complementary],[role=navigation],[role=main]," +
    "[role=dialog],[role=alertdialog],[role=tabpanel]";
  const CONTROL =
    "button,a[href],input:not([type=hidden]),select,textarea,summary,[role=button],[role=link],[role=checkbox]," +
    "[role=switch],[role=tab],[role=menuitem],[role=textbox],[role=combobox],[role=radio]";
  const FIELD =
    "input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit]),textarea,select";
  const HEAD = ["h1", "h2", "h3", "h4", "h5", "h6"].map((tag) => `${tag}:not([role])`).join(",") + ",[role=heading]";
  const LINE = "div,p,li,dt,dd,h1,h2,h3,h4,h5,h6,[role=heading]"; // begins a line of its own in plain HTML
  const NO_TEXT = "script,style,noscript,template,option,optgroup,datalist,title";
  const OVER = "dialog,[role=dialog],[role=alertdialog],[aria-modal=true],[role=menu],[role=listbox],[role=tooltip]";
  const OPENS = "summary,[aria-expanded]:not([aria-haspopup])"; // opens and closes a part of the page, and is its title
  const LIST = "ul,ol,table,[role=list],[role=table],[role=grid]";
  const APART = "nav,aside,footer,[role=navigation],[role=complementary],[role=contentinfo]";
  const LIVE = "[role=status],[role=alert],[role=log],[aria-live]"; // what the app says while it works
  const LABELLED = `:is(${ITEM},[role=group],section,div)[aria-label]`;

  // -- asking the page ------------------------------------------------------------------------------------------------
  // The engine runs in a world of its own: a page that replaced Array.prototype or document.querySelector changed its
  // own copy. One thing reaches in here all the same. A field called "children" makes `form.children` that field, and an
  // image called "body" makes `document.body` that image. So every element is asked through its prototype.
  const getter = (proto, name) => {
    const { get } = Object.getOwnPropertyDescriptor(proto, name);
    return (node) => get.call(node);
  };
  const method = (proto, name) => {
    const run = proto[name];
    return (node, ...given) => run.apply(node, given);
  };
  const parentOf = getter(Node.prototype, "parentElement");
  const nodesOf = getter(Node.prototype, "childNodes");
  const textOf = getter(Node.prototype, "textContent");
  const tagOf = getter(Element.prototype, "localName");
  const nextOf = getter(Element.prototype, "nextElementSibling");
  const previousOf = getter(Element.prototype, "previousElementSibling");
  const shadowOf = getter(Element.prototype, "shadowRoot");
  const elementsOf = getter(Element.prototype, "children");
  const bodyOf = getter(Document.prototype, "body");
  const fieldOf = getter(HTMLLabelElement.prototype, "control");
  const contains = method(Node.prototype, "contains");
  const order = method(Node.prototype, "compareDocumentPosition");
  const rootOf = method(Node.prototype, "getRootNode");
  const attr = method(Element.prototype, "getAttribute");
  const is = method(Element.prototype, "matches");
  const closest = method(Element.prototype, "closest");
  const visible = method(Element.prototype, "checkVisibility");
  const inElement = method(Element.prototype, "querySelectorAll");
  const inShadow = method(DocumentFragment.prototype, "querySelectorAll");
  const find = (el, selector) => Array.from((el.nodeType === Node.ELEMENT_NODE ? inElement : inShadow)(el, selector));
  const childrenOf = (el) => Array.from(elementsOf(el));
  const byId = (id) => Document.prototype.getElementById.call(document, id);
  const page = () => bodyOf(document);
  const before = (a, b) => !!(order(a, b) & Node.DOCUMENT_POSITION_FOLLOWING) && !contains(a, b); // a ends before b begins
  const displayOf = (el) => getComputedStyle(el).display;

  // What was worked out for an element is kept for the length of one question: the page cannot change under it.
  const forgets = [];
  function once(work) {
    let kept = new WeakMap();
    forgets.push(() => (kept = new WeakMap()));
    return (el) => {
      if (!kept.has(el)) kept.set(el, work(el));
      return kept.get(el);
    };
  }
  // A part that is folded by its style alone: it may have no height, and what is higher is cut off.
  const isFolded = once((el) => {
    const { maxHeight, overflowY } = getComputedStyle(el), parent = parentOf(el);
    return (maxHeight === "0px" && /hidden|clip/.test(overflowY)) || (!!parent && isFolded(parent));
  });
  // An element with `display: contents` has no box of its own: the one around it says whether it is in sight.
  const isShown = once((el) => {
    let boxed = el;
    while (boxed && displayOf(boxed) === "contents") boxed = parentOf(boxed);
    return !!boxed && visible(boxed, { visibilityProperty: true }) && !isFolded(boxed);
  });
  const isIn = (blocks, el) => blocks.some((block) => contains(block, el));
  function childAround(parent, el) {
    let child = el;
    while (parentOf(child) !== parent) child = parentOf(child);
    return child;
  }
  function around(a, b) {
    let el = parentOf(a);
    while (!contains(el, b)) el = parentOf(el);
    return el;
  }
  // The tags from `root` down to `el`, and which cell of a table row: two rows say the same thing at the end of the same way.
  function way(root, el) {
    const tags = [], stepTo = (n) => (is(n, CELL) ? `cell ${childrenOf(parentOf(n)).indexOf(n)}` : tagOf(n));
    for (let n = el; n && n !== root; n = parentOf(n)) tags.unshift(stepTo(n));
    return tags.join(">");
  }
  const classesOf = (el) => (attr(el, "class") || "").split(/\s+/).filter(Boolean);
  const lookOf = (el) => [tagOf(el), ...classesOf(el), attr(el, "style") || ""].join(" ");
  // One template gives its blocks one class, and a row's state may add another.
  function sharesClass(a, b) {
    const mine = classesOf(a), theirs = classesOf(b);
    return mine.length ? mine.some((name) => theirs.includes(name)) : !theirs.length;
  }
  // Whether two blocks beside each other are marked as things of one kind ("slot taken", "slot free"). A class that is
  // around them or in them too ("flex") says how a thing looks and not what it is.
  function isOfKind(a, b) {
    if (attr(a, "class") && attr(a, "class") === attr(b, "class")) return true;
    const hasIn = (el, name) => find(el, `.${CSS.escape(name)}`).length > 0;
    const isStyle = (name) => classesOf(parentOf(a)).includes(name) || hasIn(a, name) || hasIn(b, name);
    return classesOf(a).some((name) => classesOf(b).includes(name) && !isStyle(name));
  }

  // -- words ----------------------------------------------------------------------------------------------------------
  const straight = (text) => text.replace(/[\u00ad\u200b]/g, "").replace(/[\u2018\u2019]/g, "'").replace(/[\u201c\u201d]/g, '"');
  const clean = (text) => straight(text || "").replace(/\s+/g, " ").trim();
  // The same words in signs that look alike are one text: an accent of its own, a dash, a hyphen or a space that does not
  // break the line, marks that nobody sees.
  const alike = (text) => text.normalize("NFKC").replace(/[\p{Cf}\ufe00-\ufe0f]/gu, "").replace(/[\p{Pd}\u2212]/gu, "-");
  const norm = (text) => clean(alike(text || "")).toLowerCase();
  const isSentence = (text) => text.split(" ").length > 4 || /[^.][.!?]$/.test(text); // "Loading..." is none
  const withoutNumbers = (text) => text.replace(/\d[\d.,:/%-]*/g, "#");
  // Words, and not an amount, a time or a sign. Of a name that has no word itself ("1042"), any text may be another.
  const SIGN_IS_WORD = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]/u;
  const hasWord = (text) => /\p{L}{3}|^\p{L}{2}/u.test(text) || SIGN_IS_WORD.test(text);
  const hasLetter = (text) => /\p{L}/u.test(text);
  const isNameLike = (text, name) => !hasWord(name) || hasWord(text);
  // The initials of a name, two or more: one letter is as well the title over all names that begin with it.
  const isInitials = (text, name) => text.length > 1 && name.split(" ").map((word) => word[0]).join("").startsWith(text);
  // Whether `text` says `name` with more around it: "Car loan (deleted)", but not "Car loans".
  function mentions(text, name) {
    const isWord = (sign) => /[\p{L}\d]/u.test(sign || "");
    for (let at = text.indexOf(name); at >= 0; at = text.indexOf(name, at + 1)) {
      const isCut = (edge, outside) => isWord(name.at(edge)) && isWord(outside);
      if (!isCut(0, text[at - 1]) && !isCut(-1, text[at + name.length])) return true;
    }
    return false;
  }

  // Whether a leaf can be the name of something else than `name`.
  const isOther = (l, name) => isNameLike(l.text, name) && !mentions(l.text, name);

  function kindOf(el) {
    const role = attr(el, "role");
    if (role) return role;
    const tag = tagOf(el);
    if (tag !== "input") return { a: "link", summary: "button", select: "combobox", textarea: "textbox" }[tag] || tag;
    const type = (attr(el, "type") || "text").toLowerCase();
    if (["button", "submit", "reset"].includes(type)) return "button";
    if (["checkbox", "radio"].includes(type)) return type;
    return type === "number" ? "spinbutton" : "textbox";
  }
  // What a control is called. The value of a field is not read: it is what someone typed.
  function nameOf(el) {
    const ids = (attr(el, "aria-labelledby") || "").split(/\s+/).filter(Boolean);
    const by = ids.map(byId).filter(Boolean).map(textOf).join(" ");
    const isField = ["input", "select", "textarea"].includes(tagOf(el));
    const labels = isField ? Array.from(el.labels || [], textOf).join(" ") || attr(el, "placeholder") : "";
    const own = !isField ? textOf(el) : kindOf(el) === "button" ? el.value : labels;
    return clean(by) || clean(attr(el, "aria-label")) || clean(own) || clean(attr(el, "title"));
  }

  // -- what a person reads --------------------------------------------------------------------------------------------
  // Each run of text and each control of the page in order, and which of them are in which element. It is read once for
  // each question, so that a question about a long list costs one walk and not one for each row.
  let all, ranges;
  const isText = (l) => l.kind === "text";
  // Whether a text is the label of a field: it names that field, and no row and no list.
  function isLabel(l) {
    const label = closest(l.el, "label");
    return label instanceof HTMLLabelElement && !!fieldOf(label);
  }
  const isWords = (l) => isText(l) || l.kind === "link"; // what can be a name
  const leaves = once((el) => (ranges.has(el) ? all.slice(...ranges.get(el)) : []));
  function readPage() {
    all = [];
    ranges = new WeakMap();
    let glued = null; // the element whose text the next one goes on with, as in "<mark>Ca</mark>r loan"
    const add = (el, kind, said, more) => all.push({ el, kind, said: clean(said), text: norm(said), at: all.length, ...more });
    const breakLine = () => (glued = null);
    function visit(el) {
      const start = all.length, isInline = ["inline", "contents"].includes(displayOf(el)), isControl = is(el, CONTROL);
      if (!isInline || isControl) breakLine();
      if (isControl) add(el, kindOf(el), nameOf(el), { seen: is(el, FIELD) ? "" : norm(textOf(el)) });
      else if (is(el, "img[alt]") && norm(attr(el, "alt"))) add(el, "text", attr(el, "alt"));
      if (!isControl || isCard(el)) visitNodes(el);
      if (!isInline || isControl) breakLine();
      ranges.set(el, [start, all.length]);
    }
    function visitNodes(el) {
      let run = "";
      const endRun = () => {
        const isOneText = !!glued && (contains(glued, el) || contains(el, glued)); // two <span> side by side are two texts
        if (norm(run)) add(el, "text", run, { isGlued: isOneText && !/^\s/.test(run) });
        if (run) glued = norm(run) && !/\s$/.test(run) ? el : null;
        run = "";
      };
      for (const node of nodesOf(el)) {
        if (node.nodeType === Node.TEXT_NODE) run += node.nodeValue;
        if (node.nodeType !== Node.ELEMENT_NODE || is(node, NO_TEXT)) continue;
        endRun();
        if (tagOf(node) === "br") breakLine();
        else if (isShown(node)) visit(node);
      }
      endRun();
    }
    visit(page());
  }
  // A link or button with several texts in it is a card, and its texts are read one by one.
  function isCard(el) {
    if (!is(el, "a,button,summary,[role=button],[role=link]")) return false;
    const hasText = (n) => Array.from(nodesOf(n)).some((t) => t.nodeType === Node.TEXT_NODE && t.nodeValue.trim());
    return find(el, "*").filter(hasText).length > 1;
  }
  // What lies over the page or announces something is no part of it: a toast says a name too. What holds the heading
  // that was asked for is the page itself.
  const isOver = once((el) => is(el, `${OVER},${LIVE}`) || getComputedStyle(el).position === "fixed");
  function isAnnounced(el, head) {
    for (let n = el; n && n !== page() && !(head && contains(n, head)); n = parentOf(n)) if (isOver(n)) return true;
    return false;
  }

  // -- the name -------------------------------------------------------------------------------------------------------
  const tight = (text) => text.replace(/ (?=[.,;:!?)])/g, "");
  // "Item 1" with "0" right behind it is "Item 10".
  const goesOn = (l) => !!l && l.isGlued && /^[\p{L}\d]|^[.,]\d/u.test(l.text);

  // The texts of `list` from the one at `i` on that say `name` together, or null: "Atorvastatin" "20 mg". What is written
  // on a link says its name, whatever its label adds.
  function runSaying(list, i, name) {
    if (list[i].seen === name) return [list[i]];
    if (goesOn(list[i])) return null;
    let said = "";
    for (let j = i; j < Math.min(list.length, i + 6); j++) {
      if (j > i && !(isText(list[i]) && isText(list[j]))) return null;
      said = `${said}${j === i || list[j].isGlued ? "" : " "}${list[j].text}`;
      if (tight(said) === tight(name)) return goesOn(list[j + 1]) ? null : list.slice(i, j + 1);
      if (said.length > name.length + 2) return null;
    }
    return null;
  }
  // The places in `scope` that say `name`: the smallest element around it, and the texts that say it. They stand in one line:
  // "Anna" and below it "Maria" are two people, and in two rows of a table half a name is in each.
  function placesSaying(scope, name) {
    const list = leaves(scope), places = [];
    list.forEach((_, i) => {
      const run = runSaying(list, i, name);
      if (!run || new Set(run.map((l) => closest(l.el, `${ITEM},${LINE}`))).size > 1) return;
      let el = run[0].el;
      while (!run.every((l) => contains(el, l.el))) el = parentOf(el);
      places.push({ el, run, name });
    });
    const labelled = find(scope, LABELLED).filter((el) => norm(attr(el, "aria-label")) === name && isShown(el));
    return places.concat(labelled.map((el) => ({ el, run: [], name })));
  }

  const placeOf = (l) => ({ el: l.el, run: [l], name: l.text });

  // -- likeness -------------------------------------------------------------------------------------------------------
  // The fixed words and the controls of a block: what two rows of one list share. The name and numbers are left out.
  const asPart = (l) => ({ kind: l.kind, text: withoutNumbers(l.text) });
  const partsOf = (el, run) => leaves(el).filter((l) => !run.includes(l)).map(asPart);
  const shapeOf = once((el) => leaves(el).map((l) => ({ kind: "text", text: `${l.kind}:${way(el, l.el)}` })));
  function isSamePart(a, b) {
    if (a.kind !== b.kind) return false;
    if (a.text === b.text) return true;
    if (isText(a)) return false;
    const [first, last] = ends(a.text), [otherFirst, otherLast] = ends(b.text);
    return (!!first && first === otherFirst) || (!!last && last === otherLast); // "Delete Car loan", "Delete Student loan"
  }
  function ends(text) {
    const words = text.split(" ").filter((word) => word.length > 2);
    return [words[0], words[words.length - 1]];
  }
  function countShared(a, b) {
    const left = b.slice();
    let count = 0;
    for (const x of a) {
      const i = left.findIndex((y) => isSamePart(x, y));
      if (i < 0) continue;
      left.splice(i, 1);
      count++;
    }
    return count;
  }
  function likeness(a, b) {
    const count = countShared(a, b);
    return count / (a.length + b.length - count || 1);
  }
  // Whether two blocks come from one template: they share most of the smaller one, or something and nearly all of the
  // markup. Rows that only say a name have nothing but the markup.
  function areAlike(el, sibling, run) {
    if (!sharesClass(el, sibling)) return false;
    const mine = partsOf(el, run), theirs = partsOf(sibling, []);
    if (!mine.length) return likeness(shapeOf(el), shapeOf(sibling)) === 1;
    const count = countShared(mine, theirs);
    return count > 0 && (count * 2 > Math.min(mine.length, theirs.length) || likeness(shapeOf(el), shapeOf(sibling)) > 0.75);
  }

  // -- the row around a name ------------------------------------------------------------------------------------------
  const headings = once(() => find(page(), HEAD));
  const level = (h) => Number(attr(h, "aria-level") || tagOf(h).slice(1)) || 2;
  const headingIn = once((el) => (is(el, HEAD) ? el : find(el, HEAD)[0]));

  // A block with a heading, and another beside it that has one at the same place: that is a card and its title.
  const isDrawnWithTitle = once((block) => {
    const h = headingIn(block), at = h && h !== block && way(block, h);
    return !!at && childrenOf(parentOf(block)).some((s) => s !== block && tagOf(s) === tagOf(block) && headingIn(s) && way(s, headingIn(s)) === at);
  });
  // What stands beside `el` under the same heading: up to a heading that begins another list.
  function stretch(el, head) {
    const near = [];
    for (const step of [previousOf, nextOf]) {
      for (let s = step(el); s && !(head && !before(head, s)); s = step(s)) {
        if (isShown(s)) near.push(s);
        const h = headingIn(s);
        if (h && !(head && level(h) > level(head)) && !isDrawnWithTitle(s)) break;
      }
    }
    return near;
  }
  const beside = (el, head) => stretch(el, head).filter((s) => tagOf(s) === tagOf(el));

  // What `block` says where `el` says its own name, and which of that can be a name.
  function saidAt(block, el, place) {
    const at = way(el, place.run.length ? place.run[0].el : place.el);
    if (place.run.length) return leaves(block).filter((l) => way(block, l.el) === at);
    const labelled = find(parentOf(block), LABELLED).filter((n) => contains(block, n) && way(block, n) === at);
    return labelled.map((n) => ({ el: n, text: norm(attr(n, "aria-label")) }));
  }
  const namesAt = (block, el, place) => saidAt(block, el, place).filter((l) => isNameLike(l.text, place.name));
  // Two texts may be columns of one row when they are side by side, or in two cells of one table row. In a line they surely
  // are; two <div>, or two <span> of one class, may as well be two rows.
  const cellOf = (el) => closest(el, CELL);
  const columnOf = (el) => (cellOf(el) ? childrenOf(parentOf(cellOf(el))).indexOf(cellOf(el)) : -1);
  function areCells(a, b) {
    const one = cellOf(a), other = cellOf(b);
    return !!one && !!other && one !== other && parentOf(one) === parentOf(other);
  }
  const mayBeColumns = (a, b) => parentOf(a) === parentOf(b) || areCells(a, b);
  const areColumns = (a, b) => areCells(a, b) || (parentOf(a) === parentOf(b) && !is(a, LINE) && !classesOf(a).length);

  // Whether `sibling` could be another row although it says other things: a row in another state, a row that is a form.
  function mayBeRow(sibling, el, place) {
    const theirs = leaves(sibling), said = saidAt(sibling, el, place);
    if (leaves(el).length <= place.run.length) return false; // a name beside names, or a button beside buttons
    // Buttons side by side are a part of a row, and so is a block with an amount in place of the name.
    if (!theirs.some((l) => isWords(l) || is(l.el, FIELD))) return false;
    if (said.length && !said.some((l) => hasLetter(l.text)) && hasLetter(place.name)) return false;
    return namesAt(sibling, el, place).length > 0 || areAlike(el, sibling, place.run) || (!is(el, CELL) && isOfKind(el, sibling));
  }
  // Between rows that say several things, a block with one text is a title, a question or an error as well as a row.
  const saysOne = (el) => leaves(el).filter(isText).length < 2;
  // Whether `sibling` surely is another row: of the same template, with a name of its own, and no button names this row.
  // Plain blocks share a button too: a panel that opened below the row may be drawn like one, and has others.
  function isRow(sibling, el, place) {
    const isOfThis = leaves(sibling).some((l) => !isText(l) && mentions(l.text, place.name));
    const saysMore = leaves(el).length > place.run.length && leaves(sibling).length > 1 && saysOne(el) === saysOne(sibling);
    const own = ownControls(el, place);
    const sharesButton = is(el, ITEM) || !own.length || countShared(own, controlsOf(sibling)) > 0;
    return saysMore && sharesButton && !isOfThis && namesAt(sibling, el, place).length > 0 && areAlike(el, sibling, place.run);
  }
  // An <article> may be the page or a panel: it is a row only with another beside it.
  const isItem = (el, head) => is(el, ITEM) && (!is(el, "article,[role=article]") || beside(el, head).length > 0);
  // A block beside it that says several names, each in a block of its own, is a group of rows, and so is `el`.
  function isGroup(sibling, el, place) {
    if (!place.run.length) return false;
    const names = namesAt(sibling, el, place).filter((l) => lookOf(l.el) === lookOf(place.run[0].el));
    return names.some((l) => !mayBeColumns(l.el, names[0].el));
  }

  const controlsOf = (el) => leaves(el).filter((l) => !isText(l));
  const ownControls = (el, place) => controlsOf(el).filter((l) => !contains(l.el, place.el)); // a card that is one link has none

  // The row around one place that says the name. `levels` are the blocks around it that are drawn again beside it: a row,
  // its group, or a part of a row; `el` is the smallest and `outer` the largest. What is in `inner` surely is the row's.
  // `why` is set when the name is not what a row there is called.
  function rowAround(place, head, top) {
    const chain = [];
    for (let n = place.el; n && n !== top && n !== page() && !(head && contains(n, head)); n = parentOf(n)) chain.push(n);
    const levels = [];
    let isGrouped = false;
    for (const el of chain) {
      const rivals = beside(el, head).filter((s) => mayBeRow(s, el, place));
      isGrouped = rivals.some((s) => isGroup(s, el, place));
      if (isGrouped) break;
      if (rivals.length || isItem(el, head)) levels.push({ el, rivals });
    }
    const low = levels[0], blocks = low ? chain.slice(0, chain.indexOf(low.el) + 1) : chain;
    // A cell with another like it beside it is a day or a place, and what else is in it is not the row's.
    const isDay = (block) => !!low && is(low.el, CELL) && leaves(block).length === leaves(low.el).length;
    const isOfRow = (block) => (low ? !titleBefore(block, place, [low], head) : isLine(block, place));
    const isOwn = (block) => !hasSecondName(block, place, low) && !isDay(block) && isOfRow(block);
    const cut = blocks.findIndex((block) => !isOwn(block));
    const inner = blocks[(cut < 0 ? blocks.length : cut) - 1] || place.el;
    const el = low ? low.el : place.el, outer = low ? levels[levels.length - 1].el : place.el;
    return { el, outer, inner, levels, isGrouped, place, why: notItsName(place, chain, levels, head) };
  }
  // Why the name is not what a row there is called, or ''.
  function notItsName(place, chain, levels, head) {
    if (!chain.length) return "the heading and the name are in one block";
    const cell = cellOf(place.el), line = cell && parentOf(cell);
    if (cell && cell.rowSpan > 1) return "its name stands beside several rows of the table";
    if (cell && isHeaderRow(line)) return "it is the title of a column";
    if (!levels.length) return "";
    // "Monday" is the same in every week and yet a title in this one: `rowAround` then tells only a block without it.
    const largest = levels[levels.length - 1].el;
    const first = titleBefore(largest, place, levels, head) || titleBefore(place.el, place, levels.slice(0, 1), head);
    return first ? `"${first.said || shownBy(first)}" is said before it there, so it may be a detail of that` : "";
  }
  function isHeaderRow(line) {
    const cells = childrenOf(line);
    return !!closest(line, "thead") || (cells.length > 1 && cells.every((c) => is(c, "th,[role=columnheader]")));
  }
  const isHeader = (block) => is(block, "tr") && isHeaderRow(block);
  // What the row of column titles in `block` says, or '': the row itself, by its tag or its role, or a <thead> around it.
  const hasTitles = (block) => is(block, "thead") || (is(block, "tr,[role=row]") && isHeaderRow(block));
  const titlesIn = (block) => (hasTitles(block) ? leaves(block).map((l) => l.text).join(" ") : "");
  // What is said in `block` before the name and is the label of no row. It may be the name of what this is a detail of, or
  // the title of a group that has only this row ("Day 1", then "Squats", then "Start"), and then nothing else there is the
  // row's. A sign without a letter or a digit is neither, and the link of a card has the name in it.
  function titleBefore(block, place, levels, head) {
    const said = leaves(block), at = place.run.length ? said.indexOf(place.run[0]) : said.length;
    const isAround = (l) => !isText(l) && contains(l.el, place.el);
    const isLabelIn = (l) => levels.some(({ el }) => contains(el, l.el) && isSaidByAll(l, el, place, head));
    return said.slice(0, at).find((l) => /[\p{L}\d]/u.test(shownBy(l)) && !isAround(l) && !isLabelIn(l));
  }
  // Whether every row beside `el` says in that place exactly what `l` says, as a label does ("Name:").
  function isSaidByAll(l, el, place, head) {
    const at = way(el, l.el), mine = withoutName(l, place.name);
    const rows = beside(el, head).filter((s) => !isHeader(s) && leaves(s).length > 1 && saidAt(s, el, place).length > 0);
    const says = (s) => saidAt(s, el, place).some((own) => leaves(s).some((x) => way(s, x.el) === at && withoutName(x, own.text) === mine));
    return rows.length > 0 && rows.every(says);
  }
  // What a person reads there: a field shows its value, and a button that is a sign shows no word, whatever it is called.
  const shownBy = (l) => (isText(l) ? l.text : is(l.el, FIELD) ? norm(l.el.value) : l.seen);
  // The same with "#" for the name of its row or the initials. Only a picture may say more of it: "Photo of Ann Lee".
  function withoutName(l, name) {
    const text = shownBy(l);
    if (text === name || isInitials(text, name)) return "#";
    return is(l.el, "img") ? text.split(name).join("#") : text;
  }
  // A second name in `block` may begin another thing: a reply in a comment, the next item of a flat list. That is a text
  // that looks like the first, or one in a block with a control of its own; and where nothing is drawn again, any such text.
  // The label of a field to type in is no name, and a block with a button that says this name is this row's. Two texts drawn
  // alike in a plain block with no button may be two people, and with one the second is a detail.
  function hasSecondName(block, place, low) {
    const first = place.run[0], said = leaves(block);
    if (!first) return false;
    const isBehindControl = (l) => said.slice(said.indexOf(first) + 1, said.indexOf(l)).some((x) => !isText(x));
    const isOneRow = !!low && (is(low.el, ITEM) || leaves(low.el).some((l) => !isText(l)));
    const isLineOfRow = (l) => parentOf(l.el) === parentOf(first.el) && isNamedByControl(low, place, l);
    const isColumn = (l) =>
      areCells(l.el, first.el) || (isOneRow && (areColumns(l.el, first.el) || isLineOfRow(l)) && isText(l) && !isBehindControl(l));
    const lookOfName = (l) => lookOf(place.run.length > 1 ? parentOf(l.el) : l.el);
    const isOfField = (l) => isLabel(l) && is(closest(l.el, "label").control, FIELD);
    const isNamed = (n) => leaves(n).some((x) => !isText(x) && place.run.some((l) => isWords(l) && mentions(x.text, l.text)));
    const hasOwnControl = (n) => !contains(n, first.el) && leaves(n).some((x) => !isText(x)) && !isNamed(n);
    const isApart = (l) => isText(l) && !isOfField(l) && hasOwnControl(parentOf(l.el));
    const mayBegin = (l) => isApart(l) || (l.kind === first.kind && lookOfName(l) === lookOf(place.el));
    return said.some((l) => !place.run.includes(l) && mayBegin(l) && isOther(l, place.name) && !(low && isColumn(l)));
  }
  // Whether a button of the row says its name, and one in the same place of a row beside it says that row's: "Delete Car loan",
  // "Delete Student loan". Then the block is that one row, and the lines `l` right beside its name are its own, when no control there
  // is called after them. A button for the first of two things says that too ("Goal for Lions", and then "Tigers"), so the lines
  // also have to be details for sure.
  function isNamedByControl({ el, rivals }, place, l) {
    if (!place.run.length || place.run.some((x) => !isText(x))) return false;
    const controls = ownControls(el, place), names = (x, text) => x.text !== text && mentions(x.text, text);
    const isLabelled = (x, s) => namesAt(s, el, place).some((n) => leaves(s).some((y) => !isText(y) && way(s, y.el) === way(el, x.el) && y.text === x.text.replace(place.name, n.text)));
    return controls.some((x) => names(x, place.name) && rivals.some((s) => isLabelled(x, s))) && !controls.some((x) => mentions(x.text, l.text)) && areDetails(el, rivals, place);
  }
  // Whether no line beside the name, drawn like it, can begin another thing: each says an amount ("Balance $8,000"), one of them in the
  // words that a row beside this one has there, and no two say the same but for the number, as "0 goals" twice. An amount may
  // be a part of a name ("Soup $4"), and then the words of every line have to be those of the other rows.
  function areDetails(el, rivals, place) {
    const first = place.run[0].el, lines = leaves(parentOf(first)).filter((x) => isText(x) && !place.run.includes(x) && lookOf(x.el) === lookOf(first));
    const words = [place.name, ...lines.map((x) => x.text)].map(withoutNumbers);
    const isOfAll = (x) => rivals.some((s) => leaves(s).some((y) => way(s, y.el) === way(el, x.el) && withoutNumbers(y.text) === withoutNumbers(x.text)));
    const isAmount = (x) => /\p{Sc}\s?\d|\d\s?[\p{Sc}%]/u.test(x.text);
    return new Set(words).size === words.length && lines.every(isAmount) && (/\d/.test(place.name) ? lines.every(isOfAll) : lines.some(isOfAll));
  }
  // One row alone: what is said right beside the name is its own, and a button is only when it says the name. "Edit" may
  // be the row's and "Add" the list's, in the same markup.
  function isLine(block, place) {
    const said = leaves(block), isNamed = (l) => !isText(l) && !place.run.includes(l) && mentions(l.text, place.name);
    const within = block === place.el ? [] : leaves(childAround(block, place.el)); // a larger block has to add such a button
    const isClose = contains(parentOf(place.el), block) || said.some((l) => isNamed(l) && !within.includes(l)) || said.length === place.run.length;
    return isClose && said.every((l) => isText(l) || place.run.includes(l) || isNamed(l));
  }
  // The other rows of the list, or null when something else is in it too: a card with two like parts and a button is no
  // list, and a block that is no row like the others may be one of them in another state.
  function otherRows({ outer, levels, isGrouped, place }, head) {
    if (!levels.length || isGrouped) return null; // in a group, what is beside the name may be a part of the row
    const others = stretch(outer, head).filter((s) => leaves(s).length && !isHeader(s));
    return others.every((s) => tagOf(s) === tagOf(outer) && isRow(s, outer, place)) ? others : null;
  }

  // -- the heading ----------------------------------------------------------------------------------------------------
  // What stands in the way of "the row is under `head`": '' when it is under it, ELSEWHERE when it is under another. `seen` is what
  // its list said before a step: the same rows still are its rows when this one is in another state, and no longer like them.
  const ELSEWHERE = "it is under another heading";
  function notUnder(head, { el, outer, levels, place }, seen = null) {
    const rivals = levels.flatMap((l) => l.rivals), apart = closest(outer, APART);
    const isInOther = (item) => !!item && item !== closest(head, ITEM) && !contains(item, el);
    const isOfOther = (h) => isIn(rivals, h) || isInOther(closest(h, ITEM));
    const last = headings(page()).filter((h) => before(h, el) && !isOfOther(h)).pop();
    if (last && last !== head && isShown(last) && level(last) <= level(head)) return ELSEWHERE;
    if (last !== head) return "a smaller heading, or one that is not in sight, stands between them";
    if (hasHeadingBeside(head, outer)) return "two headings stand side by side";
    if (apart && !contains(apart, head)) return "it is in a part of the page that is apart from the heading";
    if (hasOwnList(head, outer)) return "the heading stands in one block with another list";
    const other = beginsAnother(head, outer, place, (seen && othersSeen({ outer, place }, seen, head)) || []);
    return other ? `"${other.said}" stands between them, and another list may begin there` : "";
  }
  // Two headings over two columns: nothing says which list is whose.
  function hasHeadingBeside(head, el) {
    const own = childAround(around(head, el), head); // the heading and what is drawn with it
    if (find(own, HEAD).some((h) => h !== head)) return true;
    const previous = headings(page()).filter((h) => before(h, head) && isShown(h)).pop();
    return !!previous && previousOf(head) === previous && tagOf(previous) === tagOf(head);
  }
  // Whether a block can be a part of a list, whatever is in it: an item, or what is drawn again beside it. Fields with their
  // labels, one after the other, are a form.
  const isContent = (l) => isWords(l) && !isLabel(l);
  const isDrawnAgain = (n) => !!nextOf(n) && tagOf(nextOf(n)) === tagOf(n) && leaves(n).some(isContent) && areAlike(n, nextOf(n), []);
  const isOfList = (n) => is(n, `${LIST},${ITEM}`) || isDrawnAgain(n);
  const isList = (block) => is(block, LIST) || find(block, "*").some(isOfList);
  // The heading of a sidebar titles the list or the boxes to tick in its own block, and not what stands beside that block.
  // The menu in the header of a page is not what its heading is about.
  function hasOwnList(head, el) {
    const own = childAround(around(head, el), head);
    const isOwn = (n) => isOfList(n) && isShown(n) && !closest(n, "header nav");
    return own !== head && (find(own, "label").length > 1 || find(own, "*").some(isOwn));
  }
  // Whether `block` is a row beside `el`, and no title with a count drawn like one: it says a name where `el` does, and has
  // a button of `el`. Without buttons it shares a word or an amount with `el`, or is of the same markup and has no number.
  function isRowLike(block, el, place) {
    if (tagOf(block) !== tagOf(el) || !namesAt(block, el, place).length) return false;
    const own = ownControls(el, place);
    if (own.length) return countShared(own, controlsOf(block)) > 0;
    const isSameShape = sharesClass(el, block) && likeness(shapeOf(el), shapeOf(block)) === 1;
    return areAlike(el, block, place.run) || (isSameShape && !leaves(block).some((l) => /\d/.test(l.text)));
  }
  // Whether two lines of a table say a text in the same cells, two or more: a title says one, or has fewer cells.
  function isLineLike(block, el) {
    const cells = childrenOf(el), others = childrenOf(block), saysText = (cell) => leaves(cell).some(isText);
    const said = cells.filter((cell) => is(cell, CELL) && saysText(cell));
    return cells.length === others.length && said.length > 1 && said.every((cell) => saysText(others[cells.indexOf(cell)]));
  }
  // A list that is empty may not be drawn, and then the next list on the page is not this one. What stands between the
  // heading and `el` and may begin another list, or null: a title, a list with nothing in it, a block with a label of its
  // own, and behind a list everything but rows of the same template. `known` surely are the other rows of the list `el` is in.
  function beginsAnother(head, el, place, known) {
    const both = around(head, el), own = childAround(both, head), heading = norm(textOf(head));
    let found = null, list = null, isBehindLike = false, hasSentence = false, titles = "";
    // A title is short or ends in a colon. A sentence is a description, but behind one ("You have no open loans.") another
    // sentence and a button alone in its block may be the title of the next list.
    function titleIn(said) {
      const texts = said.filter((l) => isText(l) && hasLetter(l.text) && !isLabel(l)), [first] = said;
      const isButton = said.length === 1 && !isText(first) && !is(first.el, FIELD) && (hasSentence || is(first.el, OPENS));
      const title = texts.find((l) => hasSentence || !isSentence(l.text) || l.text.endsWith(":")) || (isButton ? first : null);
      hasSentence = hasSentence || texts.length > 0;
      return title;
    }
    function look(block, isBesideRow) {
      const said = leaves(block), columns = titlesIn(block);
      // Other column titles below a row begin another list, and the same ones once more go on with this one.
      if (columns && list && columns !== titles) found = found || said[0];
      titles = titles || columns;
      if (is(block, "thead,label") || (isHeader(block) && !list) || isAnnounced(block, head)) return;
      if (!said.length && isShown(block) && isList(block)) found = found || { said: "an empty list" };
      if (!said.length) return;
      const isRowHere = isBesideRow && (isIn(known, block) || (isRowLike(block, el, place) && saysOne(block) === saysOne(el)) || isLineLike(block, el));
      const isForm = isBesideRow && tagOf(block) === tagOf(el) && sharesClass(block, el) && find(block, FIELD).length > 0;
      const like = isRowHere ? [block] : find(block, CSS.escape(tagOf(el))).filter((n) => isRowLike(n, el, place));
      const rows = like.filter((n, i) => !like[i + 1] || !contains(n, like[i + 1])); // the smallest: a box around a row is none
      const ofRows = new Set(rows.flatMap(leaves)), rest = said.filter((l) => !ofRows.has(l)), title = titleIn(rest);
      if (title || (list && !isRowHere && !isForm)) found = found || title || rest[0] || said[0];
      if (rows.length || isList(block)) list = list || said.find(isContent);
      isBehindLike = isBehindLike || rows.length > 0;
    }
    for (let next = childAround(both, el); ; next = childAround(next, el)) {
      const label = clean(attr(next, "aria-label")), isSame = mentions(norm(label), heading) || mentions(heading, norm(label));
      if (next !== el && label && !isSame) return { said: label };
      const parent = parentOf(next), isBetween = (l) => l.at >= ranges.get(own)[1] && l.at < ranges.get(next)[0];
      for (const l of leaves(parent).filter((l) => l.el === parent && isBetween(l))) found = found || titleIn([l]) || (list ? l : null);
      for (const block of childrenOf(parent).filter((b) => before(own, b) && before(b, next))) look(block, next === el);
      if (next === el) return found || (isBehindLike ? null : list);
    }
  }

  // -- what the page told before --------------------------------------------------------------------------------------
  // It is words and numbers that the caller keeps, so the page holds nothing of it and it outlives a reload. No element is
  // in it: an app may show the next row in the element of the one that was deleted.
  const wordsOf = (text) => norm(text).split(" ").map((word) => word.replace(/[^\p{L}\d]/gu, "")).filter(Boolean);
  const countFields = (el) => find(el, FIELD).filter(isShown).length;
  const blocksOf = (row, head) => [row, ...stretch(row, head)].sort((a, b) => (before(a, b) ? -1 : 1));
  // All that `block` says in the element that `path` leads to, or nothing: a header, a wheel. Of a name in pieces ("Report"
  // and "2") the first would not do: another row that begins alike would pass for this one.
  function nameIn(block, path) {
    const el = [block, ...find(block, "*")].find((n) => way(block, n) === path);
    return el ? leaves(el) : [];
  }
  const namesOf = (blocks, path) => blocks.map((b) => nameIn(b, path).map((l) => l.text).join(" "));
  // Which of the blocks are rows: a button in the box of the list says something too.
  const rowsOf = (blocks, names, tag) => blocks.filter((block, i) => names[i] && tagOf(block) === tag);
  // The other rows of the list, told by what it was before a step: a row in another state than those beside it is not like them any
  // more. All of them surely were rows then. Each is known by its name when the same names are there, in any order, no other block is,
  // and no button in one says the name of this row: what opened below it may have come in the place of another. Nor is a slot that
  // is drawn after each row, and was empty then, another row once something is in it: it has no name.
  function othersSeen({ outer, place }, { tag, path, names, at, isSure }, head) {
    const blocks = blocksOf(outer, head), now = namesOf(blocks, path), name = names[at], sorted = (list) => list.slice().sort().join("\n");
    if (!isSure || tagOf(outer) !== tag || way(outer, place.el) !== path || sorted(now) !== sorted(names)) return null;
    if (now[blocks.indexOf(outer)] !== name || now.filter((text) => text === name).length !== 1) return null;
    const others = blocks.filter((block) => block !== outer && leaves(block).length > 0);
    if (others.some((block) => !now[blocks.indexOf(block)])) return null;
    const isOfThis = (block) => tagOf(block) !== tag || controlsOf(block).some((l) => mentions(l.text, place.name));
    return others.some(isOfThis) ? null : others;
  }
  function listOf({ outer, place }, head, top, isSure) {
    const blocks = blocksOf(outer, head), path = way(outer, place.el);
    const words = leaves(outer).filter(isText).flatMap((l) => wordsOf(l.text)), names = namesOf(blocks, path), tag = tagOf(outer);
    const controls = head ? controlsBeside([outer, ...rowsOf(blocks, names, tag)], head, top).map(stateOf) : [];
    return { tag, path, names, at: blocks.indexOf(outer), fields: countFields(outer), words, controls, isSure };
  }
  // How a control is set. The same rows with one of them less are no delete when "Show less" turned into "Show 1 more", or
  // another filter is on, and at times only a class says that. What is in a password field is not read.
  function stateOf({ el, kind, text }) {
    const said = ["aria-selected", "aria-pressed", "aria-current", "aria-checked", "aria-disabled", "class"].map((name) => attr(el, name));
    const value = is(el, FIELD) && !is(el, "[type=password]") ? el.value : "";
    return [kind, text, value, !!el.checked, !!el.disabled, ...said, attr(parentOf(el), "class")].join("|");
  }
  // Whether the fields in `el` may be filled from the row: one shows what the row said, "8000" for "$8,000".
  function isFilledFrom(el, words) {
    const shown = find(el, FIELD).map((f) => wordsOf(f.value));
    return shown.some((said) => said.length > 0 && said.every((word) => words.includes(word)));
  }
  // Whether the form in `el` surely is the row's: a field shows its whole name, or a number the row said and no field is
  // empty. A form to add a row begins with a word or a digit that the row may have said too: "Member" is chosen, 1 piece.
  function isFormOf(el, { words, names, at }) {
    const isTyped = (f) => isShown(f) && !is(f, "select,[type=date],[type=time],[type=month],[type=week],[type=datetime-local]");
    const shown = find(el, FIELD).filter(isTyped).map((f) => wordsOf(f.value)), name = wordsOf(names[at]).join(" ");
    const isNumber = (said) => said.every((word) => words.includes(word)) && said.some((word) => /^\d{2,}$/.test(word));
    return shown.some((said) => !!name && said.join(" ") === name) || (shown.every((said) => said.length > 0) && shown.some(isNumber));
  }
  // What the fields of a form are called. The form that was told stays the row's while someone types in it.
  const fieldsOf = (el) => find(el, FIELD).filter(isShown).map((f) => `${kindOf(f)} ${nameOf(f)}`).join("|");
  const without = (list, at) => list.filter((_, i) => i !== at);
  // The list as it is now, found by another name of it that stands in a block as it did then.
  function listAgain({ tag, path, names, at }, head, top) {
    const others = without(names, at).filter(Boolean), tried = new Set();
    for (const l of partUnder(head, top)) {
      for (let el = l.el; el && !tried.has(el) && !contains(el, head); el = parentOf(el)) {
        tried.add(el);
        if (tagOf(el) !== tag || !others.includes(namesOf([el], path)[0])) continue;
        if (!notUnder(head, { el, outer: el, levels: [], place: placeOf(nameIn(el, path)[0]) })) return blocksOf(el, head);
      }
    }
    return null;
  }
  // What became of the row: { rows } when it is gone from them, { row } when it shows a form, or why it is not told. A
  // name that was not there before may have pushed it to another page of the list.
  function sinceSeen(seen, name, head, top) {
    const blocks = listAgain(seen, head, top);
    if (!blocks) return { why: "none of the rows that were beside it are there" };
    const now = namesOf(blocks, seen.path), others = without(seen.names, seen.at), el = blocks[seen.at];
    const areOthers = (names) => names.length === others.length && names.every((text, i) => text === others[i]);
    if (areOthers(now)) {
      const isItsForm = (block) => isFilledFrom(block, seen.words); // opened below the row, which then went
      if (blocks.some(isItsForm)) return { why: "fields there show what the row said" };
      const controls = controlsBeside(rowsOf(blocks, now, seen.tag), head, top).map(stateOf);
      const isSet = controls.length === seen.controls.length && controls.every((state, i) => state === seen.controls[i]);
      return isSet ? { rows: blocks.filter((_, i) => now[i]) } : { why: "the controls beside the list are not as they were, so it may show other rows" };
    }
    if (!areOthers(without(now, seen.at))) return { why: "more has changed in its list than this row" };
    if (countFields(el) <= seen.fields || !(fieldsOf(el) === seen.form || isFormOf(el, seen))) return { why: "where it stood is something else now" };
    const said = [...leaves(el).map((l) => l.text), ...find(el, FIELD).map((f) => norm(f.value))];
    if (said.some((text) => text && others.some((other) => mentions(other, text)))) return { why: "the fields where it stood say the name of another row" };
    const beside = seen.isSure ? blocks.filter((block, i) => i !== seen.at && now[i]) : [];
    return { row: { el, inner: el, others: beside, seen: { ...seen, form: fieldsOf(el) } } };
  }

  // -- the answers ----------------------------------------------------------------------------------------------------
  const untold = (why) => ({ state: "untold", why });

  // A count that a heading ends with, in brackets, or begins with. A bare number behind the words may be a name: "Week 7".
  const IN_BRACKETS = /\s*[([]\s?\d{1,3}(?:,\d{3})*\s?[)\]]$/, IN_FRONT = /^\d{1,3}(?:,\d{3})*\s+/, BEHIND = /\s+\d{1,3}(?:,\d{3})*$/;
  // The one heading that says `wanted`. A count behind it is the page's ("Current medicines (2)"), any other word is not. One before it
  // is ("2 loans") when no heading says it otherwise, and so is another count in brackets than the one in `wanted`.
  function headingSaying(wanted) {
    const found = headingWith(wanted, "");
    if (found.head || found.state === "several") return found;
    const bare = norm(wanted).replace(IN_BRACKETS, ""), other = bare && bare !== norm(wanted) ? headingWith(bare, "") : headingWith(wanted, IN_FRONT);
    return other.head || other.state === "several" ? other : found;
  }
  function headingWith(wanted, count) {
    const text = norm(wanted), shown = headings(page()).filter(isShown);
    const read = (h) => [norm(attr(h, "aria-label") || textOf(h)), leaves(h).map((l) => l.text).join(" ")];
    // Behind a number or a letter alone it would go on with the name: "Order 100" and "Order 100 1", "Vitamin B" and "B 12".
    const isOpen = /\d$|(^| )\p{L}$/u.test(text);
    const isCount = (rest) => /^ ?[([] ?\d{1,3}(,\d{3})* ?[)\]]$/.test(rest) || (!isOpen && /^ \d{1,3}(,\d{3})*$/.test(rest));
    const isWanted = (words) => (count ? words.replace(count, "") : words) === text || (words.startsWith(text) && isCount(words.slice(text.length)));
    const said = shown.filter((h) => read(h).some(isWanted));
    if (said.length === 1) return { head: said[0] };
    if (said.length) return { state: "several", why: `${said.length} headings say "${wanted}"` };
    const longer = shown.find((h) => read(h).some((words) => mentions(words, text)));
    return untold(longer ? `no heading says only "${wanted}", and one says "${clean(textOf(longer))}"` : `no heading in sight says "${wanted}"`);
  }

  // The one row called `want.row` under the heading `want.under`: { state: "one", ... }, or why it is not told.
  function resolve(want) {
    const name = norm(want.row), titled = want.under ? headingSaying(want.under) : { head: null };
    if (titled.state) return titled;
    const { head } = titled, home = head && closest(head, BLOCK); // a section of its own keeps its rows to itself
    const top = home && home !== head ? home : page();
    const { rows, refused, isSaid } = rowsCalled(name, head, top, want.seen ? JSON.parse(want.seen) : null);
    if (rows.length > 1) return { state: "several", why: `${rows.length} rows are called "${want.row}": ${whereAre(rows)}` };
    // A place that says the name and is not told counts against the row: "New" before it may be a badge, and that a second row
    // of this name. Only the row may say it twice, and in a table another column is another matter: "Ann Lee", the manager.
    const isDetail = (r) => r.el === rows[0].el || columnOf(r.place.el) !== columnOf(rows[0].place.el);
    const others = refused.filter((r) => !rows.length || parentOf(r.el) !== parentOf(rows[0].el) || !isDetail(r)), [against] = others;
    const places = [...rows, ...others];
    if (!head && places.length > 1) return untold(`${places.length} places say "${want.row}", and no heading was asked for: ${whereAre(places)}`);
    if (rows.length && against) return untold(`one row, and another place that says it: ${against.why}`);
    if (rows.length) {
      const others = otherRows(rows[0], head) || (want.seen && head && othersSeen(rows[0], JSON.parse(want.seen), head));
      return { state: "one", ...rows[0], head, top, others: others || [], isSure: !!others };
    }
    if (against) return untold(against.why);
    if (isSaid) return untold("it is only said over the page, or by what announces something");
    const since = want.seen && head ? sinceSeen(JSON.parse(want.seen), name, head, top) : {};
    if (since.row) return { state: "one", ...since.row };
    const doubt = since.why || doubtOfGone(name, head, top, since.rows);
    return doubt ? untold(doubt) : { state: "missing", why: `no row is called "${want.row}"` };
  }
  function rowsCalled(name, head, top, seen) {
    const found = [], refused = [];
    let isSaid = false;
    for (const place of placesSaying(top, name)) {
      if (head && (contains(head, place.el) || before(place.el, head))) continue;
      if (isAnnounced(place.el, head)) {
        isSaid = true;
        continue;
      }
      const row = rowAround(place, head, top), apart = head && !contains(place.el, head) ? notUnder(head, row, seen) : "";
      if (apart === ELSEWHERE) continue;
      if (row.why || apart) refused.push({ ...row, why: row.why || apart });
      else if (isOnlyLink(row) && isOverText(parentOf(row.outer), head, top)) refused.push({ ...row, levels: [], why: ONLY_LINK });
      else if (!found.some((r) => isSameRow(r, row))) found.push(row);
    }
    // Under a heading, a text beside a list is no row, so one that stands alone counts only when no list has the name. With
    // no heading asked, it may be the only row of another list.
    const listed = found.filter((row) => row.levels.length);
    const alone = found.filter((row) => !row.levels.length).map((row) => ({ ...row, why: notAlone(row, head, top) }));
    if (listed.length) return { rows: listed, refused: head ? refused.filter((row) => row.levels.length) : [...refused, ...alone], isSaid };
    return { rows: alone.filter((row) => !row.why), refused: [...refused, ...alone.filter((row) => row.why)], isSaid };
  }
  // A project and a task in it may have one name: a row in a row is another one. Where nothing is drawn again, a label on a
  // block and the text in it are one.
  function isSameRow(a, b) {
    const isAlone = !a.levels.length && !b.levels.length;
    return a.el === b.el || (isAlone && (contains(a.el, b.el) || contains(b.el, a.el)));
  }
  // Which rows they are, for a person who has to say which one is meant.
  const whereAre = (rows) => rows.slice(0, 3).map(whereIs).join(", ") + (rows.length > 3 ? ", …" : "");
  function whereIs({ el, inner, levels }) {
    const words = leaves(inner).map((l) => l.said).join(" "), rivals = levels.flatMap((l) => l.rivals);
    const head = headings(page()).filter((h) => before(h, el) && isShown(h) && !isIn(rivals, h)).pop();
    return `"${words.length > 60 ? `${words.slice(0, 60)}…` : words}"${head ? ` under "${clean(textOf(head))}"` : ""}`;
  }
  // Buttons, links and tabs over a list say the names in it, and they still do when a row is deleted: a filter, a menu that
  // leads to the row. So a name that only a control says is a row in a list of its own, and not when a text follows that list.
  const ONLY_LINK = "only a button or a link says it, and that may be a filter or lead to the row";
  const isLinked = (place) => place.run.some((l) => !isText(l));
  const isOfLink = (l, place) => place.run.includes(l) || (isText(l) && !hasLetter(l.text)); // "Food", 3
  const isOnlyLink = ({ el, place }) => isLinked(place) && leaves(el).every((l) => isOfLink(l, place));
  function isOverText(list, head, top) {
    const said = (head ? partUnder(head, top) : leaves(top)).filter((l) => isText(l) && hasLetter(l.text));
    return said.some((l) => before(list, l.el) && !closest(l.el, APART));
  }
  // Nothing beside it is like it. It is the only row of the heading when it comes right below it.
  function notAlone({ el, place }, head, top) {
    if (!head) return "nothing beside it is like it, and no heading was asked for";
    if (isLinked(place) && leaves(parentOf(el)).every((l) => !isText(l))) return ONLY_LINK;
    const isTitle = (l) => isText(l) && hasWord(l.text) && !/\d/.test(l.text) && !isLabel(l);
    const text = leaves(top).find((l) => before(head, l.el) && before(l.el, el) && isTitle(l) && !isAnnounced(l.el, head));
    if (text) return `it stands alone, and "${text.said}" is between the heading and it`;
    return listUnder(head, top) ? "it stands beside the list and not in it" : "";
  }

  // Tells whether an element is under `head`: up to the next heading that is no smaller and does not name a row.
  function underOf(head) {
    const next = headings(page()).find((h) => before(head, h) && isShown(h) && level(h) <= level(head) && !isRowName(h, head));
    const isBelow = (el) => !!next && (contains(next, el) || before(next, el));
    return (el) => before(head, el) && !isBelow(el) && !isAnnounced(el, head);
  }
  function partUnder(head, top) {
    const isUnder = underOf(head);
    return leaves(top).filter((l) => isUnder(l.el));
  }
  // What is said there without a text: the label of a picture, the title of a sign. A person sees the logo.
  function labelsIn(scope) {
    const said = (el) => [attr(el, "aria-label"), attr(el, "title")].filter(Boolean).join(" ");
    const signs = find(scope, "[aria-label],[title]").map((el) => ({ el, text: norm(said(el)) }));
    const titles = find(scope, "svg title").map((el) => ({ el: parentOf(el), text: norm(textOf(el)) }));
    return [...signs, ...titles].filter(({ el }) => isShown(el));
  }
  const canBeName = (l) => isWords(l) && !isLabel(l) && hasWord(l.text);
  // Finds the row that one text after the other names, under `head` when there is one. The rows of a list are alike, so one
  // is given up when ten of its texts name no row: each look costs the whole list, and a long one would cost its square.
  // `pick` may refuse a row, or take another block for it.
  function rowFinder(head, top, pick = (row) => row) {
    const failed = new Map(), givenUp = [];
    return (l) => {
      if (!canBeName(l) || isIn(givenUp, l.el)) return null;
      const row = rowAround(placeOf(l), head, top), list = parentOf(row.outer);
      if (!row.levels.length) return null;
      const found = !row.why && !(head && notUnder(head, row)) && pick(row);
      if (found) return found;
      failed.set(list, (failed.get(list) || 0) + 1);
      if (failed.get(list) >= 10) givenUp.push(list);
      return null;
    };
  }
  // The first row under `head`, whatever it is called.
  function listUnder(head, top) {
    const rowOf = rowFinder(head, top);
    for (const l of partUnder(head, top)) {
      const row = rowOf(l);
      if (row) return row;
    }
    return null;
  }

  // "There is no such row" is told when its list is there, all of it, and says nothing of the name. What keeps that from
  // being told, or ''. An empty list says it with a text, and so does a page that failed to load it. `known` are the rows
  // that were beside it: all of them are there and nothing else is, so no button has to be asked whether it brings more.
  function doubtOfGone(name, head, top, known) {
    if (!head) return "nothing says it, and no heading was asked for that tells in which list it would be";
    const isUnder = underOf(head), isAsked = (el) => isUnder(el) && !(known && isIn(known, el));
    const part = leaves(top).filter((l) => isAsked(l.el));
    if (part.some((l) => mentions(l.text, name) || mentions(l.seen || "", name))) return "a line there says the name and more";
    if (labelsIn(top).some(({ el, text }) => mentions(text, name) && isAsked(el))) return "a picture or a label there says the name";
    if (part.some((l) => /\.\.\.$/.test(l.text))) return "a text there is cut, or says that something is not finished";
    const { rows, why } = known ? { rows: known } : wholeList(name, head, top);
    return why || partDrawn(rows, head, top) || (known ? "" : bringsMore(rows, head, top)) || unreadSaying(name, head, top);
  }
  // The rows of the list under `head`, or why one of its blocks may be the row that is looked for.
  function wholeList(name, head, top) {
    const row = listUnder(head, top);
    if (!row || leaves(row.el).length < 2) return { why: "no row under the heading says more than a name: the list may be empty, or not be there" };
    const others = otherRows(row, head), words = name.split(" ");
    if (!others) return { why: "something in the list is no row like the others, and may be this one in another state" };
    if (!others.length) return { why: "one row is there, and it may be this one in another state" };
    const saysWords = (n) => {
      const text = [...labelsIn(n), ...leaves(n)].map((l) => l.text).join(" "); // a logo, and then "ending 42"
      return words.every((word) => mentions(text, word)) || text.replace(/ /g, "").includes(words.join(""));
    };
    const rows = [row.outer, ...others];
    if (rows.some((n) => mayHoldRows(n, row))) return { why: "what is drawn again and again there may be groups of rows" };
    return rows.some(saysWords) ? { why: "a row there says all the words of the name" } : { rows };
  }
  // A row may be a group with a title ("Open", and then its rows), and nobody looked at what happens to those. So no part of
  // it may be a row: an item, a block apart from the name that says a name and more, or an empty one beside one like it.
  function mayHoldRows(block, { outer, place }) {
    const names = namesAt(block, outer, place);
    const saysMore = (n) => leaves(n).length > 1 && leaves(n).some(canBeName) && !names.some((l) => contains(n, l.el));
    const isTwin = (s, n) => tagOf(s) === tagOf(n) && leaves(s).length > 0;
    const isEmpty = (n) => !leaves(n).length && !is(n, CELL) && childrenOf(parentOf(n)).some((s) => isTwin(s, n));
    return find(block, "*").some((n) => (is(n, ITEM) && leaves(n).length > 0) || saysMore(n) || isEmpty(n));
  }
  // Why the list may have rows that are not drawn, or '': it is loading, it draws what is in view, a part of it is closed.
  function partDrawn(rows, head, top) {
    const isBusy = (n) => isShown(n) && attr(n, "aria-hidden") !== "true" && (before(head, n) || contains(n, rows[0]));
    if (find(top, "[aria-busy=true],[role=progressbar]").some(isBusy)) return "the list is loading";
    if (hasMoreThan(rows)) return "the list has more rows than are drawn";
    const isInView = ({ position, overflowY }) => position === "absolute" || /auto|scroll/.test(overflowY);
    const saysNothing = (n) => !leaves(n).length && !is(n, "hr,br"); // a wheel, or a row that is not filled yet
    for (let n = rows[0]; n && !contains(n, head); n = parentOf(n)) {
      if (isInView(getComputedStyle(n))) return "the list may draw only what is in view";
      if (stretch(n, head).some(saysNothing)) return "something in the list or beside it says nothing: it may be loading";
    }
    const isClosed = (n) => attr(n, "aria-expanded") === "false" || is(n, "details:not([open]) > *");
    const isBelow = (n) => isShown(n) && before(head, n) && !isIn(rows, n) && !isAnnounced(n, head);
    return find(top, OPENS).some((n) => isClosed(n) && isBelow(n)) ? "a part of the page below the heading is closed" : "";
  }
  // The controls that may change which rows are drawn: a pager, a filter, a tab, "Show all", and "Add" looks the same. They
  // stand in the line of the heading, over the list or behind it, and tabs over the heading too. A footer is the page's
  // own only right in the page: one in a card or a section is that card's.
  function controlsBeside(rows, head, top) {
    const line = childAround(around(head, rows[0]), head), part = new Set(partUnder(head, top)), list = parentOf(rows[0]);
    const isInRow = (el) => el !== list && contains(list, el) && rows.includes(childAround(list, el));
    const isTab = (el) => is(el, "[role=tab]") && contains(closest(parentOf(el), BLOCK) || page(), head);
    const isOfHeading = (el) => contains(el, head) || contains(head, el);
    const isOfPage = (el) => {
      const footer = closest(el, "footer,[role=contentinfo]");
      return !!footer && parentOf(footer) === page();
    };
    const isNear = (l) => part.has(l) || contains(line, l.el) || isTab(l.el);
    return leaves(page()).filter((l) => !isText(l) && isNear(l) && !isOfHeading(l.el) && !isInRow(l.el) && !isOfPage(l.el));
  }
  // An empty field to type in hides no row, and the tab that is open is the one that is read.
  function bringsMore(rows, head, top) {
    const isEmpty = (el) => is(el, FIELD) && !is(el, "select") && !el.value;
    const control = controlsBeside(rows, head, top).find((l) => !isEmpty(l.el) && attr(l.el, "aria-selected") !== "true");
    return control ? `the ${control.kind} "${control.said}" beside the list may bring more rows` : "";
  }
  // Whether the list says itself that it has more rows; -1 is said when nobody knows how many.
  function hasMoreThan(rows) {
    const ofSet = Number(rows.map((row) => attr(row, "aria-setsize")).find(Boolean)), table = closest(rows[0], "[aria-rowcount]");
    if (ofSet) return ofSet < 0 || ofSet > rows.length;
    const ofTable = table ? Number(attr(table, "aria-rowcount")) : 0;
    return ofTable < 0 || (!!table && ofTable > find(table, "tr,[role=row]").length);
  }
  // A field, a component's own tree and a frame are not read, and may say the name.
  function unreadSaying(name, head, top) {
    const isSaying = (field) => norm(field.value) === name && isShown(field) && before(head, field);
    if (find(top, FIELD).some(isSaying)) return "a field says the name, and nothing tells which row the field is in";
    const pageIn = (el) => shadowOf(el) || (is(el, "iframe,frame") && el.contentDocument && bodyOf(el.contentDocument));
    const packed = (text) => norm(text).replace(/ /g, "");
    const says = (root) => packed(textOf(root)).includes(packed(name)) || find(root, "*").some(hides);
    const hides = (el) => !!pageIn(el) && isShown(el) && says(pageIn(el));
    return find(page(), "*").some(hides) ? "a component or a frame says the name, and it is not read" : "";
  }

  // Whether an element belongs to the row.
  function holds({ el, inner, others }, asked) {
    let target = asked; // what is inside a component is where the component stands
    while (rootOf(target) !== document && rootOf(target).host) target = rootOf(target).host;
    if (isIn(others, target)) return "no";
    if (!contains(inner, target)) return "untold";
    const item = closest(target, ITEM);
    return item && item !== el && contains(inner, item) && leaves(item).length > 1 ? "untold" : "yes"; // an item in the item
  }

  // Whether an element stands beside the item that the row is, and may be in one row with it: in the largest block around the name
  // that is drawn again, and in no item there, this one or another.
  function isBeside({ el, outer }, asked) {
    const item = closest(asked, ITEM), own = closest(el, ITEM);
    return contains(outer || el, asked) && (!item || contains(item, el)) && !(own && contains(own, asked));
  }
  // Whether a control surely is the row's own, for a step that presses it. What is in a row may have controls too: a payment
  // in a loan, a file in a folder. So nothing around the control, up to the block that also says the row's name, may be the
  // name of such a thing: a text, a picture, a field, or a link or button that the other rows do not have. A row alone has
  // no other to ask, and there a button is taken for the row's and a link is not.
  function owns({ el, place, levels }, control) {
    const own = leaves(el).find((l) => l.el === control);
    const isSame = (l) => l !== own && l.kind === own.kind && l.text === own.text;
    // Not one of two, and not what a dialog over the page has as well.
    if (!own || all.some((l) => isSame(l) && (contains(el, l.el) || isAnnounced(l.el)))) return false;
    const others = levels.length ? levels[0].rivals.filter((s) => !isHeader(s) && controlsOf(s).length) : [];
    const isInAll = (l) => others.every((s) => leaves(s).some((x) => x.kind === l.kind && x.text === l.text));
    const isButton = (l) => l.kind === "button", isSign = (l) => !/[\p{L}\d]/u.test(l.text);
    const isOfRow = (l) => isSign(l) || (isButton(l) && mentions(l.text, place.name)) || (!isText(l) && (isButton(l) || others.length > 0) && isInAll(l));
    for (let block = parentOf(control); !contains(block, place.el); block = parentOf(block)) {
      const isInControl = (n) => contains(block, closest(n, CONTROL)), isLabelOnly = (n) => is(n, "div,section,ul,[role=group]");
      const said = leaves(block).filter((l) => l !== own && !(isText(l) && isInControl(l.el)));
      if (said.some((l) => is(l.el, FIELD) || !isOfRow(l))) return false;
      if (labelsIn(block).some((l) => !isInControl(l.el) && !isLabelOnly(l.el))) return false;
    }
    return true;
  }

  // -- the outline ----------------------------------------------------------------------------------------------------
  const MAX_ROWS = 30; // of one list: an outline is read, and each name in it is looked up again

  // Whether a heading is the title of a card in a list of cards, and not of a list. The next column of a board has its
  // heading where the first one has it, or holds rows.
  function isRowName(h, head) {
    const run = leaves(h);
    if (!run.length) return false;
    const { el, levels, why } = rowAround({ el: h, run, name: norm(textOf(h)) }, head, page());
    if (why || !levels.length || !levels[0].rivals.some((s) => areAlike(el, s, run))) return false;
    const twin = contains(parentOf(el), head) ? childAround(parentOf(el), head) : null;
    if ((twin && way(twin, head) === way(el, h)) || levels[0].rivals.some((s) => holdsRows(s, run, el))) return false;
    const isInList = (l) => !run.includes(l) && rowAround(placeOf(l), h, el).levels.length > 0;
    return !find(el, FIELD).length && !leaves(el).some(isInList);
  }
  // Whether rows are in the block: an item, or what is drawn again and says several things. `names` are the block's own.
  // A line without a button that begins with a word its `twin`, the block beside it, says too is a value ("Rate 5%").
  function holdsRows(block, names, twin) {
    const isItem = (n) => is(n, ITEM) && leaves(n).length > 0 && !names.some((l) => contains(n, l.el));
    const isInTwin = (l) => !!twin && hasLetter(l.text) && leaves(twin).some((x) => x.text === l.text);
    const isValue = (n) => !controlsOf(n).length && isInTwin(leaves(n)[0]);
    return find(block, "*").some((n) => isItem(n) || (leaves(n).length > 1 && isDrawnAgain(n) && !isValue(n)));
  }
  // Whether a name is a title and not what a row is called: "To do:", "Day 1" over one exercise, where the other blocks are
  // days too, or a ribbon ("Most popular") over the heading of a card.
  function isTitleOf(el, others, place) {
    const plain = withoutNumbers(place.name), heading = headingIn(el);
    const isNumbered = plain !== place.name && others.every((s) => namesAt(s, el, place).some((l) => withoutNumbers(l.text) === plain));
    const isInAll = (l) => others.every((s) => leaves(s).some((x) => x.text === l.text));
    const isSecond = (l) => canBeName(l) && !place.run.includes(l) && !areCells(l.el, place.el) && !isInAll(l);
    return place.name.endsWith(":") || (isNumbered && leaves(el).some(isSecond)) || (!!heading && before(place.el, heading));
  }
  // Whether `s` surely is a row when `el` is one, where `areAlike` finds nothing that both say: "Ann, Admin", "Bo, Member".
  // The first line of a table or of plain blocks may be its header, so only a list that is marked as one is trusted there.
  function isItemLike(el, s) {
    const isMarked = is(el, "tr,[role=row]") ? find(closest(el, LIST) || el, "th,[role=columnheader]").length > 0 : is(el, ITEM);
    return isMarked && !controlsOf(el).length && likeness(shapeOf(el), shapeOf(s)) === 1;
  }
  // The row that an outline may offer for a name, and the rows behind it, or null. A check is drafted from it, so it has to
  // be a row for sure: a block with another like it beside it, or an item that stands alone. A bare name is one only among
  // bare names, or the title line of a list would be a row. Two such blocks around one name are a part of a row and a row,
  // or a row and its group: then only an item is taken.
  function sureRow({ levels, place }, head) {
    const othersOf = (el) => beside(el, head).filter((s) => leaves(s).length > 0 && !isHeader(s));
    const isBare = (el) => leaves(el).length <= place.run.length;
    const isLike = (el, s) => namesAt(s, el, place).length > 0 && (areAlike(el, s, place.run) || isItemLike(el, s));
    const isSure = ({ el }) => {
      const others = othersOf(el);
      if (!others.length) return is(el, ITEM);
      return isBare(el) ? others.every((s) => isLike(el, s)) : others.some((s) => isLike(el, s));
    };
    const sure = levels.filter(isSure), [level] = sure.length > 1 ? sure.filter((l) => is(l.el, ITEM)) : sure;
    if (!level || closest(level.el, "nav,[role=navigation]")) return null;
    const { el } = level, others = othersOf(el), named = others.filter((s) => namesAt(s, el, place).length > 0);
    const isGroupOfRows = [el, ...named].some((s) => holdsRows(s, namesAt(s, el, place), s === el ? named[0] : el));
    const isFilter = isOnlyLink({ el, place }) && isOverText(parentOf(el), head, page());
    if (isGroupOfRows || isFilter || isTitleOf(el, others, place)) return null;
    return { el, behind: others.filter((s) => before(el, s) && (isBare(el) || isRow(s, el, place) || isItemLike(el, s))) };
  }
  // The page as headings, their rows, and what is in no row. A row has a name only when `resolve` finds it by that name.
  // Null when it is not done by `until`.
  function inventory(until) {
    const partOf = (head) => ({ head, rows: [], loose: [], more: 0, rowOf: rowFinder(head, page(), (row) => sureRow(row, head)) });
    const parts = [partOf(null)];
    const heads = headings(page()).filter((h) => isShown(h) && !closest(h, ITEM));
    const seen = new Set();
    for (const l of leaves(page())) {
      if (Date.now() > until) return null;
      const last = parts[parts.length - 1], h = heads.find((x) => contains(x, l.el));
      if (h && !seen.has(h) && !isIn(last.rows, h)) {
        seen.add(h);
        if (!last.head || !isRowName(h, last.head)) parts.push(partOf(h));
      }
      const part = parts[parts.length - 1];
      if ((part.head && contains(part.head, l.el)) || isIn(part.rows, l.el)) continue;
      const row = part.rowOf(l);
      if (!row) part.loose.push(l);
      else part.rows.push(row.el, ...row.behind);
    }
    for (const part of parts) part.loose = part.loose.filter((l) => !isIn(part.rows, l.el)); // "08:00" before the name of its row
    const described = parts.filter((p) => p.head || p.rows.length || p.loose.length).map((part) => describePart(part, until));
    return Date.now() > until ? null : described;
  }
  function describePart({ head, rows, loose }, until) {
    const heading = head ? clean(attr(head, "aria-label") || textOf(head)) : "", lists = new Map();
    for (const row of rows) lists.set(parentOf(row), [...(lists.get(parentOf(row)) || []), row]);
    const drawn = Array.from(lists.values(), (list) => list.slice(0, MAX_ROWS)).flat();
    const described = drawn.map((row) => (Date.now() > until ? null : describeRow(row, heading)));
    return { heading, rows: described, loose: loose.map(describeLeaf), more: rows.length - drawn.length };
  }
  const describeLeaf = (l) => (isText(l) ? `"${l.said}"` : `${l.kind} "${l.said}"`);
  function describeRow(row, heading) {
    const texts = leaves(row).filter(isText).map((l) => l.said);
    return { name: nameFor(row, heading), texts, controls: controlsOf(row).map(describeLeaf) };
  }
  // The first text of the row that can be a name, alone or with the text beside it, by which this row is found again. The
  // initials before a name are a picture of it, and what is over the heading of a card is a ribbon.
  function nameFor(row, heading) {
    const h = headingIn(row), texts = leaves(row).filter((l) => isWords(l) && !(h && before(l.el, h))), others = beside(row, null);
    const isShared = (l) => others.some((s) => leaves(s).some((x) => x.text === l.text));
    const isFound = (name) => {
      const found = resolve({ row: name, under: heading });
      return found.state === "one" && found.levels.some(({ el }) => el === row);
    };
    const isPicture = (i) => !!texts[i + 1] && isInitials(texts[i].text, texts[i + 1].text);
    const first = Math.max(texts.findIndex((l, i) => hasWord(l.text) && !isShared(l) && !isPicture(i)), 0);
    for (const [from, to] of [[first, first + 1], [first, first + 2], [first - 1, first + 1], [first - 1, first + 2]]) {
      const name = from < 0 ? "" : texts.slice(from, to).map((l) => l.said).join(" ");
      if (name && isFound(name)) return name;
    }
    return "";
  }

  // -- the engine -----------------------------------------------------------------------------------------------------
  // An engine gives back elements and nothing else, so an answer in words is the text of one that is in no page.
  function answer(value) {
    const el = Document.prototype.createElement.call(document, "span");
    el.textContent = JSON.stringify(value);
    return [el];
  }
  // Whether an element is in a line of the list that is no row of its own: a slot after the row, which was drawn empty before, or a table row
  // with fewer cells. An item found by its role does not hold it, and a person reads it as a part of the item.
  function isInSlot({ outer, place, others }, asked, seen) {
    const list = outer && parentOf(outer), line = list && list !== asked && contains(list, asked) ? childAround(list, asked) : null;
    if (!line || line === outer || isIn(others, line) || isHeader(line)) return false;
    const cellsOf = (el) => childrenOf(el).filter((n) => is(n, CELL)).length;
    const isNew = !!seen && seen.names.includes("") && !seen.names.includes(namesOf([line], way(outer, place.el))[0]);
    return isNew || cellsOf(line) < cellsOf(outer);
  }
  // Many elements in one question, for a list of hundreds. The engine runs once for each of them, one right after the other, so the
  // page is read for the first and is the same for the rest. They get one answer: how many there are of each kind. The page's own
  // root stands for no element, and is there when nothing else is.
  function askEach(want) {
    const row = resolve(want), isFound = row.state === "one", told = { yes: 0, no: 0, untold: 0, beside: 0 }, [el] = answer(told);
    const seen = want.seen ? JSON.parse(want.seen) : null;
    return (root) => {
      if (root !== document.documentElement) {
        told[isFound ? holds(row, root) : "untold"]++;
        if (isFound && (isBeside(row, root) || isInSlot(row, root, seen))) told.beside++;
        el.textContent = JSON.stringify(told);
      }
      return [el];
    };
  }
  // The heading that names the list of a row which was found without one, or "": under it that very row is found again. Without its
  // count, which the next step may change: one in brackets, or the number of rows that are there. "Week 7" keeps its number.
  function headingOf(want) {
    const row = resolve(want);
    if (row.state !== "one") return "";
    const above = headings(page()).filter((h) => before(h, row.el) && isShown(h)).reverse().slice(0, 10);
    const under = (text) => {
      const found = text && /\p{L}/u.test(text) ? resolve({ row: want.row, under: text }) : null;
      return found && found.state === "one" && found.el === row.el ? found : null;
    };
    for (const h of above) {
      const whole = [attr(h, "aria-label") || textOf(h), leaves(h).map((l) => l.said).join(" ")].map(clean).find(under);
      if (!whole) continue;
      const total = under(whole).others.length + 1, isTotal = (count) => Number((count.exec(whole) || [""])[0].replace(/\D/g, "")) === total;
      const counts = [IN_BRACKETS, ...[IN_FRONT, BEHIND].filter(isTotal)];
      return counts.map((count) => whole.replace(count, "")).find((text) => text !== whole && under(text)) || whole;
    }
    return "";
  }
  function ask(want, root) {
    if (want.ask === "heading") return answer(headingOf(want));
    if (want.ask === "inventory") return answer(inventory(Date.now() + want.ms));
    const row = resolve(want), isFound = row.state === "one";
    if (want.ask === "row") return isFound ? [row.inner] : [];
    if (want.ask === "holds") return answer({ says: isFound ? holds(row, root) : "untold", why: row.why });
    if (want.ask === "owns") return answer(isFound && owns(row, root));
    const seen = isFound ? row.seen || listOf(row, row.head, row.top, row.isSure) : null;
    return answer({ state: row.state, why: row.why, seen: seen ? JSON.stringify(seen) : "" });
  }
  let each = null; // the question about many elements that is being asked, until the script that asks it ends
  return {
    queryAll(root, body) {
      if (each && each.body === body) return each.tell(root);
      forgets.forEach((forget) => forget());
      readPage();
      const want = JSON.parse(body);
      each = want.ask === "each" ? { body, tell: askEach(want) } : null;
      if (!each) return ask(want, root);
      Promise.resolve().then(() => (each = null));
      return each.tell(root);
    },
    query(root, body) {
      return this.queryAll(root, body)[0] || null;
    },
  };
})()
