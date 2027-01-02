<script setup lang="ts">
import { onMounted, onUnmounted, ref } from "vue";
import type { components } from "../schema";
import { safeWorkers, dateLabel } from "../health";

const props = defineProps<{
  load: () => Promise<components["schemas"]["WorkerListResponse"]>;
}>();
const workers = ref<ReturnType<typeof safeWorkers>>();
let timer: number | undefined;
let disposed = false;
async function refresh() {
  try {
    workers.value = safeWorkers((await props.load()).items);
  } catch {
    workers.value = null;
  } finally {
    if (!disposed) timer = window.setTimeout(refresh, 4000);
  }
}
onMounted(refresh);
onUnmounted(() => {
  disposed = true;
  window.clearTimeout(timer);
});
function age(t: number | null) {
  if (t === null) return "indisponible";
  const seconds = Math.floor(Date.now() / 1000 - t);
  return seconds < 0 ? "horloge décalée" : `il y a ${seconds} s`;
}
</script>
<template>
  <p v-if="workers === undefined">Chargement des workers…</p>
  <p v-else-if="workers === null">État des workers indisponible</p>
  <p v-else-if="!workers.length">Aucun worker signalé</p>
  <template v-else>
    <article v-for="(w, index) in workers" :key="index">
      <strong>{{ w.worker }} · </strong>
      <strong v-if="w.state === 'dead'" role="alert">Arrêt en échec</strong>
      <strong v-else-if="w.state === 'retrying'" role="alert"
        >Reprise en attente</strong
      >
      <span v-else>{{
        w.state === "running" ? "En service" : "État indisponible"
      }}</span>
      <p>
        Dernier signal : {{ age(w.heartbeat) }} · Dernière erreur :
        {{ w.last_error_code ?? "aucune" }}
      </p>
      <p v-if="w.state === 'retrying' || w.next_retry_at !== null">
        Prochaine reprise : {{ dateLabel(w.next_retry_at) }}
      </p>
    </article>
  </template>
</template>
