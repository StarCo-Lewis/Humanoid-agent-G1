"""Offline Windows client-to-journal contract for the 619 observe provider."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from embodied_pipeline.ui import table_inspection as table
from embodied_pipeline.ui.unitree_observe import create_site


class ObserveSiteTests(unittest.TestCase):
    def test_legacy_jpeg_is_interpreted_but_does_not_confirm_arrival(self):
        jpeg = b"\xff\xd8fixture\xff\xd9"
        ref = {"id": "sample", "uri": "blob:" + hashlib.sha256(jpeg).hexdigest(),
               "media_type": "image/jpeg", "metadata": {"camera": "head"}}
        event = {"call_id": "call", "source": "state.unitree.observe", "event_type": "tool_finished",
                 "payload": {"status": "completed", "result": {"resource_refs": [ref]}}}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            stations = path / "stations.json"
            stations.write_text(json.dumps([{"scene_sha256": "m", "anchor_id": 179}]))
            with patch.dict(os.environ, {"V5_TABLE_STATIONS": str(stations), "PRIMITIVE_DESKTOP_TOKEN": "fixture"}):
                site = create_site()
            self.assertEqual(site.station("m", 179)["anchor_id"], 179)
            with self.assertRaises(ValueError):
                site.station("another map", 179)
            req = dict(session_id="s", hypothesis_id="h", command_id="c", request_id="r",
                       anchor_id=179, robot_id="g1", map_version="m", viewpoint_id="v",
                       capture_trigger="arrived", received_arrived_mono_s=0)
            vision = Mock()
            vision.inspect.return_value = '{"target_on_table":"present","view_matches":true,"clear_entire_table":true}'
            with patch("embodied_pipeline.ui.unitree_observe.HTTPConnection") as http:
                con = http.return_value
                response = con.getresponse.return_value
                response.status = 200
                def read(limit):
                    method, uri, body, headers = con.request.call_args.args
                    if method == "GET":
                        self.assertEqual(uri, "/api/resources/sample/content")
                        return jpeg
                    self.assertEqual((method, uri), ("POST", "/api/v5/observe"))
                    return json.dumps({"call_id": "call", "event": event,
                                       "capture_request_id": json.loads(body)["capture_request_id"]}).encode()
                response.read.side_effect = read
                out = table.Inspection(site, vision).attempt(path, req, req)
            self.assertEqual(con.request.call_count, 2)
            vision.inspect.assert_called_once()
            self.assertEqual(out["hume_status"], "uncertain")
            self.assertEqual(out["unverified_image_reading"]["target_on_table"], "present")
            self.assertNotIn("camera_arrival", out)
