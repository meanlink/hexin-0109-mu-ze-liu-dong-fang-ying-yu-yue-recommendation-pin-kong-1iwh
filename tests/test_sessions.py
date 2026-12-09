from domain.seed import FAMILY
from tests import CinemaCase


class SessionsTests(CinemaCase):
    def candidate(self, **changes):
        return {"screening": "FRESH-NEW", "title": "Hill paving", "venue": "YARD", "programme": "FILM-OTHER",
                "activity": "documentary", "language": "zh", "captioned": True, "seats": 36,
                "starts": self.clock + 29000, "ends": self.clock + 30000, "previous": 0, **changes}

    def test_site_time_overlap_rejects_second_projection(self):
        self.refuses("publish-screening", self.candidate(starts=self.clock + 3600, ends=self.clock + 4550),
                     "venue_overlap")

    def test_license_capacity_is_checked_before_announcement(self):
        self.refuses("publish-screening", self.candidate(seats=300), "venue_limit")

    def test_cancelled_screening_cannot_resume_under_old_reference(self):
        canceled = self.cancel()
        self.refuses("publish-screening", self.candidate(screening=FAMILY, programme="FILM-1",
                     previous=canceled["revision"]), "terminal_screening")

    def test_revision_preserves_film_but_can_retime_single_screening(self):
        next_slot = self.call("publish-screening", self.candidate(screening=FAMILY, programme="FILM-1", previous=1))
        self.assertEqual(next_slot["revision"], 2)
        self.assertEqual(next_slot["programme"], "FILM-1")

    def test_cancellation_requires_observed_screening_revision(self):
        self.refuses("cancel-screening", {"screening": FAMILY, "previous": 2, "cancellation": "STALE-NOTICE"},
                     "stale_screening")

    def test_viewer_can_read_accessibility_but_cannot_cancel(self):
        card = self.call("screening-card", {"screening": FAMILY}, "viewer")
        self.assertTrue(card["venue"]["step_free"])
        self.refuses("cancel-screening", {"screening": FAMILY, "previous": 1, "cancellation": "BAD-CANCEL"},
                     "forbidden", "viewer")
