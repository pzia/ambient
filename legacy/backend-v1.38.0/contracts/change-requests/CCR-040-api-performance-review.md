# CCR-040 — Examen des performances API

Status: **resolved**  
API target: **v1.21.0**  
Backend target: **v1.30.0**  
SQLite: **v21**  
Priority: **P1**

## Decision

Ajouter un benchmark backend reproductible des routes GET chaudes, séparé du trafic HTTP réseau, afin d’objectiver p50/p95/p99, taille des payloads et classement des endpoints par p95.

## Delivery

```bash
ambient-transcriber api-benchmark --iterations 50 --warmup 5
```

Le rapport `ambient.api-benchmark.v1` expose par endpoint `min/p50/p95/p99/max`, statut et `response_bytes`, plus `ranking_by_p95`.

## Released in backend

Ambient Transcriber **1.30.0**, API **1.21.0**.
