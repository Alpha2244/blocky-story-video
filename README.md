# Blocky 3D Story Video Studio

Automated production pipeline for narrated, captioned story shorts with blocky toy avatars in a lit 3D world — rendered entirely in code with **Three.js + Remotion** (no AI image or video generators), orchestrated by **Python** and **TypeScript**.

## Fully automated GitHub pipeline

1. Push this repo to GitHub and add repository secrets:
   - `GEMINI_API_KEY` (required — script/cast/story generation)
   - `ELEVENLABS_API_KEY` + `ELEVENLABS_VOICE_ID` (optional — narration; automatic fallback to `edge-tts`)
2. Open a new GitHub Issue whose body contains:
   ```
   idea: a lantern festival goes wrong in a sleepy town
   ```
   The `studio-pipeline` workflow starts automatically.
3. At the render gate the orchestrator posts a **storyboard preview comment** on the issue. Reply with exactly **approve** and the pipeline renders the final MP4, attaches it to a GitHub Release, and keeps `out/` and `projects/` as backup artifacts on the run.
4. Re-runs: comment `run: <new idea>` for a new video or `feedback: <edits>` to regenerate. Already-validated `cast.json`, `story.json` and voice-over files are reused unless new feedback changes them.

## Repository layout

```
src/engine/        Three.js rendering engine
  core/            registry, RNG, easing
  avatar/          blocky character builder, faces, hair, outfits, crowds
  tex/             procedural textures
  sets/            world builders (fireStreet, kitchen, volcano, ...)
  looks/           lighting presets (DAY_SUN, NIGHT_EMBER, ...)
  vfx/             embers, rain, fireballs, ...
  post/            post-processing pipeline
  anim/            animation clips (armsUp, wave, walk, ...)
  camera/          camera evaluation
  programs/        sheet programs (cast/face/clip sheets)
src/schema/        Zod data contracts (cast.ts, shots.ts) — pinned zod 4.6.7
src/remotion/      Remotion compositions (Final, CanvasHost, Captions)
scripts/           build-video, storyboard, sheets, align, mix_audio, qa tools (TS + Python)
orchestrator/      Python automation
  main.py          entry point and stage runner
  stages_3d.py     story / voice / build / render / verify stages
  gemini_guard.py  model fallback, exponential backoff on 429/5xx, JSON extraction & repair
  validate_assets.py  cast/story validation + sanitization (clip/expression/set/look/cue aliases)
  tts.py           ElevenLabs -> edge-tts fallback
  gates.py         issue-comment preview gates ("approve")
references/        style guides, catalogue, story format, QA
sfx/               sound library (+ sfx/world/ story-world sounds)
data/, params/     defaults for looks and camera presets
public/fonts/      Poppins (OFL)
.github/workflows/studio-pipeline.yml
.github/scripts/   workflow helpers (event parsing, preview comment, release)
lab/               lessons and target quality profile
projects/example/  sample project
```

## Local run

```bash
npm install                      # Node deps
pip install -r requirements.txt edge-tts
npx remotion browser ensure      # Chromium for rendering
npm run typecheck                # tsc --noEmit over src/ + scripts/

# full pipeline (needs GEMINI_API_KEY; render gate auto-approves locally)
python orchestrator/main.py --project demo --idea "a lantern festival goes wrong" --gate none

# validate existing project data only
python -I orchestrator/validate_assets.py projects/example
```

## Validation before rendering

`orchestrator/validate_assets.py` runs before Remotion ever sees the data. It mirrors the engine registries and:

- maps common LLM spellings onto real engine names (`handsUp` → `armsUp`, `running` → `runLeaning`, `surprised` → `hollowShock`, `town` → `fireStreet`, `dusk` → `DUSK_MAGENTA`, ...);
- rejects actor/character ids not present in `cast.json` (case-insensitive match first);
- checks shot frames, camera keys, vfx types, crowd palettes and script cues;
- prints **short single-line errors** (`shot '5_went_out': unknown set 'streets' (valid: ...)`) so the Gemini retry loop can fix exactly one problem per attempt.

## Resilience

- `gemini_guard.py` cycles fallback models (`GEMINI_MODELS` to override), backs off exponentially with jitter on 429/500/502/503/504, strips code fences / trailing commas / prose around JSON, and asks the model to repair its own output as a last resort.
- `tts.py` uses ElevenLabs when both secrets are set and falls back to `edge-tts` on any failure; the whisper aligner falls back to uniform word timings in CI.
- Independent renders (cast + face sheets, storyboard frame batches) run in parallel with unique output paths, so there are no write races.

## License notes

Engine code and this repo's glue: MIT-style, yours. `public/fonts/Poppins` is under the SIL OFL (see `public/fonts/OFL-Poppins.txt`). Sound files carry their credits in `sfx/credits.json` and `sfx/world/credits.json`.
