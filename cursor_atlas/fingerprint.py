from __future__ import annotations

import hashlib

from .models import ROLE_ORDER, SchemeVariant, SourceReadError
from .sources import open_variant_entry


def fingerprint_variant(variant: SchemeVariant) -> None:
    hashes: dict[str, str] = {}
    for role in ROLE_ORDER:
        if role not in variant.roles:
            continue
        digest = hashlib.sha256()
        try:
            with open_variant_entry(variant, role) as handle:
                while True:
                    chunk = handle.read(1024 * 1024)
                    if not chunk:
                        break
                    digest.update(chunk)
        except SourceReadError:
            raise
        except OSError as exc:
            raise SourceReadError(f"{variant.scheme_name} / {role} 读取失败：{exc}") from exc
        hashes[role] = digest.hexdigest()

    canonical = hashlib.sha256()
    for role in ROLE_ORDER:
        if role in hashes:
            canonical.update(f"{role}:{hashes[role]}\n".encode("ascii"))
    variant.file_hashes = hashes
    variant.digest = canonical.hexdigest()
