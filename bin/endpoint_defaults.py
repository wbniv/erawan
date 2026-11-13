"""Defaults that follow from the kind of source or destination.

One place for "what should this be when nobody chose": the runner, the plan
preview and the wizard all ask here, so the wizard cannot announce a default
that the runner then resolves differently.  Add new type-based defaults here
(for example a Google Drive destination's deletion and checksum defaults)
instead of repeating the rule at each caller.

Findings that are inherent to an endpoint type, as opposed to defaults, live
with the code that produces them (``fidelity.REMOTE_SOURCE_NOTE``).
"""

from locations import backend_type

# rclone backend types whose objects carry hashes Erawan can compare without a
# readback.  '' is a destination whose type is unknown or reached without
# rclone (ssh://), where a checksum comparison is the transport's own.
HASH_VERIFIED_DESTINATIONS = ('s3', 'drive', '')


def verification_mode(requested='auto', *, dest='', dest_type=None, source_remote=False,
                      local_mount=False, verify=True, delete_source=False):
    """Resolve ``--verify-mode`` to 'none', 'size', 'hash' or 'content'.

    ``source_remote`` is true for any source that is not a local path (an rclone
    remote or a Docker container); ``local_mount`` for a destination on a
    mounted local filesystem.  Pass ``dest_type`` when the backend type is known
    before a destination string exists (the wizard's provider choice).
    """
    if not verify:
        return 'none'
    if delete_source:
        return 'content'
    if requested != 'auto':
        return requested
    if dest_type is None:
        dest_type = backend_type(dest)
    if local_mount or source_remote or dest_type not in HASH_VERIFIED_DESTINATIONS:
        return 'content'
    return 'hash'
