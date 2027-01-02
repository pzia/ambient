<script setup lang="ts">
import { ref } from "vue";

export interface SpeakerState {
  alias: string;
  confirmed: boolean;
  conflict: boolean;
}

defineProps<{
  speakerStates: SpeakerState[];
  speakerConflicts: any[];
  speakerAssignments: any[];
}>();

const emit = defineEmits<{
  confirm: [alias: string];
  detach: [alias: string];
  reassign: [asset: string, event: Event];
}>();

const rootEl = ref<HTMLDetailsElement | null>(null);

function toggle() {
  if (rootEl.value) rootEl.value.open = !rootEl.value.open;
}

defineExpose({ toggle });
</script>

<template>
  <details v-if="speakerStates.length" ref="rootEl" class="speakers-panel">
    <summary>
      Locuteurs ({{ speakerStates.length }})
      <span v-if="speakerConflicts.length" class="speakers-alert">
        {{ speakerConflicts.length }} conflit(s)
      </span>
    </summary>
    <ul class="speakers-list">
      <li v-for="s in speakerStates" :key="s.alias">
        <span>
          @{{ s.alias }}
          <span v-if="s.confirmed" class="speakers-ok">confirmé</span>
          <span v-else class="speakers-proposed">proposé</span>
          <span v-if="s.conflict" class="speakers-alert">conflit</span>
        </span>
        <button
          v-if="!s.confirmed"
          :aria-label="`Confirmer le locuteur ${s.alias}`"
          @click="emit('confirm', s.alias)"
        >
          Confirmer
        </button>
        <button
          :aria-label="`Retirer l’attribution @${s.alias} du texte`"
          @click="emit('detach', s.alias)"
        >
          Retirer du texte
        </button>
      </li>
    </ul>
    <div v-if="speakerConflicts.length" class="speakers-conflicts">
      <p
        v-for="(c, i) in speakerConflicts"
        :key="i"
        class="speakers-conflict"
      >
        <template v-if="c.type === 'multiple_profiles'">
          @{{ c.alias }} assigné à plusieurs profils (
          {{ c.assets.join(", ") }}).
          <span
            v-for="asset in c.assets"
            :key="asset"
            class="speakers-reassign"
          >
            {{ asset }}
            <input
              :aria-label="`Nouvel alias pour ${asset}`"
              placeholder="nouvel @alias"
              @keydown.enter="emit('reassign', asset, $event)"
            />
          </span>
        </template>
        <template v-else>
          {{ c.message || `@${c.alias} : ${c.type}` }}
        </template>
      </p>
    </div>
    <div v-if="speakerAssignments.length" class="speakers-assignments">
      <p v-for="a in speakerAssignments" :key="a.id">
        @{{ a.alias }} · {{ a.asset }} · {{ a.origin }} ·
        {{ a.provenance }}
      </p>
    </div>
  </details>
</template>
