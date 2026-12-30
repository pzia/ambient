# Release verification — Ambient Transcriber 1.35.1

- Backend : **1.35.1**
- API : **1.26.0**
- SQLite : **v23**
- OpenAPI : **91 paths / 127 schemas**, JSON == YAML
- Régression `ManagedCapture() takes no arguments` : corrigée
- Test `CaptureManager._start()` : OK
- Résolution Vosk avec Whisper sélectionné : OK
- Suite pytest source : **295 tests OK**
- Suite pytest depuis ZIP extrait : **295 tests OK**
- Contract API 1.26.0 SHA256 inchangé : `c3bdc1bd884c48dec0ba62dd2d6d85a65478000c66102c1c86c8214cfafb5f4e`
- UI handoff hotfix SHA256 : `7be979fff12661f2e13340af8af6a7f94a7edc71a6253ca0cc970862f43235f6`
- Manifest UI hotfix : API 1.26.0 / backend 1.35.1 / SQLite 23
