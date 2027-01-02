import { test, expect, chromium } from "@playwright/test";
import { execFileSync } from "node:child_process";
test("correction, concurrence, Unicode, undo et reprise", async () => {
  test.setTimeout(120000);
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
  });
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
  });
  page.on("pageerror", (error) => console.error(error.message));
  page.on("response", (r) => {
    if (r.status() >= 400) console.error(r.status(), new URL(r.url()).pathname);
  });
  const url = "http://127.0.0.1:8765";
  const auth = { Authorization: "Bearer " + process.env.TEST_TOKEN };
  const get = async (id = 1) =>
    await (
      await page.request.get(url + "/api/v1/sessions/" + id, { headers: auth })
    ).json();
  const activeId = async () =>
    Number(
      await page
        .locator("aside button.active")
        .evaluate((el) => el.firstChild?.textContent?.match(/·\s*(\d+)/)?.[1]),
    );
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
  await expect(
    page.getByRole("button", {
      name: "File STT : 0 en attente · 0 en cours",
      exact: true,
    }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", {
      name: "Latence STT : indisponible",
      exact: true,
    }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Stockage accessible", exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Réglages" }).click();
  await expect(page.getByText("Modèles CPU")).toBeVisible();
  const nano = page.getByRole("checkbox", { name: /Cohere Nano/ });
  const mode = page.getByRole("combobox", { name: "Transcription Nano" });
  await expect(nano).not.toBeChecked();
  await expect(mode).toBeHidden();
  await nano.check();
  await expect(mode).toHaveValue("verbatim");
  await mode.selectOption("clean");
  const apply = page.getByRole("button", { name: "Appliquer" });
  await apply.click();
  await expect(page.getByText("Paramètres enregistrés")).toBeVisible();
  await page.reload();
  await page.getByRole("button", { name: "Réglages" }).click();
  await expect(mode).toHaveValue("clean");
  await nano.uncheck();
  await expect(mode).toBeHidden();
  await apply.click();
  await expect(page.getByText("Paramètres enregistrés")).toBeVisible();
  await expect(page.getByLabel("Volume de stockage")).toBeHidden();
  await page.getByRole("button", { name: "Paramètres avancés" }).click();
  await expect(page.getByLabel("Volume de stockage")).toBeVisible();
  await expect(page.getByText(/Tiny sans texte final/)).toBeVisible();
  await expect(page.locator(".settings pre")).toBeHidden();
  await page.getByText("Diagnostic technique").click();
  await expect(page.locator(".settings pre")).toContainText("tiny_empty");
  await page.getByRole("button", { name: "Réglages rapides" }).click();
  await expect(page.getByText("Modèles CPU")).toBeVisible();
  await page.getByRole("button", { name: "Réglages" }).click();
  await page.getByText("Nouvelle session").click();
  const editor = page.locator(".cm-content");
  await editor.click();
  await page.keyboard.insertText(
    "@Amelie : Et il faut décider maintenant Super projet. Oui mais quelles actions ?",
  );
  await expect.poll(async () => (await get()).rev).toBe(1);
  await page.keyboard.press("Control+a");
  const correction =
    "@nathalie : Et il faut décider maintenant SUPERPRO.\n@amelie: Oui mais quelles actions ?\n! À revoir 🟠 #suivi.des-actions";
  await page.keyboard.insertText(correction);
  await page.keyboard.press("Control+Home");
  await page.keyboard.press("Shift+ArrowRight");
  execFileSync(
    ".venv/bin/python",
    [
      "-c",
      `from ambient.store import db
from ambient.core import *
with db(True) as d:
 s=session(d,1)
 change(d,1,Edit(base=s['rev'],oid="audio:test",pos=len(s["body"]),before="",insert="\\nSuite"),"append")`,
    ],
    { cwd: "..", env: { ...process.env, PYTHONPATH: "." } },
  );
  await expect(editor).toContainText("Suite");
  expect(await page.evaluate(() => getSelection()?.toString())).toBe("@");
  await expect
    .poll(async () => (await get()).body)
    .toBe(correction + "\nSuite");
  await page.keyboard.press("Control+z");
  await expect(editor).toContainText("Suite");
  await page.keyboard.press("Control+y");
  await expect(editor).toContainText("SUPERPRO");
  // Attend l'acquittement avant de recharger : un reload en plein milieu
  // d'une sauvegarde en vol laisserait un draft non acquitté (conflit).
  await expect(page.getByText("Enregistré", { exact: true })).toBeVisible();
  await page.reload();
  await expect(editor).toContainText("SUPERPRO");
  await editor.click();
  await page.context().setOffline(true);
  await page.keyboard.press("Control+End");
  await page.keyboard.insertText(" hors ligne");
  await expect(page.getByText(/Hors ligne · nouvelle tentative/)).toBeVisible();
  await page.context().setOffline(false);
  await expect.poll(async () => (await get()).body).toContain("hors ligne");
  await page.context().setOffline(true);
  await page.keyboard.insertText(" brouillon");
  const remote = await get();
  const res = await page.request.post(url + "/api/v1/sessions/1/operations", {
    headers: auth,
    data: {
      oid: "other",
      base: remote.rev,
      pos: 0,
      before: "@",
      insert: "@Autre ",
    },
  });
  expect(res.ok()).toBeTruthy();
  await page.context().setOffline(false);
  await expect.poll(async () => (await get()).body).toContain("brouillon");
  await expect.poll(async () => (await get()).body).toContain("@Autre");
  await expect(page.locator(".bar > span")).toHaveText("Enregistré");
  expect(await activeId()).toBe(1);
  await expect(page.getByText("Sauver dans une copie")).toHaveCount(0);
  await page.context().setOffline(true);
  await editor.click();
  await page.keyboard.press("Control+Home");
  await page.keyboard.press("ArrowRight");
  for (let i = 0; i < 5; i++) await page.keyboard.press("Shift+ArrowRight");
  await page.keyboard.insertText("Local");
  const ambiguous = await get();
  const overlap = await page.request.post(
    url + "/api/v1/sessions/1/operations",
    {
      headers: auth,
      data: {
        oid: "ambiguous",
        base: ambiguous.rev,
        pos: 1,
        before: "Autre",
        insert: "Distant",
      },
    },
  );
  expect(overlap.ok()).toBeTruthy();
  await page.context().setOffline(false);
  await expect(
    page.getByRole("button", { name: "Garder ma correction" }),
  ).toBeVisible();
  await expect(page.getByText("Sauver dans une copie")).toBeVisible();
  await page.getByRole("button", { name: "Garder ma correction" }).click();
  await expect
    .poll(async () => (await get()).body)
    .toContain("@Local nathalie");
  await expect(page.locator(".bar > span")).toHaveText("Enregistré");
  expect((await get()).body).not.toContain("Distant");
  expect(await activeId()).toBe(1);
  await expect(page.getByText("Sauver dans une copie")).toHaveCount(0);
  execFileSync(
    ".venv/bin/python",
    [
      "-c",
      "from ambient.audio import save;save(bytes(32000),'synthetic',0,1);save(bytes(32000),'synthetic',2,1)",
    ],
    { cwd: ".." },
  );
  await page
    .getByRole("button", { name: "Afficher l’audio et les versions" })
    .click();
  await expect(page.getByText(/Extrait 1 \/ 2/)).toBeVisible();
  await page.getByRole("button", { name: "Lire l’extrait" }).click();
  await expect(page.locator("audio")).toHaveCount(1);
  await page.getByRole("button", { name: "Extrait suivant" }).click();
  await expect(page.getByText(/Extrait 2 \/ 2/)).toBeVisible();
  await expect(page.locator("audio")).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Extrait suivant" }),
  ).toBeDisabled();
  await page.getByRole("button", { name: "Extrait précédent" }).click();
  await page.getByRole("button", { name: /^Annuler le job/ }).click();
  await page.getByRole("button", { name: /^Relancer le job/ }).click();
  await expect(
    page.getByRole("button", { name: /^Annuler le job/ }),
  ).toBeVisible();
  const previousId = await activeId();
  await page.getByText("Nouvelle session").click();
  await expect.poll(activeId).not.toBe(previousId);
  const liveId = await activeId();
  const lines = Array.from({ length: 40 }, (_, i) => "ligne " + i);
  const initial = ["Intro 🐦", "phrase à corriger", "fin", ...lines].join("\n");
  const expected = [
    "Introduction 🚀 🐦",
    "expression corrigée 🟠",
    "fin",
    ...lines,
    "Tiny final 😀",
  ].join("\n");
  await editor.click();
  await page.keyboard.insertText(initial);
  await expect.poll(async () => (await get(liveId)).rev).toBe(1);
  let release = () => {};
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  let markArrived = () => {};
  const arrived = new Promise<void>((resolve) => {
    markArrived = resolve;
  });
  await page.route("**/api/v1/sessions/*/operations", async (route) => {
    markArrived();
    await gate;
    await route.continue();
  });
  await editor.click();
  await page.keyboard.press("Control+Home");
  await page.keyboard.press("ArrowDown");
  for (let i = 0; i < 17; i++) await page.keyboard.press("Shift+ArrowRight");
  await page.keyboard.insertText("expression corrigée 🟠");
  await page.keyboard.press("Control+Home");
  await page.keyboard.press("ArrowDown");
  for (let i = 0; i < 11; i++) await page.keyboard.press("ArrowRight");
  for (let i = 0; i < 8; i++) await page.keyboard.press("Shift+ArrowRight");
  const scroller = page.locator(".cm-scroller");
  await scroller.evaluate((el) => {
    el.scrollTop = 120;
  });
  await page.waitForTimeout(100);
  const scroll = await scroller.evaluate((el) => el.scrollTop);
  expect(scroll).toBeGreaterThan(0);
  await arrived;
  execFileSync(
    ".venv/bin/python",
    [
      "-c",
      `from ambient.store import db
from ambient.core import *
with db(True) as d:
 s=session(d,${liveId})
 change(d,${liveId},Edit(base=s['rev'],oid="audio:live-intro",pos=0,before="Intro",insert="Introduction 🚀"),"upgrade")
 d.execute("insert into assets(id,sid,source,start) values('live-a',${liveId},'synthetic',0)")
 reconcile(d,${liveId},"live-a","partial","Tiny")
 reconcile(d,${liveId},"live-a","partial","Tiny début")
 reconcile(d,${liveId},"live-a","partial","Tiny début 🐦")
 reconcile(d,${liveId},"live-a","nano","Tiny final 😀")`,
    ],
    { cwd: "..", env: { ...process.env, PYTHONPATH: "." } },
  );
  await expect(editor).toContainText("Introduction 🚀");
  await expect(editor).toContainText("expression corrigée 🟠");
  await expect(editor).toContainText("Tiny final 😀");
  expect((await get(liveId)).body).not.toContain("expression corrigée");
  expect(await page.evaluate(() => getSelection()?.toString())).toBe(
    "corrigée",
  );
  expect(
    await page.evaluate(() =>
      document.activeElement?.classList.contains("cm-content"),
    ),
  ).toBeTruthy();
  expect(await scroller.evaluate((el) => el.scrollTop)).toBe(scroll);
  release();
  await expect.poll(async () => (await get(liveId)).body).toBe(expected);
  await expect(page.locator(".bar > span")).toHaveText("Enregistré");
  await page.unroute("**/api/v1/sessions/*/operations");
  expect(await activeId()).toBe(liveId);
  await expect(page.getByText("Sauver dans une copie")).toHaveCount(0);
  expect((await get(liveId)).body.match(/Tiny final 😀/g)).toHaveLength(1);
  expect(
    (await get(liveId)).body.match(/expression corrigée 🟠/g),
  ).toHaveLength(1);
  expect(await page.evaluate(() => getSelection()?.toString())).toBe(
    "corrigée",
  );
  await page.keyboard.press("Control+z");
  await expect(editor).not.toContainText("expression corrigée");
  await expect(editor).toContainText("Tiny final 😀");
  await page.keyboard.press("Control+y");
  await expect(editor).toContainText("expression corrigée 🟠");
  await expect(editor).toContainText("Tiny final 😀");
  await expect.poll(async () => (await get(liveId)).body).toBe(expected);
  await expect(page.locator(".bar > span")).toHaveText("Enregistré");
  let releaseOverlap = () => {};
  const overlapGate = new Promise<void>((resolve) => {
    releaseOverlap = resolve;
  });
  let markOverlap = () => {};
  const overlapArrived = new Promise<void>((resolve) => {
    markOverlap = resolve;
  });
  await page.route("**/api/v1/sessions/*/operations", async (route) => {
    markOverlap();
    await overlapGate;
    await route.continue();
  });
  await page.keyboard.press("Control+End");
  await page.keyboard.press("Shift+Home");
  await page.keyboard.insertText("correction humaine 🟠");
  await overlapArrived;
  execFileSync(
    ".venv/bin/python",
    [
      "-c",
      `from ambient.store import db
from ambient.core import reconcile
with db(True) as d:
 reconcile(d,${liveId},"live-a","2b","Proposition machine")`,
    ],
    { cwd: "..", env: { ...process.env, PYTHONPATH: "." } },
  );
  const machineRev = (await get(liveId)).rev;
  await expect
    .poll(() =>
      page.evaluate(
        (id) => JSON.parse(sessionStorage.getItem("draft-" + id) || "{}").rev,
        liveId,
      ),
    )
    .toBe(machineRev);
  await expect(editor).toContainText("correction humaine 🟠");
  await expect(editor).not.toContainText("Proposition machine");
  await expect(
    page.getByRole("button", { name: "Garder ma correction" }),
  ).toHaveCount(0);
  releaseOverlap();
  const corrected = expected.replace("Tiny final 😀", "correction humaine 🟠");
  await expect.poll(async () => (await get(liveId)).body).toBe(corrected);
  await expect(page.locator(".bar > span")).toHaveText("Enregistré");
  await page.unroute("**/api/v1/sessions/*/operations");
  execFileSync(
    ".venv/bin/python",
    [
      "-c",
      `from ambient.store import db
from ambient.core import reconcile
with db(True) as d:
 reconcile(d,${liveId},"live-a","2b","Proposition ultérieure")`,
    ],
    { cwd: "..", env: { ...process.env, PYTHONPATH: "." } },
  );
  await expect.poll(async () => (await get(liveId)).body).toBe(corrected);
  const proposals = await (
    await page.request.get(url + "/api/v1/sessions/" + liveId + "/documents", {
      headers: auth,
    })
  ).json();
  expect(
    proposals.some(
      (p: any) =>
        p.kind === "stt_proposal:2b" && p.value === "Proposition ultérieure",
    ),
  ).toBeTruthy();
  expect(await activeId()).toBe(liveId);
  const oids: string[] = [];
  let loseAck = true;
  await page.route("**/api/v1/sessions/*/operations", async (route) => {
    oids.push(route.request().postDataJSON().oid);
    if (loseAck) {
      loseAck = false;
      const response = await route.fetch();
      await route.fulfill({ response, status: 503, body: "accusé perdu" });
    } else await route.continue();
  });
  await editor.click();
  await page.keyboard.press("Control+End");
  await page.keyboard.insertText(" ✅");
  await expect
    .poll(async () => (await get(liveId)).body)
    .toBe(corrected + " ✅");
  await expect(page.locator(".bar > span")).toHaveText("Enregistré");
  await page.unroute("**/api/v1/sessions/*/operations");
  expect(oids.length).toBeGreaterThan(0);
  expect(new Set(oids).size).toBe(1);
  expect((await get(liveId)).body.match(/✅/g)).toHaveLength(1);
  const beforeGap = await get(liveId);
  let eventCalls = 0;
  const eventsPattern = /\/api\/v1\/sessions\/\d+\/events\?after=\d+/;
  await page.route(eventsPattern, async (route) => {
    const target = route
      .request()
      .url()
      .includes("/sessions/" + liveId + "/events");
    if (!target) return route.continue();
    eventCalls++;
    if (eventCalls > 1) return route.continue();
    const payload = JSON.stringify({
      oid: "duplicate",
      base: 0,
      pos: 0,
      before: "",
      insert: "",
    });
    const event = (rev: number) =>
      "data: " + JSON.stringify({ rev, origin: "append", payload }) + "\n\n";
    await route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body: event(beforeGap.rev) + event(beforeGap.rev + 2),
    });
  });
  await page.locator("aside button.active").click();
  await expect.poll(() => eventCalls).toBeGreaterThanOrEqual(2);
  await editor.click();
  await page.keyboard.press("Control+End");
  execFileSync(
    ".venv/bin/python",
    [
      "-c",
      `from ambient.store import db
from ambient.core import *
with db(True) as d:
 for oid,text in (("gap-a","GAP1"),("gap-b","GAP2")):
  s=session(d,${liveId})
  change(d,${liveId},Edit(base=s['rev'],oid=oid,pos=len(s['body']),before="",insert="\\n"+text),"append")`,
    ],
    { cwd: "..", env: { ...process.env, PYTHONPATH: "." } },
  );
  await expect
    .poll(async () => (await get(liveId)).body)
    .toBe(corrected + " ✅\nGAP1\nGAP2");
  await expect(editor).toContainText("GAP1");
  await expect(editor).toContainText("GAP2");
  await expect(page.locator(".bar > span")).toHaveText("Enregistré");
  expect((await editor.innerText()).match(/GAP1/g)).toHaveLength(1);
  expect((await editor.innerText()).match(/GAP2/g)).toHaveLength(1);
  expect((await get(liveId)).body.match(/GAP1/g)).toHaveLength(1);
  expect((await get(liveId)).body.match(/GAP2/g)).toHaveLength(1);
  await page.unroute(eventsPattern);
  expect(await activeId()).toBe(liveId);
  // #115/#197 : renommage direct du titre dans la barre (Entrée valide, Échap annule).
  const currentId = await activeId();
  const titleInput = page.getByRole("textbox", { name: "Titre de la session" });
  await expect(titleInput).toBeVisible();
  await titleInput.fill("Réunion weekly");
  await page.keyboard.press("Enter");
  await expect(page.getByText("Titre renommé")).toBeVisible();
  await expect
    .poll(async () => (await get(currentId)).title)
    .toBe("Réunion weekly");
  await titleInput.fill("Brouillon annulé");
  await page.keyboard.press("Escape");
  await expect(titleInput).toHaveValue("Réunion weekly");
  expect((await get(currentId)).title).toBe("Réunion weekly");
  // #85 : le clic sur un indicateur ouvre le diagnostic détaillé.
  await page.getByRole("button", { name: /Stockage accessible/ }).click();
  await expect(page.getByText("Diagnostic technique")).toBeVisible();
  await browser.close();
});

test("autosave des réglages rapides (#245)", async () => {
  test.setTimeout(60000);
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
  });
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
  });
  page.on("pageerror", (error) => console.error(error.message));
  const url = "http://127.0.0.1:8765";
  const auth = { Authorization: "Bearer " + process.env.TEST_TOKEN };
  const settings = async () =>
    await (
      await page.request.get(url + "/api/v1/settings", { headers: auth })
    ).json();
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
  await page.getByRole("button", { name: "Réglages" }).click();
  await expect(page.getByText("Modèles CPU")).toBeVisible();

  // Les cases du mode rapide sauvegardent sans clic sur « Appliquer ».
  const nano = page.getByRole("checkbox", { name: /Cohere Nano/ });
  const initialProfiles = (await settings()).profiles;
  if (initialProfiles.includes("nano")) {
    await nano.uncheck();
    await expect
      .poll(async () => (await settings()).profiles)
      .not.toContain("nano");
  }
  await nano.check();
  await expect.poll(async () => (await settings()).profiles).toContain("nano");

  // Le select du mode Nano suit aussi en autosave, dans les deux sens.
  const mode = page.getByRole("combobox", { name: "Transcription Nano" });
  const initialMode = (await settings()).nano_mode;
  const other = initialMode === "clean" ? "verbatim" : "clean";
  await mode.selectOption(other);
  await expect.poll(async () => (await settings()).nano_mode).toBe(other);
  await mode.selectOption(initialMode);
  await expect.poll(async () => (await settings()).nano_mode).toBe(initialMode);

  // La case glossaire Tiny aussi, avec restauration de l'état initial.
  const bias = page.getByLabel("Favoriser les termes validés dans TinyASR");
  const initialBias = (await settings()).tiny_glossary;
  await bias.setChecked(!initialBias);
  await expect
    .poll(async () => (await settings()).tiny_glossary)
    .toBe(!initialBias);
  await bias.setChecked(initialBias);
  await expect
    .poll(async () => (await settings()).tiny_glossary)
    .toBe(initialBias);

  // Persistance après rechargement, sans avoir cliqué « Appliquer ».
  await page.reload();
  await page.getByRole("button", { name: "Réglages" }).click();
  await expect(nano).toBeChecked();
  await expect(mode).toHaveValue(initialMode);

  // Nettoie : restaure les profils initiaux.
  await nano.uncheck();
  await expect
    .poll(async () => (await settings()).profiles)
    .not.toContain("nano");
  if (initialProfiles.includes("nano")) {
    await nano.check();
    await expect
      .poll(async () => (await settings()).profiles)
      .toContain("nano");
  }
  await browser.close();
});

test("indicateurs de fonctionnement, diagnostics et accessibilité", async () => {
  test.setTimeout(120000);
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
  });
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
  });
  page.on("pageerror", (error) => console.error(error.message));
  const url = "http://127.0.0.1:8765";
  const auth = { Authorization: "Bearer " + process.env.TEST_TOKEN };
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
  const activeId = async () =>
    Number(
      await page
        .locator("aside button.active")
        .evaluate((el) => el.firstChild?.textContent?.match(/·\s*(\d+)/)?.[1]),
    );
  const previousId = await activeId();
  await page.getByRole("button", { name: /Nouvelle session/ }).click();
  await expect.poll(activeId).not.toBe(previousId);
  const sessionId = await activeId();
  const readBody = async () =>
    (
      await (
        await page.request.get(url + "/api/v1/sessions/" + sessionId, {
          headers: auth,
        })
      ).json()
    ).body;
  const connectivity = page.getByRole("button", {
    name: "API : connectée · SSE : connecté",
    exact: true,
  });
  await expect(connectivity).toBeVisible();
  const record = page.getByRole("button", { name: /Record :/ });
  const streams = page.getByRole("button", { name: /flux actifs|Flux :/ });
  await expect(record).toBeVisible();
  await expect(streams).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBeTruthy();
  const editor = page.locator(".cm-content");
  const expectedText = Array.from(
    { length: 40 },
    (_, index) => `ligne ${index}`,
  ).join("\n");
  await editor.click();
  await page.keyboard.insertText(expectedText);
  await expect(page.locator(".bar > span")).toHaveText("Enregistré");
  await page.keyboard.press("Control+Home");
  await page.keyboard.press("Shift+ArrowRight");
  const scroller = page.locator(".cm-scroller");
  await scroller.evaluate((el) => {
    el.scrollTop = 120;
  });
  await page.waitForTimeout(100);
  const selection = await page.evaluate(() => getSelection()?.toString());
  const scroll = await scroller.evaluate((el) => el.scrollTop);
  const topbarHeight = await page
    .locator(".topbar")
    .evaluate((el) => el.getBoundingClientRect().height);
  const editorHeight = await scroller.evaluate(
    (el) => el.getBoundingClientRect().height,
  );
  expect(scroll).toBeGreaterThan(0);

  let mode = "alert";
  await page.route("**/api/v1/status", async (route) => {
    if (mode === "offline") return route.abort();
    const response = await route.fetch();
    const health = await response.json();
    if (mode === "alert") {
      Object.assign(health, {
        capture_assessment: "capture_degraded",
        pending_clips: 2,
        tiny_empty: 3,
        backlog_seconds: 12.5,
        pending_oldest_age_s: 4,
        mounted: false,
        jobs: [
          {
            profile: "tiny",
            state: "pending",
            count: 2,
            backlog_seconds: 12.5,
            oldest_age_s: 30,
            by_origin: { live: 1, reprocess: 1 },
          },
          {
            profile: "nano",
            state: "running",
            count: 1,
            backlog_seconds: 7,
            oldest_age_s: 45,
            by_origin: { reprocess: 1 },
          },
          {
            profile: "2b",
            state: "cancelling",
            count: 1,
            backlog_seconds: 3,
            oldest_age_s: 60,
            by_origin: { unknown: 1 },
          },
        ],
        oldest_job_age: 60,
        latency_ms: {
          first_partial: { count: 0, last: null, p50: null, p95: null },
          tiny_final: { count: 2, last: 120, p50: 110, p95: 180 },
        },
      });
    } else {
      delete health.jobs;
      delete health.pending_clips;
      delete health.tiny_empty;
      delete health.backlog_seconds;
      delete health.pending_oldest_age_s;
      delete health.mounted;
      delete health.space;
      health.capture_assessment = "unknown";
      health.latency_ms.tiny_final = {
        count: 0,
        last: null,
        p50: null,
        p95: null,
      };
    }
    await route.fulfill({ response, json: health });
  });

  const capture = page.getByRole("button", {
    name: "Capture : dégradée",
    exact: true,
  });
  const queue = page.getByRole("button", {
    name: "File STT : 2 en attente · 1 en cours · 1 arrêt en cours",
    exact: true,
  });
  const latency = page.getByRole("button", {
    name: "STT final : p95 180 ms",
    exact: true,
  });
  const samples = page.getByRole("button", {
    name: "Extraits : attention · 2 à récupérer · 3 Tiny vide",
    exact: true,
  });
  const storage = page.getByRole("button", {
    name: "Alerte : volume déconnecté",
    exact: true,
  });
  await expect(capture).toBeVisible({ timeout: 10000 });
  await expect(queue).toBeVisible();
  await expect(latency).toBeVisible();
  await expect(samples).toBeVisible();
  await expect(storage).toBeVisible();
  expect(await page.evaluate(() => getSelection()?.toString())).toBe(selection);
  expect(await scroller.evaluate((el) => el.scrollTop)).toBe(scroll);
  expect(
    await page
      .locator(".topbar")
      .evaluate((el) => el.getBoundingClientRect().height),
  ).toBe(topbarHeight);
  expect(
    await scroller.evaluate((el) => el.getBoundingClientRect().height),
  ).toBe(editorHeight);
  expect(await readBody()).toBe(expectedText);

  for (const [button, id] of [
    [connectivity, "connectivity"],
    [record, "record"],
    [capture, "capture"],
    [streams, "streams"],
    [queue, "queue"],
    [latency, "latency"],
  ] as const) {
    await button.click();
    await expect(
      page.getByRole("region", { name: "Diagnostics détaillés" }),
    ).toBeVisible();
    await expect(page.locator("#diagnostic-" + id)).toBeFocused();
    await expect(button).toHaveAttribute("aria-expanded", "true");
    await page.keyboard.press("Escape");
    await expect(button).toBeFocused();
    await expect(
      page.getByRole("region", { name: "Diagnostics détaillés" }),
    ).toHaveCount(0);
  }

  await queue.click();
  const queuePanel = page.locator("#diagnostic-queue");
  // #206 phase 2 : la ventilation live/retraitement est exposée par origine
  await expect(queuePanel).toContainText("Live / Retraitement : ventilé");
  // Ventilation par modèle : valeurs distinctes par segment, origine incluse
  await expect(queuePanel).toContainText(
    "En attente : 2 (live 1 · retraitement 1) · arriéré audio 12.5 s · plus ancien 30 s",
  );
  await expect(queuePanel).toContainText(
    "En cours : 1 (retraitement 1) · arriéré audio 7 s · plus ancien 45 s",
  );
  await expect(queuePanel).toContainText(
    "Annulation en cours : 1 (indéterminé 1) · arriéré audio 3 s · plus ancien 60 s",
  );
  // Le total global est identifié comme total et ne remplace pas la ventilation
  await expect(queuePanel).toContainText(
    "Total (tous modèles) : 2 en attente · 1 en cours · 1 arrêt en cours",
  );
  await expect(queuePanel).toContainText("Audio en attente (total) : 12.5 s");
  await expect(queuePanel).toContainText("Plus ancien travail (total) : 60 s");
  await expect(queuePanel).toContainText(
    "Plus ancien extrait en capture : 4 s",
  );
  await page.getByRole("button", { name: "Fermer les diagnostics" }).click();
  await expect(queue).toBeFocused();
  await latency.click();
  await expect(page.locator("#diagnostic-latency")).toContainText(
    "Premier texte : indisponible",
  );
  await expect(page.locator("#diagnostic-latency")).toContainText(
    "dernière 120 ms, p95 180 ms, 2 mesures",
  );
  await page.keyboard.press("Escape");
  await samples.click();
  await expect(page.locator("#diagnostic-samples")).toContainText(
    "Extraits à récupérer : 2",
  );
  await expect(page.locator("#diagnostic-samples")).toContainText(
    "Tiny sans texte final : 3",
  );
  await page.keyboard.press("Escape");
  await storage.click();
  await expect(page.locator("#diagnostic-samples")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(storage).toBeFocused();
  const outline = await storage.evaluate((el) => {
    const style = getComputedStyle(el);
    return { style: style.outlineStyle, width: style.outlineWidth };
  });
  expect(outline.style).not.toBe("none");
  expect(outline.width).not.toBe("0px");

  mode = "missing";
  await expect(
    page.getByRole("button", { name: "File STT : indisponible", exact: true }),
  ).toBeVisible({ timeout: 10000 });
  await expect(
    page.getByRole("button", {
      name: "Latence STT : indisponible",
      exact: true,
    }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Extraits : indisponibles", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Capture : indisponible", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Stockage : indisponible", exact: true }),
  ).toBeVisible();

  mode = "offline";
  await expect(
    page.getByRole("button", {
      name: "API : indisponible · SSE : connecté",
      exact: true,
    }),
  ).toBeVisible({ timeout: 10000 });
  await page.unroute("**/api/v1/status");
  await expect(connectivity).toBeVisible({ timeout: 10000 });
  const eventsPattern = /\/api\/v1\/sessions\/\d+\/events\?after=\d+/;
  await page.route(eventsPattern, (route) => route.abort());
  await page.locator("aside button.active").click();
  await expect(
    page.getByRole("button", {
      name: "API : connectée · SSE : reconnexion",
      exact: true,
    }),
  ).toBeVisible();
  await page.unroute(eventsPattern);
  await expect(connectivity).toBeVisible({ timeout: 10000 });

  for (const colorScheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme });
    const ratios = await page
      .locator(".health-bar button")
      .evaluateAll((buttons) =>
        buttons.map((button) => {
          const parse = (value: string) =>
            (value.match(/[\d.]+/g) ?? []).slice(0, 3).map(Number);
          const luminance = (rgb: number[]) => {
            const channels = rgb.map((value) => {
              const channel = value / 255;
              return channel <= 0.04045
                ? channel / 12.92
                : ((channel + 0.055) / 1.055) ** 2.4;
            });
            return (
              0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]
            );
          };
          const style = getComputedStyle(button);
          const foreground = luminance(parse(style.color));
          const background = luminance(parse(style.backgroundColor));
          return (
            (Math.max(foreground, background) + 0.05) /
            (Math.min(foreground, background) + 0.05)
          );
        }),
      );
    for (const ratio of ratios) expect(ratio).toBeGreaterThanOrEqual(4.5);
  }
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBeTruthy();
  expect(await readBody()).toBe(expectedText);
  await browser.close();
});

test("légende des décorations et panneau locuteurs (#115 phases 3-4)", async () => {
  test.setTimeout(120000);
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
  });
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
  });
  page.on("pageerror", (error) => console.error(error.message));
  const url = "http://127.0.0.1:8765";
  const auth = { Authorization: "Bearer " + process.env.TEST_TOKEN };
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
  const activeId = async () =>
    Number(
      await page
        .locator("aside button.active")
        .evaluate((el) => el.firstChild?.textContent?.match(/·\s*(\d+)/)?.[1]),
    );
  const previousId = await activeId();
  await page.getByRole("button", { name: /Nouvelle session/ }).click();
  await expect.poll(activeId).not.toBe(previousId);
  const sessionId = await activeId();
  const readBody = async () =>
    (
      await (
        await page.request.get(url + "/api/v1/sessions/" + sessionId, {
          headers: auth,
        })
      ).json()
    ).body;

  // Contenu avec plusieurs kinds de décorations : speaker, tag, annotation,
  // markdown gras.
  const editor = page.locator(".cm-content");
  await editor.click();
  await page.keyboard.insertText(
    "! Note de réunion\n@Amelie : Bonjour #projet\nDu **gras** ici",
  );
  await expect(page.locator(".bar > span")).toHaveText("Enregistré");

  // Phase 3 : bouton (i) ouvre le panneau légende avec les kinds présents.
  const legendButton = page.getByRole("button", {
    name: "Afficher la légende",
  });
  await legendButton.click();
  const panel = page.getByRole("dialog", { name: "Légende des décorations" });
  await expect(panel).toBeVisible();
  await expect(panel).toContainText("Locuteur (@nom : en début de ligne)");
  await expect(panel).toContainText("Tag (#projet)");
  await expect(panel).toContainText("Annotation manuscrite");
  await expect(panel).toContainText("Markdown : gras");
  // Un kind absent ne doit pas apparaître.
  await expect(panel).not.toContainText("Markdown : code");
  // Échap ferme et rend le focus au bouton.
  await page.keyboard.press("Escape");
  await expect(panel).toBeHidden();
  await expect(legendButton).toBeFocused();

  // Recharge la session pour que doc.profiles soit à jour (doc est figé
  // depuis le select, comme les decorations de la légende).
  await page.reload();
  await page
    .locator("aside button", { hasText: "· " + sessionId })
    .first()
    .click();
  await expect(page.locator(".cm-content")).toContainText("@Amelie");

  // Phase 4 : panneau locuteurs repliable, alias proposé puis confirmé.
  const speakersSummary = page.locator(".speakers-panel summary");
  await expect(speakersSummary).toBeVisible();
  await speakersSummary.click();
  const speakersPanel = page.locator(".speakers-panel");
  await expect(speakersPanel).toContainText("@amelie");
  await expect(speakersPanel).toContainText("proposé");
  await page
    .getByRole("button", { name: "Confirmer le locuteur amelie" })
    .click();
  await expect
    .poll(async () => page.locator(".speakers-panel").innerText())
    .toContain("confirmé");
  // L'édition directe @nom : reste possible sans panneau (body intact).
  expect(await readBody()).toContain("@Amelie : Bonjour #projet");
  await browser.close();
});

test("gestion des providers nommés (#20 phase 3)", async () => {
  test.setTimeout(120000);
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
  });
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
  });
  page.on("pageerror", (error) => console.error(error.message));
  const url = "http://127.0.0.1:8765";
  const auth = { Authorization: "Bearer " + process.env.TEST_TOKEN };
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
  await page.getByRole("button", { name: "Réglages" }).click();
  await page.getByRole("button", { name: "Paramètres avancés" }).click();
  await expect(page.getByText("Providers nommés")).toBeVisible();
  // Ajoute un provider nommé
  await page.getByRole("button", { name: "+ Ajouter un provider" }).click();
  const entry = page.locator(".provider-entry").last();
  await entry.getByLabel(/Nom du provider/).fill("alpha");
  await entry
    .getByLabel(/URL du provider/)
    .fill("https://alpha.example.org/v1");
  await entry.getByLabel(/Modèle résumé/).fill("modele-resume-1");
  // Affecte l'usage summary à ce provider
  await page.getByLabel("Résumé :").selectOption("alpha");
  // Consentement documents activable indépendamment
  const allowDocs = page.getByRole("checkbox", {
    name: /Autoriser la génération de documents distants/,
  });
  await expect(allowDocs).not.toBeChecked();
  await applyAndCheck(page);
  // Persistance après rechargement
  await page.reload();
  await page.getByRole("button", { name: "Réglages" }).click();
  await page.getByRole("button", { name: "Paramètres avancés" }).click();
  await expect(page.getByText("Providers nommés")).toBeVisible();
  await expect(page.getByLabel(/URL du provider alpha/).first()).toHaveValue(
    "https://alpha.example.org/v1",
  );
  // Vérifie via l'API que le registre est persisté
  const settings = await (
    await page.request.get(url + "/api/v1/settings", { headers: auth })
  ).json();
  const names = settings.providers.map((p: any) => p.name);
  expect(names).toContain("alpha");
  expect(settings.usage_provider.summary).toBe("alpha");
  // Nettoie : supprime le provider de test
  await page
    .getByRole("button", { name: "Supprimer le provider alpha" })
    .click();
  await applyAndCheck(page);
  await browser.close();
});

async function applyAndCheck(page: any) {
  await page.getByRole("button", { name: "Appliquer" }).click();
  await expect(
    page.getByText(/Paramètres (enregistrés|refusés)/),
  ).toBeVisible();
}

test("catalogue des modèles : installation explicite et activation (#93 phase 2)", async () => {
  test.setTimeout(120000);
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
  });
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
  });
  page.on("pageerror", (error) => console.error(error.message));
  const url = "http://127.0.0.1:8765";
  // État mutable du modèle nano, piloté par les routes mockées.
  let nanoState: "absent" | "installe" | "actif" = "absent";
  const nano = () => ({
    profile: "nano",
    label: "Cohere Transcribe 2 Nano Q4_K",
    licence: "Apache-2.0",
    source: "cstr",
    role: "Reconnaissance locale rapide.",
    note: "",
    installable: true,
    installed: nanoState !== "absent",
    verified: nanoState === "actif" || nanoState === "installe",
    active: nanoState === "actif",
    files: [
      {
        name: "nano.gguf",
        present: nanoState !== "absent",
        sha256_ok: nanoState !== "absent",
      },
    ],
  });
  const other = (profile: string, installable: boolean) => ({
    profile,
    label: profile,
    licence: "MIT",
    source: "s",
    role: "r",
    note: installable ? "" : "exception CLI",
    installable,
    installed: false,
    verified: false,
    active: false,
    files: [],
  });
  await page.route("**/api/v1/models", (route) =>
    route.fulfill({
      json: [
        {
          ...other("tiny", false),
          installed: true,
          verified: true,
          active: true,
        },
        nano(),
        other("2b", true),
        other("small", true),
        other("turbo", true),
        other("parakeet", false),
      ],
    }),
  );
  await page.route("**/api/v1/models/nano/install", (route) => {
    nanoState = "installe";
    return route.fulfill({
      json: {
        profile: "nano",
        installed: true,
        verified: true,
        message: "Cohere Transcribe 2 Nano Q4_K installé et checksum vérifié.",
      },
    });
  });
  await page.route("**/api/v1/models/nano/active", (route) => {
    nanoState = "actif";
    return route.fulfill({ json: nano() });
  });
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
  await page.getByRole("button", { name: "Réglages" }).click();
  await expect(page.getByText("Catalogue des modèles")).toBeVisible();
  const nanoRow = page.locator(".model-row", {
    hasText: "Cohere Transcribe 2 Nano",
  });
  await expect(nanoRow.getByText("non installé")).toBeVisible();
  // Installation sur action explicite
  await nanoRow.getByRole("button", { name: "Installer" }).click();
  await expect(
    page.getByText(
      "Cohere Transcribe 2 Nano Q4_K installé et checksum vérifié.",
    ),
  ).toBeVisible();
  // Après installation : activation du profil
  await nanoRow.getByRole("button", { name: "Activer" }).click();
  await expect(page.getByText("Profil activé")).toBeVisible();
  await expect(
    nanoRow.getByRole("button", { name: "Désactiver" }),
  ).toBeVisible();
  await browser.close();
});

test("état ouvert/fermé de la cible d'acquisition (#115 phase 1b)", async () => {
  test.setTimeout(120000);
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
  });
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
  });
  page.on("pageerror", (error) => console.error(error.message));
  const url = "http://127.0.0.1:8765";
  const auth = { Authorization: "Bearer " + process.env.TEST_TOKEN };
  // Crée deux sessions et ouvre la première comme cible d'acquisition
  const a = (
    await page.request.post(url + "/api/v1/sessions", { headers: auth })
  ).json();
  const sidA = (await a).valueOf();
  await page.request.post(url + `/api/v1/sessions/${sidA}/open`, {
    headers: auth,
  });
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
  // La liste affiche le badge « ouverte » sur la session cible
  const item = page.locator("aside button", { hasText: `· ${sidA}` });
  await expect(item.locator(".target-badge")).toHaveText("ouverte");
  // La barre de la conversation affiche l'état et permet de fermer
  await item.click();
  const toggle = page.getByRole("button", { name: /cible acquisition/ });
  await expect(toggle).toHaveText("●");
  await toggle.click();
  await expect(
    page.getByText("Conversation fermée", { exact: true }),
  ).toBeVisible();
  await expect(toggle).toHaveText("○");
  // Le badge de la liste a disparu après fermeture
  await expect(item.locator(".target-badge")).toHaveCount(0);
  // Réouverture via le bouton
  await toggle.click();
  await expect(toggle).toHaveText("●");
  await expect(item.locator(".target-badge")).toHaveText("ouverte");
  await browser.close();
});

test("pipeline : états des étapes visibles et actions (#180 phase 3)", async () => {
  test.setTimeout(120000);
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
  });
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
  });
  page.on("pageerror", (error) => console.error(error.message));
  const url = "http://127.0.0.1:8765";
  const auth = { Authorization: "Bearer " + process.env.TEST_TOKEN };
  const sid = await (
    await page.request.post(url + "/api/v1/sessions", { headers: auth })
  ).json();
  // Mock de l'API pipeline avec un état mutable
  let sttState = "pending";
  const pipelineJson = () => [
    {
      key: "stt",
      kind: "stt",
      depends_on: [],
      state: sttState,
      tries: 0,
      result: null,
    },
    {
      key: "llm",
      kind: "llm",
      depends_on: ["stt"],
      state: "waiting",
      tries: 0,
      result: null,
    },
    {
      key: "old",
      kind: "export",
      depends_on: [],
      state: "failed",
      tries: 3,
      result: null,
    },
  ];
  await page.route(`**/api/v1/sessions/${sid}/pipeline`, (route) =>
    route.fulfill({ json: pipelineJson() }),
  );
  await page.route(`**/api/v1/sessions/${sid}/pipeline/stt/cancel`, (route) => {
    sttState = "cancelled";
    return route.fulfill({ json: pipelineJson()[0] });
  });
  await page.route(`**/api/v1/sessions/${sid}/pipeline/old/retry`, (route) =>
    route.fulfill({ json: pipelineJson()[2] }),
  );
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
  // Sélectionne la session et ouvre le panneau pipeline
  await page.locator("aside button", { hasText: `· ${sid}` }).click();
  await page.getByRole("button", { name: /pipeline/i }).click();
  await expect(page.getByText("Aucun pipeline défini.")).toBeHidden();
  const panel = page.locator("#pipeline-panel");
  await expect(
    panel.locator(".pipeline-row", { hasText: "stt" }),
  ).toBeVisible();
  await expect(
    panel.locator(".pipeline-state", { hasText: "pending" }),
  ).toBeVisible();
  await expect(
    panel.locator(".pipeline-state", { hasText: "waiting" }),
  ).toBeVisible();
  await expect(
    panel.locator(".pipeline-state", { hasText: "failed" }),
  ).toBeVisible();
  // Annule l'étape stt en file
  await panel
    .locator(".pipeline-row", { hasText: "stt" })
    .getByRole("button", { name: "Annuler" })
    .click();
  await expect(page.getByText("Étape annulée")).toBeVisible();
  await expect(
    panel.locator(".pipeline-state", { hasText: "cancelled" }),
  ).toBeVisible();
  // Relance l'étape échouée
  await panel
    .locator(".pipeline-row", { hasText: "old" })
    .getByRole("button", { name: "Relancer" })
    .click();
  await expect(page.getByText("Étape relancée")).toBeVisible();
  await browser.close();
});

test("diagnostics : deuxième clic replie, autre section change (#194)", async () => {
  test.setTimeout(120000);
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
  });
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
  });
  page.on("pageerror", (error) => console.error(error.message));
  const url = "http://127.0.0.1:8765";
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
  const region = page.getByRole("region", { name: "Diagnostics détaillés" });
  const connectivity = page.getByRole("button", { name: /API :/ });
  const record = page.getByRole("button", { name: /Record :/ });
  // 1er clic : ouvre la section connectivity
  await connectivity.click();
  await expect(region).toBeVisible();
  await expect(page.locator("#diagnostic-connectivity")).toBeFocused();
  await expect(connectivity).toHaveAttribute("aria-expanded", "true");
  // 2e clic sur le MÊME bouton : replie et rend le focus au bouton
  await connectivity.click();
  await expect(region).toHaveCount(0);
  await expect(connectivity).toBeFocused();
  await expect(connectivity).toHaveAttribute("aria-expanded", "false");
  // Clic sur une AUTRE section pendant ouverte : change de section
  await connectivity.click();
  await expect(region).toBeVisible();
  await record.click();
  await expect(region).toBeVisible();
  await expect(page.locator("#diagnostic-record")).toBeFocused();
  await expect(record).toHaveAttribute("aria-expanded", "true");
  await expect(connectivity).toHaveAttribute("aria-expanded", "false");
  // 2e clic sur record replie
  await record.click();
  await expect(region).toHaveCount(0);
  await expect(record).toBeFocused();
  // Parcours clavier : Entrée ouvre (le focus va dans le panneau), puis on
  // revient au bouton pour la deuxième Entrée qui replie
  await record.focus();
  await page.keyboard.press("Enter");
  await expect(region).toBeVisible();
  await record.focus();
  await page.keyboard.press("Enter");
  await expect(region).toHaveCount(0);
  await expect(record).toBeFocused();
  await browser.close();
});

test("diagnostics : copier le diagnostic dans le presse-papiers (#203)", async () => {
  test.setTimeout(120000);
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
  });
  const context = await browser.newContext({
    viewport: { width: 1280, height: 800 },
    permissions: ["clipboard-read", "clipboard-write"],
  });
  const page = await context.newPage();
  page.on("pageerror", (error) => console.error(error.message));
  const url = "http://127.0.0.1:8765";
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
  const connectivity = page.getByRole("button", { name: /API :/ });
  await connectivity.click();
  const panel = page.locator("#diagnostic-connectivity");
  await expect(panel).toBeVisible();
  const copy = page.getByRole("button", {
    name: "Copier le diagnostic dans le presse-papiers",
  });
  await copy.click();
  await expect(page.getByText("Diagnostic copié")).toBeVisible();
  // Le contenu copié est le texte brut de la section affichée
  const clipboard = await page.evaluate(() => navigator.clipboard.readText());
  expect(clipboard).toContain("API :");
  expect(clipboard).not.toContain("<");
  // Le focus reste sur le bouton
  await expect(copy).toBeFocused();
  // Échec simulé : presse-papiers refusé → message explicite, pas de faux succès
  await page.evaluate(() => {
    navigator.clipboard.writeText = () => Promise.reject(new Error("refused"));
  });
  await copy.click();
  await expect(
    page.getByText("Copie impossible : presse-papiers indisponible"),
  ).toBeVisible();
  await browser.close();
});

test("synchronisation Record/Live après action externe (#193)", async () => {
  test.setTimeout(120000);
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
  });
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
  });
  page.on("pageerror", (error) => console.error(error.message));
  const url = "http://127.0.0.1:8765";
  const auth = { Authorization: "Bearer " + process.env.TEST_TOKEN };
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
  // État initial : Record arrêté, Live actif
  const recordButton = page.getByRole("button", {
    name: /enregistrement/i,
  });
  await expect(recordButton).toHaveText("● Enregistrer");
  const liveCheckbox = page.getByRole("checkbox", { name: "Transcription" });
  await expect(liveCheckbox).toBeChecked();
  // Action EXTERNE (simule GNOME/CLI/autre UI) : active Record via l'API
  await page.request.put(url + "/api/v1/capture/record", {
    headers: auth,
    data: { enabled: true },
  });
  // Convergence automatique sans rechargement (polling 4 s)
  await expect(recordButton).toHaveText("■ Suspendre", { timeout: 15000 });
  // Action externe : désactive Live
  await page.request.put(url + "/api/v1/capture/live", {
    headers: auth,
    data: { enabled: false },
  });
  await expect(liveCheckbox).not.toBeChecked({ timeout: 15000 });
  // L'action locale reste fonctionnel : le bouton bascule à nouveau
  await recordButton.click();
  await expect(recordButton).toHaveText("● Enregistrer", { timeout: 15000 });
  await browser.close();
});

test("légende : les aperçus restituent les styles des décorations (#201)", async () => {
  test.setTimeout(120000);
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
  });
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
  });
  page.on("pageerror", (error) => console.error(error.message));
  const url = "http://127.0.0.1:8765";
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
  // Crée une session avec des kinds de décorations variés
  await page.getByRole("button", { name: /Nouvelle session/ }).click();
  const editor = page.locator(".cm-content");
  await editor.click();
  await page.keyboard.insertText(
    "! Note de réunion\n@Amelie : Bonjour #projet\nDu **gras** ici",
  );
  await expect(page.locator(".bar > span")).toHaveText("Enregistré");
  await page.getByRole("button", { name: "Afficher la légende" }).click();
  const panel = page.getByRole("dialog", { name: "Légende des décorations" });
  await expect(panel).toBeVisible();
  // Chaque aperçu visible applique un style non neutre (couleur ou fond)
  const swatches = panel.locator(".legend-swatch");
  await expect(swatches.first()).toBeVisible();
  const count = await swatches.count();
  expect(count).toBeGreaterThan(0);
  for (let i = 0; i < count; i++) {
    const style = await swatches.nth(i).evaluate((el) => {
      const s = getComputedStyle(el);
      return { color: s.color, background: s.backgroundColor };
    });
    const neutral =
      style.color === "rgb(0, 0, 0)" && style.background === "rgba(0, 0, 0, 0)";
    expect(neutral).toBeFalsy();
  }
  // Les libellés texte restent présents (la couleur n'est pas le seul indice)
  await expect(panel).toContainText("Locuteur (@nom : en début de ligne)");
  await expect(panel).toContainText("Tag (#projet)");
  await browser.close();
});

test("coloration syntaxique actualisée sans rechargement (#198)", async () => {
  test.setTimeout(120000);
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
  });
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
  });
  page.on("pageerror", (error) => console.error(error.message));
  const url = "http://127.0.0.1:8765";
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
  await page.getByRole("button", { name: /Nouvelle session/ }).click();
  const editor = page.locator(".cm-content");
  await editor.click();
  await page.keyboard.insertText("Texte simple");
  await expect(page.locator(".bar > span")).toHaveText("Enregistré");
  // Pas de decoration markdown au départ
  await expect(page.locator(".ambient-md-bold")).toHaveCount(0);
  // Ajoute du markdown gras : la coloration doit apparaître sans reload
  await page.keyboard.press("Control+End");
  await page.keyboard.insertText(" et **gras**");
  await expect(page.locator(".bar > span")).toHaveText("Enregistré");
  // Le polling recharge les decorations (délai borné ~4 s)
  await expect(page.locator(".ambient-md-bold")).toHaveCount(1, {
    timeout: 15000,
  });
  // La frappe n'est pas perturbée : le curseur reste dans l'éditeur
  await expect(editor).toBeFocused();
  await browser.close();
});

test("barre de conversation : actions en icônes et titre direct (#197)", async () => {
  test.setTimeout(120000);
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
  });
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
  });
  page.on("pageerror", (error) => console.error(error.message));
  const url = "http://127.0.0.1:8765";
  const auth = { Authorization: "Bearer " + process.env.TEST_TOKEN };
  const created = await (
    await page.request.post(url + "/api/v1/sessions", { headers: auth })
  ).json();
  const sid = created.valueOf();
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
  const item = page.locator("aside button", { hasText: `· ${sid}` });
  await item.click();
  await expect(page.locator(".bar > span")).toHaveText("Enregistré");
  // Les actions de la barre sont des icônes avec libellés accessibles
  await expect(
    page.getByRole("button", { name: "Épingler la conversation" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Afficher l’audio et les versions" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Écouter un extrait audio" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "États du pipeline de la session" }),
  ).toBeVisible();
  // Pas de profils locuteurs : l'icône est masquée
  await expect(
    page.getByRole("button", { name: "Afficher les locuteurs" }),
  ).toHaveCount(0);
  // Épingler via l'icône bascule le libellé accessible
  await page.getByRole("button", { name: "Épingler la conversation" }).click();
  await expect(
    page.getByRole("button", { name: "Désépingler la conversation" }),
  ).toBeVisible();
  // Le titre est directement modifiable dans la barre
  const titleInput = page.getByRole("textbox", { name: "Titre de la session" });
  await expect(titleInput).toBeVisible();
  await titleInput.fill("Titre icônes");
  await page.keyboard.press("Enter");
  await expect(page.getByText("Titre renommé")).toBeVisible();
  await expect
    .poll(
      async () =>
        (
          await (
            await page.request.get(url + "/api/v1/sessions/" + sid, {
              headers: auth,
            })
          ).json()
        ).title,
    )
    .toBe("Titre icônes");
  await browser.close();
});

test("proposition de titre locale depuis le transcript (#187)", async () => {
  test.setTimeout(120000);
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
  });
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
  });
  page.on("pageerror", (error) => console.error(error.message));
  const url = "http://127.0.0.1:8765";
  const auth = { Authorization: "Bearer " + process.env.TEST_TOKEN };
  const created = await (
    await page.request.post(url + "/api/v1/sessions", { headers: auth })
  ).json();
  const sid = created.valueOf();
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
  const item = page.getByRole("button", { name: new RegExp(`· ${sid} `) });
  await item.click();
  await expect(page.locator(".bar > span")).toHaveText("Enregistré");
  const propose = page.getByRole("button", {
    name: "Proposer un titre automatiquement",
  });
  // Transcript vide : mode indisponible explicite
  await propose.click();
  await expect(
    page.getByText("Titre indisponible : transcript vide"),
  ).toBeVisible();
  // Avec du transcript : proposition distincte du titre confirmé
  const editor = page.locator(".cm-content");
  await editor.click();
  await page.keyboard.insertText("Réunion produit\npoint suivant");
  await expect(page.locator(".bar > span")).toHaveText("Enregistré");
  await propose.click();
  const suggest = page.locator(".title-suggest");
  await expect(suggest).toContainText("Proposition : Réunion produit");
  const titleInput = page.getByRole("textbox", { name: "Titre de la session" });
  await expect(titleInput).not.toHaveValue("Réunion produit");
  // Application : remplit le brouillon, la validation reste manuelle
  await suggest.getByRole("button", { name: "Utiliser" }).click();
  await expect(titleInput).toHaveValue("Réunion produit");
  await titleInput.click();
  await page.keyboard.press("Enter");
  await expect(page.getByText("Titre renommé")).toBeVisible();
  await expect
    .poll(
      async () =>
        (
          await (
            await page.request.get(url + "/api/v1/sessions/" + sid, {
              headers: auth,
            })
          ).json()
        ).title,
    )
    .toBe("Réunion produit");
  await browser.close();
});

test("glossaire local : ajout, modification, suppression (#94)", async () => {
  test.setTimeout(120000);
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
  });
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
  });
  page.on("pageerror", (error) => console.error(error.message));
  const url = "http://127.0.0.1:8765";
  const auth = { Authorization: "Bearer " + process.env.TEST_TOKEN };
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
  await page.getByRole("button", { name: "Réglages" }).click();
  // Section Glossaire visible dans les réglages
  await expect(page.getByRole("heading", { name: "Glossaire" })).toBeVisible();
  const termInput = page.getByRole("textbox", {
    name: "Nouveau terme du glossaire",
  });
  const replacementInput = page.getByRole("textbox", {
    name: "Correction du nouveau terme",
  });
  // Ajout d'une entrée (Unicode/accents, #94)
  await termInput.fill("Caféafé");
  await replacementInput.fill("café accentué");
  await page.getByRole("button", { name: "Ajouter", exact: true }).click();
  await expect(page.getByText("Terme ajouté au glossaire")).toBeVisible();
  await expect(
    page.locator(".glossary-row").filter({ hasText: "Caféafé" }),
  ).toBeVisible();
  // La liste est persistée côté API
  const listed = await (
    await page.request.get(url + "/api/v1/glossary", { headers: auth })
  ).json();
  expect(listed.entries.some((e: any) => e.term === "Caféafé")).toBe(true);
  // Modification de la correction
  const row = page.locator(".glossary-row").filter({ hasText: "Caféafé" });
  await row.getByRole("button", { name: "Modifier" }).click();
  await page
    .getByRole("textbox", { name: "Correction en cours d’édition" })
    .fill("correction modifiée");
  // En mode édition le terme est dans la valeur de l'input : le row filtré
  // par hasText ne matche plus, on utilise le bouton global unique.
  await page.getByRole("button", { name: "Enregistrer" }).click();
  await expect(page.getByText("Entrée du glossaire modifiée")).toBeVisible();
  await expect(
    page.locator(".glossary-row").filter({ hasText: "correction modifiée" }),
  ).toBeVisible();
  // Suppression
  await page
    .getByRole("button", { name: "Supprimer le terme Caféafé" })
    .click();
  await expect(page.getByText("Entrée du glossaire supprimée")).toBeVisible();
  await expect(
    page.locator(".glossary-row").filter({ hasText: "Caféafé" }),
  ).toHaveCount(0);
  await browser.close();
});

test("glossaire : suggestions de corrections avec validation humaine (#94 phase 2)", async () => {
  test.setTimeout(120000);
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
  });
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
  });
  page.on("pageerror", (error) => console.error(error.message));
  const url = "http://127.0.0.1:8765";
  const auth = { Authorization: "Bearer " + process.env.TEST_TOKEN };
  // Deux sessions avec des corrections humaines (via le code métier)
  execFileSync(
    ".venv/bin/python",
    [
      "-c",
      "from ambient import store, core\n" +
        "with store.db(True) as d:\n" +
        "    sid = core.create(d)\n" +
        "    core.change(d, sid, core.Edit(oid='gloss94a1', base=0, pos=0, before='', insert='Ott reunion'))\n" +
        "    core.change(d, sid, core.Edit(oid='gloss94a2', base=1, pos=0, before='Ott', insert='Over-the-top'))\n" +
        "    sid2 = core.create(d)\n" +
        "    core.change(d, sid2, core.Edit(oid='gloss94b1', base=0, pos=0, before='', insert='Nano point'))\n" +
        "    core.change(d, sid2, core.Edit(oid='gloss94b2', base=1, pos=0, before='Nano', insert='Cohere Nano'))\n",
    ],
    { cwd: ".." },
  );
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
  await page.getByRole("button", { name: "Réglages" }).click();
  await expect(page.getByRole("heading", { name: "Glossaire" })).toBeVisible();
  const bias = page.getByLabel("Favoriser les termes validés dans TinyASR");
  await expect(bias).not.toBeChecked();
  await bias.check();
  await page.getByRole("button", { name: "Appliquer" }).click();
  await expect(page.getByText("Paramètres enregistrés")).toBeVisible();
  expect(
    (
      await (
        await page.request.get(url + "/api/v1/settings", { headers: auth })
      ).json()
    ).tiny_glossary,
  ).toBe(true);
  // Deux suggestions issues des corrections humaines
  const sugOtt = page
    .locator(".glossary-suggestion")
    .filter({ hasText: "Ott" });
  const sugNano = page
    .locator(".glossary-suggestion")
    .filter({ hasText: "Nano" });
  await expect(sugOtt).toBeVisible();
  await expect(sugNano).toBeVisible();
  // Accepter la suggestion Ott → ajoutée au glossaire, plus proposée
  await sugOtt.getByRole("button", { name: "Accepter" }).click();
  await expect(
    page.getByText("Suggestion acceptée : terme ajouté au glossaire"),
  ).toBeVisible();
  await expect(
    page.locator(".glossary-row").filter({ hasText: "Ott" }),
  ).toBeVisible();
  await expect(sugOtt).toHaveCount(0);
  // Rejeter la suggestion Nano → glossaire inchangé, plus proposée
  await sugNano.getByRole("button", { name: /Rejeter/ }).click();
  await expect(page.getByText("Suggestion rejetée")).toBeVisible();
  await expect(sugNano).toHaveCount(0);
  await expect(
    page.locator(".glossary-row").filter({ hasText: "Cohere Nano" }),
  ).toHaveCount(0);
  // Vérification API : seul Ott est au glossaire
  const listed = await (
    await page.request.get(url + "/api/v1/glossary", { headers: auth })
  ).json();
  expect(listed.entries.map((e: any) => e.term)).toEqual(["Ott"]);
  await browser.close();
});

test("attribution de locuteur au passage : insertion et retrait (#235)", async () => {
  test.setTimeout(120000);
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
  });
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
  });
  page.on("pageerror", (error) => console.error(error.message));
  const url = "http://127.0.0.1:8765";
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
  await page.getByRole("button", { name: /Nouvelle session/ }).click();
  const editor = page.locator(".cm-content");
  await editor.click();
  await page.keyboard.insertText("première ligne\ndeuxième ligne");
  await expect(page.locator(".bar > span")).toHaveText("Enregistré");
  // Curseur en début de première ligne puis insertion d'un alias générique
  await page.keyboard.press("Control+Home");
  await page
    .getByRole("button", { name: "Attribuer un locuteur au passage" })
    .click();
  await expect(page.getByText(/Alias @speaker\d+ inséré/)).toBeVisible();
  await expect(page.locator(".bar > span")).toHaveText("Enregistré");
  // L'alias est dans le texte en début de passage
  await expect(editor).toContainText(/@speaker\d+: première ligne/);
  const alias = await editor.evaluate(
    (el) => el.textContent?.match(/@(speaker\d+):/)?.[1],
  );
  expect(alias).toBeTruthy();
  // L'alias apparaît dans le panneau Locuteurs (rechargement après synchro)
  await expect
    .poll(async () => {
      await page
        .getByRole("button", { name: "Afficher les locuteurs" })
        .click();
      return await page.locator(".speakers-panel").count();
    })
    .toBe(1);
  const panel = page.locator(".speakers-panel");
  await expect(panel).toContainText(`@${alias}`);
  // Retrait de l'attribution (désolidarisation du passage)
  await page
    .getByRole("button", { name: `Retirer l’attribution @${alias} du texte` })
    .click();
  await expect(
    page.getByText(`Attribution @${alias} retirée du texte`),
  ).toBeVisible();
  await expect(editor).not.toContainText(`@${alias}`);
  await browser.close();
});

test("empreintes vocales : consentement et effacement (#81)", async () => {
  test.setTimeout(120000);
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
  });
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
  });
  page.on("pageerror", (error) => console.error(error.message));
  const url = "http://127.0.0.1:8765";
  const auth = { Authorization: "Bearer " + process.env.TEST_TOKEN };
  // État initial maîtrisé : consentement retiré via l'API
  await page.request.put(url + "/api/v1/speakers/embedding/consent", {
    headers: auth,
    data: { granted: false },
  });
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
  await page.getByRole("button", { name: "Réglages" }).click();
  await expect(
    page.getByRole("heading", { name: "Empreintes vocales" }),
  ).toBeVisible();
  // Donner le consentement
  await page.getByRole("button", { name: "Donner le consentement" }).click();
  await expect(
    page.getByText("Consentement aux empreintes activé"),
  ).toBeVisible();
  const consent = await (
    await page.request.get(url + "/api/v1/speakers/embedding/consent", {
      headers: auth,
    })
  ).json();
  expect(consent.granted).toBe(true);
  // Retirer le consentement
  await page.getByRole("button", { name: "Retirer le consentement" }).click();
  await expect(page.getByText("Consentement retiré")).toBeVisible();
  // Effacement des embeddings (aucun : 0 effacé, sans erreur)
  await page.getByRole("button", { name: "Effacer les embeddings" }).click();
  await expect(page.getByText(/embedding\(s\) effacé/)).toBeVisible();
  await browser.close();
});

test("versions STT : comparer, choisir, restaurer et protéger la correction", async () => {
  test.setTimeout(60000);
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
  });
  try {
    const page = await browser.newPage();
    const url = "http://127.0.0.1:8765";
    const headers = { Authorization: "Bearer " + process.env.TEST_TOKEN };
    const sid = Number(
      execFileSync(
        ".venv/bin/python",
        [
          "-c",
          `
from ambient import store,core,audio
with store.db(True) as d:
 sid=core.create(d,"Comparaison STT")
aid="d"*32
audio.save(bytes(32000),"synthetic",0,sid=sid,aid=aid)
with store.db(True) as d:
 d.execute("delete from jobs where asset=?", (aid,))
 for profile,text in [("tiny","Texte initial"),("nano","Texte alternatif")]:
  d.execute("insert into jobs(asset,profile,state,result) values(?,?,'completed',?)",(aid,profile,text))
 core.reconcile(d,sid,aid,"tiny","Texte initial")
print(sid)
`,
        ],
        { cwd: ".." },
      )
        .toString()
        .trim(),
    );
    const settings = await (
      await page.request.get(url + "/api/v1/settings", { headers })
    ).json();
    await page.request.put(url + "/api/v1/settings", {
      headers,
      data: { ...settings, profiles: ["tiny", "nano"] },
    });
    await page.goto(url + "/#" + process.env.TEST_TOKEN);
    await page
      .getByRole("button", { name: "Afficher l’audio et les versions" })
      .click();
    const click = async (name: string) =>
      page.getByRole("button", { name, exact: true }).click();
    await click("Comparer et retraiter");
    const editor = page.locator(".cm-content");
    await expect(
      page.getByRole("article", { name: "Profil nano" }),
    ).toContainText("Texte alternatif");
    await click("Choisir nano");
    await expect(editor).toHaveText("Texte alternatif");
    await click("Choisir tiny");
    await expect(editor).toHaveText("Texte initial");
    await click("Retraiter nano");
    await expect(
      page.getByText("Retraitement demandé pour nano."),
    ).toBeVisible();
    await click("Historique nano");
    await page.getByRole("button", { name: /Restaurer nano/ }).click();
    await expect(editor).toHaveText("Texte alternatif");
    const path = url + "/api/v1/sessions/" + sid;
    const current = await (await page.request.get(path, { headers })).json();
    const edited = await page.request.post(path + "/operations", {
      headers,
      data: {
        oid: "human-239",
        base: current.rev,
        pos: 0,
        before: "Texte alternatif",
        insert: "Correction manuelle",
      },
    });
    expect(edited.ok()).toBeTruthy();
    await expect(editor).toHaveText("Correction manuelle");
    await click("Choisir tiny");
    await expect(page.getByText(/Correction humaine protégée/)).toBeVisible();
    await expect(editor).toHaveText("Correction manuelle");
  } finally {
    await browser.close();
  }
});

test("workers, archivage et admission CPU (#240)", async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
  });
  try {
    const page = await browser.newPage();
    const privateValue = "/private/FAKE_TOKEN";
    const workers = [
      {
        worker: "jobs",
        state: "retrying",
        heartbeat: Date.now() / 1000 - 20,
        next_retry_at: Date.now() / 1000 + 60,
        last_error_code: "WORKER.EXIT",
      },
      { worker: privateValue, state: "dead", last_error_code: privateValue },
    ];
    await page.route("**/api/v1/status", async (route) => {
      const response = await route.fetch();
      await route.fulfill({
        response,
        json: {
          ...(await response.json()),
          workers,
          heavy_admission: "RESOURCE_BUDGET",
          mounted: false,
          archive: {
            pending_volume: privateValue,
            pending_transfers: 2,
            pending_oldest_age_s: 90,
            last_success_at: 1700000000,
            last_error_code: "ARCHIVE.WRITE_FAILED",
            retries: 4,
          },
        },
      });
    });
    await page.route("**/api/v1/workers", (route) =>
      route.fulfill({ json: { items: workers } }),
    );
    await page.goto("http://127.0.0.1:8765/#" + process.env.TEST_TOKEN);
    await page.getByRole("button", { name: "Workers · attention" }).click();
    const panel = page.locator("#diagnostic-workers");
    await expect(panel).toBeFocused();
    for (const label of [
      "Reprise en attente",
      "Arrêt en échec",
      "Dernier signal : il y a",
      "WORKER.EXIT",
      "Prochaine reprise :",
    ])
      await expect(panel).toContainText(label);
    await expect(page.locator(".diagnostics")).not.toContainText(privateValue);
    await page.getByRole("button", { name: /^File STT/ }).click();
    await expect(page.locator("#diagnostic-queue")).toContainText(
      "budget de ressources atteint",
    );
    await page.getByRole("button", { name: /^Extraits/ }).click();
    for (const label of [
      "Archivage bloqué",
      "Transferts en attente : 2",
      "90 s",
      "ARCHIVE.WRITE_FAILED",
      "Reprises : 4",
      "2023",
    ])
      await expect(page.locator("#diagnostic-samples")).toContainText(label);
    await expect(page.locator(".diagnostics")).not.toContainText(privateValue);
  } finally {
    await browser.close();
  }
});

test("Cycle de vie au clavier et cible indépendante (#241)", async ({
  page,
}) => {
  test.setTimeout(90000);
  const url = "http://127.0.0.1:8765";
  const headers = { Authorization: "Bearer " + process.env.TEST_TOKEN };
  const create = async () =>
    (await page.request.post(url + "/api/v1/sessions", { headers })).json();
  const target = await create(),
    sid = await create();
  await page.request.post(url + "/api/v1/sessions/" + target + "/open", {
    headers,
  });
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
  const summary = page
    .locator("summary")
    .filter({ hasText: "Session sélectionnée" });
  await expect(summary).toContainText("sélectionnée · " + sid);
  await expect(summary).toContainText("capture · " + target);
  const editor = page.locator(".cm-content");
  await editor.click();
  await page.keyboard.insertText("😀A#test");
  await expect(page.locator(".bar > span")).toHaveText("Enregistré");
  await page.keyboard.press("Home");
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("ArrowRight");
  await summary.press("Enter");
  await expect(page.getByText(/Réconciliation ·/)).toBeVisible();
  const split = page.getByRole("button", { name: "Découper au curseur" });
  page.once("dialog", (dialog) => dialog.dismiss());
  await split.press("Enter");
  await expect(editor).toHaveText("😀A#test");
  page.on("dialog", (dialog) => dialog.accept());
  await split.press("Enter");
  await expect(editor).toHaveText("#test");
  await summary.press("Enter");
  await page
    .getByLabel("Session à ajouter à la sélection")
    .selectOption(String(sid));
  await page
    .getByRole("button", { name: "Fusionner", exact: true })
    .press("Enter");
  await expect(editor).toContainText("😀A");
  await page
    .getByRole("button", { name: "Continuer", exact: true })
    .press("Enter");
  await expect(
    page.getByText("Session reprise", { exact: true }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Continuer", exact: true })
    .press("Enter");
  await expect(
    page.getByText("Session déjà active", { exact: true }),
  ).toBeVisible();
  await expect(summary).toContainText("capture · " + target);
  await page.request.post(url + "/api/v1/sessions/" + target + "/close", {
    headers,
  });
});

test("La légende ouverte suit une édition SSE (#241)", async ({ page }) => {
  test.setTimeout(60000);
  const url = "http://127.0.0.1:8765";
  const headers = { Authorization: "Bearer " + process.env.TEST_TOKEN };
  const id = await (
    await page.request.post(url + "/api/v1/sessions", { headers })
  ).json();
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
  await page.getByRole("button", { name: "Afficher la légende" }).click();
  const panel = page.getByRole("dialog", { name: "Légende des décorations" });
  await expect(panel).toBeVisible();
  const response = await page.request.post(
    url + "/api/v1/sessions/" + id + "/operations",
    {
      headers,
      data: {
        oid: "sse-241-" + id,
        base: 0,
        pos: 0,
        before: "",
        insert: "#projet",
      },
    },
  );
  expect(response.ok()).toBeTruthy();
  await expect(panel).toContainText("Tag (#projet)");
  await expect(page.locator(".cm-content .ambient-tag")).toHaveText("#projet");
});

test("propositions d'attribution automatique : accepter et rejeter (#235 phase 2)", async () => {
  test.setTimeout(120000);
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
  });
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
  });
  page.on("pageerror", (error) => console.error(error.message));
  const url = "http://127.0.0.1:8765";
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
  await page.getByRole("button", { name: /Nouvelle session/ }).click();
  const editor = page.locator(".cm-content");
  await editor.click();
  await page.keyboard.insertText("alpha passage unique\nbeta passage unique");
  await expect(page.locator(".bar > span")).toHaveText("Enregistré");
  // Sans consentement empreintes vocales, repli honnête : alias génériques.
  // Le bouton Locuteurs apparaît dès qu'une proposition existe (polling).
  await expect
    .poll(async () => {
      const btn = page.getByRole("button", { name: "Afficher les locuteurs" });
      if ((await btn.count()) === 0) return 0;
      await btn.click();
      return await page.locator(".speakers-panel").count();
    })
    .toBe(1);
  const panel = page.locator(".speakers-panel");
  await expect(panel).toContainText("2 proposition(s)");
  await expect(panel).toContainText("@speaker1");
  await expect(panel).toContainText("@speaker2");
  await expect(panel).toContainText("alias générique");
  // Accepter la première proposition : insertion tracée en début de ligne 1.
  await page
    .getByRole("button", {
      name: /Accepter l’attribution @speaker1 ligne 1/,
    })
    .click();
  await expect(page.getByText(/Attribution @speaker1 acceptée/)).toBeVisible();
  await expect(editor).toContainText("@speaker1: alpha passage unique");
  await expect(panel).toContainText("1 proposition(s)");
  // Rejeter la seconde : plus de proposition, texte inchangé.
  await page
    .getByRole("button", { name: /Rejeter la proposition ligne 2/ })
    .click();
  await expect(page.getByText("Proposition rejetée")).toBeVisible();
  await expect(panel).not.toContainText("proposition(s)");
  await expect(editor).toContainText("beta passage unique");
  await expect(editor).not.toContainText("@speaker2");
  await browser.close();
});
