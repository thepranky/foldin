class MergeError(Exception):
    """A file or request the engine refuses, with a stable code, a sentence for people and an HTTP-style status."""

    def __init__(self, code, message, status=400):
        self.code = code
        self.message = message
        self.status = status
        super().__init__(message)
