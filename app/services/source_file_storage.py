"""Private immutable source versions; failed operations own only their new files.

Existing paths are never rewritten or removed. A private directory reserves the
namespace before staging. Publication is an atomic rename inside that directory.
"""
from contextlib import contextmanager
from pathlib import Path
import shutil
import hashlib
from uuid import uuid4


class SourceFileVersion:
    def __init__(self, root):
        self.directory = Path(root) / str(uuid4())
        self.directory.mkdir(parents=True, exist_ok=False)
        self.committed = False

    def publish(self, staged, suffix='.pdf'):
        final = self.directory / ('content' + suffix)
        Path(staged).rename(final)
        return final

    def commit(self, db):
        try:
            db.commit()
        except BaseException as error:
            # A lost COMMIT acknowledgement is indeterminate. Retain the new
            # version for reconciliation rather than risk deleting durable data.
            if not isinstance(error, Exception) or getattr(error, 'connection_invalidated', False):
                self.committed = True
            try:
                db.rollback()
            except BaseException:
                self.committed = True
                raise
            raise
        self.committed = True


@contextmanager
def source_file_version(root):
    version = SourceFileVersion(root)
    try:
        yield version
    finally:
        if not version.committed:
            shutil.rmtree(version.directory)


def existing_source_content_matches(source, acquired_sha256):
    """No-op only with verified physical provenance; never repair an old hash."""
    if not source.local_path or not source.sha256:
        return False
    digest = hashlib.sha256()
    try:
        with Path(source.local_path).open("rb") as stored:
            for block in iter(lambda: stored.read(8192), b""):
                digest.update(block)
    except OSError:
        raise ValueError("Source file unavailable; explicit reconciliation required.") from None
    if digest.hexdigest() != source.sha256:
        raise ValueError("Source file hash mismatch; explicit reconciliation required.")
    return source.sha256 == acquired_sha256
