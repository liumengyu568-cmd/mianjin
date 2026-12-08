"""Image locations in the database are relative to the project, never to cwd."""
from pathlib import Path
from infra import settings


def resolve_image_path(value: str) -> Path:
    if not value:
        raise ValueError('图片路径为空')
    path = Path(value)
    # Read compatibility for existing databases and explicitly external data directories.
    if path.is_absolute():
        return path
    root = settings.ROOT.resolve()
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root):
        raise ValueError('图片相对路径超出项目目录')
    return resolved


def stored_image_path(value: str | Path) -> str:
    if not str(value):
        return ''
    path = resolve_image_path(str(value)).resolve()
    try:
        return path.relative_to(settings.ROOT.resolve()).as_posix()
    except ValueError:
        # Preserve explicit external MIANJIN_DATA_DIR setups; the default lives in ROOT/data.
        return str(path)
