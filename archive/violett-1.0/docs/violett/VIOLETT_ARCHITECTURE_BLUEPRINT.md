# Project VIOLETT: Next-Generation Personal AI Operating System
## Master Architectural Blueprint & Evolution of the IRIS Framework

---

## 0. The Lineage: From IRIS to VIOLETT

VIOLETT is the direct evolutionary successor to **IRIS**. The core philosophical thesis established in IRIS remains absolute law:

> **"The brain is done. Claude-tier reasoning is already overkill for 95% of assistant tasks. What separates 'cool demo' from 'best assistant' is integration depth and reliability, not cognition. Most of the felt magic is logging + rules + routing, not intelligence. IRIS is a context engine with a voice, not a decision-maker. Jarvis feels magic because he *acts*, not because he *thinks*... What's really being built is a nervous system, not a brain."**

### What Has Changed: The 3 Unlocks Between IRIS and VIOLETT
1. **The "Box" Is No Longer Theoretical — It's Here**:
   - In IRIS's `HARDWARE.md`, a dedicated always-on node was deferred as a speculative $12k purchase.
   - **Today**: You already have an always-on PC equipped with an **NVIDIA RTX 5080 (16GB GDDR7)**. The computational nervous system can now be hosted 100% locally on-premise.
2. **Audio-Native S2S Models Have Matured**:
   - In IRIS (`pr0010` & `pr0011`), speech-to-speech was an unbuilt proposal; IRIS remained trapped in the cascaded ASR $\rightarrow$ LLM $\rightarrow$ ElevenLabs TTS pipeline.
   - **Today**: Full-duplex speech-to-speech foundation models (**Kyutai Moshi** locally on the RTX 5080, and **Gemini 2.0 Multimodal Live API / GPT-4o Realtime**) exist, allowing sub-200ms conversational duplex with native laughter, filler words, and mid-sentence barge-in.
3. **The Physical Body & Wearable Ecosystem**:
   - IRIS was largely constrained to Mac + iPhone + Apple Watch.
   - VIOLETT incorporates a **physical robotic body**, **Even Realities G2 smart glasses** (monochrome MicroLED HUD + temple mic array + R1 ring), **AirPods Pro 2 / 4**, and cross-platform orchestration.

---

## 1. Character & Core Behavioral Directives

Carried forward directly from IRIS §1 and standing vault preferences:
* **Anticipatory, not reactive** — surfaces before asked, never nags.
* **Silent by default** — noise is failure. The striking thing about a perfect assistant is how little you hear from it.
* **Lead with the direct answer** — first sentence delivers the answer, then explains. Never build up or apologize.
* **Has taste** — remembers scheduling preferences (e.g., no deep work after 4pm, no morning meetings before 10am, protects wind-down).
* **Fails loudly, never silently** — `"I couldn't reach Canvas"` beats guessing.
* **Speaks in outcomes** — `"Playing on living room speaker"`, not `"Executing tool play_music"`.
* **Zero ceremony** — no `"Certainly! I would be delighted to assist you with that!"`
* **Phonetic accuracy** — respects canonical pronunciation rules from [obsidian-vault/Violet/Playbook.md](file:///C:/Users/you/Documents/THE%20VAULT/Violet/Playbook.md) (e.g., *CSUN* as "C-Sun", *Jatin* as "Jay-thin", *W31* as "Week 31").

---

## 2. Solving the Voice Bottleneck: Full-Duplex S2S vs. Cascaded TTS

### 2.1 Why IRIS’s Cascaded Pipeline Broke the Illusion
IRIS relied on:
$$\text{Microphone} \xrightarrow{\text{Cloud Whisper}} \text{Text} \xrightarrow{\text{Claude API}} \text{Text} \xrightarrow{\text{ElevenLabs API}} \text{Audio Playback}$$
* **Accumulated Latency**: 2.5s to 3.5s delay.
* **No Interruption (`pr0003`)**: VIOLETT would talk over you; attempting to stop her required manual UI interventions or waiting out the buffer.
* **Emotional Disconnect**: ElevenLabs reads text with static studio cadence; it cannot hear pauses, chuckles, or urgency in Mark's voice.

### 2.2 The VIOLETT S2S Architecture: The Dual-Brain Pattern
Addressing **pr0010** and **pr0011** while avoiding **behavioral drift between backends**:

```
                                  [Mark Speaks]
                                        |
                 +----------------------+----------------------+
                 | (Continuous 16/24kHz Audio Stream)          |
                 v                                             v
     [Local Silero VAD v5 (<5ms)]                 [Voice ID Gate (ECAPA-TDNN)]
                 |                                (Is this Mark? -> Yes/No)
                 | (Speech detected)                           |
                 v                                             v
  +-------------------------------------------------------------------------+
  |              FRONT-OF-HOUSE CONVERSATIONALIST (Sub-200ms)               |
  |         Option A: Kyutai Moshi (Local on RTX 5080, ~12GB VRAM)          |
  |         Option B: Gemini 2.0 Multimodal Live API (WebSockets)           |
  |                                                                         |
  |  - Full Duplex: Listens and speaks simultaneously                       |
  |  - Instant Barge-In: Cuts off audio playback within 10ms of interrupt   |
  |  - Paralinguistics: Natural filler sounds ("mhm", "got it"), breaths    |
  +-------------------------------------------------------------------------+
                 |                                             |
                 v (Fast reflexes & banter)                    v (Escalated query)
         [Instant Voice Response]                     [Asynchronous Tool Call]
                                                               |
                                                               v
                                              +---------------------------------+
                                              |       THE DEEP CORTEX           |
                                              |   - Claude 3.5 Sonnet API       |
                                              |   - Obsidian Vault Semantic RAG |
                                              |   - Local RTX 5080 Code Models  |
                                              +---------------------------------+
                                                               | (Analysis ready)
                                                               v
                                              [Voice Continues Seamlessly]
```

#### Shared Tool & State Layer (Solving pr0011 Drift):
Whether an instruction arrives via typed text on the Mac or spoken natively over AirPods, **both modes execute against the exact same Python tool registry and permission tiers**. The S2S engine simply has function-calling hooks mapped to VIOLETT's backend.

---

## 3. The 9-Device "Portal" Mesh (The Nervous System)

> *"Nine devices, one brain. Devices sense and render; the PC reasons and remembers."*

```
+---------------------------------------------------------------------------------------------+
|                                    TAILSCALE ENCRYPTED MESH                                 |
|                                                                                             |
|   +----------------------------------------------------+                                    |
|   |                  24/7 HOST PC                      |                                    |
|   |         (RTX 5080 16GB, Ryzen / Windows)           |                                    |
|   |  - Central Neural Hub & WebRTC Audio Server        |                                    |
|   |  - Vault Synchronizer (obsidian-vault/Violet)           |                                    |
|   |  - Episodic Memory & Inference Loop Engine         |                                    |
|   |  - Capability Registry & Channel Policy Engine     |                                    |
|   +--------------------------+-------------------------+                                    |
|                              |                                                              |
|        +---------------------+---------------------+--------------------+                   |
|        |                     |                     |                    |                   |
|        v                     v                     v                    v                   |
|  [AirPods Pro/4]     [Even G2 Glasses]     [iPhone / Watch]      [Physical Body]            |
|  - Vocal conduit     - 576x288 Green HUD   - iOS Background hub  - ROS 2 / Micro-ROS        |
|  - Spatial audio     - 4-mic array         - HealthKit vitals    - Camera / LiDAR feed      |
|  - Push-to-talk      - R1 Ring trigger     - Push notifications  - Actuators & Grippers     |
+---------------------------------------------------------------------------------------------+
```

### 3.1 Device Manifest & Rendering Policies

Carrying forward **IRIS §5 (Channel Policy)** and **IRIS §13B (Presentation Layer)**:

```python
# Channel Policy Matrix: Determines WHERE and HOW to speak/render
if headphones_connected and not in_meeting:
    channel = "voice"          # Speak into AirPods
elif at_workstation and alone:
    channel = "card_and_voice" # Render UI card on screen + short spoken summary
elif in_class or in_meeting:
    channel = "hud_silent"     # 1-line text on Even Realities G2 glasses or Watch haptic
elif driving:
    channel = "voice_short"    # Hands-free audio only, zero screen dependencies
else:
    channel = "silent_text"    # Safe default in public / shared living spaces
```

### 3.2 Unlocking the Even Realities G2 Glasses
- **Display**: 576×288 16-shade green monochrome waveguide.
- **Render Rule**: Output strictly capped at **<15 words** in clean monospace HUD format.
- **R1 Ring Trigger**: Functions as Mark's physical "Help me here" / pull trigger (§13.2). Tapping the ring queries the Vault without saying a word out loud.

---

## 4. Resolving IRIS’s Documented Friction Points (Phase 0 Fixes)

IRIS's testing log documented real, lived bugs (`pr0001` through `pr0023`). VIOLETT resolves every single one at the architectural foundation:

| Bug ID | IRIS Friction Point | VIOLETT Architectural Fix |
| :--- | :--- | :--- |
| **pr0003** | Unable to interrupt assistant mid-speech | **Solved by Native S2S / Duplex VAD**: Speech onset detection (<10ms) instantly flushes audio playback buffers. |
| **pr0013** | Memory fog between sessions; wakes cold | **Solved by Session Continuity Buffer**: Active working memory is backed by SQLite; every session startup restores the last 3 unresolved threads and active projects from `obsidian-vault/Violet/Projects.md`. |
| **pr0019** | Confirmation misfire (registered unintended decline) | **Solved by Two-Phase Confirmation**: State-machine confirmation requiring explicit positive assertion (`confirm`/`yes`/`send`) or timeout hold; never guesses negation on ambiguous silence. |
| **pr0021** | Text truncation caps (`[:150]`, `[:600]`) & duplicate `record_idea` calls | **Eliminated hard-coded string slicing**. Replaced with dynamic schema validation and Pydantic models. Duplicate recording hooks unified into a single event bus. |
| **pr0023** | No reliable exit phrase (had to Ctrl+C) | **Deterministic Exit Handler**: Hard-coded reflex intent matching on `"goodbye"`, `"goodnight"`, `"dismissed"`, or `"stand down"`, instantly releasing audio sessions. |
| **pr0002** | Speaker-directed speech detection | **Local Silero VAD + Directional Audio Filter**: Discarding speech below confidence threshold or without wake trigger when in shared rooms. |
| **pr0004** | Voice recognition (Mark vs. others) | **ECAPA-TDNN Speaker Verification**: Local voiceprint embeddings ensure privileged system tools only execute when Mark is speaking. |

---

## 5. Cognitive Memory Architecture & "obsidian-vault" Integration

VIOLETT's mind is anchored to [path/to/obsidian-vault](file:///C:/Users/you/Documents/THE%20VAULT):

```
+-------------------------------------------------------------------------------+
|                             VIOLETT KNOWLEDGE CORE                            |
+-------------------------------------------------------------------------------+
|  TIER 1: WORKING STATE (Live RAM / SQLite)                                    |
|  - Active conversation thread, current task, pending promise log              |
+-------------------------------------------------------------------------------+
|  TIER 2: EPISODIC & DECISION LOG (Local Append-Only JSONL / ChromaDB)         |
|  - Timestamped records: what was proposed, what Mark accepted/rejected/edited |
|  - Forms the "taste layer" (IRIS §3.6)                                        |
+-------------------------------------------------------------------------------+
|  TIER 3: DERIVED INFERENCES & CANONICAL VAULT (obsidian-vault/Violet)              |
|  - Playbook.md: Permanent behavioral rules                                    |
|  - Preferences.md: Tooling, tone, phonetic rules                              |
|  - Model of Mark.md: Academic (Caltech/Faber Lab), career, and life models    |
|  - Projects.md: Active status (SURF, LPBF Additive Ceramics, ME72)           |
+-------------------------------------------------------------------------------+
```

### The Continuous Inference Loop (IRIS §3.7)
1. **Observe**: Track real task choices (e.g., rescheduling morning meetings).
2. **Synthesize**: Local 8B model or 3am Claude pass generates candidate inferences.
3. **Provisional State**: Candidate inferences inform phrasing/ordering silently without acting autonomously.
4. **Sunday Confirmation Digest**: A 3-item concise digest presented to Mark:
   ```
   I noticed: You moved 4 of 5 morning meetings this month.
   I infer: You prefer no scheduling before 10:00 AM on weekdays.
   [Confirm] [Reject] [Edit]
   ```
5. **Promote to Canonical Vault**: Confirmed beliefs are permanently written into [Playbook.md](file:///C:/Users/you/Documents/THE%20VAULT/Violet/Playbook.md).

---

## 6. Execution & Action Boundaries: The Trust Infrastructure

Carried forward directly from **IRIS §14 & §19**:
1. **Action Ledger**: Every autonomous action taken while Mark was away is logged in a clean ledger reviewable in 10 seconds.
2. **`violett why`**: Inspects the exact belief, evidence pointer, and chain-of-thought behind any recommendation.
3. **`violett forget <claim>`**: Instantly tombstones and deletes a belief.
4. **Hard Rule on Communications**: **Never auto-send an email or message.** Always draft, queue, and require an explicit single-tap or spoken confirmation.
5. **Source Code Immutability**: VIOLETT can write tests and propose patches in an isolated sandbox, but **never modifies her own running codebase**.

---

## 7. Immediate Next Steps & Build Sequencing

### Step 1: Ingest IRIS Source Code
- As soon as Mark provides the original IRIS `main.py` and supporting modules, run an audit against `pr0013`, `pr0019`, `pr0021`, and `pr0023`.

### Step 2: Stand Up the Local RTX 5080 S2S Engine
- Deploy **Kyutai Moshi** (or test the **Gemini 2.0 Multimodal Live API WebSocket bridge**) on the PC.
- Benchmark audio-to-audio latency and verify seamless barge-in interruption.

### Step 3: Connect obsidian-vault & Channel Policy
- Bind VIOLETT's memory directly to `path/to/obsidian-vault\Violet`.
- Implement the Channel Policy Engine to route outputs across AirPods, PC screen, and Even Realities G2 glasses.
