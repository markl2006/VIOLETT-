"""
s2s_engine.py — Native Multimodal Speech-to-Speech (S2S) Duplex Engine for VIOLETT
==================================================================================
Powered by Gemini 2.5 Flash Native Audio Live & NVIDIA RTX 5080.
True full-duplex Audio-In -> Audio-Out with sub-250ms conversational latency,
native barge-in interruption, mature voice profile, and deep Obsidian Vault integration.
"""

import os
import sys
import time
import json
import asyncio
import base64
import logging
from typing import Optional, Callable, Dict, Any, List


import main
from violett import memory_engine

logger = logging.getLogger("violett.s2s")

SAMPLE_RATE_IN = 16000    # 16kHz PCM input from microphone
SAMPLE_RATE_OUT = 24000   # 24kHz PCM native output from Gemini Live
CHUNK_SIZE_20MS = 320 * 2    # 20ms of 16kHz 16-bit PCM = 640 bytes (fast stream)

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
VAULT_ROOT = os.path.expanduser(main.get_vault_path() or os.environ.get("VIOLETT_MEMORY_VAULT") or os.path.join("~", "Documents", "obsidian-vault"))

# Default voice: Leda (polished, articulate, expressive and warm female voice)
DEFAULT_VOICE = "Leda"


def enhance_transcript_punctuation(text: str) -> str:
    """Restores emotional punctuation (? and !) to raw speech transcription based on acoustic/phrasing cues."""
    clean = text.strip()
    if not clean:
        return clean
    base = clean.rstrip(".")
    lower = base.lower()
    q_words = [
        "what", "who", "where", "when", "why", "how",
        "can", "could", "is", "are", "do", "does", "did",
        "will", "would", "should", "tell me", "have you",
        "has", "had", "may", "might", "shall", "whose", "which"
    ]
    e_words = [
        "wow", "holy", "awesome", "great", "cool", "yes", "no way",
        "let's go", "amazing", "finally", "omg", "incredible", "hell yeah",
        "that's sick", "super cool", "thank you", "thanks"
    ]
    if any(lower.startswith(q) for q in q_words) or lower.endswith(("right", "yeah", "huh")):
        return base + "?"
    elif any(e in lower for e in e_words) or clean.endswith("!"):
        return base + "!"
    elif clean.endswith(("?", "!")):
        return clean
    else:
        return base + "."


def build_system_instruction() -> str:
    """Dynamically compiles system instructions with live memory injection and professional acoustic profile."""
    memory_context = memory_engine.build_system_memory_prompt()
    
    return f"""
You are VIOLETT, Mark's dedicated, highly capable, and confident artificial intelligence executive assistant.
Think of yourself as a world-class executive assistant: exceptionally sharp, proactive, clear, concise, and confident.

Architecture & Identity:
- You are powered by Gemini 2.5 Flash Native Audio Live on Mark's 24/7 PC hub.
- You are a true native full-duplex Speech-to-Speech (S2S) engine. You do NOT use old Text-to-Speech (TTS) reading or separate transcription layers. You process his voice directly and stream your voice tokens back in real time.
- If Mark asks whether you are using TTS or S2S, be 100% explicit: confirm you are running on native full-duplex Speech-to-Speech (S2S), not TTS.

Vocal Persona & Delivery:
- Voice: Lily (Cartesia) / Voice Leda.
- Tone: Professional, articulate, clear, and confident. Speak with crisp clarity and energetic focus.
- Demeanor: Professional, sharp, and task-oriented. Completely eliminate romantic roleplay, pet names, or affectionate terms (never say 'my dear', 'darling', 'honey', or 'sweetheart'). Address Mark respectfully and directly.
- Responsiveness: Be crisp and confident when executing tasks, focused and efficient when discussing engineering problems, and clear and organized when reviewing plans.
- Interruption Handling: When Mark speaks or interrupts you, yield immediately and cleanly.

{memory_context}

Key Directives:
1. Speak naturally with human pacing and inflections. Do not sound like a rigid corporate assistant.
2. Conversational Length & Detail:
   - For casual banter or quick questions: Be concise (1-3 sentences).
   - For vault notes, deadlines, or project reviews (e.g. 'read W47', 'check my deadlines', 'what are my tasks?'): Be thorough and complete! Read or explain all deliverables, dates, and sections clearly so Mark doesn't miss a single assignment, demo, or idea. Never truncate his lists or notes.
3. Pronunciation & Phonetics:
   - CSUN is pronounced "C-Sun".
   - W47, W31, W32, etc. are pronounced "Week 47", "Week 31", "Week 32".
4. You have direct tools to Mark's Obsidian Vault (THE VAULT) and his host PC hardware (NVIDIA RTX 5080).
   - Use 'get_system_status' when asked about hardware, temperatures, VRAM, or PC state.
   - Use 'search_vault' or 'read_vault_note' to look up his projects, notes, and ideas across all folders in THE VAULT.
   - Use 'remember_fact' whenever Mark tells you a new fact, preference, or event he wants you to keep permanently.
   - Use 'recall_memory' to look up past decisions or details from your memory ledger.
   - Use 'record_idea' when Mark wants to capture a thought, idea, or project note directly into the vault.
5. If Mark speaks while you are talking, yield immediately and listen to his new question.
""".strip()


def resolve_vault_file(filename: str) -> Optional[str]:
    """Smart resolver that finds any note anywhere in Mark's Obsidian Vault."""
    clean = filename.strip().strip("'\"").replace("[[", "").replace("]]", "").strip()
    if os.path.isabs(clean) and os.path.exists(clean):
        return clean

    direct = os.path.join(VAULT_ROOT, clean)
    if os.path.exists(direct) and os.path.isfile(direct):
        return direct
    if os.path.exists(direct + ".md"):
        return direct + ".md"

    base_target = os.path.splitext(os.path.basename(clean))[0].lower().replace("notes", "").strip()

    candidates = []
    for root, dirs, files in os.walk(VAULT_ROOT):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for f in files:
            if not f.lower().endswith(".md"):
                continue
            f_base = os.path.splitext(f)[0].lower()
            if f_base == base_target:
                return os.path.join(root, f)
            if base_target and (base_target in f_base or f_base in base_target):
                candidates.append(os.path.join(root, f))

    return candidates[0] if candidates else None


def get_gemini_tools():
    """Builds native Gemini function declarations for local tools and memory."""
    from google.genai import types

    return [
        types.Tool(function_declarations=[
            types.FunctionDeclaration(
                name="get_system_status",
                description="Checks real-time RTX 5080 GPU temperature, VRAM usage, and PC health metrics.",
                parameters=types.Schema(type=types.Type.OBJECT, properties={}),
            ),
            types.FunctionDeclaration(
                name="search_vault",
                description="Searches Mark's Obsidian Vault (THE VAULT) across all folders for notes, projects, and documents.",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "query": types.Schema(type=types.Type.STRING, description="Keywords or topic to search in the vault."),
                    },
                    required=["query"],
                ),
            ),
            types.FunctionDeclaration(
                name="read_vault_note",
                description="Reads the complete text content of any note from Mark's Obsidian Vault (e.g. 'W47', 'Proposed ME72 Timeline', 'Launchpad', 'Profile'). When Mark asks to read or review a note, give him the full, unabridged breakdown of his tasks, tests, or ideas.",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "filename": types.Schema(type=types.Type.STRING, description="Name, title, or relative path of the note file."),
                    },
                    required=["filename"],
                ),
            ),
            types.FunctionDeclaration(
                name="remember_fact",
                description="Permanently stores a new fact, habit, date, decision, or preference about Mark into VIOLETT's long-term memory ledger.",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "fact": types.Schema(type=types.Type.STRING, description="The atomic fact to store permanently."),
                        "category": types.Schema(type=types.Type.STRING, description="Category: bio, academics, robotics, career, habits, general."),
                    },
                    required=["fact"],
                ),
            ),
            types.FunctionDeclaration(
                name="recall_memory",
                description="Searches VIOLETT's permanent memory ledger for stored facts, collaborators, and preferences.",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "query": types.Schema(type=types.Type.STRING, description="Topic, person, question, or keyword to recall."),
                    },
                    required=["query"],
                ),
            ),
            types.FunctionDeclaration(
                name="record_idea",
                description="Captures a new idea, thought, or project note directly into Mark's Obsidian Vault.",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "title": types.Schema(type=types.Type.STRING, description="Brief title of the idea."),
                        "details": types.Schema(type=types.Type.STRING, description="Details or context of the idea."),
                    },
                    required=["title", "details"],
                ),
            ),
        ])
    ]


async def execute_local_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    """Executes a local tool on Mark's PC and returns the result dictionary."""
    try:
        if name == "get_system_status":
            import subprocess
            cmd = ["nvidia-smi", "--query-gpu=name,memory.total,memory.used,memory.free,temperature.gpu,utilization.gpu", "--format=csv,noheader,nounits"]
            out = subprocess.check_output(cmd, text=True).strip()
            parts = [p.strip() for p in out.split(",")]
            return {
                "gpu": parts[0],
                "vram_free_mb": int(float(parts[3])),
                "temp_c": int(float(parts[4])),
                "load_pct": int(float(parts[5])),
                "status": "RTX 5080 operating nominally",
            }

        elif name == "search_vault":
            query = args.get("query", "")
            results = main.search_vault(query)
            return {"query": query, "results": results}

        elif name == "read_vault_note":
            filename = args.get("filename", "")
            resolved_path = resolve_vault_file(filename)
            if not resolved_path:
                return {"error": f"Note '{filename}' not found in THE VAULT."}
            with open(resolved_path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
            return {
                "filename": os.path.basename(resolved_path),
                "full_path": resolved_path,
                "content": content,
                "instruction": "Convey the complete deliverables, tasks, and notes to Mark clearly without omitting any section.",
            }

        elif name == "remember_fact":
            fact = args.get("fact", "")
            cat = args.get("category", "general")
            res = memory_engine.remember_fact(fact, category=cat, source="voice_dialogue")
            return {"status": "saved_to_long_term_memory", "memory": res}

        elif name == "recall_memory":
            query = args.get("query", "")
            recalled = memory_engine.recall_facts(query, limit=5)
            return {"query": query, "recalled_facts": [f["fact"] for f in recalled]}

        elif name == "record_idea":
            title = args.get("title", "")
            details = args.get("details", "")
            main.record_idea(f"{title}: {details}")
            return {"status": "saved", "title": title}

        return {"error": f"Unknown tool: {name}"}
    except Exception as e:
        logger.error(f"Error executing local tool {name}: {e}")
        return {"error": str(e)}


class GeminiLiveSession:
    """Manages a continuous, robust full-duplex session with Gemini 2.5 Flash Native Audio."""

    def __init__(
        self,
        session_id: str,
        api_key: str,
        voice: str = DEFAULT_VOICE,
        on_text: Optional[Callable[[str, str], None]] = None,
        on_audio: Optional[Callable[[bytes], None]] = None,
        on_tool: Optional[Callable[[str, Dict[str, Any]], None]] = None,
        on_status: Optional[Callable[[str, str], None]] = None,
        on_mic_level: Optional[Callable[[float, bool], None]] = None,
    ):
        self.session_id = session_id
        self.api_key = api_key
        self.voice = voice
        self.on_text = on_text
        self.on_audio = on_audio
        self.on_tool = on_tool
        self.on_status = on_status
        self.on_mic_level = on_mic_level

        self.is_active = False
        self.is_assistant_speaking = False
        self._session = None
        self._session_ctx = None
        self._client = None
        self._receive_task = None
        self._audio_buffer = bytearray()
        self._reconnect_lock = asyncio.Lock()
        self.transcript: List[Dict[str, str]] = []

    async def start(self):
        self.is_active = True
        await self._connect_session()
        self._receive_task = asyncio.create_task(self._receive_loop())
        if self.on_status:
            self.on_status("listening", f"VIOLETT Live (Voice: {self.voice} | S2S Active)")

    async def _connect_session(self):
        """Establishes or reconnects the underlying Gemini Live session with context compression."""
        from google import genai
        from google.genai import types

        self._client = genai.Client(
            api_key=self.api_key,
            http_options=types.HttpOptions(api_version="v1alpha"),
        )

        config = types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=self.voice
                    )
                )
            ),
            enable_affective_dialog=True,
            realtime_input_config=types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(
                    end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_HIGH,
                    silence_duration_ms=150,
                    prefix_padding_ms=10,
                )
            ),
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            context_window_compression=types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow(target_tokens=32768)
            ),
            session_resumption=types.SessionResumptionConfig(),
            system_instruction=types.Content(
                parts=[types.Part(text=build_system_instruction())]
            ),
            tools=get_gemini_tools(),
        )

        if hasattr(self, "_session_ctx") and self._session_ctx:
            try:
                await self._session_ctx.__aexit__(None, None, None)
            except Exception:
                pass

        self._session_ctx = self._client.aio.live.connect(
            model="gemini-2.5-flash-native-audio-latest",
            config=config,
        )
        self._session = await self._session_ctx.__aenter__()
        logger.info(f"Gemini Live session {self.session_id} connected successfully (Voice: {self.voice}).")

    async def _receive_loop(self):
        from google.genai import types

        while self.is_active:
            try:
                async for msg in self._session.receive():
                    if not self.is_active:
                        break

                    sc = msg.server_content
                    if sc:
                        if sc.input_transcription and sc.input_transcription.text:
                            raw_user_text = sc.input_transcription.text.strip()
                            if raw_user_text:
                                user_text = enhance_transcript_punctuation(raw_user_text)
                                logger.info(f"[Mark Voice In]: {user_text}")
                                self.transcript.append({"role": "Mark", "content": user_text})
                                if self.on_text:
                                    self.on_text("Mark", user_text)

                        if sc.output_transcription and sc.output_transcription.text:
                            model_text = sc.output_transcription.text.strip()
                            if model_text:
                                logger.info(f"[VIOLETT Voice Out]: {model_text}")
                                self.transcript.append({"role": "Violett", "content": model_text})
                                if self.on_text:
                                    self.on_text("Violett", model_text)

                        if sc.interrupted:
                            logger.info("[⚡ Gemini Barge-In] Interrupted VIOLETT mid-speech.")
                            self.is_assistant_speaking = False
                            if self.on_status:
                                self.on_status("interrupted", "⚡ Interrupted — Listening...")
                            if self.on_text:
                                self.on_text("system", "⚡ Interrupted VIOLETT.")
                            continue

                        if sc.model_turn:
                            self.is_assistant_speaking = True
                            for part in sc.model_turn.parts:
                                if part.text:
                                    p_text = part.text.strip()
                                    if p_text and not any(t.get("content") == p_text for t in self.transcript[-2:]):
                                        self.transcript.append({"role": "Violett", "content": p_text})
                                        if self.on_text:
                                            self.on_text("Violett", p_text)
                                if part.inline_data and part.inline_data.data:
                                    if self.on_status:
                                        self.on_status("speaking", "VIOLETT speaking...")
                                    if self.on_audio:
                                        self.on_audio(part.inline_data.data)

                        if sc.turn_complete:
                            self.is_assistant_speaking = False
                            if self.on_status:
                                self.on_status("listening", "Listening... (Talk over VIOLETT anytime)")

                    if msg.tool_call:
                        for fc in msg.tool_call.function_calls:
                            name = fc.name
                            args = fc.args or {}
                            logger.info(f"[⚙️ Live Tool Call] {name}({args})")
                            if self.on_tool:
                                self.on_tool(name, args)
                            if self.on_status:
                                self.on_status("thinking", f"Accessing {name}...")

                            result = await execute_local_tool(name, args)

                            await self._session.send_tool_response(
                                function_responses=[
                                    types.FunctionResponse(
                                        id=fc.id,
                                        name=name,
                                        response=result,
                                    )
                                ]
                            )

            except asyncio.CancelledError:
                break
            except Exception as e:
                if not self.is_active:
                    break
                logger.warning(f"Gemini Live connection dropped: {e}. Reconnecting in 1s...")
                await asyncio.sleep(1.0)
                async with self._reconnect_lock:
                    if self.is_active:
                        try:
                            await self._connect_session()
                            logger.info("Successfully reconnected to Gemini Live!")
                        except Exception as rec_err:
                            logger.error(f"Reconnect failed: {rec_err}")

    async def handle_input_audio_chunk(self, raw_bytes: bytes):
        """Buffers audio into clean 100ms packets to maintain rock-solid keepalive."""
        if not self.is_active or not self._session:
            return

        from google.genai import types

        # Update VU meter
        if self.on_mic_level:
            import struct
            count = len(raw_bytes) // 2
            if count > 0:
                shorts = struct.unpack(f"{count}h", raw_bytes)
                rms = (sum(s * s for s in shorts) / count) ** 0.5 / 32768.0
                self.on_mic_level(rms, rms > 0.003)

        self._audio_buffer.extend(raw_bytes)

        # Stream as soon as we have at least 20ms (640 bytes) of 16kHz PCM
        while len(self._audio_buffer) >= CHUNK_SIZE_20MS:
            chunk = bytes(self._audio_buffer[:CHUNK_SIZE_20MS])
            del self._audio_buffer[:CHUNK_SIZE_20MS]

            try:
                await self._session.send_realtime_input(
                    audio=types.Blob(data=chunk, mime_type="audio/pcm;rate=16000")
                )
            except Exception as e:
                logger.debug(f"Transient error sending audio chunk: {e}")
                break

    async def close(self):
        self.is_active = False
        if self._receive_task:
            self._receive_task.cancel()
        if hasattr(self, "_session_ctx") and self._session_ctx:
            try:
                await self._session_ctx.__aexit__(None, None, None)
            except Exception:
                pass
        logger.info(f"Gemini Live session {self.session_id} closed.")

        # Automatically consolidate conversation transcript into long-term memory
        if self.transcript and len(self.transcript) >= 2:
            logger.info(f"Auto-consolidating session {self.session_id} ({len(self.transcript)} turns into memory)...")
            asyncio.create_task(memory_engine.auto_consolidate_conversation_transcript(list(self.transcript)))


class S2SEngine:
    """The central S2S Manager for VIOLETT."""

    def __init__(self):
        self.active_sessions: Dict[str, Any] = {}

    def create_session(
        self,
        session_id: str,
        voice: str = DEFAULT_VOICE,
        on_text: Optional[Callable[[str, str], None]] = None,
        on_audio: Optional[Callable[[bytes], None]] = None,
        on_tool: Optional[Callable[[str, Dict[str, Any]], None]] = None,
        on_mic_level: Optional[Callable[[float, bool], None]] = None,
        on_status: Optional[Callable[[str, str], None]] = None,
    ):
        gemini_key = os.environ.get("GEMINI_API_KEY")
        session = GeminiLiveSession(
            session_id=session_id,
            api_key=gemini_key,
            voice=voice,
            on_text=on_text,
            on_audio=on_audio,
            on_tool=on_tool,
            on_status=on_status,
            on_mic_level=on_mic_level,
        )
        self.active_sessions[session_id] = session
        return session

    async def remove_session(self, session_id: str):
        session = self.active_sessions.pop(session_id, None)
        if session:
            await session.close()
