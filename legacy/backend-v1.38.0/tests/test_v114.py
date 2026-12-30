import tempfile
import unittest
from pathlib import Path

from ambient_transcriber.storage import initialize_database, connection, create_speaker_profile, add_speaker_embedding
from ambient_transcriber.voiceprints import encode_vector, duplicate_profile_candidates
from ambient_transcriber.speaker_recognition import benchmark_speaker_model, recognition_status, reindex_speaker_samples
from ambient_transcriber.api import ApiApplication
from ambient_transcriber.config import AppConfig


class V114Tests(unittest.TestCase):
    def test_schema_v13_and_benchmark_persists_calibration(self):
        with tempfile.TemporaryDirectory() as td:
            db=Path(td)/"db.sqlite3"
            self.assertEqual(initialize_database(db)["schema_version"],25)
            a=create_speaker_profile(db,display_name="Alice",status="confirmed")
            b=create_speaker_profile(db,display_name="Bob",status="confirmed")
            # Two distinct tight clusters with cross-device references.
            for pid, vectors in [(a,[[1,0,0],[.99,.02,0],[.98,0,.03]]),(b,[[0,1,0],[.01,.99,0],[0,.98,.03]])]:
                for i,v in enumerate(vectors):
                    add_speaker_embedding(db,profile_id=pid,embedding=encode_vector(v),model="test-model",quality=.9,
                        source_kind="microphone",segment_id=None,session_id=None,raw_speaker=None,duration_seconds=4.0,
                        source_node="dev-a" if i%2==0 else "dev-b",matching_eligible=True)
            r=benchmark_speaker_model(db,model="test-model")
            self.assertTrue(r["sufficient"])
            self.assertGreater(r["same_pairs"],0); self.assertGreater(r["different_pairs"],0)
            with connection(db) as con:
                row=con.execute("SELECT * FROM speaker_model_calibrations WHERE model='test-model'").fetchone()
                self.assertIsNotNone(row)
            status=recognition_status(db)
            self.assertTrue(any(x["model"]=="test-model" for x in status["calibrations"]))

    def test_duplicate_candidates_use_multiple_models_without_auto_merge(self):
        with tempfile.TemporaryDirectory() as td:
            db=Path(td)/"db.sqlite3"; initialize_database(db)
            a=create_speaker_profile(db,display_name="Alice A",status="confirmed")
            b=create_speaker_profile(db,display_name="Alice B",status="confirmed")
            for model, va, vb in [
                ("portable-spectral-pitch-v1",[1,0,0],[.999,.01,0]),
                ("speakeronnx:wespeaker-resnet34",[0,1,0],[.01,.999,0]),
            ]:
                add_speaker_embedding(db,profile_id=a,embedding=encode_vector(va),model=model,quality=.9,source_kind="microphone",segment_id=None,session_id=None,raw_speaker=None,duration_seconds=5,source_node="jabra",matching_eligible=True)
                add_speaker_embedding(db,profile_id=b,embedding=encode_vector(vb),model=model,quality=.9,source_kind="microphone",segment_id=None,session_id=None,raw_speaker=None,duration_seconds=5,source_node="internal",matching_eligible=True)
            items=duplicate_profile_candidates(db,threshold=.70)
            self.assertEqual(len(items),1)
            self.assertEqual(len(items[0]["model_scores"]),2)
            self.assertFalse(items[0]["automatic_merge"])

    def test_neural_reindex_dry_run_never_requires_package_or_download(self):
        with tempfile.TemporaryDirectory() as td:
            db=Path(td)/"db.sqlite3"; initialize_database(db)
            result=reindex_speaker_samples(db,dry_run=True)
            self.assertTrue(result["dry_run"])
            self.assertEqual(result["eligible"],0)
            self.assertIn("status",result)

    def test_api_exposes_recognition_status_and_safe_reindex(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=AppConfig(); cfg.storage.database_path=Path(td)/"db.sqlite3"; initialize_database(cfg.storage.database_path)
            app=ApiApplication(cfg)
            status=app.dispatch("GET","/api/v1/speaker-recognition/status")
            self.assertEqual(status.status,200); self.assertIn("neural",status.body)
            dry=app.dispatch("POST","/api/v1/speaker-recognition/reindex",{"dry_run":True})
            self.assertEqual(dry.status,200); self.assertTrue(dry.body["dry_run"])


if __name__ == "__main__":
    unittest.main()
