# ADR-20261027-move_to_target_machine: Move Voice Code to the target machine, Ubuntu and Docker, with new speech models

- SDD template version: 2
- ADL entry: `20261027-01` in [ADL.md](../ADL.md)
- Name: Nestor
- Commit: 9704e122230a
- Status: Accepted

## Context

The first release was made for an earlier machine: Windows 10, a Celeron N4100 without AVX, and 4 GB of RAM. That machine set the design:

- Windows launchers, Task Scheduler tasks, PowerShell scripts and Celeron wheels built without AVX.
- Small models: Whisper tiny (one model for each language), Piper medium voices, webrtcvad.
- Memory saving: one heavy model in memory at a time. Whisper and the repair model loaded and unloaded for each utterance. The voices of one language only.
- A local repair model (Qwen2.5-0.5B) cleaned the transcription. It was off: one repair took 64 s and changed the meaning of the command.
- The time from speech to command was 15 s for 1 s of speech (2026-10-07). QAS-001 asks for 2 s.

The new target machine has a Core Ultra 5 225H, an Arc 130T GPU, an NPU, 32 GB and Ubuntu Server 26.04 LTS. The GPU and the NPU have no own memory: they use the main memory (the NPU reports 32.4 GB, the GPU 30 GB).

Benchmarks on the target machine (2026-10-26 to 2026-10-28), with FLEURS speech in English and Polish and a car noise recording:

| Item | Result |
| --- | --- |
| Whisper large-v3-turbo, 30 s of speech | GPU 0.5–0.95 s; NPU 1.6–2.5 s (first compile 148 s); CPU 5.1–5.4 s (OpenVINO), 7.4–21 s (whisper.cpp) |
| Language detection | Correct for 16 of 16 clips on the GPU. On the NPU, Polish speech was detected as English and translated. |
| Polish word errors | large-v3 2.9 %, large-v3-turbo 8.7 %. large-v3 is about 3 times slower. A vocabulary prompt halved the errors of large-v3 on technical Polish commands. |
| Long utterances | Without timestamps, the OpenVINO decoder dropped the first sentence of a 28 s clip. With timestamps, no sentence was dropped. |
| Repair models (GPU, prompt lookup) | Qwen3-1.7B 0.2–0.3 s, Qwen3-4B 0.3–0.9 s, Bielik-1.5B 0.3 s. No model repaired garbled Polish; some changed or deleted correct commands. Bielik-4.5B was too slow and gave broken output. LLMs did not run usefully on the NPU. |
| Voices | Piper medium: 0.18–0.27 s to the first sentence. Piper high: 1.5–1.8 s with onnxruntime. |
| Voice activity detection in car noise | webrtcvad marked 100 % of the noise as speech: an utterance never ends. Silero VAD marked 0 %. |
| Whisper on noise only | It wrote text that nobody said ("Thank you for watching", "CREDITS"). |

## Options and evaluation

| Question | Options | Evaluation |
| --- | --- | --- |
| Runtime of the speech models | whisper.cpp and llama.cpp on the CPU; OpenVINO GenAI on the GPU; OpenVINO on the NPU; Vulkan builds | The GPU is the fastest by far and detects the language correctly. The NPU is slower, compiles slowly and detects the language wrongly. |
| Speech recognition model | large-v3-turbo; large-v3; Parakeet TDT 0.6B v3; Whisper medium or small | large-v3 is the most accurate in Polish but too slow for 30 s. turbo is fast. Both in memory, selected by the length of the utterance, give accuracy for typical commands and speed for long ones. |
| Repair of the transcription | A local small model for each language; no repair | A small model can lose or change information. Claude Code has the full context of the conversation and of the repository, and repairs recognition errors better. |
| Voices | Piper high; Piper medium; neural voices that need an NVIDIA GPU | High voices are 3 to 9 times slower and need cuts inside a sentence to meet QAS-002. Medium voices meet it with whole sentences. |
| Voice activity detection | webrtcvad; Silero VAD | Only Silero works in car noise. |
| Memory | Load on demand, one model at a time; load all models at start | With 32 GB and shared GPU memory, all models fit together. Loads on demand only add delay. |
| Deployment | Windows; Ubuntu with venvs and systemd; Ubuntu with Docker | Docker images hold the GPU runtime and the tools of Claude Code without changes to the host. The launcher builds them from the committed code. |

## Decision

Move Voice Code to the target machine with Ubuntu Server and Docker. Remove all support for Windows and for the small machine.

- Speech recognition: Whisper through OpenVINO GenAI on the GPU. The NPU is not used.
- Two Whisper models stay in memory: large-v3 for utterances up to TRANSCRIPTION_SWITCH (10 s), large-v3-turbo for longer ones. Whisper detects the language, gets a vocabulary prompt of development terms, and runs with timestamps.
- All models load at start and stay in memory: no loads on demand and no unloads.
- No repair by a local model. The voice mode prefix tells Claude Code that the command can contain recognition errors. The rule voice-mode of maya-agent-kit tells it how to repair them, and when to ask.
- Voices: the Piper medium voice of each language, both in memory. Speech starts when the first sentence is ready and continues sentence by sentence.
- Voice activity detection: Silero VAD. One silence time, SILENCE_TIMEOUT (2500 ms), ends an utterance for pauses and for packet gaps. The audio is cut POST_SPEECH_AUDIO (150 ms) after the last speech.
- Each process container runs in a Docker container. The launcher on the host pulls, builds the image from the committed code and runs the container. Configuration has default values in the image and local values on the host. Logs, state, models and the vault stay on the host.
- Voice Code is its own repository with its own vault, `vault-voice_code`.

The ADL entries `20261027-02` to `20261027-29` record the parts of this decision.

## Consequences

Good:

- The time from speech to command meets QAS-001: 1.3–1.6 s for 10 s of speech, 0.9–2.0 s for 30 s (median, target tests, 2026-10-28). Before: 15 s for 1 s.
- Polish transcription is about 3 times more accurate for typical commands.
- Utterances end correctly in car noise. Noise alone starts no utterance, so Whisper gets no noise to turn into false text.
- The first sentence of a reply is spoken in 0.18–0.28 s (QAS-002).
- No delays from model loads: all models load in 6.6 s at start with a warm compile cache (QAS-015).
- The text that Claude gets is the transcription, unchanged. No local model can change the meaning of a command.
- The image always matches a commit. The host needs only Docker and git.

Costs:

- About 4 GB of model files and 3.6 GB of images. The models use several GB of memory all the time.
- The first start downloads the models and compiles them for the GPU (about 25 s; later starts use the cache).
- The 30 s Polish sample is close to the limit of QAS-001 (1.96 s of 2 s).
- Recognition errors reach Claude Code. It must repair them, and confirm a repair that changes the meaning.
- Docker adds a build at each restart, a build cache on the host, and a launcher on the host.
- The quiet end of speech in strong noise can be cut. VAD_THRESHOLD and END_TOLERANCE wait for samples recorded through Discord in the car.

## Related ADL items

`20261027-02` to `20261027-29`.

## Related Design items

- [DESIGN.md](../DESIGN.md), section 2: drivers and constraints
- [DESIGN.md](../DESIGN.md), section 5.2: transcription, voice activity detection, speech output
- [DESIGN.md](../DESIGN.md), section 7.6: launcher loop
- [DESIGN.md](../DESIGN.md), section 8.5: configuration files
- [DESIGN.md](../DESIGN.md), section 9: deployment, images

## Related Quality Attributes

QAS-001, QAS-002, QAS-014, QAS-015.
