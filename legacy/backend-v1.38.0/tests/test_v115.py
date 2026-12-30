from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from ambient_transcriber.config import AppConfig, load_config
from ambient_transcriber.data_migration import migrate_storage
from ambient_transcriber.api import ApiApplication, _openapi_spec
from ambient_transcriber.retention import SessionAudioRetentionManager, session_audio_status, set_session_audio_retained
from ambient_transcriber.storage import (
    create_session,
    initialize_database,
    register_audio_stream,
    create_session_audio_archive,
)


class V115Tests(unittest.TestCase):
    def cfg(self, td: str) -> AppConfig:
        cfg=AppConfig(); root=Path(td)/"data"
        cfg.storage.data_root=root
        cfg.storage.database_path=root/"transcriber.sqlite3"
        cfg.storage.event_log_path=root/"pipewire-events.jsonl"
        cfg.storage.retained_audio_path=root/"retained-audio"
        cfg.audio.temp_root=Path(td)/"runtime"
        cfg.audio.session_retention.mode="all"
        cfg.audio.session_retention.max_disk_mb=64
        return cfg

    def test_schema_v14_and_continuous_archive(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td)
            self.assertEqual(initialize_database(cfg.storage.database_path)["schema_version"],25)
            sid=create_session(cfg.storage.database_path,origin="live_capture",started_at="2026-08-29T10:00:00+02:00")
            stream=register_audio_stream(cfg.storage.database_path,stream_key="s1",endpoint_key="e1",device_key="d1",device_label="D",direction="input",kind="microphone",node_name="mic",reasons=[],applications=[])
            mgr=SessionAudioRetentionManager(cfg)
            t=datetime.fromisoformat("2026-08-29T10:00:00+02:00")
            pcm=b"\x00\x01"*1600
            self.assertTrue(mgr.backfill_first_segment(sid,stream,source_kind="microphone",source_node="mic",pcm=pcm,started_at=t,ended_at=t+timedelta(milliseconds=100)))
            mgr.append_frame(sid,stream,source_kind="microphone",source_node="mic",pcm=pcm,timestamp=t+timedelta(milliseconds=100))
            mgr.close_all()
            status=session_audio_status(cfg,sid)
            self.assertTrue(status["audio_retained"])
            self.assertEqual(len(status["archives"]),1)
            self.assertGreater(status["archives"][0]["size_bytes"],44)
            self.assertTrue(set_session_audio_retained(cfg,sid,True)["keep_audio"])

    def test_legacy_config_derives_data_root_from_database(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/"custom"
            conf=Path(td)/"config.toml"
            conf.write_text(f'[storage]\ndatabase_path = "{root}/db.sqlite3"\nevent_log_path = "{root}/events.jsonl"\n',encoding="utf-8")
            cfg=load_config(conf)
            self.assertEqual(cfg.storage.data_root,root)
            self.assertEqual(cfg.storage.retained_audio_path,root/"retained-audio")

    def test_api_18_retention_and_storage_routes(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td); initialize_database(cfg.storage.database_path)
            sid=create_session(cfg.storage.database_path,origin="live_capture",started_at="2026-08-29T10:00:00+02:00")
            app=ApiApplication(cfg)
            self.assertEqual(app.dispatch("GET","/api/v1/audio-retention").status,200)
            self.assertEqual(app.dispatch("GET","/api/v1/storage").status,200)
            self.assertEqual(app.dispatch("GET",f"/api/v1/sessions/{sid}/audio").status,200)
            r=app.dispatch("POST",f"/api/v1/sessions/{sid}/audio/retain",{})
            self.assertTrue(r.body["keep_audio"])
            spec=_openapi_spec()
            self.assertEqual(spec["info"]["version"],"1.29.0")
            self.assertIn("/api/v1/sessions/{session_id}/audio/{archive_id}/preview",spec["paths"])

    def test_storage_migration_rewrites_persistent_paths(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td); old=cfg.storage.data_root; new=Path(td)/"moved"
            initialize_database(cfg.storage.database_path)
            sid=create_session(cfg.storage.database_path,origin="live_capture",started_at="2026-08-29T10:00:00+02:00")
            audio=cfg.storage.retained_audio_path/str(sid)/"a.wav"; audio.parent.mkdir(parents=True); audio.write_bytes(b"RIFFdummy")
            create_session_audio_archive(cfg.storage.database_path,session_id=sid,stream_id=None,source_kind="microphone",source_node="mic",audio_path=str(audio),started_at="2026-08-29T10:00:00+02:00")
            cfgfile=Path(td)/"config.toml"; cfgfile.write_text(f'[storage]\ndata_root = "{old}"\n',encoding="utf-8")
            preview=migrate_storage(cfg,new,dry_run=True,config_path=cfgfile)
            self.assertTrue(preview["dry_run"])
            result=migrate_storage(cfg,new,dry_run=False,config_path=cfgfile)
            self.assertTrue(result["verified"])
            self.assertTrue((new/"retained-audio"/str(sid)/"a.wav").is_file())
            with sqlite3.connect(new/"transcriber.sqlite3") as con:
                stored=con.execute("SELECT audio_path FROM session_audio_archives").fetchone()[0]
            self.assertTrue(str(stored).startswith(str(new)))
            text=cfgfile.read_text(encoding="utf-8")
            self.assertIn(f'data_root = "{new}"',text)


if __name__ == "__main__":
    unittest.main()
