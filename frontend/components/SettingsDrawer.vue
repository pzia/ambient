<script setup lang="ts">
defineProps<{
  visible: boolean;
  devices: any;
  cfg: any;
  health: any;
  advanced: boolean;
  secret: string;
  modelsCatalog: any[];
  modelsError: string;
  installing: string;
  glossaryEntries: any[];
  glossaryError: string;
  glossarySuggestions: any[];
  embeddingConsent: boolean;
  editingGlossaryId: number | null;
  editGlossaryTerm: string;
  editGlossaryReplacement: string;
  newGlossaryTerm: string;
  newGlossaryReplacement: string;
}>();

const emit = defineEmits<{
  "update:advanced": [value: boolean];
  "update:secret": [value: string];
  "update:editingGlossaryId": [value: number | null];
  "update:editGlossaryTerm": [value: string];
  "update:editGlossaryReplacement": [value: string];
  "update:newGlossaryTerm": [value: string];
  "update:newGlossaryReplacement": [value: string];
  toggle: [];
  configure: [immediate: boolean];
  installModel: [profile: string];
  toggleModelActive: [profile: string, active: boolean];
  addGlossaryEntry: [];
  startGlossaryEdit: [entry: any];
  saveGlossaryEdit: [id: number];
  removeGlossaryEntry: [id: number];
  acceptSuggestion: [seq: number];
  rejectSuggestion: [seq: number];
  toggleEmbeddingConsent: [];
  eraseEmbeddings: [];
}>();
</script>

<template>
  <aside v-if="visible && devices" class="settings" aria-label="Réglages">
    <button
      :aria-expanded="advanced"
      aria-controls="advanced-options"
      @click="emit('update:advanced', !advanced)"
    >
      {{ advanced ? "← Réglages rapides" : "Paramètres avancés" }}
    </button>
    <div v-show="!advanced" class="options">
      <label
        ><input
          type="checkbox"
          v-model="cfg.live"
          @change="emit('toggle')"
        />Transcription en direct</label
      >
      <h3>Sources</h3>
      <label v-for="s in devices.sources" :key="s"
        ><input
          type="checkbox"
          v-model="cfg.sources"
          :value="s"
          @change="emit('configure', false)"
        />{{ s }}</label
      >
      <p v-if="!devices.sources.length">Aucune source PipeWire</p>
      <h3>Modèles CPU</h3>
      <label v-for="p in ['tiny', 'nano', '2b']" :key="p"
        ><input
          type="checkbox"
          v-model="cfg.profiles"
          :value="p"
          @change="emit('configure', false)"
        />{{ p === "nano" ? "Cohere Nano" : p }} ·
        {{ health?.models[p] ? "détecté" : "indisponible" }}</label
      >
      <template v-if="cfg.profiles.includes('nano')">
        <label
          >Transcription Nano
          <select v-model="cfg.nano_mode" @change="emit('configure', false)">
            <option value="verbatim">Mot à mot</option>
            <option value="clean">Nettoyée</option>
          </select>
        </label>
        <small
          >Le mode nettoyé réduit les hésitations et les répétitions. Nano
          traite les extraits sur secteur.</small
        >
      </template>
      <h3>Catalogue des modèles</h3>
      <p v-if="modelsError" role="alert" class="badge alert">
        {{ modelsError }}
      </p>
      <div v-for="m in modelsCatalog" :key="m.profile" class="model-row">
        <b>{{ m.label }}</b>
        <small>{{ m.licence }} · {{ m.role }}</small>
        <small v-if="m.note">{{ m.note }}</small>
        <span>{{
          m.installed && m.verified
            ? "installé · checksum vérifié"
            : m.installable
              ? "non installé"
              : "installation CLI"
        }}</span>
        <button
          v-if="m.installable && !m.installed"
          :disabled="installing === m.profile"
          @click="emit('installModel', m.profile)"
        >
          {{ installing === m.profile ? "Installation…" : "Installer" }}
        </button>
        <button
          v-if="m.installed && m.verified"
          @click="emit('toggleModelActive', m.profile, !m.active)"
        >
          {{ m.active ? "Désactiver" : "Activer" }}
        </button>
      </div>
      <h3>Glossaire</h3>
      <p>
        <small
          >Termes et corrections locaux, soumis à validation humaine. Aucune
          modification automatique du document.</small
        >
      </p>
      <label>
        <input
          type="checkbox"
          v-model="cfg.tiny_glossary"
          @change="emit('configure', false)"
        />
        Favoriser les termes validés dans TinyASR
      </label>
      <p>
        <small
          >À partir du prochain extrait, avec un moteur TinyASR reconstruit pour
          le glossaire. Jusqu’à 32 termes récents, en local.</small
        >
      </p>
      <p v-if="glossaryError" role="alert" class="badge alert">
        {{ glossaryError }}
      </p>
      <div
        v-for="e in glossaryEntries"
        :key="e.id"
        class="model-row glossary-row"
      >
        <template v-if="editingGlossaryId === e.id">
          <input
            :value="editGlossaryTerm"
            aria-label="Terme en cours d’édition"
            @input="
              emit(
                'update:editGlossaryTerm',
                ($event.target as HTMLInputElement).value,
              )
            "
          />
          <input
            :value="editGlossaryReplacement"
            aria-label="Correction en cours d’édition"
            placeholder="Correction"
            @input="
              emit(
                'update:editGlossaryReplacement',
                ($event.target as HTMLInputElement).value,
              )
            "
          />
          <button @click="emit('saveGlossaryEdit', e.id)">Enregistrer</button>
          <button @click="emit('update:editingGlossaryId', null)">
            Annuler
          </button>
        </template>
        <template v-else>
          <b>{{ e.term }}</b>
          <small v-if="e.replacement">→ {{ e.replacement }}</small>
          <button @click="emit('startGlossaryEdit', e)">Modifier</button>
          <button
            :aria-label="`Supprimer le terme ${e.term}`"
            @click="emit('removeGlossaryEntry', e.id)"
          >
            Supprimer
          </button>
        </template>
      </div>
      <form class="glossary-add" @submit.prevent="emit('addGlossaryEntry')">
        <input
          :value="newGlossaryTerm"
          placeholder="Terme"
          aria-label="Nouveau terme du glossaire"
          @input="
            emit(
              'update:newGlossaryTerm',
              ($event.target as HTMLInputElement).value,
            )
          "
        />
        <input
          :value="newGlossaryReplacement"
          placeholder="Correction (optionnel)"
          aria-label="Correction du nouveau terme"
          @input="
            emit(
              'update:newGlossaryReplacement',
              ($event.target as HTMLInputElement).value,
            )
          "
        />
        <button type="submit">Ajouter</button>
      </form>
      <p>
        <b>Suggestions de corrections</b>
        <small> · Observations locales conservées au plus 30 jours</small>
      </p>
      <p v-if="!glossarySuggestions.length">
        <small>Aucune suggestion en attente.</small>
      </p>
      <div
        v-for="s in glossarySuggestions"
        :key="s.seq"
        class="model-row glossary-suggestion"
      >
        <b>{{ s.term }}</b>
        <small
          >→ {{ s.replacement }} · {{ s.occurrences }} correction{{
            s.occurrences > 1 ? "s" : ""
          }}
          dans {{ s.sessions }} session{{ s.sessions > 1 ? "s" : "" }}</small
        >
        <button @click="emit('acceptSuggestion', s.seq)">Accepter</button>
        <button
          :aria-label="`Rejeter la suggestion ${s.term}`"
          @click="emit('rejectSuggestion', s.seq)"
        >
          Rejeter
        </button>
      </div>
      <h3>Empreintes vocales</h3>
      <p>
        <small
          >Empreintes locales optionnelles, avec consentement explicite. Calcul
          seulement lors d'une confirmation manuelle avec un extrait audio ;
          aucune attribution automatique sans validation humaine.</small
        >
      </p>
      <p>
        <button @click="emit('toggleEmbeddingConsent')">
          {{
            embeddingConsent
              ? "Retirer le consentement"
              : "Donner le consentement"
          }}
        </button>
        <button @click="emit('eraseEmbeddings')">Effacer les embeddings</button>
      </p>
      <p v-if="embeddingConsent">
        <small>Consentement donné.</small>
      </p>
    </div>
    <div id="advanced-options" class="options" v-show="advanced">
      <h3>Diagnostic</h3>
      <template v-if="health">
        <div v-if="health.latency_ms">
          <b>Latence moteur hors affichage</b>
          <p
            v-for="(label, key) in {
              first_partial: 'Premier texte',
              tiny_final: 'Texte final',
            }"
            :key="key"
          >
            {{ label }} · {{ health.latency_ms[key].count }} mesures
            <template v-if="health.latency_ms[key].count"
              ><br />Dernière {{ health.latency_ms[key].last }} ms · p95
              {{ health.latency_ms[key].p95 }} ms</template
            >
          </p>
        </div>
        <p>
          {{ health.streams }} flux actifs · {{ health.pending_clips }} extraits
          à récupérer
        </p>
        <p>Tiny sans texte final · {{ health.tiny_empty ?? "—" }}</p>
        <p>
          {{ health.mounted ? "Stockage accessible" : "Volume déconnecté" }} ·
          {{ health.space ? "Espace disponible" : "Espace insuffisant" }}
        </p>
        <details>
          <summary>Diagnostic technique</summary>
          <pre>{{ JSON.stringify(health, null, 2) }}</pre>
        </details>
      </template>
      <p v-else>Service indisponible</p>
      <h3>Performances</h3>
      <label
        >Threads
        <input type="number" v-model.number="cfg.threads" min="1" max="6"
      /></label>
      <label
        >Inactivité GNOME avant Nano et 2B (secondes)
        <input
          type="number"
          min="0"
          max="3600"
          v-model.number="cfg.idle_seconds"
      /></label>
      <small
        >0 désactive le contrôle d’inactivité. La protection sur batterie reste
        active.</small
      >
      <p v-if="health?.heavy_admission === 'IDLE_UNAVAILABLE'">
        Compteur GNOME indisponible. Traitements lourds en attente.
      </p>
      <h3>Archives</h3>
      <label
        >Volume de stockage
        <select v-model="cfg.volume" aria-label="Volume de stockage">
          <option value="">Disque local</option>
          <option v-for="v in devices.volumes" :key="v">{{ v }}</option>
        </select>
      </label>
      <label
        >Jours <input type="number" v-model.number="cfg.days" min="1"
      /></label>
      <h3>Fournisseur facultatif</h3>
      <label
        >URL du provider
        <input
          placeholder="URL HTTPS"
          aria-label="URL du provider"
          v-model="cfg.provider"
          @input="cfg.allow_summary = cfg.allow_stt = false"
        />
      </label>
      <label
        >Modèle de résumé
        <input
          placeholder="Modèle de résumé"
          aria-label="Modèle de résumé"
          v-model="cfg.summary_model"
        />
      </label>
      <label
        ><input type="checkbox" v-model="cfg.allow_summary" />Envoyer
        automatiquement les textes des sessions closes, historique compris, pour
        résumé</label
      >
      <label
        >Modèle audio
        <input
          placeholder="Modèle audio"
          aria-label="Modèle audio STT"
          v-model="cfg.stt_model"
        />
      </label>
      <label
        ><input type="checkbox" v-model="cfg.allow_stt" />Autoriser l’envoi
        manuel de pistes audio</label
      >
      <label
        >Clé du provider
        <input
          type="password"
          placeholder="Clé du fournisseur"
          aria-label="Clé du provider"
          :value="secret"
          @input="
            emit('update:secret', ($event.target as HTMLInputElement).value)
          "
        />
      </label>
      <h3>Providers nommés</h3>
      <p>
        <small
          >Registre de providers distants (#20). Chaque usage distant exige un
          consentement explicite, désactivé par défaut. Les clés API restent
          stockées séparément.</small
        >
      </p>
      <div
        v-for="(p, index) in cfg.providers"
        :key="index"
        class="provider-entry"
      >
        <input
          v-model="p.name"
          placeholder="Nom du provider"
          :aria-label="`Nom du provider ${index}`"
        />
        <label><input type="checkbox" v-model="p.enabled" />Activé</label>
        <input
          v-model="p.url"
          placeholder="URL HTTPS"
          :aria-label="`URL du provider ${p.name || index}`"
        />
        <input
          v-model="p.summary_model"
          placeholder="Modèle résumé"
          :aria-label="`Modèle résumé de ${p.name || index}`"
        />
        <input
          v-model="p.stt_model"
          placeholder="Modèle audio"
          :aria-label="`Modèle audio de ${p.name || index}`"
        />
        <label
          >Quota/jour
          <input
            v-model.number="p.quota_per_day"
            type="number"
            min="0"
            :aria-label="`Quota journalier de ${p.name || index}`"
        /></label>
        <button
          @click="cfg.providers.splice(index, 1)"
          :aria-label="`Supprimer le provider ${p.name || index}`"
        >
          ✕
        </button>
      </div>
      <button
        @click="
          cfg.providers.push({
            name: '',
            url: '',
            summary_model: '',
            stt_model: '',
            enabled: true,
            quota_per_day: 0,
          })
        "
      >
        + Ajouter un provider
      </button>
      <h4>Affectation par usage</h4>
      <label
        >Résumé :
        <select v-model="cfg.usage_provider.summary">
          <option value="">(ancien provider unique)</option>
          <option v-for="p in cfg.providers" :key="p.name" :value="p.name">
            {{ p.name }}
          </option>
        </select>
      </label>
      <label
        >STT distant :
        <select v-model="cfg.usage_provider.stt">
          <option value="">(ancien provider unique)</option>
          <option v-for="p in cfg.providers" :key="p.name" :value="p.name">
            {{ p.name }}
          </option>
        </select>
      </label>
      <label
        ><input type="checkbox" v-model="cfg.allow_documents" />Autoriser la
        génération de documents distants</label
      >
      <label
        ><input type="checkbox" v-model="cfg.allow_diagnostic" />Autoriser
        l’envoi de diagnostics distants</label
      >
    </div>
    <button class="primary" @click="emit('configure', true)">Appliquer</button>
  </aside>
</template>
