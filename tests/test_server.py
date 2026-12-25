import json
import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import server


class ModelValidationTests(unittest.TestCase):
    def valid_arguments(self):
        return {
            "description": "A glazed ceramic vase with a narrow neck.",
            "model_name": "test vase",
            "objects": [
                {
                    "kind": "cylinder",
                    "position": [0, 0, 1],
                    "dimensions": [1, 1, 2],
                    "material": {"color": "#8A4425"},
                }
            ],
        }

    def test_valid_model_is_normalized(self):
        name, description, objects, resolution = server.validate_model(self.valid_arguments())
        self.assertEqual(name, "test-vase")
        self.assertEqual(description, "A glazed ceramic vase with a narrow neck.")
        self.assertEqual(objects[0]["material"]["color"], "#8A4425")
        self.assertEqual(resolution, 1024)

    def test_rejects_non_finite_dimensions(self):
        arguments = self.valid_arguments()
        arguments["objects"][0]["dimensions"][0] = float("inf")
        with self.assertRaisesRegex(ValueError, "dimensions"):
            server.validate_model(arguments)

    def test_rejects_non_string_shape_without_crashing_protocol(self):
        arguments = self.valid_arguments()
        arguments["objects"][0]["kind"] = []
        response = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "create_model", "arguments": arguments},
            }
        )
        self.assertTrue(response["result"]["isError"])

    def test_model_name_cannot_escape_output_directory(self):
        arguments = self.valid_arguments()
        arguments["model_name"] = "../../vase"
        name, _, _, _ = server.validate_model(arguments)
        self.assertEqual(name, "vase")

    def test_critique_sends_preview_and_description_to_openai(self):
        with tempfile.TemporaryDirectory() as directory:
            preview = Path(directory) / "preview.png"
            preview.write_bytes(b"png-bytes")
            mock_response = unittest.mock.MagicMock()
            mock_response.__enter__.return_value.read.return_value = json.dumps(
                {"output_text": "Make the vase neck narrower."}
            ).encode()
            with (
                patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}),
                patch.object(server.urllib.request, "urlopen", return_value=mock_response) as urlopen,
            ):
                critique = server.critique_render(
                    "A narrow-necked ceramic vase.", preview
                )
        self.assertEqual(critique, "Make the vase neck narrower.")
        request_body = json.loads(urlopen.call_args.args[0].data)
        image_content = request_body["input"][0]["content"]
        self.assertIn("A narrow-necked ceramic vase.", image_content[0]["text"])
        self.assertIn("cG5nLWJ5dGVz", image_content[1]["image_url"])

    def test_critique_is_explicitly_skipped_without_api_key(self):
        with tempfile.TemporaryDirectory() as directory:
            preview = Path(directory) / "unused.png"
            with patch.dict(os.environ, {}, clear=True):
                critique = server.critique_render("A vase.", preview)
        self.assertIn("Critique non effectuée", critique)

    def test_missing_blender_is_reported_to_the_tool_caller(self):
        with patch.object(server, "BLENDER", None):
            response = server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {
                        "name": "create_model",
                        "arguments": self.valid_arguments(),
                    },
                }
            )
        self.assertTrue(response["result"]["isError"])
        self.assertIn("Blender was not found", response["result"]["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
