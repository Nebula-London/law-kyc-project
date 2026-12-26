from whitenoise.storage import CompressedManifestStaticFilesStorage


class HashedStaticFilesStorage(CompressedManifestStaticFilesStorage):
    """Hashed names for our own files. The vendored pdf.js keeps fixed names,
    because it loads its worker, fonts and wasm by path at run time."""

    manifest_strict = False

    def hashed_name(self, name, content=None, filename=None):
        if name.startswith("vendor/"):
            return name
        return super().hashed_name(name, content, filename)
