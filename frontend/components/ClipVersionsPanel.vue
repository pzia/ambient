<script setup lang="ts">
defineProps<{
  clip: any;
  clipIndex: number;
  clipsCount: number;
  audio: string;
  cfg: any;
  documents: any[];
  versions: any[];
  jobLabels: Record<string, string>;
  sourceName: (source: string) => string;
}>();

const emit = defineEmits<{
  choose: [index: number];
  play: [id: string];
  sendExternal: [id: string];
  controlJob: [jid: number, action: "cancel" | "retry"];
}>();
</script>

<template>
  <div
    v-if="clip"
    class="player"
    role="group"
    aria-label="Écoute des extraits"
  >
    <button
      :disabled="clipIndex === 0"
      aria-label="Extrait précédent"
      @click="emit('choose', clipIndex - 1)"
    >
      ←
    </button>
    <span aria-live="polite" :title="clip.source"
      >Extrait {{ clipIndex + 1 }} / {{ clipsCount }} ·
      {{ sourceName(clip.source) }} ·
      {{ (clip.ms / 1000).toLocaleString("fr") }} s</span
    >
    <button
      :disabled="clipIndex === clipsCount - 1"
      aria-label="Extrait suivant"
      @click="emit('choose', clipIndex + 1)"
    >
      →
    </button>
    <audio
      v-if="audio"
      controls
      autoplay
      :src="audio"
      aria-label="Lecteur audio de l’extrait"
    ></audio>
    <button
      v-else
      :disabled="clip.purged || cfg.record"
      @click="emit('play', clip.id)"
    >
      {{
        clip.purged
          ? "Purgé"
          : cfg.record
            ? "Suspendre pour écouter"
            : "▶ Lire l’extrait"
      }}
    </button>
    <button
      v-if="cfg.allow_stt && !clip.purged"
      @click="emit('sendExternal', clip.id)"
    >
      Envoyer cet extrait à {{ cfg.provider }}
    </button>
  </div>
  <p v-for="d in documents" :key="`${d.kind}-${d.rev}-${d.source}`">
    {{ d.kind }} · v{{ d.rev }} · {{ d.value }}
  </p>
  <p v-for="j in versions" :key="j.id">
    #{{ j.id }} · {{ j.profile }} · {{ jobLabels[j.state] }}
    {{
      j.state === "completed" && !j.result?.trim()
        ? "Aucun texte final"
        : j.result
    }}
    <button
      v-if="['running', 'pending'].includes(j.state)"
      :aria-label="`Annuler le job ${j.id}`"
      @click="emit('controlJob', j.id, 'cancel')"
    >
      Annuler
    </button>
    <button
      v-if="['failed', 'cancelled'].includes(j.state)"
      :aria-label="`Relancer le job ${j.id}`"
      @click="emit('controlJob', j.id, 'retry')"
    >
      Relancer
    </button>
  </p>
</template>
