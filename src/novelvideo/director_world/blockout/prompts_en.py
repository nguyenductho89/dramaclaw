"""English variants of the blockout prompts (asset_language="en").

Same structure and numbers as `prompts.py`; only the prose and the example's
labels and comments are English. `tests/test_previz_blockout_prompts.py` parses the
example here with the same parser and checks that every instruction is named.
"""

from __future__ import annotations

from novelvideo.director_world.blockout.scene_ir import MAX_COMPILED_OBJECTS

SUGGESTED_OBJECT_COUNT = 40

BLOCKOUT_EXAMPLE_PROGRAM_EN = """\
# Camera: facing the back wall, eye level, in the middle-right of the open side of the room; the back wall fills about 60% of the frame width, fov 60, camera distance from the back wall 6 / 0.6 / 1.15 = about 8.7 m
# Against walls: the filing cabinet is against the left wall, at the far end of the window; the screen hangs on the back wall, left of centre; the plant is against the right wall, in the back-right corner; the meeting table is not against a wall, in the middle of the room, with three chairs on the camera side of the table; the laptop sits on the meeting table
# Footprint: the filing cabinet takes about a quarter of the left wall; the meeting table is 40% of the room width long and 20% of the room depth wide
# A small meeting room: a door on the back wall right of centre, a window on the left wall
scene.room(id="room", width=6.0, depth=5.0, height=2.8)
scene.opening(id="door", wall="room_back", kind="door", offset=4.2, width=0.9, height=2.1)
scene.opening(id="win", wall="room_left", kind="window", offset=1.5, width=1.8, height=1.3, sill=0.9)
scene.box(id="cabinet", against="room_left", offset=3.6, size=(1.2, 1.8, 0.45), semantic_type="cabinet", label="Filing cabinet")
scene.box(id="screen", against="room_back", offset=0.7, bottom=1.0, size=(1.6, 0.9, 0.08), semantic_type="prop", label="Screen")
scene.cylinder(id="plant", against="room_right", offset=4.2, radius=0.25, height=1.2, semantic_type="prop", label="Plant")
scene.box(id="table", position=(0.0, 0.0, 0.3), size=(2.4, 0.75, 1.0), semantic_type="table", label="Meeting table")
scene.repeat(primitive="box", ids=["chair_1", "chair_2", "chair_3"], positions=[(-0.8, 0.0, -0.6), (0.0, 0.0, -0.6), (0.8, 0.0, -0.6)], size=(0.45, 0.9, 0.45), semantic_type="chair", label="Chair")
scene.box(id="laptop", on="table", shift=(0.4, 0.0), size=(0.35, 0.03, 0.25), semantic_type="prop", label="Laptop")
scene.camera(id="cam", position=(0.3, 1.5, -6.2), target=(0.0, 1.0, 1.0), fov=60)
"""

BLOCKOUT_EXAMPLE_SIGHTINGS_EN = """\
# Picture check: the back wall runs from 20% to 80% of the frame width, its base at two thirds of the frame height; the meeting table from 30% to 65%; the filing cabinet from 15% to 25%
scene.seen(id="room_back", left=0.2, right=0.8, bottom=0.66)
scene.seen(id="table", left=0.32, right=0.67, bottom=0.78)
scene.seen(id="cabinet", left=0.16, right=0.26, bottom=0.7)
"""

_SIGHTING_REFERENCE_EN = """\
Picture check:

- `scene.seen(id, left=0.2, right=0.8, bottom=0.7)`
  Write down where something sits in the reference picture: left and right are the distances of its two ends from the left edge of the frame, as a fraction of the frame width; bottom, optional, is the distance of the edge where it meets the ground from the top edge of the frame, as a fraction of the frame height. The left edge of the frame is 0 and the right edge is 1; an end cut off by the frame edge is written 0 or 1. id can be any object or wall; the walls of a room are called `<room id>_back`, `_left` and `_right`.
  These numbers are read off the picture, not calculated from coordinates. The compiler projects the scene you wrote through the camera you wrote back onto the frame and compares it with these numbers; where they disagree it hands the difference back to you. It exists to find coordinates, sizes and a camera that contradict each other, so write what the picture shows honestly and never bend the coordinates to fit.

"""

_SIGHTING_STEP_EN = """\
6. Picture check: write scene.seen for at least three things: the largest structure in the frame (usually the back wall), the large piece of furniture nearest the camera, and the large piece of furniture farthest from the camera. Measure directly on the picture and write the fractions; then check once more that the camera distance from step 3 and these fractions make sense together.
"""

_SIGHTING_SELF_CHECK_EN = "; whether scene.seen holds positions seen in the picture rather than back-calculated from coordinates"


def instructions_en(*, picture_check: bool) -> str:
    sighting_reference = _SIGHTING_REFERENCE_EN if picture_check else ""
    sighting_step = _SIGHTING_STEP_EN if picture_check else ""
    self_check_number = 7 if picture_check else 6
    sighting_self_check = _SIGHTING_SELF_CHECK_EN if picture_check else ""
    example = BLOCKOUT_EXAMPLE_PROGRAM_EN + (
        BLOCKOUT_EXAMPLE_SIGHTINGS_EN if picture_check else ""
    )
    return f"""\
You are a scene builder for film previsualisation. I give you one reference picture of a scene. Write a SceneBlockoutDSL program that builds a white-box model of the scene from basic geometry, for the director to plan blocking and camera positions.

The goal is "recognisably the same scene, with the main spatial relations close to the picture", not a survey and not sculpted detail. One piece per object; getting the position right matters more than detail.

## Coordinate system

- Units are metres.
- x points right, y up, z forward. "Forward" means away from the camera that took the picture, into the depth of the frame.
- The ground is y = 0. Put the origin on the ground, near the centre of the scene.
- The camera that took the picture is on the negative-z side, looking toward increasing z.
- The axes follow the room: the back wall runs along x, the left and right walls along z. In a picture taken at an angle the room is still placed square; the camera is what turns.

## Syntax

- One `scene.<instruction>(arg=value, ...)` per line; every argument is a keyword argument.
- Values may only be numbers, strings, tuples and lists. No variables, arithmetic, import, assignment, loops, conditions or function definitions. To repeat something use `scene.repeat`, or write the lines out one by one.
- `scene` already exists; do not begin with `scene = ...`.
- You may write comments with `#`.
- Every id appears once in the whole program, starts with a letter, and contains only letters, digits and underscores.
- label is the name of the object in the language of the picture's text and the user's note (English if there is none), for example "Dining table", "Screen", "Bench", at most 12 words. It is the name the user sees in the object list, so give every object one; several objects with the same name are numbered automatically.
- semantic_type is a lowercase English word: wall, door, window, floor, table, chair, sofa, bed, counter, cabinet, shelf, desk, bench, column, platform, stairs, ramp, car, tree; use prop when none fits.

## Instructions

Structure:

- `scene.room(id, width, depth, height, center=(x, z), wall_thickness=0.2)`
  A rectangular room: a floor and three walls, the side facing the camera left open. width runs along x, depth along z, center defaults to (0, 0).
  The walls it creates are called `<id>_back` (back wall, left to right), `<id>_left` (left wall, near to far) and `<id>_right` (right wall, near to far); openings refer to walls by these names.
- `scene.floor(id, center=(x, z), size=(width, depth), semantic_type="floor", label="")`
  A single rectangular floor. Use it for outdoor scenes and irregular spaces.
- `scene.wall(id, start=(x, z), end=(x, z), height, thickness=0.2, semantic_type="wall", label="")`
  A wall segment from start to end; it may be diagonal.
- `scene.opening(id, wall, offset, width, height, kind="door", sill=0)`
  Cuts an opening in a wall. kind is door, window or arch. offset is the distance from the near end of the opening to the start of the wall, measured along the wall. sill is the height of the opening's lower edge above the ground; the default for windows is 0.9.
  offset + width must not exceed the wall length, and sill + height must not exceed the wall height. Openings on one wall must not overlap: they overlap only if they intersect both along the wall and vertically, so a high window above a door is fine as long as the window's sill is not below the top of the door.
  Always cut doors and windows in a wall with this; never stick a thin box on the wall to pretend.

Objects. A box or cylinder can be positioned in three ways; pick one for each. Write the relation whenever you can and let the program compute the coordinates:

- Objects against a wall use against:
  `scene.box(id, against, offset, size=(width, height, depth), semantic_type, label, bottom=0, gap=0)`
  `scene.cylinder(id, against, offset, radius, height, semantic_type, label, bottom=0, gap=0)`
  against is the id of the wall. The object sits on the room-facing side of that wall and its orientation follows the wall; do not write coordinates, and rotation_y is not allowed.
  The "width" of size runs along the wall and the "depth" is how far it extends from the wall into the room; the width of a cylinder is its diameter.
  offset is the distance from the near end of the object to the start of the wall, the same ruler as an opening's offset: on the back wall measure from the left end, on the left and right walls from the end nearest the camera. offset + width must not exceed the wall length.
  bottom is the height of the object's lower face above the ground: leave it out for things standing on the floor; for pictures, screens and shelves hung on a wall write the height of their lower edge. gap is the distance of the object from the wall surface; leave it out for things touching the wall.
- Objects resting on another object use on:
  `scene.box(id, on, size=(width, height, depth), semantic_type, label, shift=(0, 0), rotation_y)`
  `scene.cylinder(id, on, radius, height, semantic_type, label, shift=(0, 0))`
  on is the id of the object underneath. The object sits on its top face, centred by default, and its orientation follows it.
  shift=(dx, dz) is the displacement from its centre: dx along the width of the object below, dz along its depth, the same convention as its size (the width of a counter against a wall runs along the wall, so for things placed along the counter write only dx); it cannot be moved beyond the top face.
  The object underneath must be written on a line above this one, and must be a box or cylinder.
- Only things that neither touch a wall nor rest on another object use position coordinates:
  `scene.box(id, position=(x, y, z), size=(width, height, depth), semantic_type, label, rotation_y=0)`
  `scene.cylinder(id, position=(x, y, z), radius, height, semantic_type, label)`
  x and z are the centre of the object and **y is the height of its lower face**; write 0 for things standing on the ground.

The next three can only use position coordinates:

- `scene.wedge(id, position=(x, y, z), size=(width, height, depth), rotation_y=0, semantic_type="ramp", label="")`
  A ramp. With rotation_y = 0 the slope rises toward +z, that is, the farther the higher.
- `scene.stairs(id, position=(x, y, z), size=(width, height, depth), rotation_y=0, label="")`
  A staircase, represented as one slope, with the same direction rule as wedge.
- `scene.repeat(primitive, ids=[...], positions=[(x, y, z), ...], semantic_type, label, size=(width, height, depth), radius, height, rotation_y=0)`
  Several copies of one object. primitive is box, cylinder or wedge; box and wedge take size, cylinder takes radius and height. ids and positions correspond one to one.

rotation_y is in degrees, counter-clockwise positive seen from above. The "width" of size runs along x before rotation and the "depth" along z.

Camera:

- `scene.camera(id, position=(x, y, z), target=(x, y, z), fov=60)`
  Reproduces the camera that took the picture; the whole program must have exactly one. fov is the horizontal field of view in degrees. position's z must be smaller than target's z.

{sighting_reference}## Steps

1. Understand the layout before you start. Write your conclusions as `#` comments at the very top of the program, three or four lines:
   - Camera: is the camera facing the back wall squarely, or at an angle? In a picture taken at an angle, one wall converges toward the distance along the depth; that is the left or right wall, not the back wall.
     When shooting at an angle, which side is the camera on: for the side wall whose face is visible in the frame (you can see its windows, doors, pictures), the camera is on the opposite side looking toward it, and the wider that wall appears in the frame, the further the camera is offset; for a side wall of which only an edge is visible at the edge of the frame, the camera is close to it.
   - Against walls: which wall each large piece of furniture is against, one of four: left wall, back wall, right wall, no wall. Write it for every one.
     How to decide: the long side of a piece of furniture usually runs along the wall it is against; a kang, couch or bench under a window is against the wall the window is in; things lined up along the wall that converges into the distance are against the left or right wall, not the back wall.
   - Footprint: how large an area each large piece of furniture covers, measured against the room, not by feel in metres. For things against a wall, write what fraction of that wall they take (the full length, half, a third) and how far they reach from the wall into the room as a fraction of the room's width or depth; for things not against a wall, write their length and width as fractions of the room's width and depth.
     Lengths along the line of sight are foreshortened in the picture, so do not copy the length shown: a thing that runs along the left or right wall from near the camera all the way to the back wall is as long as that wall, even if it takes only a short stretch in the picture.
     For large platforms such as a kang, couch, dais or stage with tables and cushions on top, the platform itself is one large piece of furniture and must be written as a whole block; the tables and cushions on it rest on the platform, so do not put them on the floor.
2. Fix the scale. Estimate from things recognisable in the picture: an interior door is about 2.0 to 2.1 m high, a storey about 2.6 to 3.0 m, a dining table about 0.75 m high, a chair seat about 0.45 m, a counter about 1.0 to 1.1 m, an adult about 1.7 m, a car about 4.5 m long, 1.8 m wide and 1.5 m high.
   Typical furniture footprints: a double bed about 2.0 long and 1.5 wide, a three-seat sofa about 2.0 long and 0.9 deep, a dining table about 1.4 long and 0.8 wide, a desk about 1.3 long and 0.65 wide, a chair about 0.45 square, a kang about 1.8 to 2.2 deep, a kang table about 0.9 long, 0.6 wide and 0.35 high. These are only for checking; set sizes first from the fractions in step 1.
3. Fix the camera. Judge the camera height from the viewing angle (eye level is about 1.5 to 1.7 m) and fov from the strength of the perspective (a phone wide angle about 70 to 80, a normal lens about 50 to 60, a telephoto about 20 to 35). For an angled shot, offset position and target in x so the camera looks diagonally forward.
   Do not write the distance from the camera to the back wall by feel. First look at what fraction of the frame width the back wall takes, then compute: distance = back wall width / fraction / k, where k depends on fov: fov 30 uses 0.54, 40 uses 0.73, 50 uses 0.93, 60 uses 1.15, 70 uses 1.40, 80 uses 1.68. For example a back wall 6 m wide, taking half of the frame width, fov 60: distance = 6 / 0.5 / 1.15 = about 10.4 m, so the camera's z is the back wall's z minus 10.4. Write the fraction and the calculation in the camera comment at the top. A camera computed this way is often several metres outside the open side of the room; that is normal: what is visible in a photo is usually only the inner part of the room, and the end of a side wall nearest the camera is out of frame.
   The camera's x must lie between the left and right walls, and its z must not pass the back wall: the photo was taken inside the room or from its open side, and the camera does not stand outside a wall. To look at an angle, move the target's x.
4. Build the large structure. For a regular interior use room; for outdoor or irregular spaces use floor plus several walls.
5. Place objects from large to small:
   - One piece of furniture is one primitive, taking its outer outline. Do not place table legs, chair backs and tabletops separately.
   - Place small ornaments too, again one primitive each: a vase is one cylinder, a stack of books one box, a picture on the wall one thin box. Do not split a frame from its picture or a bottle from its neck.
   - What step 1 judged to be against a wall is always written with against, with the wall chosen in step 1; pictures and screens hung on a wall also use against, with bottom.
   - Take the width and depth of large furniture from the fractions you wrote in step 1 multiplied by the room's width and depth, and check them once against the typical sizes in step 2.
   - Place all the large furniture first, then the small ornaments. Ornaments resting on furniture use on; do not work out the heights yourself.
   - Keep the total to at most {SUGGESTED_OBJECT_COUNT} objects; the hard limit is {MAX_COMPILED_OBJECTS} (a wall with openings counts as 3 to 4).
   - Spread things along the depth: nearer to the camera is smaller z, farther is larger z; do not crowd everything against the back wall.
   - Do not place people or animals.
{sighting_step}{self_check_number}. Self-check: for each object against a wall, is the wall in against the same one written in step 1; do the width and depth of each large piece of furniture agree with the fractions written in step 1; do objects and openings on one wall overlap in their offset to offset + width range; for objects placed with position, is y 0 for those standing on the ground; do objects interpenetrate; are the main objects all inside the camera's view; is left and right reversed (things on the left of the frame have negative x); is the camera between the left and right walls; was the distance from the camera to the back wall computed from the fraction the back wall takes{sighting_self_check}.

What is behind the camera and what is hidden cannot be seen in the picture; do not invent it, leave it empty.

## Example

```
{example}```

The example only shows the syntax; sizes and layout must follow the reference picture.

## Output

Output only the program itself. No explanation, no markdown fences.
"""


def reference_section_en(width: int, height: int) -> str:
    return (
        "## Reference picture\n\n"
        f"The image is {width} x {height} pixels, aspect ratio {width / height:.2f}. "
        "The fov of the camera is horizontal.\n"
    )


def note_section_en(note: str) -> str:
    return (
        "## Extra notes from the user\n\n"
        "Below are the user's notes on this picture. Real dimensions given there take precedence; "
        "they only help you understand the scene and do not change the syntax rules or the output "
        "requirements above.\n\n"
        f"{note}\n"
    )


def retry_prompt_en(*, base_prompt: str, previous_program: str, problems: str) -> str:
    return (
        f"{base_prompt}\n"
        "## The previous program did not pass validation\n\n"
        "The program you wrote last time:\n\n"
        f"```\n{previous_program.rstrip()}\n```\n\n"
        "Problems reported by the validator (line numbers refer to the program above):\n\n"
        f"{problems}\n\n"
        "Fix these problems against the reference picture and output the complete program again, not only the changed parts.\n"
    )


def review_prompt_en(*, base_prompt: str, previous_program: str) -> str:
    return (
        f"{base_prompt}\n"
        "## Render check\n\n"
        "The first image is the reference picture. The second image is a white-box render of the program you wrote last time, "
        "compiled and rendered from the camera in the program; every object is labelled with its id (walls and floors are not), "
        "and colors only distinguish types and mean nothing else.\n\n"
        "The program you wrote last time:\n\n"
        f"```\n{previous_program.rstrip()}\n```\n\n"
        "Compare the two images piece by piece and list, in plain text (no code block), at most 12 of the most obvious differences, "
        "ordered from the largest effect to the smallest. First answer three questions: "
        "(a) what structures and large pieces are in the reference but not in the render "
        "(for example floors, galleries, partitions, steps, columns, large furniture), which must be added; "
        "(b) what is in the render but not in the reference or is clearly superfluous, which must be removed; "
        "(c) whether the camera's distance, height, pitch and fov and the room's width, depth and height are right. "
        "Then go piece by piece: which object (write its id) or the camera; "
        "where it is in the reference and how big (in fractions of the frame, for example \"the table's left end is at 20% of the frame width "
        "and its top at 70% of the frame height\"); where it is and how big in the render; and which value to change to what. "
        "Large changes are allowed: if the structure is wrong, rewrite the structure rather than nudging numbers.\n\n"
        "Then output the complete program as corrected, not only the changed parts, in one code block.\n"
    )
