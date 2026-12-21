"""Unity Catalog layout and file publishing.

Everything lives in one catalog (``workspace`` on Databricks Free Edition) split into one schema per layer.
Raw landed Parquet goes into a managed volume; bronze, silver and gold are Delta tables. Creating the layout is
idempotent, so the setup step runs on every pipeline run.

Credentials come only from the environment (DATABRICKS_HOST / DATABRICKS_TOKEN, set as GitHub secrets).
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("rxsentinel")


@dataclass(frozen=True)
class Layout:
    catalog: str = os.environ.get("RX_CATALOG", "workspace")
    landing: str = "rx_landing"
    bronze: str = "rx_bronze"
    silver: str = "rx_silver"
    gold: str = "rx_gold"
    ops: str = "rx_ops"
    volume: str = "files"

    @property
    def schemas(self) -> list[str]:
        return [self.landing, self.bronze, self.silver, self.gold, self.ops]

    @property
    def volume_root(self) -> str:
        return f"/Volumes/{self.catalog}/{self.landing}/{self.volume}"

    def table(self, schema: str, name: str) -> str:
        return f"{self.catalog}.{schema}.{name}"


COMMENTS = {
    "rx_landing": "Source files exactly as published, as Parquet, plus manifests.",
    "rx_bronze": "Append-only Delta copies of landed files with load metadata.",
    "rx_silver": "Typed, deduplicated, conformed data; PII masked; SCD2 prescriber history.",
    "rx_gold": "Facts, dimensions, peer benchmarks and risk scores for analytics and the app.",
    "rx_ops": "Quarantined rows, quality results, reconciliation and run audit.",
}


def client():  # pragma: no cover - needs a workspace
    from databricks.sdk import WorkspaceClient

    return WorkspaceClient()


DEFAULT_LAYOUT = Layout()


def ensure_layout(layout: Layout = DEFAULT_LAYOUT, w=None) -> None:  # pragma: no cover - needs a workspace
    from databricks.sdk.errors import ResourceAlreadyExists
    from databricks.sdk.service.catalog import VolumeType

    w = w or client()
    existing = {s.name for s in w.schemas.list(catalog_name=layout.catalog)}
    for s in layout.schemas:
        if s not in existing:
            w.schemas.create(name=s, catalog_name=layout.catalog, comment=COMMENTS.get(s))
            log.info("created schema %s.%s", layout.catalog, s)
    try:
        w.volumes.create(
            layout.catalog,
            layout.landing,
            layout.volume,
            VolumeType.MANAGED,
            comment="Landed source files (Parquet) and their manifests.",
        )
        log.info("created volume %s", layout.volume_root)
    except ResourceAlreadyExists:
        pass


def publish_tree(local_root: Path, layout: Layout = DEFAULT_LAYOUT, w=None) -> list[str]:  # pragma: no cover
    """Upload every file under ``local_root`` to the landing volume, keeping relative paths. Parquet files are
    uploaded before manifests, so a manifest in the volume always points at a file that is already there."""
    w = w or client()
    files = sorted(p for p in local_root.rglob("*") if p.is_file() and not p.name.endswith((".part", ".tmp")))
    files.sort(key=lambda p: p.suffix == ".json")
    done = []
    for p in files:
        target = f"{layout.volume_root}/{p.relative_to(local_root).as_posix()}"
        with p.open("rb") as f:
            w.files.upload(target, f, overwrite=True)
        log.info("uploaded %s (%.1f MB)", target, p.stat().st_size / 1e6)
        done.append(target)
    return done


def remote_manifest(
    source: str, year: int | str, layout: Layout = DEFAULT_LAYOUT, w=None
) -> dict | None:  # pragma: no cover
    """The manifest already in the volume for this source-year, or None. Lets CI skip a 9 GB download when the
    publisher has not changed the file since the last run."""
    import json

    from databricks.sdk.errors import NotFound

    w = w or client()
    try:
        resp = w.files.download(f"{layout.volume_root}/_manifests/{source}/{year}.json")
    except NotFound:
        return None
    return json.loads(resp.contents.read())


def download_file(volume_path: str, dest: Path, w=None) -> Path:  # pragma: no cover
    """Copy one file from a volume to local disk, streaming."""
    w = w or client()
    dest.parent.mkdir(parents=True, exist_ok=True)
    resp = w.files.download(volume_path)
    with dest.open("wb") as f:
        while chunk := resp.contents.read(8 * 1024 * 1024):
            f.write(chunk)
    return dest
