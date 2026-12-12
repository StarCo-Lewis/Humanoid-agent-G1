"""Station-selection bounds for the 619 tethered trial, in SLAM world metres."""
import math

from ..execution import navigation_free_space as space
from ..execution.navigation_points import validate_clearance
from ..execution.g1_619_call import MIN_CLEARANCE_M
from .v5_task_route import REVIEWED_619_GRAPH

# 306 x 319 field crop, aligned to the pinned 5 cm grid (top-down image).
# Fully contained cell edges: columns 54..178, south-up rows 196..326.
# Round world edges inward to centimetres; contains() also insets station centres.
BOUNDS = (-10.15, -3.96, -2.76, 3.74)
GRID_SHA = "bc56e8d1e48fd363101723d10c5e392d22b40f65c8729fe88b11a0c8bf37effd"


def contains(x, y, inset=0):
    left, right, bottom, top = BOUNDS
    return left + inset <= x <= right - inset and bottom + inset <= y <= top - inset


def checked_grid(scene):
    grid = space.scene_grid(scene)
    if scene["graph_hash"] != REVIEWED_619_GRAPH or grid.sha256 != GRID_SHA:
        raise ValueError("网线区只适用于已对齐的 619 场景与栅格。")
    return grid


def check_station(node, pose, grid):
    if not contains(*node["bbox_center"][:2]):
        raise ValueError(f"目标 ID {node['id']} 在网线区外。")
    if not contains(pose["x"], pose["y"], space.FOOTPRINT_RADIUS_M):
        raise ValueError("候选站位超出网线区（含机器人占地）。")
    validate_clearance(node, pose, MIN_CLEARANCE_M)
    space.validate_endpoint(grid, pose)


def calibrated_station(station, node, grid):
    """Keep the initial calibrated pose and only usable alternate viewpoints."""
    def check(row):
        check_station(node, dict(zip(("x", "y", "yaw"), row["expected_pose_xy_yaw"])), grid)
    check(station)
    alternates = []
    for alt in station.get("alternate_stations", ()):
        try:
            check(alt)
        except (TypeError, KeyError, ValueError):
            continue
        alternates.append(alt)
    return {**station, "alternate_stations": alternates}


def stand(node, grid, start=None):
    if not contains(*node["bbox_center"][:2]):
        raise ValueError(f"目标 ID {node['id']} 在网线区外。")
    points = space.ring_candidates(node, MIN_CLEARANCE_M)
    if start is not None:
        points = sorted(points, key=lambda p: math.hypot(p["x"]-start[0], p["y"]-start[1]))
    for point in points:
        if contains(point["x"], point["y"], space.FOOTPRINT_RADIUS_M) and space.point_check(grid, point)["free"]:
            validate_clearance(node, point, MIN_CLEARANCE_M)
            return point
    raise ValueError(f"ID {node['id']} 缺少网线区内可用的站位。")


def restricted_inventory(base, source, grid, inspection=None):
    nodes = {node["id"]: node for node in source["nodes"]}
    def inventory(scene, search):
        regions, anchors, mentions = base(scene, search) if base else search.inventory(scene)
        allowed = []
        for anchor in anchors:
            node = nodes[anchor.id]
            if not contains(*node["bbox_center"][:2]):
                continue
            try:
                if inspection is None:
                    stand(node, grid)
                else:
                    station = inspection.site.station(source["graph_hash"], anchor.id)
                    check_station(node, dict(zip(("x", "y", "yaw"), station["expected_pose_xy_yaw"])), grid)
            except (KeyError, TypeError, ValueError):
                continue
            allowed.append(anchor)
        return regions, tuple(allowed), mentions
    return inventory


def binding_scene(source, grid):
    """Scope name matches and clarification choices to eligible source IDs."""
    nodes = []
    for node in source["nodes"]:
        if node.get("active", True) is not True:
            continue
        try:
            stand(node, grid)
        except ValueError:
            continue
        nodes.append(node)
    return {**source, "nodes": nodes}
