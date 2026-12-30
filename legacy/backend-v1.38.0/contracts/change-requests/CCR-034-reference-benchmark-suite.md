# CCR-034 — Benchmark de référence multi-échantillons

Status: **resolved**  
Backend target: **v1.27.0**

## Decision

`ambient-transcriber reference-benchmark --samples N` (1..20) peut exécuter le benchmark sur plusieurs fenêtres SUMM-RE indépendantes et produire un rapport agrégé.

Par défaut, les fenêtres sont diversifiées par réunion. Pour une réunion explicitement imposée, plusieurs fenêtres non chevauchantes sont sélectionnées lorsque possible.

Le rapport `ambient.reference-benchmark-suite.v1` contient les rapports unitaires ainsi que les médianes WER, CER, RTF, latence et DER approximatif. Les min/max WER et DER sont également exposés.

Cette évolution est CLI/fichier uniquement : aucun nouvel endpoint HTTP n'est ajouté.
