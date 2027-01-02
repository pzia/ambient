
# Éditeur textuel vivant — contrat central

## 1. Principe

Le document est un texte UTF-8 éditable intégralement au clavier comme un Notepad. Ni bulles, ni champs locuteur verrouillés, ni boîte de dialogue obligatoire. L'utilisateur corrige directement les caractères, coupe/colle, sélectionne, insère des lignes, supprime ou déplace du texte. La transcription streaming arrive à la fin sans changer la sélection, le focus ni le scroll pendant une correction en amont.

### Provenance visuelle (ticket #15)

La provenance du texte est restituée **uniquement par des decorations CodeMirror** (couleurs de police, fonds, liserés). **Aucun marquage textuel** n'est ajouté au document : pas de badge, préfixe ou marqueur dans le `body`, le copier-coller, les exports ou le MCP.

| Élément | Style | Variables CSS |
|---|---|---|
| Annotation `!` | Fond ambre + liseré latéral sur la ligne | `--ambient-annotation-bg`, `--ambient-annotation-border` |
| Tag `#...` | Police turquoise | `--ambient-tag-color` |
| Locuteur `@nom :` | Police violette, gras | `--ambient-speaker-color` |
| Correction humaine | Fond vert | `--ambient-human-bg` |
| Partiel machine | Fond bleu clair + soulignement pointillé | `--ambient-partial-bg` |
| Consolidé | Gris neutre | `--ambient-consolidated-color` |
| Upgrade automatique | Fond gris-bleu | `--ambient-upgrade-bg` |
| Markdown manuel | Police violette selon le type | `--ambient-md-color` |

L'interrupteur **Couleurs** dans l'en-tête active/désactive les decorations. Les themes clair/sombre sont supportés via `light-dark()`.

## 2. Syntaxe légère

- @nom : au début d'une ligne ouvre un tour de parole. Espaces optionnels avant le deux-points ; alias insensibles à la casse, accents/orthographe conservés à l'affichage. L'identité interne reste un ID de profil stable. Un nouveau nom non résolu reste une proposition/inconnu jusqu'à validation selon politique, pas de création à chaque frappe.
- Une ligne dont le premier caractère est ! est une annotation utilisateur (même si elle contient du Markdown). Il n'est pas nécessaire d'introduire une balise [!note]. Les annotations sont séparées sémantiquement des paroles, recherchables, exposées au MCP et protégées contre toute retranscription. Elles ne sont jamais des exemples STT ou de diarisation.
- Hashtags comme #suivi.des-actions et #projet.superpro indexables avec ancre de document et session. Un # suivi d'un espace conserve la signification d'en-tête Markdown ; dans #suivi.des actions le tag est #suivi.des suivi du mot actions. Définir précisément la grammaire des hashtags et tester les accents/ponts de mots ; la portée par section ne doit pas s'inventer.
- Markdown standard autorisé : titres, emphase, listes, liens, etc. Conserver le texte source exact, aucun parseur ne réécrit le document de force. Parseur déterministe et tolérant à la frappe incomplète. Les balises ne font pas partie des mots d'entraînement ; distinguer un ajout éditorial du texte réellement prononcé. Pour un point d'exclamation parlé au début d'une ligne, une échappatoire textuelle (proposition : antislash) peut être documentée.
- Les temps sont visibles dans une marge optionnelle et ne sont pas injectés comme contenu textuel par défaut. L’alignement mot et cette marge sont évalués dans #91. Coloration syntaxique désactivable ; aucune annotation invisible ne doit empêcher copie/édition libre.

Exemple :

    # Réunion SUPERPRO
    @nathalie : Et il faut décider maintenant SUPERPRO.
    @amelie : Oui mais quelles actions ?
    ! Prévoir une réunion de suivi avec Marc.
    #suivi.des-actions
    @nathalie : Nous devons finaliser la liste des actions.

## 3. UI

Vue 3 + CodeMirror 6 (@codemirror), sans WYSIWYG Tiptap comme éditeur central. CodeMirror gère document plat et transactions incrémentales ; extension Ambient pour activer coloration, suggestions facultatives @ et #, annotations visuelles et audio. Source : https://codemirror.net/ ; valider comportement réel avec tests navigateur.

Fonctions :
- Saisie ordinaire, copier/coller, recherche/remplacement, undo/redo des opérations humaines (pas de suppression du flux arrivé entre temps), raccourcis clavier ; Ctrl+Espace proposé pour vérification audio sélectionnée, Ctrl+Fin pour fin du document, retour au direct explicite.
- Enregistrement automatique des modifications, état visible sauvegarde/attente/conflit. En cas de perte réseau locale ou restart, conserver opérations locales non acquittées durablement si possible, resynchroniser et ne pas écraser ce que l'utilisateur a tapé.
- Streaming partiel identifié visuellement, modifiable immédiatement ; quand un utilisateur le modifie, l'édition prime sur les améliorations futures. Ajouter les nouveaux mots à la bonne fin, sans recréer l'éditeur ni déplacer le curseur. Pas de défilement imposé quand l'utilisateur a quitté le direct.
- Audio à la demande à partir de la sélection / du passage ; si non disponible (purge), indiquer explicitement. Ne pas recapter la préécoute.

## 4. Contrat interne

Le texte visible est distinct des sorties moteur immuables, des annotations internes et des patches humains. Stocker un document canonique versionné et ses opérations ; éviter une représentation HTML ou un format dépendant de l'éditeur comme seule source de vérité. Les offsets dans une révision sont utiles mais ne sont pas des identités : chaque référence persiste via un passage stable et, quand connu, source audio + plage temporelle + IDs de mots source.

Une opération humaine a au minimum : document/session ID, op_id idempotent, base_revision, type, range dans base_revision, expected_before, insert, passages/ancres affectés et provenance. Définir convention d'offset explicite compatible JS/Python Unicode (par exemple offsets UTF-16 sur le wire), tests accents, emojis, CRLF et index. Le serveur applique atomiquement si précondition valide, remappe les plages au fil des opérations concurrentes ou répond conflit/version actuelle ; ne pas accepter de réécriture opaque du document à chaque frappe. Conserver texte brut exact et permettre reconstruction d'une révision.

Le serveur publie les modifications acceptées par SSE avec séquence et origine, ack REST ; le client mappe les opérations reçues sur la sélection. Reconnecter par curseur (ou relecture REST puis rebase si gap). Pas de CRDT ni de multi-utilisateur requis ; optimisme transactionnel, conflits explicites et sérialisation des mutations métier suffisent. Ne pas stocker toutes les frappes brutes indéfiniment si un journal d'opérations compact et snapshots vérifiés satisfait audit/undo.

### Concurrence pendant la transcription (#113)

Les offsets échangés avec le core sont des positions en points de code Unicode ; le frontend les convertit aux offsets UTF-16 de CodeMirror uniquement pour les transactions visuelles. Une édition humaine dont la `base` est dépassée est rebasée atomiquement à travers les opérations machine `append`, `chronological` et `upgrade` tant que les plages ne se chevauchent pas. L'opération stockée porte la révision et la position effectivement appliquées ; la requête initiale est conservée pour rejouer le même `oid` sans dupliquer le texte. Deux éditions humaines concurrentes sur une plage ambiguë restent un conflit explicite.

Le client compose le brouillon avec chaque opération SSE sans recréer l'éditeur. Les transactions distantes sont incrémentales, exclues de l'historique undo et laissent CodeMirror mapper la sélection et le scroll. Les doublons de révision sont ignorés et un trou reconnecte le flux depuis la dernière révision contiguë. L'accusé REST ne réapplique pas le texte une seconde fois : l'opération propre est consommée dans l'ordre SSE, y compris si l'accusé arrive avant ou après elle. Une erreur réseau ou un accusé perdu conserve la requête en vol dans le brouillon de session et la rejoue avec le même `oid`.

La priorité humaine s'applique aussi lorsqu'un upgrade machine touche le brouillon : le texte humain reste visible et une édition fondée sur la révision distante est envoyée dans la même session. Si la correction humaine est déjà canonique, un upgrade qui chevauche son passage ne modifie ni le corps ni la révision ; le texte machine est conservé séparément dans `documents` avec le type `stt_proposal:<profil>` et la source audio, donc sans écrasement et avec possibilité de l'ignorer ou de le reprendre explicitement. Les autres passages continuent leur réconciliation. Seul un chevauchement humain réellement ambigu affiche « Garder ma correction » et « Utiliser le texte distant » ; « Sauver dans une copie » est un secours uniquement déclenché par l'utilisateur.

L'articulation avec #108 est explicite : les partiels Tiny sont jetables et ne doivent pas devenir canoniques dans l'architecture cible. Tant que l'étape intermédiaire les conserve dans le document, leurs `upgrade` suivent exactement le même rebase complet que les autres opérations machine ; le correctif direct ne dépend donc pas de la refonte #108.

## 5. Fusion des moteurs et correction humaine

TinyASR fournit partiels ; Nano et 2B proposent sorties alignées sur la même matière audio. Le réconciliateur associe le texte par source, intervalle temporel et alignement de tokens ; il remplace uniquement les plages de reconnaissance non corrigées. Les tags, annotations, texte ajouté et modifications humaines survivent à la consolidation. Si correspondance incertaine ou conflit avec une correction, conserver la version humaine, mettre la proposition moteur en attente et afficher une comparaison facultative. Une nouvelle segmentation moteur n'annule pas une frontière humaine. Pas de duplication des nouveaux mots après restart, ni de remontée de flux après un undo utilisateur.

Dans l'exemple initial, le premier passage a été assigné à Nathalie, SUPERPRO remplace Super projet, et le mot Oui est la meilleure ancre potentielle pour la frontière. Si le modèle ne donne pas de timestamps mot fiables, enregistrer la frontière approximative plutôt que l'inventer. Un changement de casse/ponctuation ne doit pas être traité comme une erreur acoustique.

## 6. Apprentissage futur

L'entraînement de modèles STT ne fait pas partie de la première version. Préparer observations réversibles/dédupliquées, avec auteur/provenance, texte avant/après, type (terme, orthographe, manque, hallucination, locuteur, frontière, reformulation), alignement, confiance et statut de validation. Les corrections quelque peu ambiguës restent non classées ou à confirmer. Les observations lexicales peuvent générer des suggestions de glossaire (#94) ; les adaptations runtime ne sont activées que si capacités réellement disponibles.

Empreintes vocales (#81) : identifications confirmées, modèle d'embedding versionné, qualité de l'audio et consentement approprié, retrait/réadaptation en cas d'erreur. Ne pas créer de collection biométrique opaque ou assimiler confiance modèle à validation humaine. Les notes !, tags et Markdown ne sont pas des mots prononcés. Échantillons d'entraînement acoustique nécessitent audio disponible et validation. Le pinning explicite et les politiques de conservation restent respectés ; éviter de créer un second corpus permanent de manière implicite.

## 7. Tests incontournables

1. Éditer une phrase pendant arrivée de partiels et de texte final ; curseur et sélection restent logiquement stables, texte ajouté une seule fois.
2. Transformer EXACTEMENT l'exemple Amelie/Nathalie/SUPERPRO ; la version humaine, les deux tours et ancres persistent après refresh/restart.
3. Insérer ! note utilisateur et hashtag entre tours ; consolidation et replay ne les modifient pas, ils sont indexés mais exclus des exemples acoustiques.
4. Corriger le même mot que Nano/2B au même moment : correction humaine gagne ; conflit explicite et provenance conservée.
5. Undo/redo n'annule pas le flux serveur, pas de ghost speaker pendant une frappe incomplète.
6. Déconnecter/reconnecter SSE avec gap, doublon et ack perdu ; convergence sans perte ni doublon.
7. Unicode, déplacement/collage multiligne, suppression et correction de frontière, grand document, bonne réactivité UI.
8. Audio sélectionné : exact si horodatage exact, approximation signalée sinon, indisponibilité explicite après purge.

### Observations lexicales (#232)

Le cœur reconstruit les termes autour des opérations humaines après rebase.
Les paires avant/après sont normalisées en NFC et regroupées entre sessions.
Les modifications structurelles et les opérations machine ne génèrent pas
de suggestions. La validation reste explicite. Les limites de conservation,
l’activation de TinyASR et la comparaison appariée sont décrites dans
[les opérations](OPERATIONS.md#corrections-et-contexte-tinyasr-232).
