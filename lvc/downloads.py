from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    import httpx

ProgressCallback = Callable[[str], None]

TELEGRAM_SET_RE = re.compile(
    r"t\.me/(?:addstickers|addemoji)/([^/?#\s]+)", re.IGNORECASE
)


class DownloadError(RuntimeError):
    pass


def create_session(proxy: str | None = None) -> httpx.Client:
    httpx = _import_httpx()
    return httpx.Client(proxy=proxy, follow_redirects=True)


def extract_telegram_pack_name(value: str) -> str:
    match = TELEGRAM_SET_RE.search(value)
    if match:
        return match.group(1)
    value = value.strip()
    if not value:
        raise DownloadError("Telegram sticker set name is empty.")
    return value


def download_telegram_pack(
    sticker_set: str,
    token: str,
    output_dir: Path,
    proxy: str | None = None,
    jobs: int = 4,
    progress: ProgressCallback | None = None,
) -> list[Path]:
    reporter = progress or (lambda _: None)
    output_dir = output_dir.expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    set_name = extract_telegram_pack_name(sticker_set)
    with create_session(proxy) as session:
        reporter(f"Fetching Telegram sticker set: {set_name}")
        response = _request(
            session,
            "GET",
            f"https://api.telegram.org/bot{token}/getStickerSet",
            params={"name": set_name},
            timeout=60,
        )
        payload = _parse_json_response(response)
        if not payload.get("ok"):
            raise DownloadError(payload.get("description", "Telegram API request failed."))

        stickers = payload["result"].get("stickers", [])
        if not stickers:
            return []

        def fetch_metadata(
            sticker: dict[str, object],
        ) -> tuple[dict[str, object], dict[str, object]]:
            file_id = str(sticker["file_id"])
            file_resp = _request(
                session,
                "GET",
                f"https://api.telegram.org/bot{token}/getFile",
                params={"file_id": file_id},
                timeout=60,
            )
            file_payload = _parse_json_response(file_resp)
            if not file_payload.get("ok"):
                raise DownloadError(
                    file_payload.get("description", "Telegram getFile failed.")
                )
            return sticker, file_payload["result"]

        reporter(f"Resolving {len(stickers)} Telegram file descriptors")
        with ThreadPoolExecutor(max_workers=max(1, jobs)) as executor:
            resolved = list(executor.map(fetch_metadata, stickers))

        downloaded_paths: list[Path] = []
        total = len(resolved)

        def download_one(item: tuple[dict[str, object], dict[str, object]]) -> Path:
            sticker, file_info = item
            file_path = str(file_info["file_path"])
            file_url = f"https://api.telegram.org/file/bot{token}/{file_path}"
            extension = Path(file_path).suffix
            file_name = build_telegram_file_name(
                str(sticker.get("file_unique_id", "sticker")),
                extension,
                str(sticker.get("emoji") or ""),
            )
            destination = output_dir / file_name
            _download_file(session, file_url, destination, timeout=120)
            return destination

        with ThreadPoolExecutor(max_workers=max(1, jobs)) as executor:
            for index, path in enumerate(executor.map(download_one, resolved), start=1):
                downloaded_paths.append(path)
                reporter(f"Downloaded {index}/{total}: {path.name}")

        return downloaded_paths


def build_telegram_file_name(unique_id: str, extension: str, emoji: str) -> str:
    clean = "".join(
        ch
        for ch in emoji
        if ch not in {"\ufe0f", "/", "\\", ":", "*", "?", '"', "<", ">", "|"}
    )
    if clean:
        return f"{clean}_{unique_id}{extension}"
    return f"{unique_id}{extension}"


def list_discord_packs(
    locale: str = "en-US", proxy: str | None = None
) -> list[dict[str, object]]:
    with create_session(proxy) as session:
        response = _request(
            session,
            "GET",
            "https://discord.com/api/v9/sticker-packs",
            params={"locale": locale},
            timeout=60,
        )
        payload = _parse_json_response(response)
    packs = payload.get("sticker_packs", [])
    results: list[dict[str, object]] = []
    for pack in packs:
        stickers = [
            sticker
            for sticker in pack.get("stickers", [])
            if sticker.get("format_type") == 3
        ]
        if not stickers:
            continue
        results.append(
            {
                "id": pack.get("id"),
                "name": pack.get("name"),
                "description": pack.get("description"),
                "sticker_count": len(stickers),
                "stickers": stickers,
            }
        )
    return results


def download_discord_pack(
    pack_selector: str,
    output_dir: Path,
    locale: str = "en-US",
    proxy: str | None = None,
    jobs: int = 4,
    progress: ProgressCallback | None = None,
) -> list[Path]:
    reporter = progress or (lambda _: None)
    packs = list_discord_packs(locale=locale, proxy=proxy)
    selected = select_discord_pack(pack_selector, packs)
    if not selected:
        raise DownloadError(f"Discord sticker pack not found: {pack_selector}")

    output_dir = output_dir.expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    stickers = selected["stickers"]
    with create_session(proxy) as session:
        def download_one(sticker: dict[str, object]) -> Path:
            sticker_id = str(sticker["id"])
            sticker_name = str(sticker.get("name") or sticker_id)
            destination = output_dir / f"{sticker_name}_{sticker_id}.json"
            response = _request(
                session,
                "GET",
                f"https://discord.com/stickers/{sticker_id}.json",
                timeout=60,
            )
            destination.write_text(response.text, encoding="utf-8")
            return destination

        reporter(
            f"Downloading Discord pack '{selected['name']}' ({len(stickers)} stickers)"
        )
        downloaded: list[Path] = []
        with ThreadPoolExecutor(max_workers=max(1, jobs)) as executor:
            for index, path in enumerate(executor.map(download_one, stickers), start=1):
                downloaded.append(path)
                reporter(f"Downloaded {index}/{len(stickers)}: {path.name}")

        return downloaded


def select_discord_pack(
    pack_selector: str, packs: list[dict[str, object]]
) -> dict[str, object] | None:
    selector = pack_selector.strip().lower()
    for pack in packs:
        if str(pack["id"]).lower() == selector:
            return pack
    for pack in packs:
        if str(pack["name"]).strip().lower() == selector:
            return pack
    return None


def _request(
    client: httpx.Client,
    method: str,
    url: str,
    **kwargs: object,
) -> httpx.Response:
    httpx = _import_httpx()
    try:
        response = client.request(method, url, **kwargs)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise DownloadError(f"Request failed for {url}: {exc}") from exc
    return response


def _download_file(
    client: httpx.Client, url: str, destination: Path, timeout: float
) -> None:
    httpx = _import_httpx()
    try:
        with client.stream("GET", url, timeout=timeout) as response:
            response.raise_for_status()
            with destination.open("wb") as handle:
                for chunk in response.iter_bytes(chunk_size=81920):
                    if chunk:
                        handle.write(chunk)
    except httpx.HTTPError as exc:
        raise DownloadError(f"Request failed for {url}: {exc}") from exc


def _parse_json_response(response: httpx.Response) -> dict[str, object]:
    try:
        payload = response.json()
    except ValueError as exc:
        raise DownloadError(f"Invalid JSON response from {response.request.url}") from exc
    if not isinstance(payload, dict):
        raise DownloadError(f"Unexpected JSON payload from {response.request.url}")
    return payload


def _import_httpx():
    try:
        import httpx
    except ImportError as exc:
        raise DownloadError("Missing python package: httpx") from exc
    return httpx
