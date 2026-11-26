# MMD (.pmx) -> Godot humanoid, any animation

Two scripts, no Blender needed to run them. Python 3 + numpy (+ pillow for the preview and tga/bmp textures, tkinter for the GUI).

    sudo pacman -S python-numpy python-pillow tk

Workflow:

    Blender: clean + rename bones (Lilya.blend)  ->  export .pmx
    pmx2godot.py   .pmx  ->  <name>_tpose.glb + <name>_bonemap.tres
    bake_animations.py  <name>_tpose.glb + any animation files  ->  model with animations (repeat as often as you like)

## 1. pmx2godot.py  (T-pose + BoneMap, hierarchy untouched)

    python pmx2godot.py INPUT OUTPUT_FOLDER --name Lilya --names Lilya_names.json
    python pmx2godot.py                          # GUI (both modes, every option has a description)

INPUT = `.pmx`, `.zip` or a folder of models. Per model it writes `OUTPUT/<name>/`:

| file | what |
|---|---|
| `<name>_tpose.glb` | the model in T-pose, **every bone kept**, textures, facial morphs |
| `<name>_bonemap.tres` | Godot BoneMap. Created, or **updated** when it already exists |
| `<name>_tree.txt` | bone hierarchy as a tree (humanoid slot, weighted or not, warnings) |
| `<name>_springbones.txt` | `Hair_` / `髪_` chains (root + end bone) for SpringBoneSimulator3D |
| `<name>_names.json` | PMX bone name -> bone name in the GLB (editable, reused on the next run) |
| `<name>_preview.png` | front/side picture to check the T-pose (point-splat render, not Godot) |

What it does **not** do: add, remove, merge or reparent bones. No weights are moved. The only bones dropped are
mmd_tools helper bones `_dummy_*` / `_shadow_*` (`--keep-helpers` keeps them). The only change to the model is the pose:
arms to T-pose (default), legs only with `--straighten-legs`.

### Bone names
Order of priority: `--names` file > `names_profile.json` > English name in the PMX > PMX name.
`names_profile.json` maps humanoid slots to your Blender naming (Pelvis, UpperBody, Arm_L, Elbow_L, Wrist_L, Leg_L,
Knee_L, Ankle_L, Toe_L, finger names, D-bones `LegD_L` ...). Slots are detected from Japanese / English / Blender style
names **or from the bone hierarchy alone** (see "Finding the humanoid bones" below), so another model gets the same names
without manual edits. Edit the json to change the style. If a slot is still wrong, `--map-file overrides.json`
({"LeftUpperArm": "bone name"}); those slots are never changed by the detection.
`Lilya_names.json` is the full PMX->Blender list exported from `Lilya.blend`; use it once with `--names`, afterwards the
copy in `<name>_names.json` is used.

### Finding the humanoid bones: names or hierarchy  (`--detect auto|names|structure`)
The bone names do not have to be recognisable. Two detectors run:

- **names**: Japanese / English / Blender / Mixamo style names (the old behaviour).
- **structure**: only the hierarchy, the bone positions and the vertex weights. Legs = two mirrored branches that reach the floor;
  hips = where legs and trunk meet; trunk up to the point where two mirrored arms fork off; head = end of the neck chain;
  arm = shoulder, upper arm, forearm, hand (the hand is the bone that fans out into 5 finger chains); fingers = the branches
  of the hand (thumb = the branch closest to the wrist, the others sorted by distance from it); left / right from where
  the toes point. Helper / IK / control bones without weight are ignored.

`--detect auto` (default): the names win when they give a complete and consistent humanoid (all 15 required slots, every
chain really descends in the hierarchy, left/right on the right sides), so a model that worked before gives the same result.
Otherwise the hierarchy decides, and whatever one side lacks (fingers, toes, shoulders, eyes, ...) is filled in from the other
when it fits. The log shows which one decided and where the hierarchy would pick a different bone.
`--detect names` = old behaviour only; `--detect structure` = ignore the names completely (useful to test a rig).

What the hierarchy needs: a normal humanoid skeleton (Y up, standing, arms may point anywhere), a mesh with weights (without
weights it still works on clean rigs, less reliably), and the real joint positions. Not found by hierarchy: eyes and jaw (taken
from the names when they exist; they are optional in Godot). Not handled: a rig whose knee/ankle bone heads are piled on the hip
(fix the pivots first, see below), several characters in one skeleton, quadrupeds. Rigs with only a few spine bones, no clavicle,
no toe bones, no fingers, twist bones, control legs under the hips, twin tails or long skirts were tested on real rigs (see the end).

### Collapsed knee/ankle pivots (on by default, `--no-fix-pivots` to disable)
Some PMX exports put the knee and ankle bone heads at the hip (Lilya: Blender is correct, the exported PMX is not).
Then the legs have no length and animations cannot be retargeted. The script estimates the real pivots from the weight
transition zones (vertices shared between thigh/shin and shin/foot). Check `Lilya_tree.txt`; override with
`--knee-height` / `--ankle-height` (metres above the lowest vertex).

### Mode 2: bonemap from an edited GLB
After you changed bones in Blender and exported a GLB:

    python pmx2godot.py --update-bonemap EDITED.glb --bonemap Lilya_bonemap.tres

Entries whose bone still exists are kept, the rest is re-detected. Printed as `+` added, `~` changed, `-` lost.
Without `--bonemap` it uses the `*_bonemap.tres` in the GLB's folder; if there is none, a new one is written. `--fresh-bonemap` starts
from scratch (mode 1 and mode 2). `--detect` as above. After the update the result is checked: if a slot sits on the wrong
branch or two slots share a bone (for example from an old hand-edited .tres) a `warning:` line says so.

This also works for **animation files**: run it on a source GLB with unusual bone names and the baker uses the
`<name>_bonemap.tres` next to that file:

    python pmx2godot.py --update-bonemap SomeAnimation.glb        # writes SomeAnimation_bonemap.tres next to it
    python bake_animations.py Model_tpose.glb SomeAnimation.glb Model_anim.glb

### Other options
`--scale` (metres per MMD unit, default 0.08), `--height 1.6`, `--no-tpose`, `--arm-angle 15` (degrees below horizontal),
`--straighten-legs`, `--spring-prefix Hair_,髪_,Skirt_`, `--no-morphs`, `--blend-alpha`, `--no-glb`, `--no-preview`,
`--profile other_profile.json`, `--detect auto|names|structure`.

### SpringBoneSimulator3D
`<name>_springbones.txt` lists the chains. Godot only supports straight chains root -> end; one-bone chains need
"Extend End Bone". Branching chains are reported, not changed.

## 2. bake_animations.py  (any animation -> the model)

    python bake_animations.py Lilya_tpose.glb anim1.glb anim2.glb folder_with_glbs Lilya_anim.glb
    python bake_animations.py Lilya_anim.glb more.glb Lilya_anim.glb       # adds to the previous result
    python bake_animations.py                                              # GUI

- Sources: any `.glb` with animations, with or without a mesh (Mixamo, Quaternius UAL1/UAL2, Blender exports, ...).
- Animations already in the model are **kept** (new ones are added). `--replace` removes them first and drops the unused data.
- The model's bonemap (`<name>_bonemap.tres` next to the model, or `--bonemap F`) decides which bone gets which humanoid
  slot, so it works with your own bone names. The source is mapped by name (Mixamo, UAL, VRoid, Godot, Blender style), or by a
  `<name>_bonemap.tres` next to the source file (make one with `pmx2godot.py --update-bonemap SOURCE.glb` when its names are unusual).
- Limbs and fingers are corrected for the difference between the source rest pose and the model's T-pose, hip travel is
  scaled by the leg length ratio, a source that faces the other way is turned (printed in the log). `--in-place` removes root travel.
- Bones without a source counterpart (hair, skirt, ribbons ...) are left alone.
- Mixamo `.fbx`: Blender > File > Import FBX, then File > Export > glTF Binary (.glb) with Animation ticked.
- Stops with a clear error when the model's knee/ankle pivots are collapsed (run pmx2godot with pivot fixing).

## In Godot
Import the baked `.glb` as is: the animations appear in the AnimationPlayer; no BoneMap needed.
To use Godot's own retargeting instead: select `<name>_tpose.glb` > Import dock > Skeleton3D > Bone Map > load
`<name>_bonemap.tres` (the animation file gets its own BoneMap; Mixamo auto-maps).

## Checked and not checked
Checked: Lilya and Carlotta convert; both outputs (and baked files) pass the Khronos glTF validator with 0 errors;
arm directions after T-pose are exact and only arm-weighted vertices move; leg pivot estimate matches the Blender
original (knee 0.538 m, ankle 0.113 m); the baker puts limb directions of synthetic sources on the model exactly.
Hierarchy detection: on Carlotta (472 bones), UAL1 and UAL2 (65 bones) with every bone renamed to b0000, b0001, ...
it finds the same 53 slots as the name-based detection (eyes excluded) and the same bones in the same slots as the hand-corrected
bonemap; baking the renamed UAL1 + UAL2 onto the renamed Carlotta gives bit-identical animation data to the named bake (86 animations).
Mode 1 was run on a synthetic PMX made from Carlotta's skeleton, mesh and weights (named and renamed): same bones, same positions,
left / right correct. With only the fingers, toes or one arm renamed the hierarchy fills in exactly the missing bones.
26 of 27 synthetic mutations of those rigs pass (control legs + D legs + skirt, twist bones, no clavicle, no toes, one / two spine bones,
two neck bones, arms hanging down, rotated 180 degrees, scaled x100, twin tails, hands without fingers, no weights).
The one failure: a Lilya-style rig with control legs and **no weights at all** (nothing says which leg chain is the real one).
**Not checked:** a real Lilya / other PMX through the new detection (not available while writing; with complete names
`auto` keeps the name-based result, so Lilya should not change - compare the log line `slot detection:`), VRM / VRoid / Mixamo rigs
by hierarchy, import in a real Godot (no Godot available while writing), the GUI in a real window (only
constructed with a stub tkinter), real Mixamo files (UAL1 / UAL2 were checked). Test one animation in Godot first.

## Not converted
Physics (rigid bodies/joints), toon/sphere/edge shading (GLB keeps the diffuse texture), bone/flip/impulse morphs
(the GLB only has vertex + group morphs). Cloth bones with 1-4 weighted vertices are kept as they are.

## Tests
`tests/` has the scripts used to check the bone detection (they need test models, which are not in this repo; Carlotta + the Quaternius UAL files were used):

    python3 tests/test_struct.py WORK     # hierarchy-only detection vs the name-based result; WORK has model/Carlotta.glb, anims/UAL1_Standard.glb, anims/UAL2_Standard.glb
    python3 tests/stress.py WORK          # 27 mutated rigs (control legs, twist bones, no clavicle, no toes, rotated, scaled, twin tails ...)
    python3 tests/scramble.py _ IN.glb OUT.glb   # rename every bone to b0000, b0001, ... then run pmx2godot.py --update-bonemap OUT.glb
    python3 tests/cmp_scr.py ORIG.glb NEW.tres REF.tres   # bonemap of the renamed file vs the reference, mapped back to the original names
    python3 tests/cmp_bake.py A.glb B.glb          # compare two baked files over all animations
    python3 tests/gen_pmx.py _ IN.glb OUT.pmx orig|scrambled   # synthetic PMX from a skinned GLB, to test mode 1
    python3 tests/partial.py _ IN.glb OUT.glb fingers|leftarm|toes   # rename only some bones

`P2G_TOOLS=/path` points the tests at another folder with `pmx2godot.py` and `bake_animations.py` (default: the repo root).
