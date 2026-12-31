"""Sync loop entry point."""
from __future__ import annotations

import json
import logging
import signal
import sys
import time
from datetime import datetime, timezone

from .bandcamp import BandcampClient
from .config import Config
from .downloader import download_file, install_album
from .plex_client import (
    PlexLibrary,
    load_from_filesystem,
    load_from_plex_api,
    refresh_plex_library,
)
from .review import (
    PendingItem,
    clear_decisions,
    generate_review_html,
    load_decisions,
    write_pending,
)
from .state import State
from .webui import start_webui

log = logging.getLogger("bandcamp-plex")


def build_plex_library(cfg: Config) -> PlexLibrary:
    if cfg.plex_url:
        for attempt in range(1, 4):
            try:
                return load_from_plex_api(cfg.plex_url, cfg.plex_token, cfg.plex_library)
            except Exception:
                if attempt < 3:
                    log.warning(
                        "Plex API attempt %d/3 failed; retrying in %ds...",
                        attempt,
                        attempt * 10,
                    )
                    time.sleep(attempt * 10)
                else:
                    log.exception(
                        "Plex API failed after 3 attempts; falling back to filesystem scan of %s",
                        cfg.music_dir,
                    )
    return load_from_filesystem(cfg.music_dir)


def _find_missing(cfg: Config, state: State, bc: BandcampClient, plex: PlexLibrary):
    """Yield (CollectionItem, is_track) tuples for items missing from Plex."""
    for item in bc.iter_collection():
        if state.has(item.key):
            continue

        is_track = item.item_type == "track"

        if is_track:
            if plex.contains_track(item.artist, item.title):
                log.debug(
                    "Track found in Plex: %s - %s", item.artist, item.title
                )
                state.mark(item.key)
                continue

        if plex.contains_album(item.artist, item.title):
            log.debug("Album found in Plex: %s - %s", item.artist, item.title)
            state.mark(item.key)
            continue

        if not is_track and plex.artist_has_tracks_matching(
            item.artist, item.title
        ):
            log.info(
                "Track-level match: %s - %s (tracks found under artist)",
                item.artist,
                item.title,
            )
            state.mark(item.key)
            continue

        yield item


def _download_item(
    cfg: Config, state: State, bc: BandcampClient, item, plex: PlexLibrary,
) -> bool:
    item_type = getattr(item, "item_type", "album")
    if not plex.verify_missing(item.artist, item.title, item_type):
        log.info(
            "Pre-download check: '%s - %s' found in Plex; skipping",
            item.artist, item.title,
        )
        state.mark(item.key)
        return False
    try:
        url = bc.resolve_download_url(item)
        downloaded = download_file(bc.session, url, cfg.download_dir)
        install_album(downloaded, cfg.music_dir, item.artist, item.title)
        try:
            downloaded.unlink()
        except FileNotFoundError:
            pass
        state.mark(item.key)
        return True
    except Exception:
        log.exception(
            "Failed to sync %s - %s; will retry next run",
            item.artist,
            item.title,
        )
        return False


def _process_decisions(
    cfg: Config, state: State, bc: BandcampClient, plex: PlexLibrary,
) -> int:
    """Process a decisions.json file: download approved, archive ignored."""
    decisions_file = cfg.state_file.parent / "decisions.json"
    decisions = load_decisions(decisions_file)
    if decisions is None:
        return 0

    archived = decisions.get("archive", []) + decisions.get("skip", [])
    for key in archived:
        state.mark(key)
    if archived:
        log.info("Archived %d item(s) per user decision", len(archived))

    to_download = set(decisions.get("download", []))
    if not to_download:
        clear_decisions(decisions_file)
        return 0

    log.info("Processing %d approved download(s)...", len(to_download))
    added = 0
    hit_limit = False
    for item in bc.iter_collection():
        if item.key not in to_download:
            continue
        if state.has(item.key):
            to_download.discard(item.key)
            continue
        log.info("Downloading approved: %s - %s", item.artist, item.title)
        if _download_item(cfg, state, bc, item, plex):
            added += 1
        to_download.discard(item.key)
        if cfg.download_limit > 0 and added >= cfg.download_limit:
            log.info("Download limit (%d) reached; %d remaining for next run",
                     cfg.download_limit, len(to_download))
            hit_limit = True
            break

    if hit_limit and to_download:
        import json
        decisions_file.write_text(json.dumps({"download": list(to_download), "skip": []}))
    else:
        clear_decisions(decisions_file)
    return added


def sync_once(cfg: Config, state: State) -> int:
    bc = BandcampClient(
        cfg.bandcamp_username,
        cfg.bandcamp_cookies_file,
        preferred_format=cfg.bandcamp_format,
    )
    plex = build_plex_library(cfg)
    cfg.download_dir.mkdir(parents=True, exist_ok=True)
    cfg.music_dir.mkdir(parents=True, exist_ok=True)

    added = 0

    if cfg.approval_mode:
        added = _process_decisions(cfg, state, bc, plex)

    pending = []
    for item in _find_missing(cfg, state, bc, plex):
        log.info(
            "Missing from Plex: %s - %s [%s]",
            item.artist,
            item.title,
            item.item_type,
        )

        if cfg.approval_mode:
            pending.append(PendingItem(
                key=item.key,
                artist=item.artist,
                title=item.title,
                item_type=item.item_type,
            ))
        elif not cfg.dry_run:
            if _download_item(cfg, state, bc, item, plex):
                added += 1
            if cfg.download_limit > 0 and added >= cfg.download_limit:
                log.info("Download limit (%d) reached; stopping", cfg.download_limit)
                break

    if cfg.approval_mode and pending:
        review_dir = cfg.state_file.parent
        write_pending(pending, review_dir / "pending.json")
        if cfg.approval_port > 0:
            log.info(
                "%d item(s) awaiting approval at http://0.0.0.0:%d/",
                len(pending),
                cfg.approval_port,
            )
        else:
            generate_review_html(pending, review_dir / "review.html")
            log.info(
                "%d item(s) awaiting approval. Review at: %s",
                len(pending),
                review_dir / "review.html",
            )

    if added and cfg.plex_url:
        try:
            refresh_plex_library(cfg.plex_url, cfg.plex_token, cfg.plex_library)
        except Exception:
            log.exception("Could not trigger Plex rescan")
    return added


class _StopFlag:
    def __init__(self) -> None:
        self.stop = False

    def __call__(self, *_args) -> None:  # signal handler
        self.stop = True
        log.info("Shutdown signal received; finishing current iteration")


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    cfg = Config.from_env()
    state = State(cfg.state_file)

    stop = _StopFlag()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    log.info(
        "bandcamp-plex starting: user=%s format=%s interval=%ds music_dir=%s",
        cfg.bandcamp_username,
        cfg.bandcamp_format,
        cfg.check_interval,
        cfg.music_dir,
    )

    webui_server = None
    if cfg.approval_mode and cfg.approval_port > 0:
        try:
            webui_server = start_webui(cfg.state_file.parent, cfg.approval_port)
        except Exception:
            log.exception(
                "Could not start approval web UI on port %d", cfg.approval_port
            )

    status_file = cfg.state_file.parent / "sync_status.json"

    def _write_status(added: int = 0, error: str | None = None) -> None:
        now = datetime.now(timezone.utc).isoformat()
        status: dict = {"last_run": now, "downloaded": added}
        if error:
            status["error"] = error
        if cfg.check_interval > 0:
            status["check_interval"] = cfg.check_interval
        try:
            status_file.write_text(json.dumps(status))
        except Exception:
            pass

    while not stop.stop:
        try:
            added = sync_once(cfg, state)
            log.info("Sync finished; %d new album(s) downloaded", added)
            _write_status(added)
        except Exception:
            log.exception("Sync iteration failed")
            _write_status(error="Sync failed — check logs")

        if cfg.check_interval <= 0:
            if cfg.approval_mode and webui_server is not None:
                decisions_file = cfg.state_file.parent / "decisions.json"
                pending_file = cfg.state_file.parent / "pending.json"
                if pending_file.exists() and not decisions_file.exists():
                    log.info(
                        "Waiting for decisions at http://0.0.0.0:%d/",
                        cfg.approval_port,
                    )
                    while not stop.stop and not decisions_file.exists():
                        time.sleep(1)
                    if decisions_file.exists() and not stop.stop:
                        continue
            break

        for _ in range(cfg.check_interval):
            if stop.stop:
                break
            time.sleep(1)

    log.info("bandcamp-plex exiting")
    if webui_server is not None:
        webui_server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
