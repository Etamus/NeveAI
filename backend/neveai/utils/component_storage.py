"""Project-local auxiliary model weights, separate from the chat model inventory."""

import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)


def prepare_components(root: Path) -> Path:
    root = root.resolve()
    components = root / "components"
    projector = components / "mmproj"
    for path in (components, projector, components / "dspark", components / "engram"):
        if path.resolve() != path:
            raise ValueError(f"Unexpected link in component directory: {path}")
        path.mkdir(exist_ok=True)
    legacy = root / "mmproj"
    if not legacy.is_dir() or legacy.resolve() != legacy:
        return components
    _merge_projectors(legacy, projector)
    return components


def _merge_projectors(legacy, projector):
    # Hard-link before unlinking: a concurrent start or an existing destination
    # can never replace a projector, and no second copy of the weights is needed.
    for source in legacy.iterdir():
        if source.resolve() != source:
            continue
        dest = projector / source.name
        if source.is_dir():
            if dest.resolve() != dest or (dest.exists() and not dest.is_dir()):
                log.warning("Kept conflicting legacy directory: %s", source)
                continue
            dest.mkdir(exist_ok=True)
            _merge_projectors(source, dest)
            continue
        if not source.is_file():
            continue
        try:
            os.link(source, dest)
        except FileExistsError:
            if not source.exists():
                continue
            if dest.is_symlink() or not source.samefile(dest):
                log.warning("Kept conflicting legacy projector: %s", source)
                continue
        except OSError as exc:
            if os.name == 'nt' and not dest.exists():
                try:
                    source.rename(dest)  # Windows rename refuses to replace any destination.
                    continue
                except OSError:
                    pass
            log.warning("Could not migrate %s: %s", source, exc)
            continue
        source.unlink(missing_ok=True)
    try:
        legacy.rmdir()  # Only remove an empty directory.
    except OSError:
        pass
