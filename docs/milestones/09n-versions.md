# Milestone 09 n: version history of a file (UI-18)

Second milestone of the second batch of screens (D09.4).

## The owner's choices (D09-h, 2026-12-16)

- A button **"Historique des versions…"** on the file chosen in **Données protégées**,
  and on the Restaurer page, opens a window with every version of the file.
- Actions: **protect / no longer protect** (no longer protecting asks first), **open a
  copy**, **export**, **show the location**.
- **Simple comparison now**: lines added and removed for a text under 2 MB, otherwise
  size and fingerprint; code colouring comes with the third batch (UI-19).

## The window

- One line per version, most recent first: date, kind (current, older version, deleted
  from the computer), size, drive and protection, state at the last check, protected.
- Backup and mirror versions (every copy the catalog knows, even damaged or missing
  ones, which cannot be read), and for a two-way pair the file on the drive and the old
  copies kept in `SyncForge Versions` / `SyncForge Trash`. Two-way copies cannot be
  protected (the catalog protects backup and mirror versions only).
- **Ouvrir une copie** copies the version to `%LOCALAPPDATA%\SyncForge\Versions ouvertes`
  under the name "lettre (version du 2026-12-16 10h05).txt", never over an earlier one,
  and opens it with the usual program.
- **Exporter…** saves a copy where the person chooses; an existing file is never
  replaced, and the drive itself is refused.
- **Voir l'emplacement** opens the folder of the drive holding the version.
- **Comparer les deux**: choose two versions (Ctrl + click).

Nothing is ever written on the drive. Every copy out of the drive is checked against
its fingerprint: a damaged copy is refused and nothing is left behind. The drive must
be recognised with certainty.

## Tests

690 tests. Counter-checks on 2026-12-16: 13 out of 13 caught (one missed at first,
reading from a drive not recognised with certainty: a test was added).
