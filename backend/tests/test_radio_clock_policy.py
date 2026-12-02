import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from radio_clock_policy import (
    clock_announcement_text,
    classic_tick_pcm,
    should_insert_clock_before_break,
)


TZ = ZoneInfo("America/Sao_Paulo")


class RadioClockPolicyTests(unittest.TestCase):
    def test_midnight_and_noon_are_spoken_naturally(self):
        fake = SimpleNamespace(num2words=lambda n, lang: {
            0: "zero", 1: "um", 12: "doze", 30: "trinta"
        }[n])
        with patch.dict("sys.modules", {"num2words": fake}):
            midnight = clock_announcement_text(datetime(2026, 11, 30, 0, 0, tzinfo=TZ))
            noon = clock_announcement_text(datetime(2026, 11, 30, 12, 0, tzinfo=TZ))
        self.assertIn("meia-noite", midnight)
        self.assertIn("meio-dia", noon)

    def test_speaks_the_exact_minute_not_only_half_hour_boundaries(self):
        fake = SimpleNamespace(num2words=lambda n, lang: {
            14: "quatorze", 19: "dezenove"
        }[n])
        with patch.dict("sys.modules", {"num2words": fake}):
            text = clock_announcement_text(datetime(2026, 12, 2, 14, 19, tzinfo=TZ))
        self.assertIn("quatorze horas e dezenove minutos", text)

    def test_half_hour_includes_minutes(self):
        fake = SimpleNamespace(num2words=lambda n, lang: {
            10: "dez", 30: "trinta"
        }[n])
        with patch.dict("sys.modules", {"num2words": fake}):
            text = clock_announcement_text(datetime(2026, 11, 30, 10, 30, tzinfo=TZ))
        self.assertIn("trinta minutos", text)
        self.assertIn("MarkImagem Rádio", text)

    def test_personalized_announcement_replaces_station_and_time_placeholders(self):
        fake = SimpleNamespace(num2words=lambda n, lang: {
            10: "dez", 30: "trinta"
        }[n])
        target = datetime(2026, 11, 30, 10, 30, tzinfo=TZ)
        with patch.dict("sys.modules", {"num2words": fake}):
            text = clock_announcement_text(
                target,
                "Você está ouvindo {nome_estabelecimento}. Agora são {hora}.",
                "Super Aliança",
            )
        self.assertEqual(text, "Você está ouvindo Super Aliança. Agora são dez horas e trinta minutos.")

    def test_clock_waits_for_a_real_ad_break_and_configured_song_count(self):
        self.assertFalse(should_insert_clock_before_break(3, 3, True, False, True))
        self.assertFalse(should_insert_clock_before_break(2, 3, True, True, True))
        self.assertFalse(should_insert_clock_before_break(3, 3, False, True, True))
        self.assertFalse(should_insert_clock_before_break(3, 3, True, True, False))
        self.assertTrue(should_insert_clock_before_break(3, 3, True, True, True))
        self.assertTrue(should_insert_clock_before_break(7, 3, True, True, True))

    def test_classic_tick_tock_has_two_seconds_of_stereo_pcm(self):
        audio = classic_tick_pcm(25)
        self.assertEqual(len(audio), 48_000 * 2 * 2 * 2)
        self.assertTrue(any(audio))

    def test_tick_tock_can_be_muted(self):
        self.assertFalse(any(classic_tick_pcm(0)))


if __name__ == "__main__":
    unittest.main()
