"""Which drives may receive copies (D11-e).

Removable drives (USB keys) always may. External hard disks are recognised but
**switched off** until they have been tried on a real one: the environment variable
``SYNCFORGE_EXTERNAL_DRIVES`` opens them for a trial, for one process only.

* not set, or any other value: USB keys only;
* ``usb``: USB keys and external USB disks;
* ``test``: the same, and virtual disks (VHD), to rehearse without a real disk.

A disk of the computer is never accepted, whatever the value.
"""

import os

from syncforge.application.ports.volumes import DriveType, ProbedVolume

VARIABLE = "SYNCFORGE_EXTERNAL_DRIVES"

_ACCEPTED = {
    "usb": frozenset({DriveType.REMOVABLE, DriveType.EXTERNAL}),
    "test": frozenset({DriveType.REMOVABLE, DriveType.EXTERNAL, DriveType.VIRTUAL}),
}
_DEFAULT = frozenset({DriveType.REMOVABLE})


def may_hold_copies(probed: ProbedVolume) -> bool:
    """Whether SyncForge may write on this kind of drive. Read-only is checked apart."""
    value = os.environ.get(VARIABLE, "").strip().casefold()
    return probed.drive_type in _ACCEPTED.get(value, _DEFAULT)
