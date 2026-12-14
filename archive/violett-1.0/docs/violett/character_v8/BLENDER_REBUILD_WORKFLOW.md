# VIOLETT V8 — Blender production workflow

## Design lock

Preserve the approved turnaround: silver-white inked hair, matte featureless shadow face, white almond eyes, fine silver clips, black cosmic folds and subtle violet starfields, floating tapered silhouette and delicate celestial rings. No visible conventional feet in the normal rendered form. Full humanoid legs are internal support/collision anatomy; hide or mask them where the final silhouette requires, without deleting the source body. Maintain one character, no mini orb.

## 0. Set up the project

Save a new `VIOLETT_V8_Foundation.blend`. Use collections MASTER_REFERENCE (locked/hidden render), DONOR, DEFORM_BODY, HAIR, CLOTH, EYES, FX, RIG, COLLISION, REVIEW. Import original N1 master and second split GLB into reference collections; import donor to DONOR. Pack source textures; retain original units and transforms in a manifest. Work on copies. Match scale, front axis, rest pose and body landmarks before applying transforms. Keep the V6 and V7.4 rigs for motion reference, not as mandatory geometry or weight sources. Do not retarget by matching names alone.

## 1. Body quality

Use front/side orthographic and three-quarter views. Fit donor proportions to approved model using landmarks (head height, neck, chest, shoulder width, upper arm, elbow, wrist, hand and hips). Preserve natural arm lengths and joints; do not squash the body to match a silhouette. Build a continuous neck/torso/clavicle/shoulder/armpit/upper arm surface. Preserve original head geometry if practicable; otherwise retain its recognizable silhouette and shader and document the compromise. Keep skin separate from all clothing/hair, not separate at the shoulder itself.

Inspect wireframe and topology; retopologize joint regions manually or with assisted tools wherever loops are missing. Aim for controlled loops around deltoid, armpit, elbow, wrist, finger knuckles; even density and no intersecting or duplicate surfaces. Triangles are fine outside deformation areas; a quad count is not a quality certificate. Bake high-resolution visual details onto the clean mesh where appropriate. Never run a global decimator as a substitute for joint topology. Preserve hair/gown high-detail originals independently.

## 2. Anatomy rig BEFORE costume

Use an aligned Rigify human meta-rig (if installed and compatible) or a clean custom equivalent; keep meta-rig and generated rig. Add clavicle, neck, spine, pelvis, upper-arm/forearm twist where necessary, wrists, fingers and legs. Set axes and rest transforms explicitly. Use IK/FK controls and stable elbow pole targets. Lock impossible bend directions; avoid bone scale/stretch for normal reaches. Verify left/right labels from character coordinates, not an assumed camera view.

Bind body only (automatic weights are a starting point); normalize deform weights, inspect isolated arm and finger groups and paint locally. Test Preserve Volume in Blender's Armature modifier, but do not assume the effect exports to glTF. Use corrective shape keys or pose-space deformation for shoulder raises, forward reach, elbows and wrists, validated visually in each pose. Bake or implement corrective morph weights at runtime if export cannot preserve drivers. Avoid adding constraints to old animation curves without independent evaluation.

## 3. Pose acceptance gate — body only

Render front, side, rear and 3/4 in neutral and key poses. Review close-ups of both axillae, clavicles, elbows, wrists and fingers. See the directive's gate matrix for 45/90/135-degree arm elevations, forward reaches, elbows, wrists, hand curl/open and overhead pose. No severe pinching, shoulder spikes, rubbery arms, collapse, gaps or unintended arm influence on torso outside joint zones. Confirm hand clearance and consistent colors in rendered views. Save videos and stills, not only frame counts. If a gate fails, do not fit the costume or mark anatomy complete.

## 4. Fit original character visuals

Use new split hair, clips and garment as starting surfaces. Delete obsolete reconstructed anatomy from working copies, not source. Preserve original UVs and textures as much as practical. Fit hair to head/neck and garment to new body. Reconstruct inaccessible inner cloth surfaces or missing panels where needed; remove printed cut caps/artifacts and intersections without removing the outer silhouette. Do not simply weld dress to skin. Make shoulder drape independent with anchors; weight it to appropriate chest/clavicle/cloth controls, with intentional motion documented. Free trailing cloth has no arm/finger bone influences. Use separate upper wrap and lower trailing ribbons where possible, separate hair roots and locks, and a light proxy collision setup. Hide legs where needed through render masks/surface arrangement and retain them for authoring. Preserve eye shape and emissive color, clip placement and orbital effect scale.

## 5. Materials and physics

Use cohesive cool near-black skin material with subtle controlled illustrated shading; no bright wrist patches, excessive specular effects or hard material joins. Keep N1 garment atlas as a source; use color masks, re-baking or targeted UV cleanup where needed. Soft manga shader in Blender is a reference; create a runtime-compatible counterpart (custom shaders and procedural effects are not automatically carried by GLB). Make independently skinned strand/ribbon chains driven by damped secondary simulation with collision proxies; optionally author true cloth simulations on low-poly proxies and bake for preview. Prevent face, shoulders, torso and hands from routine penetration. Explicitly distinguish baked clips from real-time physics. No full high-poly cloth simulation as default.

## 6. Animation and delivery

Create new poses on the accepted rig; retarget old clips only after axis/scale/rest-pose mapping, and review every result. Idle quiet, attention, listening with open posture, thinking with palm-up celestial object, speaking with deliberate asymmetric gestures, greeting, discovery, uncertainty, directional head-led flight and settling. Acknowledge that intent is separate from locomotion; blend eye changes, gestures, root flight and secondary physics. Keep subtle idle plus clear expressive actions. Don't convert the character into a generic orb or let her dominate the minimalist conversation UI. Waveform stays beside her name, not attached to moving character.

Export `.blend` editable source, GLB deform rig (no unsupported control drivers assumed), separate texture files, and bone map. Retain packed material source. Use single-clip GLBs plus MP4 action previews for easy review. Validate glTF animation input/output counts (including morphs and CUBICSPLINE), skin joint/weight bounds, textures and re-import in Blender; test runtime rendering before integration. Profile high-poly master and optimized variants; consider ~50k–100k total triangles as a starting desktop runtime candidate, then select by appearance and frame time. Measure actual RTX 5080/Prime latency; do not assume performance. Keep the V6/V7 files intact and never deploy without approval.

Reference: https://docs.blender.org/manual/en/latest/addons/rigify/basics.html
