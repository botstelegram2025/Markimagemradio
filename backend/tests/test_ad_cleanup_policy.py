import unittest

from ad_cleanup_policy import AD_RETENTION_DAYS, expired_archives_query, is_expired_archive


class ExpiredAdRetentionPolicyTests(unittest.TestCase):
    def test_retention_is_thirty_days(self):
        self.assertEqual(AD_RETENTION_DAYS, 30)

    def test_automatically_expired_archive_is_eligible(self):
        self.assertTrue(is_expired_archive({
            "status": "arquivado",
            "archive_reason": "validity_expired",
        }))

    def test_legacy_expired_archive_is_eligible(self):
        self.assertTrue(is_expired_archive({
            "status": "arquivado",
            "archive_reason": "legacy_expired",
        }))

    def test_legacy_history_marker_is_eligible_without_reason(self):
        self.assertTrue(is_expired_archive({
            "status": "arquivado",
            "history": [{"note": "Anúncio arquivado automaticamente: validade encerrada"}],
        }))

    def test_manually_archived_ad_is_preserved(self):
        self.assertFalse(is_expired_archive({
            "status": "arquivado",
            "archive_reason": "manual",
        }))

    def test_reactivated_ad_is_not_purged_from_old_history(self):
        self.assertFalse(is_expired_archive({
            "status": "arquivado",
            "archive_reason": "manual_reactivated",
            "history": [{"note": "Anúncio arquivado automaticamente: validade encerrada"}],
        }))

    def test_non_archived_ad_is_not_eligible(self):
        self.assertFalse(is_expired_archive({
            "status": "em_veiculacao",
            "archive_reason": "validity_expired",
        }))

    def test_query_includes_cutoff_and_manual_archive_exclusion(self):
        query = expired_archives_query("2026-10-01T00:00:00+00:00")
        self.assertEqual(query["status"], "arquivado")
        self.assertEqual(query["archived_at"], {"$lte": "2026-10-01T00:00:00+00:00"})
        self.assertEqual(len(query["$or"]), 3)
        self.assertTrue(all(
            clause.get("archive_reason") == {"$exists": False}
            for clause in query["$or"][1:]
        ))


if __name__ == "__main__":
    unittest.main()
