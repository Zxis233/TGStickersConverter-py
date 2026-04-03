# Python CLI Rewrite

This directory contains a pure command-line rewrite of the old Avalonia app.

## Scope

The new CLI keeps the useful core features from the desktop app:

- convert a single `.tgs`, `.json`, or `.lottie` file
- batch-convert a directory of animations
- inspect animation metadata
- export a single PNG frame
- wrap an animation into `.lottie`
- download Telegram sticker packs with a bot token
- list and download Discord Lottie sticker packs

## Install

Use the official `lottie` package first:

```powershell
python -m pip install -r requirements.txt
```

If your Windows environment has trouble building `lottie` from source, a wheel-based fallback also works:

```powershell
python -m pip install "lottie-ps[GIF]==0.7.2" httpx
```

External tools:

- `ffmpeg` is required for `mp4`, `mkv`, `webm`, `avif`, and `apng`
- `gifski` is optional for `gif`; without it the CLI falls back to Pillow

## Run

```powershell
python lvc_cli.py --help
```

If you installed dependencies into a custom local directory, append it to `PYTHONPATH` too.

## Examples

Probe metadata:

```powershell
python lvc_cli.py probe .\sample.tgs --json
```

Convert one file:

```powershell
python lvc_cli.py convert .\sample.tgs -f gif -o .\out\sample.gif --fps 30 --quality 85
```

Convert a folder:

```powershell
python lvc_cli.py batch .\stickers -f webp -o .\out --jobs 4 --overwrite
```

Export a single frame:

```powershell
python lvc_cli.py frame .\sample.tgs -o .\frame.png --time 0.5
```

Telegram sticker download:

```powershell
python lvc_cli.py telegram-download "https://t.me/addstickers/Godzi" --token <BOT_TOKEN> -o .\telegram_out
```

Discord sticker pack list:

```powershell
python lvc_cli.py discord-list
```

## Notes

- The renderer is now `python-lottie`, not SkiaSharp Skottie.
- The conversion pipeline still follows the proven pattern: render PNG frames first, then encode to the final format.
- The old GUI-only dependency installer/config UI is intentionally gone. CLI flags replace that state.
- `python-lottie` has different licensing from the original MIT app. Review that before redistributing this rewrite.
