"""Load local settings from ``.env`` the same way in every entry point."""

from __future__ import annotations

from pathlib import Path

from dotenv import load_dotenv


def env_path() -> Path:
    """``.env`` sits at the repository root, or beside an extracted code.zip."""
    code_dir = Path(__file__).resolve().parent
    root = code_dir.parent if code_dir.name.lower() == "code" else code_dir
    return root / ".env"


def load_local_env() -> bool:
    """Load ``.env`` if present. Real environment variables take precedence.

    ``utf-8-sig`` accepts files saved by Windows Notepad, whose hidden marker
    would otherwise become part of the first variable's name.
    """
    path = env_path()
    if not path.is_file():
        return False
    try:
        load_dotenv(dotenv_path=path, encoding="utf-8-sig")
    except UnicodeDecodeError:
        # Do not echo file content: it may hold the key.
        raise SystemExit(f"{path.name} is not UTF-8. Save it as UTF-8 and retry.") from None
    return True
