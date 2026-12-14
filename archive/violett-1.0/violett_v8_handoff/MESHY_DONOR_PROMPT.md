# VIOLETT V8 — Anatomical donor generation

The original cosmic-shadow turnaround is the visual reference for the finished character, NOT an input image for the new body. The body is only an animation foundation. Do not re-create the gown as part of the body.

## Generation prompt

Professional game-ready stylized adult female humanoid character base mesh for an elegant ethereal anime digital assistant. Full-body symmetrical anatomical foundation in a neutral A-pose, arms angled approximately 40 degrees away from the torso, elbows slightly relaxed, palms facing forward, five individually separated fingers per hand, natural shoulder and armpit anatomy, anatomically proportioned upper arms, forearms, wrists and hands. Graceful slender proportions with natural human joint placement, complete torso, pelvis, legs and feet. Smooth featureless face with no visible mouth or nose details. Completely covered in a seamless fitted matte charcoal-black bodysuit, without seams, armor, accessories or decorative textures. Bald head. No hair, no gown, no cloak, no ribbons, no jewelry, no celestial effects. Clean continuous anatomical surfaces, distinct limbs, symmetrical neutral stance, clear separation between arms and torso and between fingers. Prioritize animation-ready anatomy, believable shoulder transitions and clean deformation topology over surface decoration. This is an anatomical donor mesh for a professionally rigged character, not the final character artwork. Do not merge limbs with the torso or with clothing.

## Generation attempts

- A: Smart Topology / T2.5 if available, A-pose, ~20k–30k faces, simple matte charcoal, private. Avoid image enhancement if using a clean body reference. No split.
- B: Same instructions, another candidate. Compare anatomy, not texture or face quality.
- C (only if A/B are poor): High Detail / Meshy 7.1, A-pose; keep source and retopologize a duplicate. More triangles do not imply better deformation.
- If using Image to 3D, use a NEW unobstructed A-pose reference. Do not use the old arms-down clothed turnaround. If Smart Topology is unavailable in the current text workflow, use 3D Agent or Image to 3D with an appropriate new reference.
- Do not use auto-rig until an unrigged candidate passes inspection. After that, one humanoid auto-rig candidate may be useful as a comparison, not as a guaranteed final skeleton.

## Inspect before downloading

Rotate the candidate front, side, rear and 3/4. Reject merged fingers, missing thumbs, fused arms and torso, broken underarms, rubbery or incorrect upper arms, asymmetric shoulders, disconnected wrists, or distorted proportions. The body should have a continuous shoulder-to-torso surface and completely unobstructed arms. Do not expect AI generation alone to deliver hand-authored deformation edge loops.

## Exports

Keep one or two best candidates, unrigged GLB and FBX (if available), original textures, and a separate rigged GLB/FBX only if testing automatic rigging. Name them `V8_Donor_A_unrigged.glb`, `V8_Donor_B_unrigged.glb`, etc. Capture standing neutral front/side/back and hand close-ups. Keep all previous VIOLETT files unchanged. Upload final candidates for inspection before garment fitting.

## References checked 2026-11-19

- https://docs.meshy.ai/en/webapp/image-to-3d
- https://docs.meshy.ai/en/webapp/getting-started
- https://docs.meshy.ai/en/api/text-to-3d
- https://docs.meshy.ai/en/webapp/guides/3d-model/rigging
