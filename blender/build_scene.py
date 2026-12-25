"""Build, render and export one model. Run by Blender in background mode."""

import argparse
import json
import sys
from pathlib import Path

import bpy
from mathutils import Vector


def parse_args():
    args = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", required=True)
    parser.add_argument("--output", required=True)
    return parser.parse_args(args)


def srgb_to_linear(value):
    value /= 255.0
    return value / 12.92 if value < 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def make_material(name, settings):
    material = bpy.data.materials.new(name)
    material.diffuse_color = (0.5, 0.5, 0.5, 1)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    shader = nodes.get("Principled BSDF")
    color = settings["color"].lstrip("#")
    shader.inputs["Base Color"].default_value = tuple(
        srgb_to_linear(int(color[index : index + 2], 16))
        for index in (0, 2, 4)
    ) + (1,)
    shader.inputs["Metallic"].default_value = settings["metallic"]
    shader.inputs["Roughness"].default_value = settings["roughness"]
    if settings["noise_scale"] > 0:
        noise = nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = settings["noise_scale"]
        noise.inputs["Detail"].default_value = 3
        bump = nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = settings["bump_strength"]
        bump.inputs["Distance"].default_value = 0.025
        links.new(noise.outputs["Fac"], bump.inputs["Height"])
        links.new(bump.outputs["Normal"], shader.inputs["Normal"])
    return material


def add_object(spec):
    kind = spec["kind"]
    x, y, z = spec["position"]
    dx, dy, dz = spec["dimensions"]
    if kind == "cube":
        bpy.ops.mesh.primitive_cube_add(size=1, location=(x, y, z))
    elif kind == "sphere":
        bpy.ops.mesh.primitive_uv_sphere_add(segments=64, ring_count=32, location=(x, y, z))
    elif kind == "cylinder":
        bpy.ops.mesh.primitive_cylinder_add(vertices=64, location=(x, y, z))
    elif kind == "cone":
        bpy.ops.mesh.primitive_cone_add(vertices=64, location=(x, y, z))
    elif kind == "torus":
        bpy.ops.mesh.primitive_torus_add(major_segments=64, minor_segments=24, location=(x, y, z))
    elif kind == "monkey":
        bpy.ops.mesh.primitive_monkey_add(location=(x, y, z))
    else:
        bpy.ops.mesh.primitive_plane_add(size=2, location=(x, y, z))

    obj = bpy.context.object
    obj.name = spec["name"]
    if kind == "plane":
        obj.scale = (dx / 2, dy / 2, 1)
    else:
        obj.dimensions = (dx, dy, dz)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if kind in {"sphere", "torus"}:
        for polygon in obj.data.polygons:
            polygon.use_smooth = True
    bevel = spec.get("bevel", min(dx, dy, dz) * 0.025)
    if kind in {"cube", "cylinder"} and bevel > 0:
        modifier = obj.modifiers.new("Soft edge highlights", "BEVEL")
        modifier.width = min(bevel, min(dx, dy, dz) * 0.45)
        modifier.segments = 4
        modifier.profile = 0.5
        obj.modifiers.new("Weighted corner normals", "WEIGHTED_NORMAL")
    material = make_material(f"{spec['name']} material", spec["material"])
    obj.data.materials.append(material)
    return obj


def add_ground(center, size, floor_height):
    bpy.ops.mesh.primitive_plane_add(
        size=size, location=(center.x, center.y, floor_height)
    )
    ground = bpy.context.object
    ground.name = "Studio ground"
    material = make_material(
        "Matte studio floor",
        {
            "color": "#777777",
            "metallic": 0,
            "roughness": 0.8,
            "noise_scale": 0,
            "bump_strength": 0,
        },
    )
    ground.data.materials.append(material)
    return ground


def point_at(obj, target):
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()


def add_area_light(name, location, target, energy, size):
    light_data = bpy.data.lights.new(name, type="AREA")
    light_data.energy = energy
    light_data.shape = "DISK"
    light_data.size = size
    light = bpy.data.objects.new(name, light_data)
    bpy.context.collection.objects.link(light)
    light.location = location
    point_at(light, target)


def build(spec, output_dir):
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 48
    scene.cycles.use_denoising = True
    scene.render.resolution_x = spec["render_resolution"]
    scene.render.resolution_y = spec["render_resolution"]
    scene.render.resolution_percentage = 100
    scene.view_settings.view_transform = "AgX"
    scene.world.color = (0.12, 0.12, 0.12)

    objects = [add_object(item) for item in spec["objects"]]
    corners = [obj.matrix_world @ Vector(corner) for obj in objects for corner in obj.bound_box]
    minimum = Vector(tuple(min(point[i] for point in corners) for i in range(3)))
    maximum = Vector(tuple(max(point[i] for point in corners) for i in range(3)))
    center = (minimum + maximum) / 2
    span = max(maximum.x - minimum.x, maximum.y - minimum.y, maximum.z - minimum.z, 1)
    floor_size = max(span * 20, 20)
    add_ground(center, floor_size, minimum.z)
    camera_data = bpy.data.cameras.new("Studio camera")
    camera = bpy.data.objects.new("Studio camera", camera_data)
    scene.collection.objects.link(camera)
    camera.location = center + Vector((span * 2.4, -span * 3.2, span * 2.2))
    camera_data.lens = 52
    point_at(camera, center)
    scene.camera = camera
    add_area_light(
        "Key softbox",
        center + Vector((span * 1.2, -span * 1.5, span * 2.8)),
        center,
        1800 * span,
        span * 2,
    )
    add_area_light(
        "Fill softbox",
        center + Vector((-span * 2, -span, span * 1.2)),
        center,
        900 * span,
        span * 2.5,
    )
    add_area_light(
        "Rim softbox",
        center + Vector((span * 0.5, span * 2, span * 2)),
        center,
        2200 * span,
        span * 1.5,
    )

    name = spec["name"]
    output_dir.mkdir(parents=True, exist_ok=True)
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = str(output_dir / f"{name}.png")
    bpy.ops.wm.save_as_mainfile(filepath=str(output_dir / f"{name}.blend"))
    bpy.ops.render.render(write_still=True)
    bpy.ops.export_scene.gltf(
        filepath=str(output_dir / f"{name}.glb"),
        export_format="GLB",
        use_selection=False,
    )


if __name__ == "__main__":
    arguments = parse_args()
    with open(arguments.spec, encoding="utf-8") as source:
        model_spec = json.load(source)
    build(model_spec, Path(arguments.output))
