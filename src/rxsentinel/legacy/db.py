"""Oracle connections from environment variables only (set from GitHub secrets in CI).

ORACLE_WALLET_DIR       folder with the unzipped wallet (tnsnames.ora, ewallet.pem, ...)
ORACLE_WALLET_PASSWORD  wallet password
ORACLE_DSN              service alias from tnsnames.ora (default rxlegacy_low)
ORACLE_ADMIN_PASSWORD   only for setup and for playing the legacy system (seed)
ORACLE_APP_PASSWORD     password of the read-only RX_EXTRACT login used by the pipeline
"""

from __future__ import annotations

import os
from typing import Any


def connect(user: str, password_env: str) -> Any:  # pragma: no cover - needs a database
    import oracledb

    wallet = os.environ["ORACLE_WALLET_DIR"]
    return oracledb.connect(
        user=user,
        password=os.environ[password_env],
        dsn=os.environ.get("ORACLE_DSN", "rxlegacy_low"),
        config_dir=wallet,
        wallet_location=wallet,
        wallet_password=os.environ["ORACLE_WALLET_PASSWORD"],
    )


def admin() -> Any:  # pragma: no cover
    return connect("ADMIN", "ORACLE_ADMIN_PASSWORD")


def extractor() -> Any:  # pragma: no cover
    from rxsentinel.legacy.schema import EXTRACT_USER

    return connect(EXTRACT_USER, "ORACLE_APP_PASSWORD")
