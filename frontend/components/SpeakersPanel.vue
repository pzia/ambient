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
  attributions: any[];
}>();

const emit = defineEmits<{
  confirm: [alias: string];
  detach: [alias: string];
  reassign: [asset: string, event: Event];
  acceptAttribution: [key: string, alias: string];
  rejectAttribution: [key: string];
}>();

const rootEl = ref<HTMLDetailsElement | null>(null);

function toggle() {
  if (rootEl.value) rootEl.value.open = !rootEl.value.open;
}

defineExpose({ toggle });
</script>

<template>
  <details
    v-if="speakerStates.length || attributions.length"
    ref="rootEl"
    class="speakers-panel"
  >
    <summary>
      Locuteurs ({{ speakerStates.length }})
      <span v-if="speakerConflicts.length" class="speakers-alert">
        {{ speakerConflicts.length }} conflit(s)
      </span>
      <span v-if="attributions.length" class="speakers-proposed">
        {{ attributions.length }} proposition(s)
      </span>
    </summary>
    <div v-if="attributions.length" class="speakers-attributions">
      <p class="speakers-attributions-help">
        Propositions d’attribution automatique — à valider :
      </p>
      <ul class="speakers-list">
        <li v-for="a in attributions" :key="a.key">
          <span>
            ligne {{ a.line }} · « {{ a.text }} » →
            <strong>@{{ a.suggested_alias }}</strong>
            <span v-if="a.reason === 'recognized'" class="speakers-ok"
              >voix reconnue</span
            >
            <span v-else class="speakers-proposed">alias générique</span>
          </span>
          <button
            :aria-label="`Accepter l’attribution @${a.suggested_alias} ligne ${a.line}`"
            @click="emit('acceptAttribution', a.key, a.suggested_alias)"
          >
            Accepter
          </button>
          <button
            :aria-label="`Rejeter la proposition ligne ${a.line}`"
            @click="emit('rejectAttribution', a.key)"
          >
            Rejeter
          </button>
        </li>
      </ul>
    </div>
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
      <p v-for="(c, i) in speakerConflicts" :key="i" class="speakers-conflict">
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
