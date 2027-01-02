<script setup lang="ts">
import type { LegendEntry } from "../decorations";

defineProps<{
  open: boolean;
  entries: LegendEntry[];
}>();

const emit = defineEmits<{
  close: [];
}>();
</script>

<template>
  <section
    v-if="open"
    id="legend-panel"
    class="legend-panel"
    role="dialog"
    aria-label="Légende des décorations"
    tabindex="-1"
    @keydown.esc="emit('close')"
  >
    <div class="legend-header">
      <b>Légende</b>
      <button
        type="button"
        aria-label="Fermer la légende"
        @click="emit('close')"
      >
        Fermer
      </button>
    </div>
    <ul v-if="entries.length" class="legend-list">
      <li v-for="entry in entries" :key="entry.kind">
        <span :class="entry.className" class="legend-swatch">Aperçu</span>
        {{ entry.label }}
      </li>
    </ul>
    <p v-else>Aucune décoration dans ce document.</p>
  </section>
</template>
