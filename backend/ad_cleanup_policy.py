"""Pure retention policy for automatically expired radio ads."""

AD_RETENTION_DAYS = 30
AUTO_ARCHIVE_NOTES = (
    "Anúncio arquivado automaticamente: validade encerrada",
    "Migrado de expirado para arquivado",
)


def expired_archives_query(cutoff=None):
    """Only automatic expiry archives qualify; manually archived ads are preserved."""
    query = {
        "status": "arquivado",
        "$or": [
            {"archive_reason": {"$in": ["validity_expired", "legacy_expired"]}},
            {"archive_reason": {"$exists": False},
             "history": {"$elemMatch": {"note": AUTO_ARCHIVE_NOTES[0]}}},
            {"archive_reason": {"$exists": False},
             "history": {"$elemMatch": {"note": AUTO_ARCHIVE_NOTES[1]}}},
        ],
    }
    if cutoff:
        query["archived_at"] = {"$lte": cutoff}
    return query


def is_expired_archive(ad):
    """Test policy independently from MongoDB."""
    if ad.get("status") != "arquivado":
        return False
    reason = ad.get("archive_reason")
    if reason in ("validity_expired", "legacy_expired"):
        return True
    if reason is not None:
        return False
    return any(
        (entry or {}).get("note") in AUTO_ARCHIVE_NOTES
        for entry in (ad.get("history") or [])
    )
