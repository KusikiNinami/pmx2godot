# tests

Developer scripts used to check pmx2godot 2.1, mainly the **hierarchy detection** (`--detect structure`) and the **animation baker**. You do **not** need them to use the tools. They are kept so the checks can be repeated and extended.

> **These scripts cannot run from a fresh clone.** They need test rigs (a model `.glb` and the animation packs) that are not part of this repository, see [Working folder](#working-folder).

## Contents

- [Requirements](#requirements)
- [Working folder](#working-folder)
- [The scripts](#the-scripts)
- [Typical runs](#typical-runs)
- [Results](#results)
- [Keeping `structural_block.py` in sync](#keeping-structural_blockpy-in-sync)

## Requirements

- Python 3.8 or newer and `numpy`.
- `pmx2godot.py` and `bake_animations.py` in the repository root (one folder above this one). To use copies in another folder, set the environment variable `P2G_TOOLS` to that folder. Every script reads it.
- Run the scripts with `python3 -I` (isolated mode, so no stray module in the current folder is imported). `P2G_TOOLS` still works in isolated mode.

## Working folder

Most scripts take a `WORKDIR` argument. The layout the scripts expect:

```
WORKDIR/
├─ model/
│  └─ Carlotta.glb          the skinned humanoid test model used for the results below
└─ anims/
   ├─ UAL1_Standard.glb     animation pack 1 (Quaternius Universal Animation Library, standard)
   └─ UAL2_Standard.glb     animation pack 2
```

`test_struct.py` and `stress.py` load exactly these paths, and they know the bone names of these particular rigs (Carlotta's Blender style names, the Unreal style names of the UAL packs) to build their reference results. Another model needs the reference code in those two scripts adapted. The Quaternius packs and the test model are not included here: get them from their own sources and follow their licenses.

`scramble.py`, `partial.py` and `gen_pmx.py` also take `WORKDIR` as their first argument for consistency, but do not use it. `cmp_scr.py` and `cmp_bake.py` take no `WORKDIR`.

## The scripts

### `structural_block.py`

Not a test, and not run directly. It is a **copy of the hierarchy-detection code** from `pmx2godot.py` (the section "detection from the hierarchy": `_is_desc`, `_chain_ok`, `detect_structural`). The test scripts `exec` this file so they can test `detect_structural` on its own without importing the whole converter, and so you can try a modified version by passing another file with the same content as an argument.

### `test_struct.py`

Compares the **hierarchy-only detection** with a reference ("truth") for three rigs, each once with weights and once with the weights removed.

```
python3 -I tests/test_struct.py WORKDIR [block.py]
```

- Rigs: `model/Carlotta.glb`, `anims/UAL1_Standard.glb`, `anims/UAL2_Standard.glb`.
- Truth for Carlotta: the **name-based** detection of `pmx2godot.py` (`detect_slots` + `find_hips_root` + `refine_spine`). Truth for UAL1 / UAL2: the slot map of `bake_animations.py`, which knows Unreal / Mixamo / VRoid names.
- Eyes and jaw are skipped (they are not detected from the hierarchy).
- Prints one line per case: `truth slots N | structure matches N | wrong/missing N | extra N`, and under it each wrong, missing or extra slot with the bone names, plus the detector's notes.
- Optional second argument: another file with the detection code instead of `structural_block.py`.
- It also provides helper functions (`arrays`, `truth`, `truth_baker`, `compare`) that `stress.py` imports.

### `stress.py`

The mutation test: takes the real rigs, changes them in 27 ways in memory and checks that the hierarchy detection still finds the same bones as before the change.

```
python3 -I tests/stress.py WORKDIR [block.py]
```

- Bases: UAL1 (18 mutations) and Carlotta (9 mutations that make sense for it). The mannequin's head is given a realistic number of weighted vertices first.
- Mutations: no change (baseline), a Lilya-style rig (waist / groove / center chain, control legs under a cancel bone, skirt chains under the control knee, shoulder parents, twist controls and weighted twist bones) with and without control legs, no clavicle, no toe bones, one spine bone, two spine bones, two neck bones, hands without fingers, arms hanging down, model rotated 180 degrees, scaled x100 and moved off-centre, a long heavy skirt (16 chains), twin tails, twin tails plus hands without fingers, and runs with **all weights removed** (baseline, arms down, and for UAL1 also the Lilya-style rig).
- A case passes when every expected slot is found on the same bone and no extra slot appears (eyes and jaw are ignored).
- Prints `PASS` / `FAIL` per case (with the wrong slots under a failure) and `N/27 cases pass` at the end.

### `scramble.py`

Renames **every joint of a GLB's skin** to `b0000`, `b0001`, ... (in node order), so no name carries any information. Used to prove that detection and baking do not depend on names.

```
python3 -I tests/scramble.py WORKDIR IN.glb OUT.glb
```

The output keeps the same skeleton, mesh and animations.

### `partial.py`

Renames **only some** bones to `xNNNN`, so names are partly useful and partly not. Tests how the two detectors fill each other's gaps in `--detect auto`.

```
python3 -I tests/partial.py WORKDIR IN.glb OUT.glb KIND
```

`KIND` selects the bones to rename. The patterns match the Blender style names of the Carlotta model:

| KIND | renames |
|---|---|
| `fingers` | every bone whose name contains `Finger` or `Thumb` |
| `leftarm` | `Shoulder_L`, `Arm_L`, `Elbow_L`, `Wrist_L` |
| `toes` | every bone whose name contains `LegTip` or `Toe` |
| `allbutbody` | accepted, but renames nothing (no pattern is defined for it) |

Prints how many bones were renamed.

### `gen_pmx.py`

Builds a **synthetic PMX 2.0** from a skinned GLB, so mode 1 of `pmx2godot.py` (PMX to GLB) can be tested without owning a real PMX.

```
python3 -I tests/gen_pmx.py WORKDIR IN.glb OUT.pmx orig|scrambled
```

- Copies skeleton, mesh, weights and normals; converts to PMX space (z flipped, 1 unit = 8 cm, triangle winding reversed to match).
- `orig` keeps the bone names, `scrambled` names them `b0000`, `b0001`, ...
- Limits: one material, no textures, no morphs, every vertex written as BDEF4, all bones written with the same flags.
- Then run `python3 pmx2godot.py OUT.pmx some_output_folder` and compare the bones, positions and left/right sides with the source GLB.

### `cmp_scr.py`

Compares the BoneMap made for a **scrambled** GLB with a reference BoneMap, after mapping the `b0000` names back to the original names.

```
python3 -I tests/cmp_scr.py ORIG.glb SCR_BONEMAP.tres REF_BONEMAP.tres
```

- `ORIG.glb`: the GLB before scrambling (to translate `b0000` back to the real bone names).
- `SCR_BONEMAP.tres`: the BoneMap made from the scrambled file with `pmx2godot.py --update-bonemap`.
- `REF_BONEMAP.tres`: the BoneMap you trust (for example the hand-corrected one).
- Prints every slot that differs (`DIFF slot scrambled->bone reference=bone`) and a summary `slots: scrambled N, reference N, differing N`.

### `cmp_bake.py`

Compares **two baked GLBs** animation by animation, to show that two bakes give the same result (for example a bake with real names and a bake with scrambled names).

```
python3 -I tests/cmp_bake.py A_anim.glb B_anim.glb
```

- Requires the same number of animations, in the same order, with the same names.
- Samples every animation of both files and compares the world-space rotation matrix and position of every node on every frame.
- Prints the animation count and `max |rotation matrix diff| = ... , max |position diff| = ...`. `0` means identical.

## Typical runs

Detection on real rigs, and the mutation test:

```
python3 -I tests/test_struct.py WORKDIR
python3 -I tests/stress.py WORKDIR
```

Names do not matter (detection and baking on scrambled names):

```
python3 -I tests/scramble.py WORKDIR WORKDIR/model/Carlotta.glb WORKDIR/model/Carlotta_scr.glb
python3 pmx2godot.py --update-bonemap WORKDIR/model/Carlotta_scr.glb --bonemap WORKDIR/model/Carlotta_scr_bonemap.tres
python3 -I tests/cmp_scr.py WORKDIR/model/Carlotta.glb WORKDIR/model/Carlotta_scr_bonemap.tres WORKDIR/model/Carlotta_bonemap.tres
```

Scramble the animation packs the same way, make a BoneMap for each scrambled pack with `--update-bonemap` (explicit `--bonemap`, see the main README), bake both the named and the scrambled set onto the model with `bake_animations.py`, then `cmp_bake.py` the two results.

Mode 1 on a synthetic PMX:

```
python3 -I tests/gen_pmx.py WORKDIR WORKDIR/model/Carlotta.glb Carlotta_synth.pmx orig
python3 pmx2godot.py Carlotta_synth.pmx out
```

## Results

What these scripts showed for version 2.1:

- The conversion ran on several real PMX models without errors, and the results looked correct.
- Output files, and baked files, pass the Khronos glTF validator with 0 errors.
- Arm directions after the T-pose are exact, and only arm-weighted vertices move.
- The baker puts the limb directions of the source on the model exactly (checked with synthetic sources). Quaternius UAL1 and UAL2 were baked as real sources.
- Hierarchy detection: with every bone renamed to `b0000, b0001, ...` it finds the same slots as the name-based detection (eyes excluded). Baking the renamed animation packs onto the renamed model (with a BoneMap made by `--update-bonemap` for each source) gives the same animation data as the named bake: 86 animations, difference 0.
- Mode 1 on a synthetic PMX made from Carlotta (named and scrambled): same bones, same positions, left and right correct. With only the fingers, toes or one arm renamed, the hierarchy fills in exactly the missing bones.
- `stress.py`: 26 of 27 mutations pass. The one failure is a Lilya-style rig with control legs and **no weights at all** (nothing says which leg chain is the real one).

Not covered: the GUIs in a real window, importing the results in Godot, and VRM / VRoid or Mixamo skeletons through the hierarchy detector.

## Keeping `structural_block.py` in sync

`structural_block.py` is a plain copy. If you change `detect_structural` (or `_is_desc` / `_chain_ok`) in `pmx2godot.py`, copy the same text here, or the tests will keep testing the old code. As of this commit the two are identical.
