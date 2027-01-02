<script setup lang="ts">
import WorkerDiagnostics from "./WorkerDiagnostics.vue";
import { admissionLabel, archiveWarning, dateLabel } from "../health";
import type { components } from "../schema";
defineProps<{
  loadWorkers: () => Promise<components["schemas"]["WorkerListResponse"]>;
  open: boolean;
  section: string;
  title: string;
  apiConnected: boolean;
  sseConnected: boolean;
  hasDoc: boolean;
  health: any;
  captureLabel: string;
  streamsLabel: string;
  storageLabel: string;
  samplesAlert: boolean;
  queueSegments: any[] | null;
  jobLabels: Record<string, string>;
  pendingJobs: number | null;
  runningJobs: number | null;
  cancellingJobs: number | null;
  formatMetric: (value: any, suffix?: string) => string;
  formatSeconds: (value: any) => string;
  originBreakdown: (segment: any) => string;
}>();

const emit = defineEmits<{
  copy: [];
  close: [];
}>();
</script>

<template>
  <section
    v-if="open"
    class="diagnostics"
    aria-label="Diagnostics détaillés"
    @keydown.esc="emit('close')"
  >
    <div class="diagnostics-header">
      <b>{{ title }}</b>
      <button
        type="button"
        aria-label="Copier le diagnostic dans le presse-papiers"
        @click="emit('copy')"
      >
        Copier
      </button>
      <button
        type="button"
        aria-label="Fermer les diagnostics"
        @click="emit('close')"
      >
        Fermer
      </button>
    </div>
    <div :id="`diagnostic-${section}`" class="diagnostic-target" tabindex="-1">
      <template v-if="section === 'connectivity'">
        <p>API : {{ apiConnected ? "connectée" : "indisponible" }}</p>
        <p>
          SSE :
          {{
            !hasDoc ? "indisponible" : sseConnected ? "connecté" : "reconnexion"
          }}
        </p>
      </template>
      <template v-else-if="section === 'record'">
        <template v-if="health">
          <p>
            Record :
            {{
              typeof health.record === "boolean"
                ? health.record
                  ? "actif"
                  : "arrêté"
                : "indisponible"
            }}
          </p>
          <p>
            Live :
            {{
              typeof health.live === "boolean"
                ? health.live
                  ? "actif"
                  : "inactif"
                : "indisponible"
            }}
          </p>
        </template>
        <p v-else>Record/Live : indisponible</p>
      </template>
      <template v-else-if="section === 'capture'">
        <template v-if="health">
          <p>{{ captureLabel }}</p>
          <p>État publié : {{ health.capture_assessment ?? "indisponible" }}</p>
          <p>Sources détectées : {{ formatMetric(health.sources) }}</p>
        </template>
        <p v-else>Capture : indisponible</p>
      </template>
      <template v-else-if="section === 'streams'">
        <p>{{ streamsLabel }}</p>
      </template>
      <WorkerDiagnostics
        v-else-if="section === 'workers'"
        :load="loadWorkers"
      />
      <template v-else-if="section === 'queue'">
        <p>
          Traitements lourds : {{ admissionLabel(health?.heavy_admission) }}
        </p>
        <template v-if="health">
          <p>
            Live / Retraitement : ventilé par origine des jobs quand elle est
            connue (capture = live, retraitement ciblé = retraitement) ; les
            jobs antérieurs au marquage restent « indéterminé ».
          </p>
          <p>
            <small
              >En attente : job créé non commencé · En cours : traitement en
              cours · Arrêt en cours : annulation demandée · Arriéré audio :
              durée audio restant à traiter · Ancienneté : temps depuis la
              création du plus ancien job non terminé du segment. Une métrique
              absente reste « indisponible ».</small
            >
          </p>
          <div
            v-for="g in queueSegments ?? []"
            :key="g.profile"
            class="queue-profile"
          >
            <p>
              <b>{{ g.label }}</b>
              ({{ g.profile }}) ·
              {{ g.configured ? "configuré" : "non configuré" }}
            </p>
            <p v-if="!g.segments.length">
              <small>Aucun travail pour ce modèle.</small>
            </p>
            <p v-for="s in g.segments" :key="s.state">
              {{ jobLabels[s.state] ?? s.state }} : {{ s.count
              }}{{ originBreakdown(s) }} · arriéré audio
              {{ formatSeconds(s.backlog_seconds) }} · plus ancien
              {{ formatSeconds(s.oldest_age_s) }}
            </p>
          </div>
          <p>
            Total (tous modèles) : {{ formatMetric(pendingJobs) }} en attente ·
            {{ formatMetric(runningJobs) }} en cours ·
            {{ formatMetric(cancellingJobs) }} arrêt en cours
          </p>
          <p>
            Audio en attente (total) :
            {{ formatSeconds(health.backlog_seconds) }}
          </p>
          <p>
            Plus ancien travail (total) :
            {{ formatSeconds(health.oldest_job_age) }}
          </p>
          <p>
            Plus ancien extrait en capture :
            {{ formatSeconds(health.pending_oldest_age_s) }}
          </p>
        </template>
        <p v-else>File STT : indisponible</p>
      </template>
      <template v-else-if="section === 'latency'">
        <template v-if="health">
          <p>Mesures moteur hors affichage, sans latence UI déduite.</p>
          <p
            v-for="(label, key) in {
              first_partial: 'Premier texte',
              tiny_final: 'Texte final',
            }"
            :key="key"
          >
            {{ label }} :
            <template v-if="health.latency_ms?.[key]?.count">
              dernière {{ formatMetric(health.latency_ms[key].last, " ms") }},
              p95 {{ formatMetric(health.latency_ms[key].p95, " ms") }},
              {{ health.latency_ms[key].count }} mesures
            </template>
            <template v-else>indisponible</template>
          </p>
        </template>
        <p v-else>Latence STT : indisponible</p>
      </template>
      <template v-else-if="section === 'samples'">
        <template v-if="health">
          <p>Extraits à récupérer : {{ formatMetric(health.pending_clips) }}</p>
          <p>Tiny sans texte final : {{ formatMetric(health.tiny_empty) }}</p>
          <p v-if="samplesAlert">
            Alerte : des extraits à récupérer ou des finales Tiny vides sont
            présents.
          </p>
          <p>{{ storageLabel }}</p>
          <b>Archivage</b>
          <template v-if="health.archive">
            <p
              v-if="archiveWarning(health.archive, health.mounted)"
              role="alert"
            >
              {{ archiveWarning(health.archive, health.mounted) }}
            </p>
            <p>
              Transferts en attente :
              {{ formatMetric(health.archive.pending_transfers) }} · Plus ancien
              : {{ formatSeconds(health.archive.pending_oldest_age_s) }}
            </p>
            <p>
              Dernier succès : {{ dateLabel(health.archive.last_success_at) }}
            </p>
            <p>
              Dernière erreur :
              {{ health.archive.last_error_code ?? "aucune" }} · Reprises :
              {{ formatMetric(health.archive.retries) }}
            </p>
          </template>
          <p v-else>Statistiques indisponibles</p>
          <p>Purge bloquée : {{ formatMetric(health.purge_blocked) }}</p>
        </template>
        <p v-else>Extraits et stockage : indisponibles</p>
      </template>
    </div>
    <details v-if="health">
      <summary>Diagnostic technique</summary>
      <pre>{{ JSON.stringify(health, null, 2) }}</pre>
    </details>
    <p v-else>Diagnostic technique indisponible</p>
  </section>
</template>
