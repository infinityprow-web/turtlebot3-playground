"""
Extract the wall layout of the official TurtleBot3 house from its Gazebo SDF model.

Usage (from the package root):

    python3 web/scripts/extract_house.py path/to/turtlebot3_house/model.sdf

Source: https://github.com/ROBOTIS-GIT/turtlebot3_simulations
(turtlebot3_gazebo/models/turtlebot3_house), licensed under Apache-2.0. Only the box collision
geometry is used. Those are the walls, and they are the only parts Gazebo collides with. The
furniture is visual only, so the robot passes through it in the real simulation.
"""

import json
import math
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

OUTPUT = Path(__file__).resolve().parents[1] / 'data' / 'turtlebot3_house.json'


def compose(parent, child):
    """2D pose composition for (x, y, yaw): child expressed in the parent frame."""
    px, py, pyaw = parent
    cx, cy, cyaw = child
    return (
        px + math.cos(pyaw) * cx - math.sin(pyaw) * cy,
        py + math.sin(pyaw) * cx + math.cos(pyaw) * cy,
        pyaw + cyaw,
    )


def read_pose(element):
    """(x, y, yaw) from an SDF <pose> child; z, roll and pitch are zero here and ignored."""
    text = element.findtext('pose') if element is not None else None
    values = [float(v) for v in text.split()] if text else [0.0] * 6
    while len(values) < 6:
        values.append(0.0)
    if abs(values[3]) > 1e-9 or abs(values[4]) > 1e-9:
        raise ValueError('tilted geometry is not supported')
    return values[0], values[1], values[5]


def box_segments(pose, size_x, size_y):
    cx, cy, yaw = pose
    hx, hy = size_x / 2, size_y / 2
    corners = []
    for sx, sy in ((-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy)):
        corners.append(
            (
                cx + math.cos(yaw) * sx - math.sin(yaw) * sy,
                cy + math.sin(yaw) * sx + math.cos(yaw) * sy,
            )
        )
    return [
        [
            round(corners[i][0], 4),
            round(corners[i][1], 4),
            round(corners[(i + 1) % 4][0], 4),
            round(corners[(i + 1) % 4][1], 4),
        ]
        for i in range(4)
    ]


def extract(sdf_path):
    model = ET.parse(sdf_path).getroot().find('model')
    if model is None:
        raise SystemExit('no <model> element in the SDF file')
    model_pose = read_pose(model)
    walls = []
    boxes = 0
    for link in model.findall('link'):
        link_pose = compose(model_pose, read_pose(link))
        for collision in link.findall('collision'):
            geometry = collision.find('geometry')
            box = geometry.find('box') if geometry is not None else None
            if box is None:
                continue
            size = [float(v) for v in box.findtext('size').split()]
            pose = compose(link_pose, read_pose(collision))
            walls.extend(box_segments(pose, size[0], size[1]))
            boxes += 1
    if boxes == 0:
        raise SystemExit('no box collisions found')
    return boxes, walls


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    boxes, walls = extract(Path(sys.argv[1]))
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(
            {
                'world': 'house',
                'source': 'https://github.com/ROBOTIS-GIT/turtlebot3_simulations '
                '(turtlebot3_gazebo/models/turtlebot3_house)',
                'license': 'Apache-2.0',
                'note': 'Box collision walls only. Furniture has no collision in the official '
                'model.',
                'boxes': boxes,
                'walls': walls,
            },
            indent=1,
        )
        + '\n'
    )
    print(f'wrote {OUTPUT}: {boxes} boxes, {len(walls)} wall segments')


if __name__ == '__main__':
    main()
