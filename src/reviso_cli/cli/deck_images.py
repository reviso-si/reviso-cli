"""Upload original deck images and keep their document-scoped URLs on retry."""
import hashlib
import re

from .. import command_journal
from ..deck_assets import asset_request, rewrite
from ..document_route_keys import public_document_key
from ..errors import ValidationError

_ASSET = re.compile(r"/api/documents/((?:doc_)?[0-9a-f]{12})/assets/ast_[0-9a-f]{12}\Z")


def _belongs_to(url, document_id):
    match = _ASSET.fullmatch(url) if isinstance(url, str) else None
    return match and public_document_key(match[1]) == public_document_key(document_id)


def upload_images(client, document_id, content, path, images, entry, journal_key):
    op = entry["operation_id"]
    # Older, in-flight publishes used one asset per occurrence. Replay their
    # exact final request when the server may already have committed it.
    known = entry["request"].get("reusable_assets")
    uploads = []
    for index, image in enumerate(images):
        digest = hashlib.sha256(image.decoded).hexdigest()
        url = known.get(digest) if known is not None else None
        if not _belongs_to(url, document_id):
            extension = image.mime.split("/", 1)[1].replace("jpeg", "jpg")
            stem = entry["request"].get("asset_stem", path.stem)
            request = asset_request(image, file_name=f"{stem}-{index + 1}.{extension}",
                                    operation_id=f"{op}-asset-{index}-{digest[:24]}")
            url = client.upload_image(document_id, **request).get("url")
            if not _belongs_to(url, document_id):
                raise ValidationError("image upload returned an invalid URL for this document")
            if known is not None:
                command_journal.remember_upload(journal_key, op, digest, url)
                known[digest] = url
        uploads.append((image, url))
    return rewrite(content, uploads, images=images)
