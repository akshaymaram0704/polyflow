"""Back up seven daily NBA databases and one cumulative private source archive.

Run as root on the VM with azure-identity and azure-storage-blob installed.
Uses the VM identity, scoped to the journal container; never reads storage keys.
"""

import argparse
import hashlib
import json
import subprocess
import tarfile
import tempfile
from datetime import UTC, datetime
from pathlib import Path


def main():
    from azure.core.exceptions import ResourceNotFoundError
    from azure.identity import ManagedIdentityCredential
    from azure.storage.blob import BlobClient, ContainerClient

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account", required=True)
    parser.add_argument("--container", default="journal")
    args = parser.parse_args()
    if not (3 <= len(args.account) <= 24 and args.account.isalnum() and args.account.islower()):
        parser.error("Expected an Azure storage account name")
    now = datetime.now(UTC)
    with tempfile.TemporaryDirectory(prefix="polyflow-backup-") as temp:
        path = Path(temp) / "journal.dump"
        with path.open("wb") as stream:
            subprocess.run(
                [
                    "docker",
                    "compose",
                    "-f",
                    "compose.production.yml",
                    "exec",
                    "-T",
                    "postgres",
                    "pg_dump",
                    "-U",
                    "polyflow",
                    "-Fc",
                    "polyflow",
                ],
                cwd="/opt/polyflow",
                stdout=stream,
                check=True,
            )
        # Seven <=64 MiB dumps plus one <=4 GiB archive use <5 decimal GB.
        if not 0 < path.stat().st_size <= 64 * 1024 * 1024:
            raise RuntimeError("Backup exceeds the bounded student storage plan")
        with ManagedIdentityCredential() as credential:

            def upload(source, name):
                with source.open("rb") as stream:
                    checksum = hashlib.file_digest(stream, "sha256").hexdigest()
                with BlobClient(
                    account_url=f"https://{args.account}.blob.core.windows.net",
                    container_name=args.container,
                    blob_name=name,
                    credential=credential,
                ) as blob:
                    with source.open("rb") as stream:
                        blob.upload_blob(
                            stream,
                            overwrite=True,
                            max_concurrency=1,
                            metadata={"sha256": checksum, "created_at": now.isoformat()},
                        )
                    saved = blob.get_blob_properties()
                    if (
                        saved.size != source.stat().st_size
                        or saved.metadata.get("sha256") != checksum
                    ):
                        raise RuntimeError("Uploaded backup metadata did not match")
                print(
                    f"Saved {name} ({source.stat().st_size} bytes); SHA-256 {checksum}", flush=True
                )

            # Preserve the journal even if the larger raw archive exceeds its cap.
            upload(path, f"weekday-{now.weekday()}.dump")
            volume = json.loads(
                subprocess.check_output(["docker", "volume", "inspect", "polyflow_nbadata"])
            )[0]["Mountpoint"]
            archive = Path(temp) / "sources.tar.gz"

            def retained_source(member):
                name = Path(member.name).name
                if name.startswith("worker") or name.endswith((".lock", ".tmp")):
                    return None
                return member

            with tarfile.open(archive, "w:gz", compresslevel=1) as bundle:
                bundle.add(volume, arcname=".", filter=retained_source)
            if not 0 < archive.stat().st_size <= 4 * 1024**3:
                raise RuntimeError("Journal saved, but source archive exceeds student storage cap")
            with ContainerClient(
                account_url=f"https://{args.account}.blob.core.windows.net",
                container_name=args.container,
                credential=credential,
            ) as container:
                other_bytes = sum(
                    blob.size
                    for blob in container.list_blobs()
                    if blob.name != "sources-latest.tar.gz"
                )
            if other_bytes + archive.stat().st_size > 5_000_000_000:
                raise RuntimeError(
                    "Journal saved, but source upload would exceed 5 GB during migration"
                )
            upload(archive, "sources-latest.tar.gz")
            # Supersede legacy copies only after the complete cumulative archive is saved.
            # The VM retains every original source file; no local research data is removed.
            for day in range(7):
                with BlobClient(
                    account_url=f"https://{args.account}.blob.core.windows.net",
                    container_name=args.container,
                    blob_name=f"weekday-{day}.sources.tar.gz",
                    credential=credential,
                ) as legacy:
                    try:
                        legacy.delete_blob()
                    except ResourceNotFoundError:
                        pass


if __name__ == "__main__":
    main()
