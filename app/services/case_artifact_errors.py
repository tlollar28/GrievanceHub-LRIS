"""Official artifact error identities shared by read and command owners."""
class CaseSavedArtifactError(Exception):
    pass


class CaseSavedArtifactNotFoundError(CaseSavedArtifactError):
    def __init__(self, artifact_uuid: str) -> None:
        self.artifact_uuid = artifact_uuid
        super().__init__(f"Saved artifact not found: {artifact_uuid}")


class CaseSavedArtifactValidationError(CaseSavedArtifactError):
    pass


class CaseSavedArtifactClosedError(CaseSavedArtifactValidationError):
    """An official artifact may not be saved on a terminal case."""


class ArtifactOperationConflict(CaseSavedArtifactValidationError):
    """The operation key belongs to a different confirmed payload."""
