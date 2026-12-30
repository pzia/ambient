import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createStatusFeature, batchStatusFiltersFromSearch } from "../src/features/status.js";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = relative => fs.readFileSync(path.join(root, relative), "utf8");
const json = relative => JSON.parse(read(relative));

class FakeClassList {
  constructor() { this.values = new Set(); }
  toggle(name, force) {
    if (force === undefined) {
      if (this.values.has(name)) this.values.delete(name);
      else this.values.add(name);
      return this.values.has(name);
    }
    if (force) this.values.add(name);
    else this.values.delete(name);
    return force;
  }
  contains(name) { return this.values.has(name); }
}

class FakeElement {
  constructor(dataset = {}) {
    this.dataset = dataset;
    this.hidden = false;
    this.style = { display: "" };
    this.classList = new FakeClassList();
    this.attributes = new Map();
    this.handlers = new Map();
    this.textContent = "";
  }
  addEventListener(type, handler) {
    const handlers = this.handlers.get(type) || [];
    handlers.push(handler);
    this.handlers.set(type, handlers);
  }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  toggleAttribute(name, force) {
    if (force) this.attributes.set(name, "");
    else this.attributes.delete(name);
    return Boolean(force);
  }
  click() {
    for (const handler of this.handlers.get("click") || []) handler({ currentTarget: this, target: this });
  }
}

function createFilterHarness() {
  const rows = ["pending", "running", "completed", "failed"].map(status => new FakeElement({ batchStatusRow: status }));
  const filters = ["pending", "running", "cancelling", "completed", "cancelled", "failed"].map(status => new FakeElement({ batchStatusFilter: status }));
  const active = new FakeElement();
  const all = new FakeElement();
  const count = new FakeElement();
  const empty = new FakeElement();
  const document = {
    querySelectorAll(selector) {
      if (selector === "[data-batch-status-row]") return rows;
      if (selector === "[data-batch-status-filter]") return filters;
      return [];
    },
    querySelector(selector) {
      if (selector === ".batch-filter-active") return active;
      if (selector === ".batch-filter-all") return all;
      if (selector === "#batch-visible-count") return count;
      if (selector === "#batch-status-filter-empty") return empty;
      return null;
    },
  };
  return { rows, filters, active, all, count, empty, document };
}

function visibleStatuses(rows) {
  return rows.filter(row => !row.hidden && row.style.display !== "none" && !row.classList.contains("is-filtered-out")).map(row => row.dataset.batchStatusRow);
}

test("le hotfix v0.34.1 de masquage Batch reste conservé", () => {
  assert.match(read("src/features/status.js"), /batchJobState\(job\)/);
  assert.match(read("src/features/status.js"), /job\?\.state \?\? job\?\.status/);
  assert.match(read("src/styles.css"), /\.batch-status-job\.is-filtered-out \{ display: none !important; \}/);
});

test("Status → Batch applique réellement pending + running puis les changements de filtre au DOM", () => {
  const originalDocument = globalThis.document;
  const harness = createFilterHarness();
  globalThis.document = harness.document;
  try {
    const state = { batchStatusFilters: new Set(["pending", "running"]) };
    const feature = createStatusFeature({
      api: {}, state,
      hasOperation: () => false,
      esc: value => String(value ?? ""),
      route: () => ({ name: "status" }),
      showToast: () => {},
      confirmAction: async () => false,
      refreshRouteInPlace: async () => {},
      apiItems: () => [],
      adminSettled: value => value,
      CONTRACT_PATHS: {},
      fmtDate: value => String(value ?? ""),
      fmtDuration: value => String(value ?? ""),
      formatBytes: value => String(value ?? ""),
      UI: {},
    });

    feature.bindStatus();
    assert.deepEqual(visibleStatuses(harness.rows), ["pending", "running"]);
    assert.equal(harness.count.textContent, "2 / 4");
    assert.equal(harness.rows[2].attributes.has("hidden"), true);
    assert.equal(harness.rows[2].attributes.get("aria-hidden"), "true");

    harness.all.click();
    assert.deepEqual(visibleStatuses(harness.rows), ["pending", "running", "completed", "failed"]);
    assert.equal(harness.count.textContent, "4 / 4");

    harness.filters.find(button => button.dataset.batchStatusFilter === "completed").click();
    assert.deepEqual(visibleStatuses(harness.rows), ["pending", "running", "failed"]);
    assert.equal(harness.rows[2].style.display, "none");

    harness.active.click();
    assert.deepEqual(visibleStatuses(harness.rows), ["pending", "running"]);
    assert.equal(harness.count.textContent, "2 / 4");
  } finally {
    globalThis.document = originalDocument;
  }
});


test("Status → Batch synchronise réellement les clics de filtre avec l’URL", () => {
  const originalDocument = globalThis.document;
  const originalLocation = globalThis.location;
  const originalHistory = globalThis.history;
  const harness = createFilterHarness();
  const replaced = [];
  globalThis.document = harness.document;
  globalThis.location = { pathname: "/status", search: "?view=batch&batch_status=running,failed", hash: "" };
  globalThis.history = {
    state: { source: "test" },
    replaceState(_state, _title, next) {
      replaced.push(next);
      const value = String(next);
      const q = value.indexOf("?");
      const h = value.indexOf("#");
      globalThis.location.search = q >= 0 ? value.slice(q, h >= 0 ? h : undefined) : "";
    },
  };
  try {
    const state = { batchStatusFilters: batchStatusFiltersFromSearch(globalThis.location.search) };
    const feature = createStatusFeature({
      api: {}, state,
      hasOperation: () => false,
      esc: value => String(value ?? ""),
      route: () => ({ name: "status" }),
      showToast: () => {},
      confirmAction: async () => false,
      refreshRouteInPlace: async () => {},
      apiItems: () => [],
      adminSettled: value => value,
      CONTRACT_PATHS: {},
      fmtDate: value => String(value ?? ""),
      fmtDuration: value => String(value ?? ""),
      formatBytes: value => String(value ?? ""),
      UI: {},
    });

    feature.bindStatus();
    assert.deepEqual(visibleStatuses(harness.rows), ["running", "failed"]);
    assert.equal(replaced.at(-1), "/status?view=batch&batch_status=running,failed");

    harness.all.click();
    assert.equal(replaced.at(-1), "/status?view=batch&batch_status=all");

    harness.active.click();
    assert.equal(replaced.at(-1), "/status?view=batch");
  } finally {
    if (originalDocument === undefined) delete globalThis.document; else globalThis.document = originalDocument;
    if (originalLocation === undefined) delete globalThis.location; else globalThis.location = originalLocation;
    if (originalHistory === undefined) delete globalThis.history; else globalThis.history = originalHistory;
  }
});
