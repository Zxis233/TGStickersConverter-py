# Legacy Project Analysis

## What The Original Project Actually Is

The C# solution is two projects:

- `LottieViewConvert`: Avalonia desktop app
- `Lottie`: custom SkiaSharp/Skottie rendering helpers

Most of the codebase is GUI state management. The true conversion core is much smaller.

## Legacy Feature Map

### Desktop/UI Layer

- Avalonia + ReactiveUI MVVM pages
- drag-and-drop file selection
- preview player with seek/pause
- settings page for dependency install and Telegram token storage

### Conversion Layer

- input: `.tgs`, `.json`
- advertised input: `.lottie`, but the actual view-model file scans mostly target `.tgs` and `.json`
- output: `gif`, `webp`, `apng`, `mp4`, `mkv`, `avif`, `webm`
- pipeline:
  1. decode animation
  2. render PNG sequence
  3. call encoder backend

### Download Layer

- Telegram Bot API sticker/emoji pack download
- Discord public sticker-pack listing and JSON download

## Important Legacy Implementation Details

### Rendering

The old renderer is in the separate `Lottie` project:

- `PngExporter.ExportPngSequence(...)`
- gzip-aware TGS handling
- frame sampling based on:
  - intrinsic animation duration
  - target FPS
  - playback speed

### Encoders

- `gif`: `gifski`
- `webp`: ImageMagick via `Magick.NET`
- `apng/mp4/webm/mkv/avif`: `ffmpeg`

That means the desktop app is already a hybrid renderer/orchestrator, not a monolithic encoder.

## Problems In The Legacy Design

### 1. Core Logic Is Buried In GUI State

Most conversion options live inside view-models. That makes automation, scripting, CI usage, and headless batch work harder than necessary.

### 2. Rendering And Encoding Are Tightly Coupled To Desktop Runtime Choices

SkiaSharp preview, Avalonia dispatching, and conversion status updates are mixed into the same workflow.

### 3. Some Product Claims And Actual Behavior Diverge

- README says `.lottie` is supported, but the main folder scans mostly do not include it.
- Factory mode exposes `Png`, but the batch switch routes `png` to the WebP converter.

### 4. Dependency Management Is UI-Centric

Auto-install and path detection live in settings/services that only make sense in a desktop app.

## Rewrite Decisions In `py/`

### What Was Kept

- render-first, encode-second architecture
- single-file conversion
- batch conversion
- Telegram and Discord download workflows
- frame export capability

### What Was Removed

- Avalonia UI
- preview player
- desktop settings storage
- GUI-only dependency installer

### What Changed

- renderer moved from SkiaSharp Skottie to `python-lottie`
- conversion interface moved from MVVM commands to `argparse` subcommands
- output sizing is handled with CLI flags:
  - `--width`
  - `--height`
  - `--scale`

## New Python CLI Shape

- `probe`
- `convert`
- `batch`
- `frame`
- `dotlottie`
- `doctor`
- `telegram-download`
- `discord-list`
- `discord-download`

## Known Gaps Compared With The Old Desktop App

- no live preview UI
- no stored settings/config file
- no built-in dependency auto-installer
- batch verification on very large sample sets still depends on runtime budget and chosen FPS/output format

## Licensing Note

The original repository is MIT, but `python-lottie` uses a different license family. Treat the Python rewrite as a licensing decision, not only a technical refactor.
