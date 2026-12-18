// Tests for the site's own scripts in docs/scripts/, run with
// `node --test CI/test_scripts.mjs`. Each script runs in a fresh context
// against a minimal document that models the theme's page lifecycle: the
// first page fires DOMContentLoaded, and instant navigation replaces the
// content and emits on document$ without firing it again.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const SCRIPTS = new URL("../docs/scripts/", import.meta.url);

// Compound selectors (tag and classes) joined by descendant combinators.
function matches(element, selector) {
  const compounds = selector.trim().split(/\s+/).map((compound) => {
    const [tag, ...classes] = compound.split(".");
    return { tag: tag.toUpperCase(), classes };
  });
  const fits = (node, { tag, classes }) =>
    node.classes !== undefined &&
    (tag === "" || node.tagName === tag) &&
    classes.every((name) => node.classes.includes(name));
  if (!fits(element, compounds.at(-1))) return false;
  let index = compounds.length - 2;
  for (let node = element.parentNode; node && index >= 0; node = node.parentNode) {
    if (fits(node, compounds[index])) index -= 1;
  }
  return index < 0;
}

class FakeNode {
  constructor() {
    this.parentNode = null;
    this.children = [];
    this.listeners = {};
  }
  addEventListener(type, listener) {
    (this.listeners[type] ??= []).push(listener);
  }
  append(...children) {
    for (const child of children) {
      child.parentNode = this;
      this.children.push(child);
    }
  }
  replaceChildren(...children) {
    this.children = [];
    this.append(...children);
  }
  *descendants() {
    for (const child of this.children) {
      yield child;
      yield* child.descendants();
    }
  }
  querySelectorAll(selector) {
    return [...this.descendants()].filter((node) => matches(node, selector));
  }
}

class FakeElement extends FakeNode {
  constructor(tag, classes, ...children) {
    super();
    this.tagName = tag.toUpperCase();
    this.classes = classes;
    this.append(...children);
  }
  matches(selector) {
    return matches(this, selector);
  }
  closest(selector) {
    for (let node = this; node instanceof FakeElement; node = node.parentNode) {
      if (node.matches(selector)) return node;
    }
    return null;
  }
  click() {
    const event = { type: "click", target: this, bubbles: true };
    for (let node = this; node; node = node.parentNode) {
      for (const listener of node.listeners.click ?? []) listener.call(node, event);
    }
  }
}

const element = (tag, classes, ...children) => new FakeElement(tag, classes, ...children);

// A problem page's content: the test harness with its Test button, and a
// button styled the same way outside it.
function problemPage() {
  const testButton = element("button", ["md-button", "md-button--primary"]);
  const otherButton = element("button", ["md-button", "md-button--primary"]);
  return {
    content: [element("div", ["pdiv"], testButton), otherButton],
    testButton,
    otherButton,
  };
}

function site(script) {
  const document = new FakeNode();
  const container = element("div", ["md-content"]);
  document.append(element("body", [], container));
  const observers = [];
  const document$ = {
    subscribe(observer) {
      observers.push(observer);
      if (document.loaded) observer(document);
      return { unsubscribe() {} };
    },
  };
  const context = { document, document$, location: { pathname: "" }, _paq: [] };
  context.window = context;
  vm.createContext(context);

  const show = ({ content }, title, pathname) => {
    container.replaceChildren(...content);
    document.title = title;
    context.location.pathname = pathname;
  };
  const emit = () => {
    document.loaded = true;
    for (const observer of observers) observer(document);
  };

  return {
    // Copied out of the script's realm, whose arrays have another prototype.
    get events() {
      return context._paq.map((entry) => [...entry]);
    },
    load(page, title, pathname) {
      show(page, title, pathname);
      vm.runInContext(readFileSync(new URL(script, SCRIPTS), "utf8"), context);
      for (const listener of document.listeners.DOMContentLoaded ?? []) {
        listener.call(document, { type: "DOMContentLoaded" });
      }
      emit();
    },
    navigate(page, title, pathname) {
      show(page, title, pathname);
      emit();
    },
  };
}

const event = (title, pathname) => [
  "trackEvent",
  "APL Quest Example",
  "Click",
  `${title} (${pathname})`,
];

test("reports a Test click on the first page of a visit", () => {
  const visit = site("track-test-buttons.js");
  const first = problemPage();
  visit.load(first, "APL Quest 2023-1", "/2023/1/");
  first.testButton.click();
  assert.deepEqual(visit.events, [event("APL Quest 2023-1", "/2023/1/")]);
});

test("reports a Test click on a page reached by instant navigation", () => {
  const visit = site("track-test-buttons.js");
  visit.load(problemPage(), "APL Quest 2023-1", "/2023/1/");
  const second = problemPage();
  visit.navigate(second, "APL Quest 2023-2", "/2023/2/");
  second.testButton.click();
  assert.deepEqual(visit.events, [event("APL Quest 2023-2", "/2023/2/")]);
});

test("reports each Test click once after several navigations", () => {
  const visit = site("track-test-buttons.js");
  visit.load(problemPage(), "APL Quest 2023-1", "/2023/1/");
  visit.navigate(problemPage(), "APL Quest 2023-2", "/2023/2/");
  const third = problemPage();
  visit.navigate(third, "APL Quest 2023-3", "/2023/3/");
  third.testButton.click();
  assert.deepEqual(visit.events, [event("APL Quest 2023-3", "/2023/3/")]);
});

test("ignores primary buttons outside the test harness", () => {
  const visit = site("track-test-buttons.js");
  const first = problemPage();
  visit.load(first, "APL Quest 2023-1", "/2023/1/");
  first.otherButton.click();
  assert.deepEqual(visit.events, []);
});
