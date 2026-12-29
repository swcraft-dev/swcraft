(function () {
  "use strict";

  // The page's limits: how much the list shows at a time and how the picture scales. The picture's geometry, the
  // accepted mock-up's margins and gaps, stays where it is drawn (labelLayout, lay, node), as do the tooltip's
  // offsets and how long a note stays.
  var LIMITS = {
    // Rows shown in the list, and how many more one click shows.
    listStep: 25,
    // Rows shown under each component in "By component" before its "Show all" button.
    componentRows: 5,
    // The picture's greatest height in pixels: with many links the scale shrinks until both sides fit in it.
    pictureHeight: 540,
    // The greatest height one link may take in pixels: with few links the picture is only as high as they need.
    linkHeight: 24,
    // Up to this many elements each have a band of their own.
    ownBands: 12,
    // With more, this many keep a band of their own and the rest share one.
    bandsBeforeOther: 11,
    // Components shown at a time in "By component".
    componentsStep: 10,
  };

  var STATE = { linked: "L", "confirm-again": "C", "not-linked": "N" };
  // The states in the order the page counts and stacks them.
  var STATE_ORDER = ["L", "C", "N"];
  var STATE_WORDS = { L: "Linked", C: "Confirm again", N: "Not linked" };
  var STATE_FILL = { L: "--btn", C: "--y", N: "--bad" };
  var NOT_LINKED = "nl";
  // The shared band of the elements, and of the documents, that have no band of their own.
  var OTHER = "other";
  var OTHER_DOCUMENT = -1;
  var NO_DOCUMENT = "No document";
  var NOT_DELIVERED = "The text was not delivered with the requirements.";
  var KIND_WORDS = {
    swc: "Component",
    interface: "Interface",
    composition: "Composition",
    task: "Task",
    processor: "Processor",
    core: "Core",
    memory: "Memory",
    partition: "Partition",
  };
  var REASONS = {
    "declared-twice": function () {
      return "the id is declared twice";
    },
    "not-a-version": function () {
      return "the version suffix is not a version";
    },
    "no-version": function () {
      return "no version stated";
    },
    stale: function (site) {
      return "linked at version " + site.stated + ", now version " + site.current;
    },
  };
  // Every unconfirmed site to a held requirement carries one of the REASONS.
  function reasonText(site) {
    return REASONS[site.reason](site);
  }
  var NOT_HELD_WORDS = { stub: "stub", "not-declared": "not declared" };
  var ICONS = {
    L: [["path", { d: "M3 8.5l3.2 3.2L13 5", fill: "none", stroke: "currentColor", "stroke-width": "2" }]],
    C: [
      ["path", { d: "M8 2l6.5 12h-13z", fill: "none", stroke: "currentColor", "stroke-width": "1.6" }],
      ["path", { d: "M8 6.5v3.4M8 11.2v1.3", stroke: "currentColor", "stroke-width": "1.6" }],
    ],
    N: [
      ["circle", { cx: "8", cy: "8", r: "6", fill: "none", stroke: "currentColor", "stroke-width": "1.7" }],
      ["path", { d: "M5 8h6", stroke: "currentColor", "stroke-width": "1.8" }],
    ],
  };

  function $(id) {
    return document.getElementById(id);
  }

  var picture = $("picture");
  // The namespace of the page's own <svg>, so the script names no address of its own.
  var SVG_NS = picture ? picture.namespaceURI : null;
  // In the VS Code tab the bridge defines window.swcraftHost before this script runs; a browser has none.
  var host = window.swcraftHost || null;

  function fill(element, attributes, children) {
    var name;
    for (name in attributes || {}) {
      var value = attributes[name];
      if (value === null || value === undefined || value === false) {
        continue;
      }
      element.setAttribute(name, value === true ? "" : String(value));
    }
    (children || []).forEach(function (child) {
      if (child === null || child === undefined || child === false) {
        return;
      }
      element.appendChild(
        typeof child === "object" ? child : document.createTextNode(String(child)),
      );
    });
    return element;
  }

  function h(tag, attributes, children) {
    return fill(document.createElement(tag), attributes, children);
  }

  function s(tag, attributes, children) {
    return fill(document.createElementNS(SVG_NS, tag), attributes, children);
  }

  function num(x) {
    return String(x).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  }

  // A count in a sentence is spelled out up to twenty, as English prose writes it.
  var NUMBER_WORDS = [
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty",
  ];

  function spelled(x) {
    return x < NUMBER_WORDS.length ? NUMBER_WORDS[x] : num(x);
  }

  function plural(x, word) {
    return num(x) + " " + word + (x === 1 ? "" : "s");
  }

  function icon(code) {
    return s(
      "svg",
      { class: "ic " + code, viewBox: "0 0 16 16", "aria-hidden": "true" },
      ICONS[code].map(function (part) {
        return s(part[0], part[1]);
      }),
    );
  }

  // A requirement's text as delivered may hold HTML's line break and character references: shown as a break and as
  // the character, never parsed as HTML. Any other tag or reference stays as it stands. The Link Requirements tab
  // reads a text by the same rule (linkingMarkup.ts), held alike by a shared vector of cases.
  var BREAK = /<br(?: ?\/)?>/gi;
  var REFERENCE = /&(?:(amp|lt|gt|quot|apos|nbsp)|#([0-9]{1,7})|#[xX]([0-9A-Fa-f]{1,6}));/g;
  var NAMED = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: "\u00a0" };

  function character(code) {
    var control = code <= 0x1f || (code >= 0x7f && code <= 0x9f);
    return control || (code >= 0xd800 && code <= 0xdfff) || code > 0x10ffff ? null : String.fromCodePoint(code);
  }

  function decoded(text) {
    return text.replace(REFERENCE, function (whole, name, decimal, hex) {
      if (name) {
        return NAMED[name];
      }
      var shown = character(decimal ? parseInt(decimal, 10) : parseInt(hex, 16));
      return shown === null ? whole : shown;
    });
  }

  // The children a text is shown as: its pieces as text, a <br> element at each line break.
  function shownText(text) {
    var children = [];
    text.split(BREAK).forEach(function (part, at) {
      if (at > 0) {
        children.push(h("br", {}, []));
      }
      if (part !== "") {
        children.push(decoded(part));
      }
    });
    return children;
  }

  // A text inside a sentence: its references shown, a line break as a space.
  function inlineText(text) {
    return decoded(text.split(BREAK).join(" "));
  }

  function byText(a, b) {
    return a < b ? -1 : a > b ? 1 : 0;
  }

  // --- The data ----------------------------------------------------------------------

  var block = $("swcraft-trace");
  var data = null;
  try {
    data = JSON.parse(block ? block.textContent : "");
  } catch (error) {
    data = null;
  }
  if (!data || !Array.isArray(data.rows) || !Array.isArray(data.elements) || !Array.isArray(data.sites)) {
    var head = $("head");
    if (head) {
      head.appendChild(h("h1", {}, ["This page holds no traceability it can read."]));
      head.appendChild(h("p", { class: "dim" }, ["Draw the traceability again."]));
    }
    return;
  }

  var elements = data.elements;
  var storages = new Set();
  elements.forEach(function (element) {
    storages.add(element.storage);
  });

  function elementLabel(index) {
    var element = elements[index];
    return element.kind === "swc" ? element.name : element.kind + " " + element.name;
  }

  function holderLabel(site) {
    return elementLabel(site.element) + (site.member ? "." + site.member.name : "");
  }

  var heldSites = new Map();
  var notHeld = [];
  data.sites.forEach(function (site) {
    if (site.reason in NOT_HELD_WORDS) {
      notHeld.push(site);
      return;
    }
    if (!heldSites.has(site.requirement)) {
      heldSites.set(site.requirement, []);
    }
    heldSites.get(site.requirement).push(site);
  });

  var named = new Set();
  data.rows.forEach(function (row) {
    if (row.document !== null) {
      named.add(row.document);
    }
  });
  var documents = Array.from(named).sort(byText);
  if (
    data.rows.some(function (row) {
      return row.document === null;
    })
  ) {
    documents.push(null);
  }

  // The name the Link Requirements tab shows of a document, computed with the page's data; the value where two
  // names would be equal.
  var shownNames = new Map(Array.isArray(data.documents) ? data.documents : []);

  function documentName(index) {
    if (index === OTHER_DOCUMENT) {
      return "Other: " + plural(restDocuments.size, "document");
    }
    var value = documents[index];
    return value === null ? NO_DOCUMENT : shownNames.get(value) || value;
  }

  // The whole document value, shown on hover where the name is shorter; null for no document and the shared band.
  function documentValue(index) {
    var value = index === OTHER_DOCUMENT ? null : documents[index];
    return value === null || value === documentName(index) ? null : value;
  }

  var byId = new Map();
  var entries = data.rows.map(function (row, index) {
    var sites = heldSites.get(row.id) || [];
    var els = [];
    sites.forEach(function (site) {
      if (els.indexOf(site.element) < 0) {
        els.push(site.element);
      }
    });
    var entry = {
      row: row,
      index: index,
      state: STATE[row.state],
      d: documents.indexOf(row.document),
      sites: sites,
      els: els,
      keys: els.length ? els.map(String) : [NOT_LINKED],
      open: false,
    };
    if (!byId.has(row.id)) {
      byId.set(row.id, entry);
    }
    return entry;
  });
  entries.forEach(function (entry) {
    var parents = entry.row.parents
      .map(function (parent) {
        if (parent.requirement === undefined) {
          return "";
        }
        var held = byId.get(parent.requirement);
        return parent.requirement + " " + (held ? held.row.title : "");
      })
      .join(" ");
    entry.search = [
      entry.row.id,
      parents,
      entry.row.title,
      entry.row.description,
      entry.els.map(elementLabel).join(" "),
    ]
      .join(" ")
      .toLowerCase();
  });

  // Every element some requirement row is linked to, in the order of its name.
  var linked = [];
  entries.forEach(function (entry) {
    entry.els.forEach(function (index) {
      if (linked.indexOf(index) < 0) {
        linked.push(index);
      }
    });
  });
  linked.sort(function (a, b) {
    return byText(elementLabel(a), elementLabel(b)) || a - b;
  });

  function keyName(key) {
    if (key === OTHER) {
      return "Other: " + plural(restElements.size, "component");
    }
    return key === NOT_LINKED ? STATE_WORDS.N : elementLabel(+key);
  }

  // --- The bands of the picture ----------------------------------------------------------

  // Up to LIMITS.ownBands items each keep a band; with more, the largest LIMITS.bandsBeforeOther keep one, in
  // the given order, and the rest share one band.
  function grouped(items, size) {
    if (items.length <= LIMITS.ownBands) {
      return { kept: items.slice(), rest: new Set() };
    }
    var position = new Map();
    items.forEach(function (item, at) {
      position.set(item, at);
    });
    var ranked = items.slice().sort(function (a, b) {
      return size(b) - size(a) || position.get(a) - position.get(b);
    });
    var kept = new Set(ranked.slice(0, LIMITS.bandsBeforeOther));
    return {
      kept: items.filter(function (item) {
        return kept.has(item);
      }),
      rest: new Set(ranked.slice(LIMITS.bandsBeforeOther)),
    };
  }

  var documentRows = documents.map(function () {
    return 0;
  });
  var load = new Map();
  var fromDocument = new Map();
  entries.forEach(function (entry) {
    documentRows[entry.d] += 1;
    entry.els.forEach(function (index) {
      load.set(index, (load.get(index) || 0) + 1);
      if (!fromDocument.has(index)) {
        fromDocument.set(
          index,
          documents.map(function () {
            return 0;
          }),
        );
      }
      fromDocument.get(index)[entry.d] += 1;
    });
  });

  var documentBands = grouped(
    documents.map(function (_, index) {
      return index;
    }),
    function (index) {
      return documentRows[index];
    },
  );
  var restDocuments = documentBands.rest;
  var left = documentBands.kept.concat(restDocuments.size ? [OTHER_DOCUMENT] : []);

  function documentSide(index) {
    return restDocuments.has(index) ? OTHER_DOCUMENT : index;
  }

  var elementBands = grouped(linked, function (index) {
    return load.get(index);
  });
  var restElements = elementBands.rest;

  function elementSide(index) {
    return restElements.has(index) ? OTHER : String(index);
  }

  function keySide(key) {
    return key === OTHER || key === NOT_LINKED ? key : elementSide(+key);
  }

  // The left band an element gets most of its links from, as its position on the left.
  function mainBand(index) {
    var counts = left.map(function () {
      return 0;
    });
    fromDocument.get(index).forEach(function (rows, d) {
      counts[left.indexOf(documentSide(d))] += rows;
    });
    return counts.indexOf(Math.max.apply(null, counts));
  }

  var main = new Map();
  elementBands.kept.forEach(function (index) {
    main.set(index, mainBand(index));
  });
  // The right side by the band most links come from, then by size, so that bands cross less.
  var right = elementBands.kept
    .slice()
    .sort(function (a, b) {
      return main.get(a) - main.get(b) || load.get(b) - load.get(a);
    })
    .map(String)
    .concat(restElements.size ? [OTHER] : [], [NOT_LINKED]);

  entries.forEach(function (entry) {
    var side = [];
    entry.keys.forEach(function (key) {
      var band = keySide(key);
      if (side.indexOf(band) < 0) {
        side.push(band);
      }
    });
    entry.side = side;
  });

  var leftTally = new Map();
  var rightTally = new Map();
  entries.forEach(function (entry) {
    var d = documentSide(entry.d);
    leftTally.set(d, (leftTally.get(d) || 0) + 1);
    entry.side.forEach(function (key) {
      rightTally.set(key, (rightTally.get(key) || 0) + 1);
    });
  });

  function groupsNote() {
    var words = "";
    if (restDocuments.size) {
      words += "The " + spelled(LIMITS.bandsBeforeOther) +
        " documents with the most requirements have their own band, the others share one. ";
    }
    if (restElements.size) {
      words += "The " + spelled(LIMITS.bandsBeforeOther) +
        " components with the most links have their own band, the others share one. ";
    }
    return words;
  }

  // --- What is shown -------------------------------------------------------------------

  var filter = { d: null, e: null, s: null, u: null, q: "" };
  var by = "r";
  var more = LIMITS.listStep;
  var groupsShown = LIMITS.componentsStep;
  // Per opened chain ("<row>|<chain>"), the requirement ids whose parents are shown, from the first parent up.
  var paths = new Map();

  function count(code) {
    return entries.filter(function (entry) {
      return entry.state === code;
    }).length;
  }

  function derivedFrom(entry, identifier) {
    return entry.row.parents.some(function (parent) {
      return parent.requirement === identifier;
    });
  }

  function inDocument(entry) {
    return filter.d === null || (filter.d === OTHER_DOCUMENT ? restDocuments.has(entry.d) : entry.d === filter.d);
  }

  function inElement(entry) {
    return filter.e === null || (filter.e === OTHER ? entry.side.indexOf(OTHER) >= 0 : entry.keys.indexOf(filter.e) >= 0);
  }

  function hit(entry) {
    return (
      inDocument(entry) &&
      inElement(entry) &&
      (!filter.s || entry.state === filter.s) &&
      (!filter.u || derivedFrom(entry, filter.u)) &&
      (!filter.q || entry.search.indexOf(filter.q) >= 0)
    );
  }

  function anyFilter() {
    return filter.d !== null || filter.e !== null || !!filter.s || !!filter.u || !!filter.q;
  }

  function drawHead() {
    var total = entries.length;
    var states = h("div", { class: "states" });
    STATE_ORDER.forEach(function (code) {
      states.appendChild(
        h("button", { type: "button", "data-s": code }, [
          icon(code),
          h("b", {}, [num(count(code))]),
          STATE_WORDS[code],
        ]),
      );
    });
    $("head").replaceChildren(
      h("h1", {}, [num(total - count("N")) + " of " + num(total) + " requirements are linked to the architecture"]),
      h("p", { class: "dim" }, [
        data.project + ", drawn by SWCraft from the model. The same model always gives the same page.",
      ]),
      states,
    );
  }

  function drawSelects() {
    var docs = [h("option", { value: "" }, ["All documents"])];
    documents.forEach(function (_, index) {
      docs.push(h("option", { value: String(index), title: documentValue(index) }, [documentName(index)]));
    });
    if (restDocuments.size) {
      docs.push(h("option", { value: String(OTHER_DOCUMENT) }, [documentName(OTHER_DOCUMENT)]));
    }
    $("doc").replaceChildren.apply($("doc"), docs);
    var els = [h("option", { value: "" }, ["All components"])];
    linked.forEach(function (index) {
      els.push(h("option", { value: String(index) }, [elementLabel(index)]));
    });
    if (restElements.size) {
      els.push(h("option", { value: OTHER }, [keyName(OTHER)]));
    }
    els.push(h("option", { value: NOT_LINKED }, [STATE_WORDS.N]));
    $("el").replaceChildren.apply($("el"), els);
  }

  // --- The picture -----------------------------------------------------------------------

  // A label's width as drawn; where nothing is laid out (a hidden tab), a generous estimate.
  function measurer() {
    var probe = s("text", {});
    picture.appendChild(probe);
    return function (text) {
      probe.textContent = text;
      var measured = probe.getComputedTextLength ? probe.getComputedTextLength() : 0;
      return measured > 0 ? measured : text.length * 8.4;
    };
  }

  function labelWidths(texts) {
    var width = measurer();
    return texts.map(function (text) {
      return width(text);
    });
  }

  // A name too long for its side, on two lines no wider than *room*: broken after a "/" or at a space, never inside
  // a word, and the count stays with the last word. Where no break gives two lines that narrow, the break that gives
  // the narrowest two, and the picture is laid out wider than its box and drawn smaller (drawFlow) before a name is
  // cut. Two lines fit in the slot of one (a band's 20 and the gap of 14 after it), so a picture of such names is laid
  // out as before.
  function wrapLabel(label, room) {
    var width = measurer();
    var pieces = label.split("/").join("/\n").split(" ").join("\n ").split("\n").filter(Boolean);
    if (pieces.length > 1) {
      pieces.splice(-2, 2, pieces[pieces.length - 2] + pieces[pieces.length - 1]);
    }
    var best = [label];
    var bestWidth = width(label);
    if (bestWidth <= room) {
      return best;
    }
    for (var k = 1; k < pieces.length; k++) {
      var lines = [pieces.slice(0, k).join("").trim(), pieces.slice(k).join("").trim()];
      var wide = Math.max(width(lines[0]), width(lines[1]));
      if (wide <= room && width(pieces.slice(0, k + 1).join("").trim()) > room) {
        return lines;
      }
      if (wide < bestWidth) {
        best = lines;
        bestWidth = wide;
      }
    }
    return best;
  }

  var LINE_HEIGHT = 16;
  // The width the picture is laid out for where its box has none (a hidden tab): the accepted mock-up's narrowest.
  var UNLAID_PICTURE_WIDTH = 548;
  // The space between two bands of one side.
  var BAND_GAP = 14;

  function widest(lines) {
    return Math.max.apply(
      null,
      labelWidths(
        lines.reduce(function (all, some) {
          return all.concat(some);
        }, []),
      ),
    );
  }

  // Where the names go in a box *base* wide: each side's lines, the bars' places x0 and x1, and the picture's width.
  // A name ends 10 before the left bar and starts 10 after the right one, with 4 to the edge; the margins grow to the
  // longest name. When the names do not fit beside each other, the right side first gives up its least width and keeps
  // only the room its own names need, then the left names, then the right ones, take two lines (wrapLabel); only a
  // picture whose names still do not fit is laid out wider than its box, and drawFlow draws it smaller to the box's
  // width, so no name and no count is ever cut or scrolled out of sight.
  function labelLayout(base) {
    var leftLabels = left.map(function (id) {
      return documentName(id) + " " + num(leftTally.get(id) || 0);
    });
    var rightLabels = right.map(function (key) {
      return keyName(key) + " " + num(rightTally.get(key) || 0);
    });
    var leftLeast = Math.min(236, Math.max(204, base * 0.33));
    var rightLeast = base < 800 ? 200 : 216;
    var leftLines = leftLabels.map(function (label) {
      return [label];
    });
    var rightLines = rightLabels.map(function (label) {
      return [label];
    });
    var leftMargin = Math.max(leftLeast, widest(leftLines) + 14);
    var rightMargin = Math.max(rightLeast, widest(rightLines) + 14);
    if (leftMargin + 144 + rightMargin > base) {
      rightMargin = widest(rightLines) + 14;
    }
    if (leftMargin + 144 + rightMargin > base) {
      var leftRoom = Math.max(leftLeast, base - 144 - rightMargin) - 14;
      leftLines = leftLabels.map(function (label) {
        return wrapLabel(label, leftRoom);
      });
      leftMargin = Math.max(leftLeast, widest(leftLines) + 14);
    }
    if (leftMargin + 144 + rightMargin > base) {
      var rightRoom = Math.max(rightLeast, base - 144 - leftMargin) - 14;
      rightLines = rightLabels.map(function (label) {
        return wrapLabel(label, rightRoom);
      });
      rightMargin = widest(rightLines) + 14;
    }
    // Names that still do not fit narrow the bands' middle from 144 to 96 before the picture grows.
    var width = Math.max(
      base,
      leftMargin + Math.max(96, Math.min(144, base - leftMargin - rightMargin)) + rightMargin,
    );
    return { leftLines: leftLines, rightLines: rightLines, x0: leftMargin, x1: width - rightMargin, width: width };
  }

  // The ribbons, one per document band, element band and state with its count of links, in the order they are
  // stacked; and each band's links on either side.
  function bandLinks() {
    var bands = new Map();
    entries.forEach(function (entry) {
      entry.side.forEach(function (key) {
        var band = [documentSide(entry.d), key, entry.state].join("|");
        bands.set(band, (bands.get(band) || 0) + 1);
      });
    });
    var links = Array.from(bands).map(function (pair) {
      var parts = pair[0].split("|");
      return { d: +parts[0], e: parts[1], s: parts[2], v: pair[1] };
    });
    var totals = { d: new Map(), e: new Map() };
    links.forEach(function (link) {
      totals.d.set(link.d, (totals.d.get(link.d) || 0) + link.v);
      totals.e.set(link.e, (totals.e.get(link.e) || 0) + link.v);
    });
    links.sort(function (a, b) {
      return (
        left.indexOf(a.d) - left.indexOf(b.d) ||
        right.indexOf(a.e) - right.indexOf(b.e) ||
        STATE_ORDER.indexOf(a.s) - STATE_ORDER.indexOf(b.s)
      );
    });
    return { links: links, totals: totals };
  }

  // The bands *ids* of one side at *unit* pixels a link: each one's top, height, links and the top of its next
  // ribbon (a), and the side's end.
  function lay(ids, totals, unit) {
    var y = 8;
    var placed = {};
    ids.forEach(function (id) {
      var v = totals.get(id) || 0;
      var height = Math.max(v * unit, 4);
      var gap = Math.max(0, 20 - height);
      placed[id] = { y: y + gap / 2, h: height, v: v, a: y + gap / 2 };
      y += height + gap + BAND_GAP;
    });
    placed.end = y;
    return placed;
  }

  // The scale shrinks until both sides fit in the greatest height; at the greatest scale the picture is only as
  // high as its taller side. A step search rather than a closed form, kept because the pictures already drawn
  // (the per-band floor and the gaps make the height piecewise in the unit) stay the same.
  function scaled(totals) {
    var tallest = LIMITS.pictureHeight;
    var unit = Math.min(LIMITS.linkHeight, tallest / Math.max(entries.length, 1));
    for (
      var step = 0;
      step < 2000 && Math.max(lay(left, totals.d, unit).end, lay(right, totals.e, unit).end) > tallest;
      step++
    ) {
      unit *= 0.985;
    }
    var leftPlaces = lay(left, totals.d, unit);
    var rightPlaces = lay(right, totals.e, unit);
    var height = unit < LIMITS.linkHeight ? tallest : Math.ceil(Math.max(leftPlaces.end, rightPlaces.end));
    var shift = (height - leftPlaces.end) / 2;
    left.forEach(function (id) {
      leftPlaces[id].y += shift;
      leftPlaces[id].a += shift;
    });
    return { unit: unit, leftPlaces: leftPlaces, rightPlaces: rightPlaces, height: height };
  }

  // The ribbons' paths, each lit when *any* filter of the picture is chosen and the ribbon is inside it.
  function ribbons(links, frame, scale, any) {
    var litDocument = filter.d === null ? null : documentSide(filter.d);
    var litElement = filter.e === null ? null : keySide(filter.e);
    var x0 = frame.x0;
    var x1 = frame.x1;
    var middle = (x0 + x1) / 2;
    return links.map(function (link) {
      var height = link.v * scale.unit;
      var a = scale.leftPlaces[link.d].a;
      var b = scale.rightPlaces[link.e].a;
      scale.leftPlaces[link.d].a += height;
      scale.rightPlaces[link.e].a += height;
      var on =
        any &&
        (litDocument === null || litDocument === link.d) &&
        (litElement === null || litElement === link.e) &&
        (!filter.s || filter.s === link.s);
      return s("path", {
        class: "rib" + (on ? " on" : ""),
        "data-r": link.d + "|" + link.e + "|" + link.s,
        "data-tip":
          plural(link.v, "link") +
          ", " +
          STATE_WORDS[link.s].toLowerCase() +
          ": " +
          documentName(link.d) +
          " to " +
          keyName(link.e),
        fill: "var(" + STATE_FILL[link.s] + ")",
        d:
          "M" + (x0 + 8) + " " + a + "C" + middle + " " + a + " " + middle + " " + b + " " + (x1 - 8) + " " + b +
          "V" + (b + height) + "C" + middle + " " + (b + height) + " " + middle + " " + (a + height) + " " +
          (x0 + 8) + " " + (a + height) + "Z",
      });
    });
  }

  // A name of one line: the name and its count, dimmed; of several, one tspan per line, the count on the last.
  function labelText(lines, x) {
    var last = lines[lines.length - 1];
    var cut = last.lastIndexOf(" ");
    var tally = s("tspan", { fill: "var(--dim)" }, [last.slice(cut + 1)]);
    if (lines.length === 1) {
      return [last.slice(0, cut + 1), tally];
    }
    return lines.map(function (line, at) {
      var dy = at === 0 ? -((lines.length - 1) * LINE_HEIGHT) / 2 : LINE_HEIGHT;
      var words = at === lines.length - 1 ? [line.slice(0, cut + 1), tally] : [line];
      return s("tspan", { class: "ln", x: x, dy: dy }, words);
    });
  }

  // One band's bar and name at *place*, with the area a click reaches, on the left side or the right of *frame*.
  function node(frame, place, onLeft, lines, attribute, value) {
    var attributes = { class: "nb" };
    attributes[attribute] = value;
    var x = onLeft ? frame.x0 : frame.x1 - 6;
    var tx = onLeft ? x - 10 : x + 16;
    var reach = Math.max(18, (lines.length * LINE_HEIGHT) / 2 + 2);
    return s("g", attributes, [
      s("rect", {
        x: onLeft ? 0 : frame.x1 + 2,
        y: place.y + place.h / 2 - reach,
        width: onLeft ? frame.x0 : frame.width - frame.x1 - 2,
        height: 2 * reach,
        fill: "transparent",
      }),
      s("rect", { class: "nd", x: x, y: place.y, width: 6, height: place.h, rx: 2 }),
      s(
        "text",
        { x: tx, y: place.y + place.h / 2 + 5, "text-anchor": onLeft ? "end" : "start" },
        labelText(lines, tx),
      ),
    ]);
  }

  function drawFlow() {
    var box = $("flow");
    var base = box.clientWidth || UNLAID_PICTURE_WIDTH;
    var frame = labelLayout(base);
    var sized = bandLinks();
    var scale = scaled(sized.totals);
    var any = filter.d !== null || filter.e !== null || !!filter.s;
    box.setAttribute("class", "flow" + (any ? " has" : ""));
    var parts = ribbons(sized.links, frame, scale, any);
    left.forEach(function (id, at) {
      var band = node(frame, scale.leftPlaces[id], true, frame.leftLines[at], "data-d", String(id));
      parts.push(fill(band, { "data-tip": documentValue(id) }, []));
    });
    right.forEach(function (key, at) {
      parts.push(node(frame, scale.rightPlaces[key], false, frame.rightLines[at], "data-e", key));
    });
    // The picture is always as wide as its box (trace_page.css): laid out wider, it is drawn smaller, its names and
    // counts with it, and never scrolls, so a name or a count is never cut at the box's edge.
    picture.setAttribute("viewBox", "0 0 " + frame.width + " " + scale.height);
    picture.setAttribute("role", "img");
    picture.setAttribute(
      "aria-label",
      "Links from " + plural(documents.length, "document") + " to " + plural(linked.length, "component") +
        ". The list below holds the same data.",
    );
    picture.replaceChildren.apply(picture, parts);
  }

  // --- A requirement's chain -------------------------------------------------------------

  function openButton(storage, text) {
    return h("button", { type: "button", class: "lk", "data-open": storage }, [text]);
  }

  function reasonsOf(entry) {
    var texts = [];
    entry.sites.forEach(function (site) {
      if (!site.confirmed) {
        var text = reasonText(site);
        if (texts.indexOf(text) < 0) {
          texts.push(text);
        }
      }
    });
    return texts;
  }

  // One parent entry of a box: its id, its text, and what may be opened above it.
  function parentEntry(parent, onPath, chainKey, depth) {
    if (parent.requirement === undefined) {
      if (parent.element !== undefined) {
        return [openButton(elements[parent.element].storage, elements[parent.element].name)];
      }
      return [h("span", {}, [parent.layer + ":" + parent.name]), h("span", {}, ["The model does not hold this element."])];
    }
    var identifier = parent.requirement;
    var held = byId.get(identifier);
    var parts = [
      h("button", { type: "button", class: "lk", "data-u": identifier }, [identifier]),
      h("span", {}, held ? shownText(held.row.title) : [NOT_DELIVERED]),
    ];
    if (!parent.confirmed && held) {
      parts.push(h("small", {}, [icon("C"), " " + STATE_WORDS.C]));
    }
    if (onPath.indexOf(identifier) >= 0) {
      parts.push(h("small", { class: "rep" }, ["repeats, already on this chain"]));
    } else if (held && held.row.parents.length) {
      var opened = paths.get(chainKey) || [];
      parts.push(
        h("button", { type: "button", class: "lk", "data-up": chainKey + "|" + depth + "|" + identifier }, [
          opened[depth] === identifier ? "Hide its parent" : "Show its parent",
        ]),
      );
    }
    return parts;
  }

  function parentBox(label, parents, onPath, chainKey, depth) {
    var children = [h("small", {}, [label])];
    parents.forEach(function (parent) {
      children.push(h("div", { class: "pe" }, parentEntry(parent, onPath, chainKey, depth)));
    });
    return h("li", {}, children);
  }

  function elementSteps(entry) {
    if (!entry.els.length) {
      return h("li", { class: "gap" }, [
        h("small", {}, ["Component"]),
        h("span", {}, [icon("N"), " No component fulfils it yet."]),
      ]);
    }
    return h(
      "li",
      { class: "pairs" },
      entry.els.map(function (index) {
        var element = elements[index];
        var step = h("div", { class: "step" }, [
          h("small", {}, [KIND_WORDS[element.kind]]),
          openButton(element.storage, element.name),
        ]);
        if (element.kind !== "swc") {
          return h("div", { class: "pair one" }, [step]);
        }
        var own = sitesOf(entry, index);
        var members = own.filter(function (site) {
          return site.member;
        });
        var kinds = new Set(
          members.map(function (site) {
            return site.member.kind;
          }),
        );
        var label = kinds.size === 1 ? (kinds.has("port") ? "Port" : "Runnable") : "Port or runnable";
        var memberStep = h("div", { class: "step" }, [h("small", {}, [label])]);
        members.forEach(function (site) {
          memberStep.appendChild(openButton(element.storage, site.member.name));
        });
        if (members.length < own.length) {
          memberStep.appendChild(h("span", {}, ["The whole component is linked."]));
        }
        return h("div", { class: "pair" }, [step, memberStep]);
      }),
    );
  }

  function sitesOf(entry, index) {
    return entry.sites.filter(function (site) {
      return site.element === index;
    });
  }

  function meStep(entry) {
    var reasons = reasonsOf(entry);
    return h("li", { class: "me" }, [
      h("small", {}, ["Software requirement"]),
      h("b", {}, [entry.row.id]),
      h("span", {}, [
        icon(entry.state),
        " " + STATE_WORDS[entry.state] + (reasons.length ? ": " + reasons.join("; ") : ""),
      ]),
    ]);
  }

  function parentLabel(parent) {
    if (parent.element !== undefined) {
      return KIND_WORDS[elements[parent.element].kind];
    }
    return parent.requirement === undefined ? "Element" : "System requirement";
  }

  function chain(entry, parent, k) {
    var chainKey = entry.index + "|" + k;
    var steps = [];
    if (parent === null) {
      steps.push(h("li", {}, [h("small", {}, ["System requirement"]), h("span", {}, ["None. This requirement names no parent."])]));
    } else {
      var opened = parent.requirement === undefined ? [] : paths.get(chainKey) || [];
      var onPath = [entry.row.id];
      // The levels above the first parent, the highest first.
      var upper = [];
      var below = [entry.row.id, parent.requirement];
      for (var depth = 0; depth < opened.length; depth++) {
        var held = byId.get(opened[depth]);
        if (!held) {
          break;
        }
        var parents = held.row.parents;
        upper.unshift(
          parentBox(
            parents.length === 1 ? "Parent requirement" : "Parent requirements",
            parents,
            below.slice(),
            chainKey,
            depth + 1,
          ),
        );
        if (opened[depth + 1] !== undefined) {
          below.push(opened[depth + 1]);
        }
      }
      steps = steps.concat(upper);
      steps.push(parentBox(parentLabel(parent), [parent], onPath, chainKey, 0));
    }
    steps.push(meStep(entry));
    steps.push(elementSteps(entry));
    return h("ol", { class: "chain" }, steps);
  }

  function chains(entry) {
    var parents = entry.row.parents;
    if (!parents.length) {
      return [chain(entry, null, 0)];
    }
    return parents.map(function (parent, k) {
      return chain(entry, parent, k);
    });
  }

  // --- The list --------------------------------------------------------------------------

  function stateCell(entry) {
    var cell = h("div", { class: "st" }, [icon(entry.state), " " + STATE_WORDS[entry.state]]);
    entry.sites.forEach(function (site) {
      if (!site.confirmed) {
        cell.appendChild(
          h("small", { class: "why" }, [
            holderLabel(site) + ": " + reasonText(site),
          ]),
        );
      }
    });
    return cell;
  }

  function rowView(entry) {
    var row = entry.row;
    var children = [
      h("div", {}, [
        h("button", { type: "button", class: "t", "data-x": entry.index, "aria-expanded": String(entry.open) }, [row.id]),
        h("p", { "data-x": entry.index }, shownText(row.title)),
      ]),
      h(
        "div",
        { class: "els" },
        entry.els.map(function (index) {
          return openButton(elements[index].storage, elementLabel(index));
        }),
      ),
      stateCell(entry),
    ];
    if (entry.open) {
      var full = [];
      if (row.description) {
        full.push(h("p", {}, shownText(row.description)));
      }
      full = full.concat(chains(entry));
      full.push(
        h("dl", {}, [
          h("dt", {}, ["Document"]),
          h("dd", {}, [row.document === null ? NO_DOCUMENT : row.document]),
          h("dt", {}, ["Safety level"]),
          h("dd", {}, [row.asil === null ? "Not stated" : row.asil]),
          h("dt", {}, ["Version"]),
          h("dd", {}, [row.version]),
        ]),
      );
      children.push(h("div", { class: "full" }, full));
    }
    return h("div", { class: "row" }, children);
  }

  function drawList() {
    var shown = entries.filter(hit);
    var any = anyFilter();
    $("clear").hidden = !any;
    $("clear-picture").hidden = !any;
    var parts = [];
    var counted;
    if (any) {
      counted = plural(shown.length, "requirement") + " of " + num(entries.length);
      if (filter.u) {
        var parent = byId.get(filter.u);
        counted += ", derived from " + filter.u + (parent ? ": " + inlineText(parent.row.title) : "");
      }
    } else {
      counted = "All " + plural(entries.length, "requirement");
    }
    parts.push(h("p", { class: "dim" }, [counted]));
    if (by === "r") {
      shown.slice(0, more).forEach(function (entry) {
        parts.push(rowView(entry));
      });
      if (shown.length > more) {
        parts.push(
          h("p", {}, [h("button", { type: "button", id: "more" }, ["Show " + Math.min(LIMITS.listStep, shown.length - more) + " more"])]),
        );
      }
    } else {
      var drawn = 0;
      var notShown = 0;
      linked
        .map(String)
        .concat([NOT_LINKED])
        .forEach(function (key) {
          if (filter.e !== null && filter.e !== key && !(filter.e === OTHER && keySide(key) === OTHER)) {
            return;
          }
          var group = shown.filter(function (entry) {
            return entry.keys.indexOf(key) >= 0;
          });
          if (!group.length) {
            return;
          }
          if (++drawn > groupsShown) {
            notShown += 1;
            return;
          }
          parts.push(
            h("h3", {}, [
              key === NOT_LINKED ? STATE_WORDS.N : openButton(elements[+key].storage, elementLabel(+key)),
              h("span", { class: "dim" }, [plural(group.length, "requirement")]),
            ]),
          );
          group.slice(0, LIMITS.componentRows).forEach(function (entry) {
            parts.push(rowView(entry));
          });
          if (group.length > LIMITS.componentRows) {
            parts.push(h("p", {}, [h("button", { type: "button", "data-e": key }, ["Show all " + num(group.length)])]));
          }
        });
      if (notShown) {
        parts.push(
          h("p", { class: "next" }, [
            h("button", { type: "button", id: "more-components" }, [
              "Show " + Math.min(LIMITS.componentsStep, notShown) + " more components",
            ]),
            " ",
            h("span", { class: "dim" }, [num(notShown) + " left"]),
          ]),
        );
      }
    }
    if (!shown.length) {
      parts.push(h("p", {}, ["Nothing matches. Clear the filter to see everything."]));
    }
    $("list").replaceChildren.apply($("list"), parts);
  }

  function drawNotHeld() {
    var section = $("notheld");
    if (!section) {
      return;
    }
    section.hidden = !notHeld.length;
    $("notheld-list").replaceChildren.apply(
      $("notheld-list"),
      notHeld.map(function (site) {
        return h("div", { class: "nh" }, [
          openButton(elements[site.element].storage, holderLabel(site)),
          h("span", {}, [site.requirement]),
          h("span", { class: "dim" }, [NOT_HELD_WORDS[site.reason]]),
        ]);
      }),
    );
  }

  function draw() {
    drawFlow();
    document.querySelectorAll("[data-s]").forEach(function (button) {
      button.setAttribute("aria-pressed", String(filter.s === button.getAttribute("data-s")));
    });
    document.querySelectorAll("[data-by]").forEach(function (button) {
      button.setAttribute("aria-pressed", String(by === button.getAttribute("data-by")));
    });
    $("doc").value = filter.d === null ? "" : String(filter.d);
    $("el").value = filter.e === null ? "" : filter.e;
    drawList();
  }

  // --- What a click does -------------------------------------------------------------------

  var timer = null;
  function say(text) {
    $("say").textContent = text;
    clearTimeout(timer);
    timer = setTimeout(function () {
      $("say").textContent = "";
    }, 3500);
  }

  function open(storage) {
    if (!storages.has(storage)) {
      return;
    }
    if (host) {
      host.open(storage);
    } else {
      say("In VS Code this opens " + storage + ".");
    }
  }

  function firstPage() {
    more = LIMITS.listStep;
    groupsShown = LIMITS.componentsStep;
  }

  // What the filter and the order select, to tell a click that changes them from one that changes nothing.
  function selection() {
    return [filter.d, filter.e, filter.s, filter.u, filter.q, by].join("|");
  }

  function clearFilter() {
    filter = { d: null, e: null, s: null, u: null, q: "" };
    $("q").value = "";
  }

  // A click on the picture that reaches no band and no name: the picture's own <svg>, or a part of it.
  function onEmptyPicture(target) {
    return !!target.closest && target.closest("svg") === picture;
  }

  function toggleParent(value) {
    var parts = value.split("|");
    var chainKey = parts[0] + "|" + parts[1];
    var depth = +parts[2];
    var identifier = parts.slice(3).join("|");
    var opened = (paths.get(chainKey) || []).slice(0, depth);
    if ((paths.get(chainKey) || [])[depth] !== identifier) {
      opened.push(identifier);
    }
    paths.set(chainKey, opened);
  }

  // The element at or above *target* that carries *attribute*, or null.
  function holding(target, attribute) {
    return target.closest ? target.closest("[" + attribute + "]") : null;
  }

  // Choose what a click on *target* selects: the filter it sets or clears, or the order. Returns what it reached,
  // or null for a click that selects nothing.
  function choose(target) {
    var found = holding(target, "data-r");
    if (found) {
      var band = found.getAttribute("data-r").split("|");
      filter.d = +band[0];
      filter.e = band[1];
      filter.s = band[2];
      return "band";
    }
    found = holding(target, "data-u");
    if (found) {
      filter.u = found.getAttribute("data-u");
      return "parent";
    }
    found = holding(target, "data-d");
    if (found) {
      filter.d = +found.getAttribute("data-d");
      return "document";
    }
    found = holding(target, "data-e");
    if (found) {
      filter.e = found.getAttribute("data-e");
      if (found.tagName === "BUTTON") {
        by = "r";
      }
      return "element";
    }
    found = holding(target, "data-s");
    if (found) {
      filter.s = found.getAttribute("data-s");
      return "state";
    }
    found = holding(target, "data-by");
    if (found) {
      by = found.getAttribute("data-by");
      return "order";
    }
    if (target.id === "clear" || target.id === "clear-picture" || onEmptyPicture(target)) {
      clearFilter();
      return "clear";
    }
    return null;
  }

  function clicked(target) {
    var found = holding(target, "data-open");
    if (found) {
      open(found.getAttribute("data-open"));
      return;
    }
    found = holding(target, "data-up");
    if (found) {
      toggleParent(found.getAttribute("data-up"));
      drawList();
      return;
    }
    found = holding(target, "data-x");
    if (found) {
      var index = +found.getAttribute("data-x");
      entries[index].open = !entries[index].open;
      drawList();
      var toggle = document.querySelector('button[data-x="' + index + '"]');
      if (toggle) {
        toggle.focus({ preventScroll: true });
      }
      return;
    }
    if (target.id === "more") {
      more += LIMITS.listStep;
      drawList();
      return;
    }
    if (target.id === "more-components") {
      groupsShown += LIMITS.componentsStep;
      drawList();
      return;
    }
    // A click selects; a second click on the selected one changes nothing, the list's page included, and only
    // Clear filter or the picture's empty place clears it.
    var before = selection();
    var reached = choose(target);
    if (reached === null || selection() === before) {
      return;
    }
    firstPage();
    draw();
    if (reached === "parent") {
      $("clear").focus();
      $("req").scrollIntoView();
    }
  }

  document.addEventListener("click", function (event) {
    clicked(event.target);
  });
  $("doc").addEventListener("change", function (event) {
    filter.d = event.target.value === "" ? null : +event.target.value;
    firstPage();
    draw();
  });
  $("el").addEventListener("change", function (event) {
    filter.e = event.target.value || null;
    firstPage();
    draw();
  });
  $("q").addEventListener("input", function (event) {
    filter.q = event.target.value.trim().toLowerCase();
    firstPage();
    draw();
  });
  document.addEventListener("pointermove", function (event) {
    var tip = $("tip");
    var band = event.target && event.target.closest ? event.target.closest("[data-tip]") : null;
    tip.hidden = !band;
    if (band) {
      tip.textContent = band.getAttribute("data-tip");
      tip.style.left = Math.min(event.clientX + 14, window.innerWidth - 310) + "px";
      tip.style.top = event.clientY + 16 + "px";
    }
  });
  window.addEventListener("resize", drawFlow);

  drawHead();
  if ($("groups")) {
    $("groups").textContent = groupsNote();
  }
  drawSelects();
  drawNotHeld();
  draw();
})();
