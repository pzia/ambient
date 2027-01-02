<script setup lang="ts">
import { ref, watch, computed } from "vue";
import type { Client } from "openapi-fetch";
import type { paths, components } from "../schema";
type Models = components["schemas"];
type Profile = Models["RawJob"]["profile"];
const props = defineProps<{
  client: Client<paths>;
  sid: number;
  aid: string;
  jobs: Models["RawJob"][];
  enabled: Profile[];
  purged: boolean;
  labels: Record<string, string>;
  canApply: () => boolean;
}>();
const emit = defineEmits<{ changed: [] }>();
const profiles: Profile[] = [
  "tiny",
  "nano",
  "2b",
  "small",
  "turbo",
  "parakeet",
];
const comparison = ref<Models["EngineComparison"]>();
const history = ref<Models["JobVersion"][]>([]);
const selected = ref<Profile>();
const busy = ref(false),
  open = ref(false),
  message = ref("");
const path = computed(() => ({ aid: props.aid }));
let generation = 0;
async function load() {
  const id = ++generation;
  const profile = selected.value;
  try {
    const { data } = await props.client.GET("/api/v1/assets/{aid}/compare", {
      params: { path: path.value },
    });
    if (id !== generation) return;
    if (!data) throw Error();
    comparison.value = data;
    if (profile) {
      const result = await props.client.GET("/api/v1/assets/{aid}/versions", {
        params: { path: path.value, query: { profile } },
      });
      if (id !== generation) return;
      if (!result.data) throw Error();
      history.value = result.data;
    }
  } catch {
    if (id === generation) {
      comparison.value = undefined;
      history.value = [];
      message.value =
        "Impossible de charger les versions. Réouvrez la comparaison.";
    }
  }
}
watch(
  () => [
    open.value,
    selected.value,
    JSON.stringify(props.jobs.map((j) => [j.id, j.state, j.result])),
  ],
  () => {
    if (open.value) void load();
  },
);
function toggle(profile: Profile) {
  history.value = [];
  selected.value = selected.value === profile ? undefined : profile;
}
async function run(
  profile: Profile,
  action: "reprocess" | "select",
  text?: string,
) {
  if (busy.value) return;
  if (action === "select" && !props.canApply()) {
    message.value =
      "Enregistrez votre correction avant de choisir une version.";
    return;
  }
  busy.value = true;
  message.value = "";
  try {
    if (action === "reprocess") {
      const { response } = await props.client.POST(
        "/api/v1/assets/{aid}/reprocess",
        { params: { path: path.value }, body: { profile } },
      );
      if (!response.ok) throw Error();
      message.value = "Retraitement demandé pour " + profile + ".";
      selected.value = undefined;
    } else {
      const { response } = await props.client.POST(
        "/api/v1/sessions/{sid}/assets/{aid}/select-version",
        {
          params: { path: { ...path.value, sid: props.sid } },
          body: { profile, text, force: false },
        },
      );
      if (response.status === 409) {
        message.value =
          "Correction humaine protégée. La version n’a pas été appliquée.";
        return;
      }
      if (!response.ok) throw Error();
      message.value =
        "Version " +
        profile +
        " appliquée. Vous pouvez choisir une autre version.";
    }
    emit("changed");
    await load();
  } catch {
    message.value =
      "Demande impossible. Vérifiez le travail et la disponibilité de l’extrait.";
  } finally {
    busy.value = false;
  }
}
</script>
<template>
  <section aria-label="Comparaison des transcriptions">
    <button :aria-expanded="open" @click="open = !open">
      Comparer et retraiter
    </button>
    <span role="status">{{ message }}</span>
    <div v-if="open && comparison" class="profiles">
      <article
        v-for="profile in profiles"
        :key="profile"
        :aria-label="'Profil ' + profile"
      >
        <strong>{{ profile }}</strong> ·
        {{
          comparison[profile]
            ? labels[comparison[profile]!.state]
            : "Aucune version"
        }}
        <div class="text">{{ comparison[profile]?.result }}</div>
        <button
          v-if="
            comparison[profile]?.state === 'completed' &&
            comparison[profile]?.result?.trim()
          "
          :disabled="busy"
          @click="
            run(profile, 'select', comparison[profile]?.result ?? undefined)
          "
        >
          Choisir {{ profile }}
        </button>
        <button
          :disabled="
            busy ||
            purged ||
            !enabled.includes(profile) ||
            ['pending', 'running', 'cancelling'].includes(
              comparison[profile]?.state ?? '',
            )
          "
          @click="run(profile, 'reprocess')"
        >
          Retraiter {{ profile }}
        </button>
        <small v-if="purged">Audio purgé</small>
        <small v-else-if="!enabled.includes(profile)"
          >À activer dans Réglages</small
        >
        <button :aria-expanded="selected === profile" @click="toggle(profile)">
          Historique {{ profile }}
        </button>
        <template v-if="selected === profile">
          <div v-if="!history.length">Aucune version archivée</div>
          <div v-for="version in history" :key="version.id" class="text">
            {{ version.result }}
            <button
              v-if="version.result?.trim()"
              :disabled="busy"
              @click="run(profile, 'select', version.result)"
            >
              Restaurer {{ profile }} · v{{ version.id }}
            </button>
          </div>
        </template>
      </article>
    </div>
  </section>
</template>
<style scoped>
.profiles {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 19rem), 1fr));
  gap: 0.5rem;
  margin-block: 0.5rem;
}
article {
  border: 1px solid currentColor;
  border-radius: 0.5rem;
  padding: 0.65rem;
  overflow-wrap: anywhere;
}
.text {
  white-space: pre-wrap;
  margin-block: 0.5rem;
}
button {
  margin: 0.2rem;
}
small {
  display: block;
}
</style>
