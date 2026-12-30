from __future__ import annotations

import unittest
from unittest.mock import patch

from ambient_transcriber.config import AppConfig
from ambient_transcriber.streams import discover_capture_targets, list_native_pipewire_activity, physical_device_key


class StreamDiscoveryTests(unittest.TestCase):
    def test_device_key_pairs_input_output_by_bus_path(self) -> None:
        props = {"device.bus_path": "pci-0000:00-usb-0:2", "device.serial": "ABC123"}
        a = physical_device_key("alsa_input.usb-any.mono", props)
        b = physical_device_key("alsa_output.usb-any.stereo", props)
        self.assertEqual(a, b)

    @patch("ambient_transcriber.streams.list_client_streams")
    @patch("ambient_transcriber.streams.list_audio")
    def test_defaults_plus_non_default_active_streams(self, list_audio, list_clients) -> None:
        cfg = AppConfig()
        cfg.daemon.capture_all_physical_microphones = True
        cfg.daemon.capture_native_pipewire_streams = False
        list_audio.return_value = {
            "default_source": "mic-a",
            "default_sink": "sink-a",
            "sources": [
                {"index": "1", "name": "mic-a", "description": "Mic A", "kind": "microphone", "default": True, "properties": {"device.serial": "A"}},
                {"index": "2", "name": "mic-b", "description": "Mic B", "kind": "microphone", "default": False, "properties": {"device.serial": "B"}},
                {"index": "3", "name": "sink-a.monitor", "description": "Monitor A", "kind": "system-monitor", "default": False, "properties": {"device.serial": "OUTA"}},
                {"index": "4", "name": "sink-b.monitor", "description": "Monitor B", "kind": "system-monitor", "default": False, "properties": {"device.serial": "OUTB"}},
            ],
            "sinks": [
                {"index": "10", "name": "sink-a", "description": "Sink A", "monitor_source": "sink-a.monitor", "default": True, "properties": {"device.serial": "OUTA"}},
                {"index": "11", "name": "sink-b", "description": "Sink B", "monitor_source": "sink-b.monitor", "default": False, "properties": {"device.serial": "OUTB"}},
            ],
        }
        list_clients.return_value = {
            "source_outputs": [{"index": 101, "source": 2, "properties": {"application.name": "Meeting"}}],
            "sink_inputs": [{"index": 201, "sink": 11, "properties": {"application.name": "Meeting"}}],
        }
        targets = discover_capture_targets(cfg)
        keys = {t.key for t in targets}
        self.assertEqual(keys, {"input:mic-a", "input:mic-b", "output:sink-a", "output:sink-b"})
        active_input = next(t for t in targets if t.key == "input:mic-b")
        active_output = next(t for t in targets if t.key == "output:sink-b")
        self.assertIn("client-input", active_input.reasons)
        self.assertIn("client-output", active_output.reasons)
        self.assertEqual(active_input.applications, ("Meeting",))

    @patch("ambient_transcriber.streams.list_client_streams")
    @patch("ambient_transcriber.streams.list_audio")
    def test_ambient_capture_process_is_ignored(self, list_audio, list_clients) -> None:
        cfg = AppConfig()
        cfg.daemon.capture_native_pipewire_streams = False
        cfg.daemon.capture_default_fallback = False
        list_audio.return_value = {
            "default_source": "mic-a", "default_sink": None,
            "sources": [{"index": "1", "name": "mic-a", "description": "Mic A", "kind": "microphone", "default": True, "properties": {}}],
            "sinks": [],
        }
        list_clients.return_value = {
            "source_outputs": [{"index": 101, "source": 1, "properties": {"application.process.id": "4242", "application.name": "ffmpeg"}}],
            "sink_inputs": [],
        }
        self.assertEqual(discover_capture_targets(cfg, ignore_pids={4242}), [])

    @patch("ambient_transcriber.streams.run")
    def test_native_pipewire_links_stream_to_device(self, run):
        import json
        from types import SimpleNamespace
        graph = [
            {"id": 10, "type": "PipeWire:Interface:Node", "info": {"props": {"media.class": "Audio/Source", "node.name": "mic-native"}}},
            {"id": 20, "type": "PipeWire:Interface:Node", "info": {"props": {"media.class": "Stream/Input/Audio", "application.name": "NativeMeeting"}}},
            {"id": 30, "type": "PipeWire:Interface:Node", "info": {"props": {"media.class": "Stream/Output/Audio", "application.name": "NativeMeeting"}}},
            {"id": 40, "type": "PipeWire:Interface:Node", "info": {"props": {"media.class": "Audio/Sink", "node.name": "sink-native"}}},
            {"id": 100, "type": "PipeWire:Interface:Link", "info": {"output-node-id": 10, "input-node-id": 20, "props": {}}},
            {"id": 101, "type": "PipeWire:Interface:Link", "info": {"output-node-id": 30, "input-node-id": 40, "props": {}}},
        ]
        run.return_value = SimpleNamespace(stdout=json.dumps(graph))
        result = list_native_pipewire_activity()
        self.assertEqual(result["capture"][0]["endpoint_name"], "mic-native")
        self.assertEqual(result["playback"][0]["endpoint_name"], "sink-native")


if __name__ == "__main__":
    unittest.main()


class StreamP0Tests(unittest.TestCase):
    @patch("ambient_transcriber.streams.list_client_streams")
    @patch("ambient_transcriber.streams.list_audio")
    def test_all_physical_microphones_are_captured_even_non_default(self, list_audio, list_clients) -> None:
        cfg = AppConfig()
        cfg.daemon.capture_all_physical_microphones = True
        cfg.daemon.capture_native_pipewire_streams = False
        list_audio.return_value = {
            "default_source": "alsa_input.internal", "default_sink": None,
            "sources": [
                {"index": "1", "name": "alsa_input.internal", "description": "Internal", "kind": "microphone", "default": True, "monitor_of_sink": None, "properties": {"device.api": "alsa", "media.class": "Audio/Source", "device.bus_path": "pci-a"}},
                {"index": "2", "name": "alsa_input.usb-room", "description": "USB room mic", "kind": "microphone", "default": False, "monitor_of_sink": None, "properties": {"device.api": "alsa", "media.class": "Audio/Source", "device.bus_path": "usb-b"}},
                {"index": "3", "name": "virtual_source", "description": "Virtual", "kind": "microphone", "default": False, "monitor_of_sink": None, "properties": {"media.class": "Audio/Source"}},
            ],
            "sinks": [],
        }
        list_clients.return_value = {"source_outputs": [], "sink_inputs": []}
        targets = discover_capture_targets(cfg)
        self.assertEqual({t.key for t in targets}, {"input:alsa_input.internal", "input:alsa_input.usb-room"})
        usb = next(t for t in targets if t.endpoint_name == "alsa_input.usb-room")
        self.assertIn("physical-input", usb.reasons)

    @patch("ambient_transcriber.streams.list_native_pipewire_activity")
    @patch("ambient_transcriber.streams.list_client_streams")
    @patch("ambient_transcriber.streams.list_audio")
    def test_pulse_and_native_views_of_same_stream_are_deduplicated(self, list_audio, list_clients, list_native) -> None:
        cfg = AppConfig()
        cfg.daemon.capture_default_fallback = False
        cfg.daemon.capture_all_physical_microphones = False
        list_audio.return_value = {
            "default_source": None, "default_sink": None,
            "sources": [{"index": "1", "name": "mic", "description": "Mic", "kind": "microphone", "default": False, "monitor_of_sink": None, "properties": {}}],
            "sinks": [],
        }
        common = {"application.name": "Firefox", "application.process.id": "42", "object.serial": "46530", "media.class": "Stream/Input/Audio"}
        list_clients.return_value = {"source_outputs": [{"index": 46530, "source": 1, "properties": dict(common)}], "sink_inputs": []}
        list_native.return_value = {"capture": [{"index": "pw:46", "endpoint_name": "mic", "properties": dict(common), "application": "Firefox"}], "playback": []}
        targets = discover_capture_targets(cfg)
        self.assertEqual(len(targets), 1)
        self.assertEqual(targets[0].client_stream_ids, ("serial:46530",))
        self.assertIn("client-input", targets[0].reasons)
        self.assertIn("native-client-input", targets[0].reasons)


class PipeWireDumpParsingV13Tests(unittest.TestCase):
    def test_concatenated_pw_dump_documents_are_flattened(self) -> None:
        from ambient_transcriber.streams import _parse_pw_dump_payload
        payload = '[{"id":1,"type":"PipeWire:Interface:Node"}]\n[{"id":2,"type":"PipeWire:Interface:Link"}]\n'
        rows = _parse_pw_dump_payload(payload)
        self.assertEqual([row["id"] for row in rows], [1, 2])

    def test_pw_dump_parser_skips_non_json_noise(self) -> None:
        from ambient_transcriber.streams import _parse_pw_dump_payload
        payload = 'warning: transient line\n[{"id":3}]\n'
        rows = _parse_pw_dump_payload(payload)
        self.assertEqual(rows, [{"id": 3}])
