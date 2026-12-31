import { test, expect, chromium } from "@playwright/test";
import { execFileSync } from "node:child_process";
test("correction, concurrence, Unicode, undo et reprise", async () => {
  test.setTimeout(60000);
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
  const get = async () =>
    await (
      await page.request.get(url + "/api/v1/sessions/1", { headers: auth })
    ).json();
  await page.goto(url + "/#" + process.env.TEST_TOKEN);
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
  await expect(page.getByText("Sauver dans une copie")).toBeVisible();
  await page.getByText("Sauver dans une copie").click();
  await expect
    .poll(
      async () =>
        (
          await (
            await page.request.get(url + "/api/v1/sessions/2", {
              headers: auth,
            })
          ).json()
        ).body,
    )
    .toContain("brouillon");
  expect((await get()).body).toContain("@Autre");
  execFileSync(
    ".venv/bin/python",
    [
      "-c",
      "from ambient.audio import save;save(bytes(32000),'synthetic',0,2);save(bytes(32000),'synthetic',2,2)",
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
  await browser.close();
});
