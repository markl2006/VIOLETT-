# VIOLETT V8 review pipeline

Run the commands from this folder in PowerShell. Preview delivery is local and uses Blender’s bundled Python. The workstation already has FFmpeg in the Codex runtime.

```powershell
$blender = 'C:/Program Files/Blender Foundation/Blender 5.3/blender.exe'
$python = 'C:/Program Files/Blender Foundation/Blender 5.3/5.3/python/bin/python.exe'
$ffmpeg = 'C:/Users/you/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/Lib/site-packages/imageio_ffmpeg/binaries/ffmpeg.exe'
$background = @('-b', '--factory-startup', '--disable-autoexec', '-t', '1', '--python-exit-code', '1')
```

## Preserve and classify assets

```powershell
& $python pipeline/inventory.py --root 'C:/Users/you/Downloads' --root 'path/to/VIOLETT' --stage v001
& $blender @background --python pipeline/blender_foundation.py -- --working local/working/v001 --out local/authoring/VIOLETT_V8_Foundation.blend
```

`local/master/` contains hash-matched read-only preservation copies. `local/working/v001/` contains byte-verified copies for inspection. If a working copy has been edited, use a new version name. Generated assets, reports and video stay under the Git-ignored `local/` folder. The foundation contains two packed, hidden reference collections. Toggle one child collection’s monitor icon in the Outliner to see it. Keep the original geometry and transforms in those collections.

For a newly supplied donor, record its supplier, terms, filename, SHA-256 and source orientation. Use `--donor` with the source path and a new working version. For a file with external textures, copy the companion files together and preserve relative paths. Audit GLB before importing. The import script supports GLB, FBX and BLEND, with automatic script execution disabled by the command above.

```powershell
& $python pipeline/inventory.py --root 'C:/Users/you/Downloads' --donor 'C:/Users/you/Downloads/V8_Donor_A_unrigged.glb' --stage v002
& $python pipeline/validate_glb.py local/working/v002/V8_Donor_A_unrigged.glb --output local/diagnostics/donor-a-glb.json
& $blender @background --python pipeline/blender_inspect.py -- --source local/working/v002/V8_Donor_A_unrigged.glb --out local/review/donor-a-neutral --role donor --front=-Y --views front,left,rear,right,three_quarter --modes shaded,clay,wire --resolution 640 --samples 6
```

Confirm the actual front axis visually. Render close-ups by supplying `--center X Y Z --span S` in Blender world units with a fresh output directory. Inspect shoulders and axillae from the front, rear and profile. Inspect each hand from palm and dorsal angles, count five separated digits, and confirm thumb placement and wrist continuity. Verify torso continuity, symmetry, plausible proportions, full legs and feet, outward normals, UVs, and all visible seams. Compare edge flow and skin volume in clay and wire. Record findings per view with frame and filename. Importer UV and normal splits can inflate raw component and boundary counts. Investigate coincident vertices and actual surface continuity before interpreting those counts.

## Exercise the hard anatomy gate

Use an authored, body-only `.blend` with evaluation-ready frame markers and a stable topology. The pose tool uses authored controls and can report a partially populated test matrix. Record actual angles and any range limits. An example plan file follows. Replace the object names and frame numbers with those from the candidate and fill in the remaining cases from [pose_gate_matrix.json](pipeline/pose_gate_matrix.json).

```json
{
  "body": "V8 Body",
  "armature": "V8 Deform",
  "frames": {
    "neutral": 1,
    "arms-down": 25,
    "lateral-45.L": 49
  },
  "proximity_pairs": [
    {"sample_group": "Review Left Hand", "surface_group": "Review Torso", "distance": 0.015}
  ]
}
```

Use disjoint, purpose-made vertex groups and choose proximity distances based on candidate scale. Proximity is an unsigned, sampled surface measure. Compare it against neutral, classify intended contacts manually and inspect missed penetration visually. The output checks finite matrices and vertices, weight sums within 1e-4, and poses that deviate from unit scale or rest bone length. Edge ratios above 2× trigger inspection. Open each flagged frame in Blender with its neutral comparison. If a modifier changes topology or vertex indexing, use a deformation-only inspection copy for metric comparison.

```powershell
& $blender @background --python pipeline/blender_pose_review.py -- --source local/authoring/V8_02_BodyRig.blend --plan local/authoring/pose-plan.json --out local/diagnostics/body-pose-review.json
& $blender @background --python pipeline/blender_inspect.py -- --source local/authoring/V8_02_BodyRig.blend --out local/review/lateral-45-left-body --role exploratory-rig --object 'V8 Body' --frame 49 --front=-Y --views front,left,rear,right,three_quarter --modes shaded,clay,wire
```

Keep camera angle, span and lighting comparable between neutral and stressed poses. Use two side profiles and enough close-ups to show both shoulders, elbows, wrists and individual fingers. Add short transitions at the action level to catch intermediate folding. In the review notes for each case, record the status, render paths, side and angle, visible defect or contact, and affected loops, weight groups or corrective shape. Attachment geometry and clothing fitting depend on the completed body review and operator approval.

## Play an action without Blender

The motion script binds the source’s actual action slots, including supported eye shape keys and FX object tracks. It renders into a new frame folder and writes an MP4 plus its provenance JSON. Increase the frame rate by reducing `--stride`. `--center` and `--span` together define a fixed close-up. Render positions are relative to Blender −Y.

```powershell
& $blender @background --python pipeline/blender_motion_review.py -- --source local/working/v001/VIOLETT_True_Form_Living_Rig_V6.glb --action 'V6 Gentle conversation' --kind historical-reference --ffmpeg $ffmpeg --out local/review/v6-motion-front-three-quarter.mp4 --angle 11 --size 448 --samples 4 --stride 3 --start 0 --end 192
```

Open `review/index.html` directly in a browser to compare approved artwork and MP4s or load files through the picker. Its state controls simulate intent, flight and waveform amplitude independently. Reduced motion requires manual playback. This review page decodes offline previews and diagnostics with no backend connection.

## Verify an export

For a candidate, validate the GLB, reimport it in a fresh Blender scene, play each required clip and compare its evaluated skin, morphs and renders with the Blender source at the same poses. Review baked animation and runtime playback separately. The fixture below exercises a hinged test strip with two morph targets at three timeline samples.

```powershell
& $blender @background --python pipeline/blender_roundtrip_fixture.py -- --out local/diagnostics/roundtrip-new
& $python pipeline/validate_glb.py local/diagnostics/roundtrip-new/fixture.glb --output local/diagnostics/roundtrip-new/validate.json
& $blender @background --python pipeline/blender_pose_review.py -- --source local/diagnostics/roundtrip-new/fixture.blend --plan local/diagnostics/roundtrip-new/pose-plan.json --out local/diagnostics/roundtrip-new/pose-review.json
Push-Location pipeline
& $python -B -m unittest -v test_validate_glb
Pop-Location
```

Validator failures stop the corresponding candidate export review. Its CLI provides bounds, skinning, asset availability and animation diagnostics. Texture signatures do not guarantee valid decoded pixels or correct color, and glTF structure cannot prove deformation or runtime behavior.
