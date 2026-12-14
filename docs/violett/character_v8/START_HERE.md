# VIOLETT V8 — Start here

1. Keep all prior models unchanged. The included `GOLD_STANDARD_ART.png` is the approved artwork, not the new donor input.
2. Use `MESHY_DONOR_PROMPT.md` to generate two clean A-pose body candidates. Download unrigged GLB/FBX and send them for inspection. No new wardrobe generation.
3. Extract this folder into a development area of the VIOLETT repository, for example `docs/violett/character_v8/` (choose a location consistent with the actual project). Keep the existing Genesis overnight directive separate.
4. Supply the existing original N1 model, newest six-part split, and V6 motion reference from prior downloads, along with the donor. `ASSET_MANIFEST.json` identifies exact files by SHA-256; large GLBs are not bundled.
5. Give Codex `V8_PROFESSIONAL_REBUILD_DIRECTIVE.md`, with `BLENDER_REBUILD_WORKFLOW.md` and the artwork beside it. Do not authorize production deployment or external spending. User review gates are mandatory before promoting anatomy or appearance.

## Codex prompt

Read `docs/violett/character_v8/V8_PROFESSIONAL_REBUILD_DIRECTIVE.md` and companion files. Implement the V8 character pipeline in a separate development workspace, preserving the approved artwork, original N1 assets and all prior rigs. Prioritize clean donor anatomy, shoulder/elbow/wrist/finger deformation, and pose acceptance before garment fitting, physics or new animation. Locate actual input files and Blender, and perform real tests and direct rendered previews. If the donor is missing, complete the safe audit and review infrastructure and report the blocker. Do not modify live Prime/Genesis, spend credits, or run competing GPU-intensive tasks without approval. Report completed and unverified work separately. Do not stop at a plan where safe implementation is possible.

## Lightweight audit

`python audit_glb.py path/to/model.glb`

The smoke check was exercised against the original V7.3 export (rejected 30 sampler count mismatches), repaired V7.3 export (passed) and V6 (passed). It is not a full glTF validator or a Blender runtime test. No new donor or rig has been produced by this handoff.
