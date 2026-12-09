# pmx2godot

Turn an MMD model (`.pmx`) into a **T-posed humanoid `.glb` for Godot 4**, with a ready-made **BoneMap**, and then put **any humanoid animation** (Mixamo, Quaternius UAL, Blender exports, ...) on it.

- No Blender, no Godot, no add-ons needed to run it. Two plain Python scripts.
- The bone hierarchy of your model is **never changed**: no bones added, merged or reparented, no weights moved. The only change is the pose (arms to T-pose).
- Works on models with Japanese, English or unreadable bone names: the humanoid bones can be found from the bone hierarchy alone.

```
your_model.pmx --> pmx2godot.py --Result--> model_tpose.glb + model_bonemap.tres
                                         │
        any animation .glb --> bake_animations.py --> model_anim.glb  (repeat as often as you like)
                                         │
                                       Godot
```

> Only convert models whose license allows it. Many MMD models forbid conversion or redistribution.

---

## Contents

1. [Requirements and install](#1-requirements-and-install)
2. [Quick start](#2-quick-start)
3. [Step by step](#3-step-by-step)
4. [Output files](#4-output-files)
5. [Options](#5-options)
6. [How the humanoid bones are found](#6-how-the-humanoid-bones-are-found)
7. [Bone names](#7-bone-names)
8. [Troubleshooting](#8-troubleshooting)
9. [Limits](#9-limits)
10. [What was tested](#10-what-was-tested)
11. [License](#11-license)

---

## 1. Requirements and install

| | needed for |
|---|---|
| Python 3.8 or newer | everything |
| `numpy` | everything |
| `pillow` (optional) | `_preview.png`, and converting `.tga` / `.bmp` textures to PNG. Without it only PNG and JPEG textures are embedded and no preview is drawn |
| `tkinter` (optional) | the GUI only |

**Linux (recommended): install from your distro's package manager.** No virtual environment needed, and the tools then run with the system Python:

| distro | command (numpy + pillow + tkinter) |
|---|---|
| Arch | `sudo pacman -S python-numpy python-pillow tk` |
| Debian / Ubuntu | `sudo apt install python3-numpy python3-pil python3-tk` |
| Fedora | `sudo dnf install python3-numpy python3-pillow python3-tkinter` |

**Windows, macOS, or any system without those packages: use pip.**

```
python -m pip install numpy pillow
```

Use `python3` instead of `python` on Linux and macOS, and `py` on Windows if `python` is not found.

If pip refuses to install system-wide (recent Debian, Ubuntu, Fedora, Arch), use the package manager above, or a virtual environment:

```
python3 -m venv .venv
```

| shell | activate |
|---|---|
| bash / zsh | `source .venv/bin/activate` |
| fish | `source .venv/bin/activate.fish` |
| Windows (cmd / PowerShell) | `.venv\Scripts\activate` |

then run the `pip install` line above.

`tkinter` ships with the python.org installers for Windows and macOS. On Linux it is included in the package-manager commands above (the `tk` / `python3-tk` / `python3-tkinter` part). A virtual environment created with `python3 -m venv` can use it too once it is installed on the system.

Download the repository (`git clone https://github.com/KusikiNinami/pmx2godot` or the ZIP button) and keep these files together in one folder:

```
pmx2godot.py
bake_animations.py
names_profile.json     (optional, bone naming style, see section 7)
```

`tests/` holds the developer test scripts (section 10) and `LICENSE` is the GPL-3.0 text. You do not need either to use the tools.

---

## 2. Quick start

```
python pmx2godot.py MyCharacter.pmx out
python bake_animations.py out/MyCharacter/MyCharacter_tpose.glb walk.glb idle.glb out/MyCharacter/MyCharacter_anim.glb
```

1. The first command writes `out/MyCharacter/MyCharacter_tpose.glb`, the BoneMap and some report files.
2. The second command copies every animation in `walk.glb` and `idle.glb` onto the model and writes `MyCharacter_anim.glb`.
3. Drop `MyCharacter_anim.glb` into your Godot project.

Run either script **without arguments** to open its GUI.

---

## 3. Step by step

### Step 1: get a usable PMX or GLB

- The file must be **PMX** or **GLB** (`.pmx` or `.glb`). Old `.pmd` is not supported: open it in PMXEditor or Blender (mmd_tools) and export as `.pmx` or `.glb`.
- Keep the textures next to the `.pmx` (sub-folders are fine). Missing textures are reported in the log and those materials get a plain colour.
- You can give a `.pmx`, a `.zip` containing models, or a folder with several models. Each model gets its own output folder.

### Step 2: convert

```
python pmx2godot.py INPUT OUTPUT_FOLDER
```

Useful extras:

```
python pmx2godot.py MyCharacter.pmx out --name Hero          # output name (default: file name)
python pmx2godot.py MyCharacter.pmx out --height 1.6         # scale the model to 1.6 m
python pmx2godot.py models.zip out                           # every .pmx in the zip
```

The log shows what happened. Look for these lines:

```
  humanoid slots found: NN / 56
  slot detection: names            <- or "structure"
  Left arm: 35.0 deg below horizontal -> 0.0 deg
  Left leg pivots fixed: knee ..., ankle ...         <- only when they were collapsed
  wrote Hero_tpose.glb (... bones, ... morph targets, ... materials)
```

### Step 3: check the result

Open two of the generated files:

- **`<name>_preview.png`**: front and side picture. Red lines = humanoid bones found. The arms should be horizontal and the legs should have visible knees.
- **`<name>_tree.txt`**: the whole bone tree. `*` marks a humanoid slot. The top of the file lists **warnings** (missing required slots, bones that carry weights outside the humanoid, long cloth chains). Fix anything listed under `REQUIRED humanoid slots not found` before you continue (see [Troubleshooting](#8-troubleshooting)).

Eyes, jaw and fingers may be empty. The other slots (marked `*` in the [bone tree](#the-humanoid-bone-tree)) should be filled when your model has those bones.

### Step 4 (optional): edit the rig, then refresh the BoneMap

If you reorganise bones in Blender (or any DCC) and export a new `.glb`, you do not have to start over. Update the BoneMap from the edited file:

```
python pmx2godot.py --update-bonemap EDITED.glb --bonemap out/Hero/Hero_bonemap.tres
```

- Entries whose bone still exists are kept (including entries you edited by hand).
- The rest are detected again. The report prints `+` added, `~` changed, `-` lost.
- Without `--bonemap` it looks for `<glb name>_bonemap.tres` in the GLB's folder, or the **only** `*_bonemap.tres` there, and writes a new one if there is none. **Careful:** if a GLB sits in a folder that already holds one other BoneMap (for example your model's output folder), that BoneMap would be picked and changed. Give `--bonemap` explicitly, or keep each GLB in its own folder.
- `--fresh-bonemap` ignores the old file and starts from scratch.
- After the update the result is checked. A `warning:` line appears if a slot sits on the wrong branch or two slots share one bone.

### Step 5: add animations

```
python bake_animations.py MODEL.glb ANIM_1.glb ANIM_2.glb ANIM_FOLDER OUT.glb
```

- `MODEL.glb`: the character, normally `<name>_tpose.glb`. Its bone map is read from `<name>_bonemap.tres` next to it (or give `--bonemap FILE`) (its optional to add the `<name>_bonemap.tres`).
- Animation sources: any number of `.glb` files and/or folders (searched recursively). A source may have a mesh or not.
- `OUT.glb`: the character with the animations added. **Animations already in the model are kept**, so you can bake in several rounds:

  Use `--replace` to remove the existing animations first.
- Same animation name twice: the second one becomes `name_2`. A file with a single animation is named after the file. In a file with several animations, generic names (`mixamo.com`, `Take 001`, ...) get the file name as a prefix.
- `--in-place` removes the horizontal travel of the Root bone (of the Hips when the source has no root bone). Useful for walk cycles you move in code.


**Source file with unusual bone names?** Make a BoneMap for it first. The baker reads it automatically:

```
python pmx2godot.py --update-bonemap SomeAnimation.glb --bonemap SomeAnimation_bonemap.tres
python bake_animations.py Hero_tpose.glb SomeAnimation.glb Hero_anim.glb
```

The BoneMap must be called `<source name>_bonemap.tres` and sit in the same folder as the source file. Passing `--bonemap` explicitly also protects your model's own BoneMap (see step 4). If the model's folder holds more than one `_bonemap.tres`, give the model's with `--bonemap FILE` on the `bake_animations.py` command too.

**Mixamo gives `.fbx`.** Convert once in Blender: *File > Import > FBX*, then *File > Export > glTF Binary (.glb)* with **Animation** ticked. The baker accepts only `.glb`.

### Step 6: Godot

1. Copy the baked `.glb` into your project. Godot imports it. The animations appear in the scene's `AnimationPlayer`. No BoneMap is needed for the baked file.
2. To use Godot's own retargeting instead: double-click `<name>.glb` (Advanced Import Settings), select the `Skeleton3D` node, open *Retarget > Bone Map* and load `<name>_bonemap.tres` (recommended).
3. **Hair / skirt physics** (Godot 4.4 or newer): add a `SpringBoneSimulator3D` as a child of the `Skeleton3D`. `<name>_springbones.txt` lists the chains (root bone and end bone). Godot supports only straight chains root → end. A one-bone chain needs *Extend End Bone*. Add `SpringBoneCollision3D` nodes on the body; the file suggests which bones to use.

Test one animation in Godot before you bake a whole library.

---

## 4. Output files

`pmx2godot.py` writes `OUTPUT/<name>/`:

| file | what |
|---|---|
| `<name>_tpose.glb` | the model in T-pose, **every bone kept**, textures, facial morphs (vertex + group morphs as blend shapes) |
| `<name>_bonemap.tres` | Godot BoneMap (humanoid profile). Created, or **updated** if it already exists |
| `<name>_tree.txt` | bone hierarchy as a tree: humanoid slot, weighted or not, warnings, what was changed |
| `<name>_springbones.txt` | `Hair_` / `髪_` chains (root + end bone) for `SpringBoneSimulator3D` |
| `<name>_names.json` | PMX bone name → bone name in the GLB. Editable, and **reused on the next run** |
| `<name>_preview.png` | front / side picture to check the pose (a quick point render, not Godot) |

Units and orientation: 1 MMD unit = 8 cm (`--scale 0.08`, the mmd_tools convention), Y up, character faces +Z (glTF).

What it changes in the model: arms to T-pose (on by default), legs only with `--straighten-legs`, collapsed knee / ankle pivots put back where they belong, mmd_tools helper bones `_dummy_*` / `_shadow_*` removed, bones renamed, and the characters `. : / @ " %` (not allowed in glTF names) replaced by `_`. Nothing else.

---

## 5. Options

### pmx2godot.py

`python pmx2godot.py INPUT OUTPUT [options]`. The GUI labels are currently in Indonesian; the middle column tells you which label belongs to which option. Several GUI items are checkboxes that are switched **on** by default and are the inverse of the `--no-...` / `--keep-...` flags (T-pose lengan, Perbaiki pivot kaki, Buang bone helper, Morph wajah, Tulis preview PNG).

| option | GUI label | meaning |
|---|---|---|
| `--name NAME` | Nama output | output name, default is the `.pmx` file name. Use it with a single model only: with several models they would all get the same name |
| `--names FILE` | File nama bone | a names json (PMX name → GLB name), see section 7 |
| `--profile FILE` | (CLI only) | naming profile, default `names_profile.json` next to the script |
| `--detect auto\|names\|structure` | Deteksi bone humanoid | how humanoid bones are found, see section 6 |
| `--map-file FILE` | (CLI only) | JSON `{"LeftUpperArm": "PMX bone name", ...}` to force slots. Those slots are never changed by detection |
| `--no-tpose` | T-pose lengan | keep the original arm pose |
| `--arm-angle DEG` | Sudut lengan | degrees **below horizontal**, default `0` (straight T-pose) |
| `--straighten-legs` | Luruskan kaki | rotate the legs to vertical (off by default, only needed when the legs lean noticeably) |
| `--no-fix-pivots` | Perbaiki pivot kaki | do not repair knee / ankle pivots that collapsed onto the hip |
| `--knee-height M` | Tinggi lutut | knee height in metres above the lowest vertex (default automatic) |
| `--ankle-height M` | Tinggi pergelangan | same for the ankle |
| `--keep-helpers` | Buang bone helper mmd_tools | keep `_dummy_*` / `_shadow_*` bones |
| `--spring-prefix A,B` | Prefix rantai spring | chain prefixes for `_springbones.txt`, default `Hair_,髪_` |
| `--fresh-bonemap` | Buat ulang bonemap dari nol (tab 1), Abaikan bonemap lama (tab 2) | write a new BoneMap instead of updating the existing one, in both modes |
| `--scale S` | Skala | metres per MMD unit, default `0.08` |
| `--height M` | (CLI only) | scale the model to this height in metres instead of using `--scale` |
| `--no-morphs` | Morph wajah di GLB | leave facial morphs out |
| `--blend-alpha` | (CLI only) | alpha blending instead of cut-out for textures with alpha |
| `--no-glb` | (CLI only) | write only the reports and the BoneMap |
| `--no-preview` | Tulis preview PNG | skip `_preview.png` |
| `--update-bonemap GLB` | tab 2 | mode 2: update a BoneMap from a GLB, see step 4 |
| `--bonemap FILE` | BoneMap lama | with `--update-bonemap`: the `.tres` to update |
| `--gui` | | open the GUI |

Exit code is `0` when every model converted, `2` when one failed or no `.pmx` was found.

### bake_animations.py

`python bake_animations.py MODEL.glb ANIMS... OUT.glb [options]`

| option | meaning |
|---|---|
| `--bonemap FILE` | BoneMap of the model. Default: `<name>_bonemap.tres` next to it (a trailing `_tpose` / `_anim` in the model's file name is ignored), or the only `*_bonemap.tres` in that folder. Without a BoneMap the bone names are detected |
| `--replace` | remove the animations already in the model first |
| `--in-place` | remove horizontal root travel |

---

## 6. The humanoid bone tree and how the bones are found

### The humanoid bone tree

Godot's humanoid profile has 56 slots. This is the main tree they form, starting at `Root`. The names are Godot's slot names, not your bone names (the BoneMap connects the two). `*` = important slots: map all of them when your model has those bones (checked in Godot's Bone Map editor). Eyes, jaw and fingers are not marked: they may stay empty.

```
Root  *
└─ Hips  *
   ├─ Spine  *
   │  └─ Chest  *
   │     └─ UpperChest  *
   │        ├─ Neck  *
   │        │  └─ Head  *
   │        │     ├─ LeftEye
   │        │     ├─ RightEye
   │        │     └─ Jaw
   │        ├─ LeftShoulder  *
   │        │  └─ LeftUpperArm  *
   │        │     └─ LeftLowerArm  *
   │        │        └─ LeftHand  *
   │        │           ├─ LeftThumbMetacarpal → LeftThumbProximal → LeftThumbDistal
   │        │           ├─ LeftIndexProximal → LeftIndexIntermediate → LeftIndexDistal
   │        │           ├─ LeftMiddleProximal → LeftMiddleIntermediate → LeftMiddleDistal
   │        │           ├─ LeftRingProximal → LeftRingIntermediate → LeftRingDistal
   │        │           └─ LeftLittleProximal → LeftLittleIntermediate → LeftLittleDistal
   │        └─ RightShoulder  *
   │           └─ RightUpperArm  *
   │              └─ RightLowerArm  *
   │                 └─ RightHand  *   (+ 15 finger bones: the same as the left hand, with "Right")
   ├─ LeftUpperLeg  *
   │  └─ LeftLowerLeg  *
   │     └─ LeftFoot  *
   │        └─ LeftToes  *
   └─ RightUpperLeg  *
      └─ RightLowerLeg  *
         └─ RightFoot  *
            └─ RightToes  *
```

pmx2godot itself only reports 15 of the `*` slots as `REQUIRED` in `_tree.txt` (`Hips`, `Spine`, `Head`, both arms: upper arm, lower arm, hand, both legs: upper leg, lower leg, foot). A missing `*` slot outside those 15 is not an error for the tool, but fill it when your model has the bone.

Each slot must lie **below** the previous slot of its chain in your model's hierarchy (a slot may be skipped, but the order may not be reversed). That is the check behind "consistent" in the detection below. Every other bone of your model (hair, skirt, ribbons, twist and helper bones, ...) stays where it is, as an ordinary child of one of these bones. `<name>_tree.txt` (section 4) prints your own model's full tree and marks the slot bones with `*`.

### How the slots are found

Two detectors can fill the 56 slots:

- **names**: Japanese, English, Blender and Mixamo style names (`上半身`, `UpperArm_L`, `mixamorig:LeftHand`, ...).
- **structure**: ignores names and uses only the hierarchy, the bone positions and the vertex weights. Legs are two mirrored branches that reach the floor. Hips are where legs and trunk meet. The trunk runs up to the point where two mirrored arms branch off. The hand is the bone that fans out into five finger chains (thumb = the branch closest to the wrist). Left and right come from where the toes point. Helper, IK and control bones without weights are ignored.

`--detect auto` (the default): the names win when they give a **complete and consistent** humanoid (all 15 required slots, every chain really descends in the hierarchy, left and right on the correct sides). Otherwise the hierarchy decides, and whatever one side lacks (fingers, toes, shoulders, ...) is filled in from the other when it fits. The log says which one decided (`slot detection: names|structure`).

`--detect names` and `--detect structure` force one of them. `structure` is handy to test a rig whose names you do not trust.

What the hierarchy detector needs: a normal standing humanoid (Y up, arms may point anywhere), a mesh with weights (it still works on clean rigs without weights, less reliably), and real joint positions. Eyes are only taken from names, and the jaw is not detected at all (both are optional in Godot). Set them with `--map-file` or by editing the `.tres` if you need them.

---

## 7. Bone names

Bone name priority:

1. the `--names` file / the earlier `<name>_names.json`
2. `names_profile.json`, for humanoid slots (a slot the profile does not list keeps Godot's slot name, for example `LeftUpperArm`)
3. the English name stored in the PMX
4. the PMX (usually Japanese) name

`names_profile.json` maps each humanoid slot to the name you want in the GLB. The one in this repository uses one particular Blender naming style (`Pelvis`, `UpperBody`, `Arm_L`, `Elbow_L`, `Wrist_L`, `Leg_L`, `LegD_L` for D bones, ...). It has three sections: `humanoid` (slot → name), `d_bones` (used when the bone found for a leg slot is an MMD D bone) and `toe_ex` (used when the toe bone is the EX bone). Edit it freely. It applies to every model you convert.

**Want plain Godot names** (`Hips`, `LeftUpperArm`, ...)? Use a profile with no names:

```
{"humanoid": {}}
```

Save it as e.g. `godot_names.json` and run with `--profile godot_names.json` (or delete `names_profile.json`, which has the same effect). The log then prints a note that `names_profile.json` was not found. Ignore it: the humanoid bones simply keep Godot's slot names, which is what you want here.

**Two things to know**

- `<name>_names.json` is **reused**. If you change `names_profile.json` and run again, bones listed in the old `_names.json` keep their old names. Delete that file to rename everything.
- An existing `<name>_bonemap.tres` is **updated, not overwritten**: entries that still point to an existing bone are kept. Use `--fresh-bonemap` to rebuild it.

---

## 8. Troubleshooting

**`_tree.txt` says `REQUIRED humanoid slots not found`**
Run once with `--detect structure`. If that is also wrong, force the slots:

```
{"LeftUpperArm": "左腕", "LeftLowerArm": "左ひじ", "LeftHand": "左手首"}
```

Save it as `fix.json` and pass `--map-file fix.json`. Use the **PMX** bone names (Japanese or English), not the final GLB names. Slot names are Godot's humanoid names (`Hips`, `Spine`, `LeftUpperLeg`, `RightFoot`, ...). You can also edit the slot directly in `<name>_bonemap.tres`.

**Legs have no length / the baker stops with "zero length ... pivots are probably collapsed"**
Some PMX exports put the knee and ankle bone heads on the hip. pmx2godot repairs this by default (estimated from the weights). Do not use `--no-fix-pivots`. If the estimate is off, set the heights yourself, in metres above the lowest vertex:

```
python pmx2godot.py model.pmx out --knee-height 0.54 --ankle-height 0.11
```

**Arms look stretched at the armpits**
The T-pose uses ordinary skinning, so some stretching under the arms is normal. A small angle such as `--arm-angle 15` may reduce it. The baker corrects for whatever rest pose the model has.

**Textures are missing (plain colour)**
The log says how many texture files were not found. Keep the textures next to the `.pmx` (same folder or sub-folders), or convert from a `.zip` that contains them.

**I changed `names_profile.json` or an option, but the output did not change**
Delete `<name>_names.json` (names) and/or run with `--fresh-bonemap` (BoneMap). See section 7.

**The baker says `skipped: no Hips/pelvis bone recognised`**
The source uses unusual names. Make a BoneMap for it (step 5, `--update-bonemap SOURCE.glb --bonemap SOURCE_bonemap.tres`) and run the baker again.

**The baker says `the model has no Hips bone in its bone map / names`**
It did not find the model's BoneMap. Use the `<name>_tpose.glb` made by `pmx2godot.py` with its `_bonemap.tres` next to it, or pass `--bonemap FILE`.

**`ModuleNotFoundError: No module named 'numpy'`**
Install the requirements (section 1), inside the virtual environment if you made one.

**The character walks away or drifts in place**
Use `--in-place`. If the source faces another way, the log says `source faces another way: turned ... deg`; that is handled automatically.

**Hair and skirt do not move**
By design: bones without a source counterpart get no animation track. Use `SpringBoneSimulator3D` (step 6).

**`... is not a PMX file`**
It is probably a `.pmd`. Open it in PMXEditor or Blender with mmd_tools and save as `.pmx`.

**Long list of warnings about cloth bones**
Hundreds of skirt or clothing bones with only a few weighted vertices each are kept as they are. The warning tells you they are not good spring-bone candidates. Clean them up in your DCC if you want physics for them.

**Something else is wrong**
Open an issue and attach the console log and `<name>_tree.txt` (not the model, if its license forbids sharing).

---

## 9. Limits

- Not converted: MMD physics (rigid bodies, joints), toon / sphere / edge shading (the GLB keeps the diffuse texture), bone / flip / impulse morphs (the GLB has vertex and group morphs only).
- Not handled by the hierarchy detector: rigs whose knee / ankle bone heads are piled on the hip (the name-based path plus pivot repair still apply), several characters in one skeleton, quadrupeds, and a rig that has control legs **and** no weights at all (nothing says which leg chain is the real one).
- Eyes and jaw are not detected from the hierarchy. Eyes are found from names only, the jaw is never detected automatically.
- Bones with weights outside the humanoid slots (twist bones, for example) are not animated by the baker.
- The T-pose uses linear blend skinning, so the armpit area can stretch a little.
- Only `.glb` animation sources are read. FBX and plain `.gltf` must be exported to `.glb` first.

---

## 10. What was tested

- The conversion ran on several real PMX models without errors, and the results looked correct.
- Output files, and baked files, pass the Khronos glTF validator with 0 errors.
- Arm directions after the T-pose are exact, and only arm-weighted vertices move.
- The baker puts the limb directions of the source on the model exactly (checked with synthetic sources). Quaternius UAL1 and UAL2 were baked as real sources.
- Hierarchy detection: with every bone renamed to `b0000, b0001, ...` it finds the same slots as the name-based detection (eyes excluded), and baking the renamed animation packs onto the renamed model (with a BoneMap made by `--update-bonemap` for each source) gives the same animation data as the named bake. 26 of 27 synthetic rig mutations pass (control legs, twist bones, no clavicle, no toes, one or two spine bones, arms hanging down, rotated 180 degrees, scaled x100, twin tails, hands without fingers, no weights). The one failure is the case listed in section 9.

Not covered by automated tests: the GUIs in a real window, importing the result in Godot (test one animation there before baking a whole library), and VRM / VRoid or Mixamo skeletons through the hierarchy detector. If a model fails, please report it.

The scripts in `tests/` are the ones used for these checks (`stress.py` is the mutation test, `scramble.py` renames every bone, `cmp_bake.py` / `cmp_scr.py` compare results, `gen_pmx.py` builds a synthetic PMX). They are kept for reference: they expect a working folder with test rigs (a model `.glb` and the animation packs) that is **not** part of this repository. Most scripts have a usage line at the top; the others take the same working folder. They look for `pmx2godot.py` and `bake_animations.py` in the repository root, or in the folder given by the `P2G_TOOLS` environment variable.

---

## 11. License

GNU General Public License v3.0, see [LICENSE](LICENSE). The license covers these scripts only, not the models you convert: follow the terms of each model's own license.
