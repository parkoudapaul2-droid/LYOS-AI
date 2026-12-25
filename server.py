#!/usr/bin/env python3
"""Minimal stdio MCP server that asks Blender to create and render models."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
import base64
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent
BUILDER = ROOT / "blender" / "build_scene.py"
OUTPUT_DIR = Path(os.environ.get("LYOS_OUTPUT_DIR", ROOT / "generated")).expanduser()
BLENDER = os.environ.get("BLENDER_PATH") or shutil.which("blender")
OPENAI_ENDPOINT = "https://api.openai.com/v1/responses"
OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4.1-mini")
SUPPORTED_KINDS = {"cube", "sphere", "cylinder", "cone", "torus", "monkey", "plane"}

TOOLS = [
    {
        "name": "create_model",
        "description": (
            "Create a complete Blender model from named primitive parts, render a studio "
            "preview with Cycles, and export editable .blend and portable .glb files. "
            "Then ask OpenAI to critique the rendered preview against the requested "
            "description. Use its concrete feedback to refine the model in a follow-up call. "
            "Compose parts with positions, dimensions and PBR materials; use multiple "
            "overlapping parts for detailed objects."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "description": {
                    "type": "string",
                    "description": "What the finished model should look like; used by the visual reviewer.",
                },
                "model_name": {
                    "type": "string",
                    "description": "Short name used for the generated files.",
                },
                "objects": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 100,
                    "description": "Parts that make up the model.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "kind": {
                                "type": "string",
                                "enum": sorted(SUPPORTED_KINDS),
                            },
                            "position": {
                                "type": "array",
                                "items": {"type": "number"},
                                "minItems": 3,
                                "maxItems": 3,
                                "description": "World-space x, y, z in meters.",
                            },
                            "dimensions": {
                                "type": "array",
                                "items": {"type": "number"},
                                "minItems": 3,
                                "maxItems": 3,
                                "description": "Overall x, y, z size in meters.",
                            },
                            "bevel": {
                                "type": "number",
                                "description": "Optional edge bevel width in meters.",
                            },
                            "material": {
                                "type": "object",
                                "properties": {
                                    "color": {
                                        "type": "string",
                                        "description": "Hex color, e.g. #8A4425.",
                                    },
                                    "metallic": {"type": "number"},
                                    "roughness": {"type": "number"},
                                    "noise_scale": {
                                        "type": "number",
                                        "description": "Procedural texture scale; 0 disables it.",
                                    },
                                    "bump_strength": {"type": "number"},
                                },
                                "additionalProperties": False,
                            },
                        },
                        "required": ["kind", "position", "dimensions"],
                        "additionalProperties": False,
                    },
                },
                "render_resolution": {
                    "type": "integer",
                    "minimum": 256,
                    "maximum": 2048,
                    "description": "Square preview resolution; defaults to 1024.",
                },
            },
            "required": ["description", "model_name", "objects"],
            "additionalProperties": False,
        },
    }
]


def _finite_number(value: Any, label: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a number.")
    number = float(value)
    if not math.isfinite(number) or not minimum <= number <= maximum:
        raise ValueError(f"{label} must be between {minimum} and {maximum}.")
    return number


def validate_model(arguments: Any) -> tuple[str, str, list[dict[str, Any]], int]:
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be an object.")
    description = arguments.get("description")
    if not isinstance(description, str) or not description.strip():
        raise ValueError("description must be a non-empty string.")
    if len(description) > 4000:
        raise ValueError("description must be 4000 characters or fewer.")
    model_name = arguments.get("model_name")
    if not isinstance(model_name, str) or not model_name.strip():
        raise ValueError("model_name must be a non-empty string.")
    safe_name = re.sub(r"[^A-Za-z0-9_-]+", "-", model_name.strip()).strip("-_")
    if not safe_name:
        raise ValueError("model_name must include at least one letter or number.")

    objects = arguments.get("objects")
    if not isinstance(objects, list) or not 1 <= len(objects) <= 100:
        raise ValueError("objects must contain between 1 and 100 parts.")

    checked_objects: list[dict[str, Any]] = []
    for index, item in enumerate(objects):
        label = f"objects[{index}]"
        if not isinstance(item, dict):
            raise ValueError(f"{label} must be an object.")
        kind = item.get("kind")
        if not isinstance(kind, str) or kind not in SUPPORTED_KINDS:
            raise ValueError(f"{label}.kind must be one of {', '.join(sorted(SUPPORTED_KINDS))}.")
        position = item.get("position")
        dimensions = item.get("dimensions")
        if not isinstance(position, list) or len(position) != 3:
            raise ValueError(f"{label}.position must contain exactly 3 numbers.")
        if not isinstance(dimensions, list) or len(dimensions) != 3:
            raise ValueError(f"{label}.dimensions must contain exactly 3 numbers.")

        checked: dict[str, Any] = {
            "name": str(item.get("name") or f"{kind}_{index + 1}")[:80],
            "kind": kind,
            "position": [
                _finite_number(value, f"{label}.position", -100, 100)
                for value in position
            ],
            "dimensions": [
                _finite_number(value, f"{label}.dimensions", 0.001, 100)
                for value in dimensions
            ],
        }
        if "bevel" in item:
            checked["bevel"] = _finite_number(item["bevel"], f"{label}.bevel", 0, 10)
        material = item.get("material", {})
        if not isinstance(material, dict):
            raise ValueError(f"{label}.material must be an object.")
        checked_material: dict[str, Any] = {}
        color = material.get("color", "#B8B8B8")
        if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ValueError(f"{label}.material.color must be a hex color such as #8A4425.")
        checked_material["color"] = color
        checked_material["metallic"] = _finite_number(
            material.get("metallic", 0), f"{label}.material.metallic", 0, 1
        )
        checked_material["roughness"] = _finite_number(
            material.get("roughness", 0.45), f"{label}.material.roughness", 0, 1
        )
        checked_material["noise_scale"] = _finite_number(
            material.get("noise_scale", 0), f"{label}.material.noise_scale", 0, 1000
        )
        checked_material["bump_strength"] = _finite_number(
            material.get("bump_strength", 0.15),
            f"{label}.material.bump_strength",
            0,
            1,
        )
        checked["material"] = checked_material
        checked_objects.append(checked)

    resolution = arguments.get("render_resolution", 1024)
    if isinstance(resolution, bool) or not isinstance(resolution, int) or not 256 <= resolution <= 2048:
        raise ValueError("render_resolution must be an integer between 256 and 2048.")
    return safe_name, description.strip(), checked_objects, resolution


def critique_render(description: str, preview_path: Path) -> str:
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        return (
            "Critique non effectuée : configure OPENAI_API_KEY pour activer "
            "l’évaluation visuelle OpenAI."
        )
    try:
        image = base64.b64encode(preview_path.read_bytes()).decode("ascii")
    except OSError as error:
        raise RuntimeError(f"Cannot read rendered preview at {preview_path}: {error}") from error

    request_body = {
        "model": OPENAI_MODEL,
        "input": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "input_text",
                        "text": (
                            "Critique this Blender render as a 3D art reviewer. Compare it to "
                            f"the intended description: {description}\n\n"
                            "Give a concise assessment of visual match, proportions, shape "
                            "readability, materials, texture, and lighting. List concrete "
                            "improvements Claude can make in Blender. Do not claim to inspect "
                            "hidden geometry or topology; judge only what is visible."
                        ),
                    },
                    {
                        "type": "input_image",
                        "image_url": f"data:image/png;base64,{image}",
                    },
                ],
            }
        ],
        "max_output_tokens": 500,
    }
    request = urllib.request.Request(
        OPENAI_ENDPOINT,
        data=json.dumps(request_body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise RuntimeError(
            f"OpenAI visual critique failed with HTTP {error.code}; check API access and OPENAI_MODEL."
        ) from error
    except (urllib.error.URLError, TimeoutError) as error:
        raise RuntimeError(f"Could not reach OpenAI for visual critique: {error}") from error
    except json.JSONDecodeError as error:
        raise RuntimeError("OpenAI returned an invalid JSON response for the visual critique.") from error

    if not isinstance(payload, dict):
        raise RuntimeError("OpenAI returned an unexpected response for the visual critique.")
    output_text = payload.get("output_text")
    if isinstance(output_text, str) and output_text.strip():
        return output_text.strip()
    output_items = payload.get("output", [])
    if isinstance(output_items, list):
        for output_item in output_items:
            if not isinstance(output_item, dict):
                continue
            content_items = output_item.get("content", [])
            if not isinstance(content_items, list):
                continue
            for content_item in content_items:
                if not isinstance(content_item, dict):
                    continue
                text = content_item.get("text")
                if (
                    content_item.get("type") == "output_text"
                    and isinstance(text, str)
                    and text.strip()
                ):
                    return text.strip()
    raise RuntimeError("OpenAI returned no text for the visual critique.")


def create_model(arguments: Any) -> str:
    if not BLENDER:
        raise RuntimeError(
            "Blender was not found. Install Blender or set BLENDER_PATH to its executable."
        )
    name, description, objects, resolution = validate_model(arguments)
    try:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        spec_path = OUTPUT_DIR / f".{name}.json"
        spec_path.write_text(
            json.dumps(
                {
                    "name": name,
                    "objects": objects,
                    "render_resolution": resolution,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    except OSError as error:
        raise RuntimeError(f"Cannot write model files to {OUTPUT_DIR}: {error}") from error
    try:
        result = subprocess.run(
            [
                BLENDER,
                "--background",
                "--python",
                str(BUILDER),
                "--",
                "--spec",
                str(spec_path),
                "--output",
                str(OUTPUT_DIR),
            ],
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("Blender did not finish rendering within 300 seconds.") from error
    except OSError as error:
        raise RuntimeError(f"Cannot run Blender at {BLENDER}: {error}") from error
    finally:
        spec_path.unlink(missing_ok=True)
    if result.returncode:
        details = (result.stderr or result.stdout)[-4000:]
        raise RuntimeError(f"Blender failed (exit {result.returncode}):\n{details}")
    preview_path = OUTPUT_DIR / f"{name}.png"
    critique = critique_render(description, preview_path)
    return "\n".join(
        [
            f"Model created: {name}",
            f"Blender scene: {OUTPUT_DIR / f'{name}.blend'}",
            f"GLB export: {OUTPUT_DIR / f'{name}.glb'}",
            f"Rendered preview: {preview_path}",
            f"Visual critique:\n{critique}",
        ]
    )


def handle_message(message: dict[str, Any]) -> dict[str, Any] | None:
    method = message.get("method")
    request_id = message.get("id")
    if method is None:
        return None
    if method == "initialize":
        params = message.get("params") or {}
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "protocolVersion": params.get("protocolVersion", "2024-11-05"),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "lyos-3d", "version": "1.0.0"},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": request_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = message.get("params") or {}
        try:
            if params.get("name") != "create_model":
                raise ValueError(f"Unknown tool: {params.get('name')}")
            text = create_model(params.get("arguments"))
            result = {"content": [{"type": "text", "text": text}]}
        except (ValueError, RuntimeError) as error:
            result = {
                "content": [{"type": "text", "text": str(error)}],
                "isError": True,
            }
        return {"jsonrpc": "2.0", "id": request_id, "result": result}
    if request_id is not None:
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    return None


def main() -> None:
    for line in sys.stdin:
        try:
            message = json.loads(line)
            response = handle_message(message)
            if response is not None:
                sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
                sys.stdout.flush()
        except (json.JSONDecodeError, TypeError) as error:
            sys.stderr.write(f"Invalid MCP message: {error}\n")
            sys.stderr.flush()


if __name__ == "__main__":
    main()
