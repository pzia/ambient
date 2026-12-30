from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ambient_transcriber.api import ApiApplication
from ambient_transcriber.attachments import add_attachment_bytes
from ambient_transcriber.config import AppConfig
from ambient_transcriber.documents import generate_session_document
from ambient_transcriber.speaker_intelligence import suggest_identities
from ambient_transcriber.storage import (
    add_speaker_embedding,
    connection,
    create_session,
    create_speaker_profile,
    get_session_document,
    initialize_database,
    list_identity_suggestions,
)
from ambient_transcriber.util import now_iso
from ambient_transcriber.voiceprints import _profile_scores


def chat_payload(content: str, finish: str = "stop"):
    return {"choices": [{"message": {"content": content}, "finish_reason": finish}]}


class FakeChatClient:
    def __init__(self, content: str):
        self.content=content; self.calls=[]
    def chat_completion(self, **kwargs):
        self.calls.append(kwargs); return chat_payload(self.content)


class V111Tests(unittest.TestCase):
    def cfg(self, td: str) -> AppConfig:
        cfg=AppConfig(); cfg.storage.database_path=Path(td)/"ambient.sqlite3"; cfg.audio.temp_root=Path(td)/"runtime"
        cfg.refinement.model="text-model"; cfg.documents.model="text-model"; cfg.speaker.identity_model="text-model"
        initialize_database(cfg.storage.database_path); return cfg

    def fixture(self,cfg:AppConfig):
        sid=create_session(cfg.storage.database_path,origin="live_capture",started_at=now_iso(),title="Réunion budget")
        with connection(cfg.storage.database_path) as con:
            con.execute("INSERT INTO session_speaker_clusters(session_id,label,created_at) VALUES (?,?,?)",(sid,"S1",now_iso()))
            con.execute("INSERT INTO session_speaker_clusters(session_id,label,created_at) VALUES (?,?,?)",(sid,"S2",now_iso()))
            con.execute("INSERT INTO segments(session_id,started_at_ms,ended_at_ms,source_kind,source_node,raw_text,final_text,speaker_cluster,revision,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",(sid,0,3000,"microphone","mic-a","Bonjour Alexandre, tu peux présenter le budget ?","Bonjour Alexandre, tu peux présenter le budget ?","S1",1,now_iso()))
            con.execute("INSERT INTO segments(session_id,started_at_ms,ended_at_ms,source_kind,source_node,raw_text,final_text,speaker_cluster,revision,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",(sid,3200,6500,"microphone","mic-b","Oui, le budget est de dix millions.","Oui, le budget est de dix millions.","S2",1,now_iso()))
        return sid

    def test_schema_v10_and_attachment_is_local_context_only(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td); self.assertEqual(initialize_database(cfg.storage.database_path)["schema_version"],25); sid=self.fixture(cfg)
            item=add_attachment_bytes(cfg,sid,filename="agenda.md",data=b"Participants: Marie, Alexandre\nProjet: Orion",kind="agenda")
            self.assertEqual(item["extraction_status"],"ready")
            with connection(cfg.storage.database_path) as con:
                before=con.execute("SELECT count(*) FROM segments").fetchone()[0]
            self.assertTrue(Path(item["storage_path"]).is_file())
            with connection(cfg.storage.database_path) as con:
                self.assertEqual(con.execute("SELECT count(*) FROM segments").fetchone()[0],before)

    def test_markdown_generation_uses_attachments_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td); sid=self.fixture(cfg)
            add_attachment_bytes(cfg,sid,filename="agenda.md",data="Projet Orion".encode(),kind="agenda")
            fake=FakeChatClient("# Compte rendu\n\nLe budget est évoqué.")
            with mock.patch("ambient_transcriber.documents.provider_client", return_value=fake):
                first=generate_session_document(cfg,sid,mode="summary")
                second=generate_session_document(cfg,sid,mode="summary")
            self.assertEqual(first["markdown"],"# Compte rendu\n\nLe budget est évoqué.")
            self.assertTrue(second["reused"]); self.assertEqual(len(fake.calls),1)
            with mock.patch("ambient_transcriber.documents.provider_client", return_value=fake):
                forced=generate_session_document(cfg,sid,mode="summary",force=True)
            self.assertFalse(forced["reused"]); self.assertNotEqual(first["id"],forced["id"]); self.assertEqual(len(fake.calls),2)
            stored=get_session_document(cfg.storage.database_path,int(first["id"])); self.assertIn("Projet Orion", fake.calls[0]["messages"][1]["content"]); self.assertEqual(stored["mode"],"summary")

    def test_llm_identity_suggestion_never_assigns_profile(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td); sid=self.fixture(cfg); pid=create_speaker_profile(cfg.storage.database_path,display_name="Alexandre",status="confirmed")
            fake=FakeChatClient(json.dumps({"suggestions":[{"speaker_cluster":"S2","candidate_profile_id":pid,"confidence":0.9,"reasons":["S1 l'appelle Alexandre"],"evidence":["Bonjour Alexandre"]}]}))
            with mock.patch("ambient_transcriber.speaker_intelligence.provider_client",return_value=fake):
                out=suggest_identities(cfg,sid)
            self.assertEqual(out["items"][0]["candidate_profile_id"],pid)
            with connection(cfg.storage.database_path) as con:
                assigned=con.execute("SELECT count(*) FROM segments WHERE session_id=? AND speaker_profile_id IS NOT NULL",(sid,)).fetchone()[0]
            self.assertEqual(assigned,0)
            self.assertTrue(list_identity_suggestions(cfg.storage.database_path,sid))

    def test_cross_device_score_caps_single_device_and_auto_refs_can_be_ineligible(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td); pid=create_speaker_profile(cfg.storage.database_path,display_name="A",status="confirmed")
            # Same vector on two device nodes. One noisy pile on mic-a must not dominate by count.
            good=b"[1.0,0.0]"; other=b"[0.9,0.1]"
            for _ in range(5): add_speaker_embedding(cfg.storage.database_path,profile_id=pid,embedding=good,model="portable-spectral-pitch-v1",quality=1,source_kind="microphone",segment_id=None,session_id=None,raw_speaker=None,duration_seconds=2,source_node="mic-a")
            add_speaker_embedding(cfg.storage.database_path,profile_id=pid,embedding=other,model="portable-spectral-pitch-v1",quality=1,source_kind="microphone",segment_id=None,session_id=None,raw_speaker=None,duration_seconds=2,source_node="mic-b",matching_eligible=False)
            scores=_profile_scores(cfg.storage.database_path,[1.0,0.0],max_refs_per_device=2)
            self.assertEqual(scores[0][2]["reference_count"],2)  # mic-b is ineligible, mic-a capped to one

    def test_api_contract_routes_work(self):
        with tempfile.TemporaryDirectory() as td:
            cfg=self.cfg(td); sid=self.fixture(cfg); app=ApiApplication(cfg)
            content=base64.b64encode(b"Participants: Alexandre").decode()
            r=app.dispatch("POST",f"/api/v1/sessions/{sid}/attachments",{"filename":"participants.txt","content_base64":content,"kind":"participants"})
            self.assertEqual(r.status,201)
            self.assertEqual(app.dispatch("GET",f"/api/v1/sessions/{sid}/attachments").status,200)
            self.assertEqual(app.dispatch("GET",f"/api/v1/sessions/{sid}/documents").status,200)
            self.assertEqual(app.dispatch("GET",f"/api/v1/sessions/{sid}/speaker-identity-suggestions").status,200)

if __name__ == "__main__": unittest.main()
