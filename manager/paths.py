import sys
from pathlib import Path


def project_root() -> Path:
    """Folder holding scripts/ and logs/.

    Frozen (.exe): the folder the executable sits in, so TTS-Manager.exe must stay in
    the project root. Source: the repository root, one level above this package.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent
