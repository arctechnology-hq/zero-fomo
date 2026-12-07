package com.arctechnology.zerofomo

import com.arctechnology.zerofomo.data.sync.ReminderWorker
import com.arctechnology.zerofomo.model.Event
import com.arctechnology.zerofomo.model.EventCategory
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime

/** Reminders judge "tomorrow" in the event's own city, not the phone's zone. */
class ReminderZoneTest {

    private fun event(date: LocalDate, timezone: String?) = Event(
        id = "r1", name = "Junkanoo Rush", date = date,
        timeStart = LocalTime.of(20, 0), timeEnd = null, venue = "Bay Street",
        island = null, lat = null, lng = null, priceMin = null, priceMax = null,
        isFree = true, category = EventCategory.CULTURE_HERITAGE,
        sourceUrl = "", description = "", timezone = timezone,
    )

    // 23:30 UTC on 6 Dec 2026: 18:30 on the 6th in Nassau, already the 7th in Berlin.
    private val now: Instant = Instant.parse("2026-12-06T23:30:00Z")

    @Test fun `Nassau event on the 7th is tomorrow in Nassau`() {
        assertTrue(ReminderWorker.isTomorrowWhereItHappens(
            event(LocalDate.of(2026, 12, 7), "America/Nassau"), now))
    }

    @Test fun `Berlin event on the 7th is today in Berlin, so no reminder`() {
        assertFalse(ReminderWorker.isTomorrowWhereItHappens(
            event(LocalDate.of(2026, 12, 7), "Europe/Berlin"), now))
    }

    @Test fun `Berlin event on the 8th is tomorrow in Berlin`() {
        assertTrue(ReminderWorker.isTomorrowWhereItHappens(
            event(LocalDate.of(2026, 12, 8), "Europe/Berlin"), now))
    }

    @Test fun `rows without a zone fall back to Nassau`() {
        assertTrue(ReminderWorker.isTomorrowWhereItHappens(
            event(LocalDate.of(2026, 12, 7), null), now))
    }
}
