import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { readUiRuntimeSource } from "./helpers/source.mjs";

const app = readUiRuntimeSource();
const styles = fs.readFileSync(new URL("../src/styles.css", import.meta.url), "utf8");

test("le nom du speaker ouvre un menu de profils confirmés déjà présents dans la session", () => {
  assert.match(app, /sessionConfirmedProfiles/);
  assert.match(app, /profile\?\.status === "confirmed"/);
  assert.match(app, /speaker-name-menu/);
  assert.match(app, /speaker-quick-profile/);
  assert.match(app, /Modifier \/ autre profil…/);
  assert.match(app, /await api\.matchSpeaker\(id, \{ speaker_cluster: cluster, profile_id: profileId \}\)/);
  assert.match(styles, /\.speaker-name-menu__menu/);
});

test("les suggestions de rematch sont visibles dans le transcript et validables inline", () => {
  assert.match(app, /speakerRematchSuggestions\(id, true\)/);
  assert.match(app, /speaker-name-label--proposed/);
  assert.match(app, /speaker-proposal-accept/);
  assert.match(app, /acceptSpeakerRematchSuggestion\(id, suggestionId\)/);
  assert.match(app, /speaker-reject-proposal/);
  assert.match(app, /rejectSpeakerRematchSuggestion\(id, suggestionId\)/);
  assert.match(styles, /\.speaker-proposal-accept/);
});

test("les attributions rapides sont appliquées localement sans refresh de route", () => {
  assert.match(app, /function updateSpeakerAssignmentLocally/);
  assert.match(app, /function suppressLocalSpeakerInvalidations/);
  const quickStart = app.indexOf('const quick = event.target.closest?.(".speaker-quick-profile")');
  const quickBlock = app.slice(quickStart, app.indexOf('const accept = event.target.closest?.(".speaker-proposal-accept")', quickStart));
  assert.match(quickBlock, /updateSpeakerAssignmentLocally/);
  assert.match(quickBlock, /suppressLocalSpeakerInvalidations/);
  assert.doesNotMatch(quickBlock, /refreshRouteInPlace/);
});

test("les SSE speaker/transcript correspondant à une mutation locale acquittée sont brièvement absorbés", () => {
  assert.match(app, /sessionMutationSuppressUntil/);
  assert.match(app, /Date\.now\(\) < state\.sessionMutationSuppressUntil/);
});
