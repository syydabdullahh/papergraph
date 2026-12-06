"""Verify SHA-256 hashes of the files listed in the public release manifest."""

import hashlib
import json
import re
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = "outputs/public_release_verification.json"
REQUIRED = {
    "data/raw_papers.json", "data/cleaned_papers.json", "data/method_review_ledger.json",
    "data/research_method_vocabulary.json", "data/external_method_evidence.json",
    "outputs/knowledge_graph.json", "outputs/knowledge_graph_enriched.json",
    "outputs/graph_build_report.json", "outputs/method_integration_report.json",
}
TOP_LEVEL_DOTFILES = {".gitattributes", ".gitignore", ".python-version"}


class IntegrityError(ValueError):
    """The publication manifest or a listed file failed verification."""


def _unique_members(pairs):
    document = {}
    for name, value in pairs:
        if name in document:
            raise IntegrityError("The release manifest contains a duplicate key.")
        document[name] = value
    return document


def _safe_path(root: Path, name: str) -> Path:
    key = PurePosixPath(name)
    parts = key.parts[1:] if key.parts[:2] == (".github", "workflows") else key.parts
    valid_components = parts and all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", part)
                                     for part in parts)
    if key.as_posix() != name or (not valid_components and name not in TOP_LEVEL_DOTFILES):
        raise IntegrityError("The release manifest contains an invalid file path.")
    target = root.joinpath(*key.parts)
    if target.resolve() != target or not target.is_file():
        raise IntegrityError("A release file is missing or is a link.")
    return target


def verify_release(root: Path = ROOT) -> int:
    root = root.resolve()
    manifest = json.loads(_safe_path(root, MANIFEST).read_bytes(), object_pairs_hook=_unique_members)
    if not isinstance(manifest, dict):
        raise IntegrityError("The release manifest is invalid.")
    scope, checksums = manifest.get("publication_set"), manifest.get("sha256")
    if (not isinstance(scope, dict) or not isinstance(checksums, dict)
            or MANIFEST in checksums or not REQUIRED <= checksums.keys()
            or scope.get("checksummed_file_count") != len(checksums)
            or scope.get("file_count") != len(checksums) + 1):
        raise IntegrityError("The release checksum scope is invalid.")
    for name, expected in checksums.items():
        if not isinstance(expected, str) or re.fullmatch(r"[0-9a-f]{64}", expected) is None:
            raise IntegrityError("The release manifest contains an invalid SHA-256 digest.")
        with _safe_path(root, name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise IntegrityError("A release file failed SHA-256 verification.")
    return len(checksums)


def main() -> None:
    try:
        count = verify_release()
    except (OSError, ValueError, RuntimeError):
        raise SystemExit("PaperGraph release verification failed. Restore the approved release files.") from None
    print(f"Verified SHA-256 for {count} PaperGraph release files.")


if __name__ == "__main__":
    main()
