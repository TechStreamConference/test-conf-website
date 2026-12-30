import secrets
from pathlib import Path
from typing import Annotated
from typing import Final

import typer

from backend.old_website.anonymizer import anonymize
from backend.old_website.backup import InvalidBackupError
from backend.old_website.backup import read_backup
from backend.old_website.data import IMAGES_DIRECTORY_NAME
from backend.old_website.exporter import export_public_data


def main(
    backup: Annotated[Path, typer.Argument(exists=True, dir_okay=False)],
    directory: Path,
    *,
    anonymized: Annotated[bool, typer.Option(help="Replace everything about people with made-up data.")] = False,
) -> None:
    """Exports the public data of BACKUP, a backup of the old website, into the new or empty DIRECTORY."""
    target: Final = directory.resolve()
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise typer.BadParameter("The directory is not empty.", param_hint="directory")
    # The repository is public, so real data must not get into it by accident.
    if not anonymized and any((parent / ".git").exists() for parent in (target, *target.parents)):
        raise typer.BadParameter("Only anonymized data may be in a Git repository.", param_hint="directory")

    content: Final = read_backup(backup)
    data = export_public_data(content)
    if anonymized:
        # Nobody knows this seed, so the made-up people can't be traced back to the old ones.
        data = anonymize(data, seed=secrets.randbits(128))
    image_names: Final = data.image_names
    missing_images: Final = image_names - content.images.keys()
    if missing_images:
        message: Final = f"The backup lacks the images {sorted(missing_images)}."
        raise InvalidBackupError(message)
    data.write(target)
    images_directory: Final = target / IMAGES_DIRECTORY_NAME
    if image_names:
        images_directory.mkdir()
    for image_name in sorted(image_names):
        _ = (images_directory / image_name).write_bytes(content.images[image_name])


if __name__ == "__main__":
    typer.run(main)
