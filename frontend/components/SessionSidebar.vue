<script setup lang="ts">
defineProps<{
  visible: boolean;
  list: any[];
  currentId?: number;
  query: string;
}>();

const emit = defineEmits<{
  add: [];
  upload: [event: Event];
  "update:query": [value: string];
  search: [];
  select: [id: number];
}>();

function onInput(event: Event) {
  emit("update:query", (event.target as HTMLInputElement).value);
  emit("search");
}
</script>

<template>
  <aside v-show="visible">
    <button class="primary" @click="emit('add')">＋ Nouvelle session</button>
    <label class="file"
      >Importer un audio<input
        type="file"
        accept="audio/*"
        multiple
        @change="emit('upload', $event)"
    /></label>
    <input
      type="search"
      placeholder="Rechercher…"
      aria-label="Rechercher dans les sessions"
      :value="query"
      @input="onInput"
    />
    <button
      v-for="s in list"
      :key="s.id"
      @click="emit('select', s.id)"
      :class="{ active: s.id === currentId }"
    >
      {{ s.pin ? "★ " : "" }}{{ s.title }} · {{ s.id
      }}<small v-if="s.is_open" class="target-badge">ouverte</small
      ><small>{{ new Date(s.created * 1000).toLocaleString("fr") }}</small>
    </button>
  </aside>
</template>
