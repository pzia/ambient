<script setup lang="ts">
defineProps<{
  apiConnected: boolean;
  captureAlert: boolean;
  samplesAlert: boolean;
  workerAlert: boolean;
  storageAlert: boolean;
  diagnosticsOpen: boolean;
  diagnosticSection: string;
  connectivityLabel: string;
  recordLabel: string;
  captureLabel: string;
  streamsLabel: string;
  queueLabel: string;
  latencyLabel: string;
  samplesLabel: string;
  storageLabel: string;
}>();

const emit = defineEmits<{
  openDiagnostic: [section: string, event: MouseEvent];
}>();
</script>

<template>
  <nav
    class="health-bar"
    aria-label="État du fonctionnement"
    aria-live="polite"
  >
    <button
      type="button"
      :class="{ warning: !apiConnected }"
      :aria-expanded="diagnosticsOpen && diagnosticSection === 'connectivity'"
      aria-controls="diagnostic-connectivity"
      @click="emit('openDiagnostic', 'connectivity', $event)"
    >
      {{ connectivityLabel }}
    </button>
    <button
      type="button"
      :aria-expanded="diagnosticsOpen && diagnosticSection === 'record'"
      aria-controls="diagnostic-record"
      @click="emit('openDiagnostic', 'record', $event)"
    >
      {{ recordLabel }}
    </button>
    <button
      type="button"
      :class="{ warning: captureAlert }"
      :aria-expanded="diagnosticsOpen && diagnosticSection === 'capture'"
      aria-controls="diagnostic-capture"
      @click="emit('openDiagnostic', 'capture', $event)"
    >
      {{ captureLabel }}
    </button>
    <button
      type="button"
      :aria-expanded="diagnosticsOpen && diagnosticSection === 'streams'"
      aria-controls="diagnostic-streams"
      @click="emit('openDiagnostic', 'streams', $event)"
    >
      {{ streamsLabel }}
    </button>
    <button
      type="button"
      :aria-expanded="diagnosticsOpen && diagnosticSection === 'queue'"
      aria-controls="diagnostic-queue"
      @click="emit('openDiagnostic', 'queue', $event)"
    >
      {{ queueLabel }}
    </button>
    <button
      type="button"
      title="Mesure moteur hors affichage"
      :aria-expanded="diagnosticsOpen && diagnosticSection === 'latency'"
      aria-controls="diagnostic-latency"
      @click="emit('openDiagnostic', 'latency', $event)"
    >
      {{ latencyLabel }}
    </button>
    <button
      type="button"
      :class="{ warning: samplesAlert }"
      :aria-expanded="diagnosticsOpen && diagnosticSection === 'samples'"
      aria-controls="diagnostic-samples"
      @click="emit('openDiagnostic', 'samples', $event)"
    >
      {{ samplesLabel }}
    </button>
    <button
      type="button"
      :class="{ warning: storageAlert }"
      :aria-expanded="diagnosticsOpen && diagnosticSection === 'samples'"
      aria-controls="diagnostic-samples"
      @click="emit('openDiagnostic', 'samples', $event)"
    >
      {{ storageLabel }}
    </button>
    <button
      type="button"
      :class="{ warning: workerAlert }"
      :aria-expanded="diagnosticsOpen && diagnosticSection === 'workers'"
      aria-controls="diagnostic-workers"
      @click="emit('openDiagnostic', 'workers', $event)"
    >
      Workers{{ workerAlert ? " · attention" : "" }}
    </button>
  </nav>
</template>
