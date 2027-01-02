<script setup lang="ts">
import { ref } from "vue";
defineProps<{
  sid: number;
  target?: number | null;
  sessions: { id: number; title: string }[];
  status: string;
  busy: boolean;
}>();
const emit = defineEmits<{
  run: [action: "continue" | "merge" | "split", source?: number];
  toggle: [open: boolean];
}>();
const source = ref<number>();
</script>
<template>
  <details
    class="session-actions"
    @toggle="emit('toggle', ($event.target as HTMLDetailsElement).open)"
  >
    <summary>
      Session sélectionnée · {{ sid }} —
      {{
        target === undefined
          ? "Cible inconnue"
          : target === null
            ? "Aucune session ouverte"
            : "Ouverte pour la capture · " + target
      }}
    </summary>
    <div>
      <button :disabled="busy" @click="emit('run', 'continue')">
        Continuer
      </button>
      <button :disabled="busy" @click="emit('run', 'split')">
        Découper au curseur
      </button>
      <select v-model="source" aria-label="Session à ajouter à la sélection">
        <option :value="undefined">Session à ajouter…</option>
        <option
          v-for="s in sessions.filter((s) => s.id !== sid)"
          :key="s.id"
          :value="s.id"
        >
          {{ s.title }} · {{ s.id }}
        </option>
      </select>
      <button
        :disabled="
          busy || !sessions.some((s) => s.id === source && source !== sid)
        "
        @click="emit('run', 'merge', source)"
      >
        Fusionner
      </button>
      <small role="status">{{ status }}</small>
    </div>
  </details>
</template>
<style scoped>
details {
  padding: 0.35rem 0.7rem;
  font-size: 0.88rem;
}
summary {
  cursor: pointer;
}
div {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  flex-wrap: wrap;
  margin-top: 0.4rem;
}
select {
  max-width: min(100%, 20rem);
}
</style>
