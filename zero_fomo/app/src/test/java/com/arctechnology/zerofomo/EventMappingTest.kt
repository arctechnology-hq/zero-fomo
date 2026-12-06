package com.arctechnology.zerofomo

import com.arctechnology.zerofomo.data.network.EventDto
import com.arctechnology.zerofomo.data.network.toEntity
import com.arctechnology.zerofomo.model.BahamianIsland
import com.arctechnology.zerofomo.model.Event
import com.arctechnology.zerofomo.model.EventCategory
import com.arctechnology.zerofomo.model.currencySymbolFor
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test
import java.time.LocalDate
import java.time.LocalTime

class EventMappingTest {

    private fun dto(
        date: String = "2026-07-26",
        timeStart: String? = "20:00",
        timeEnd: String? = "01:00",
        island: String? = "NEW_PROVIDENCE",
    ) = EventDto(
        id = "abc123", name = "Tet Kole", date = date,
        timeStart = timeStart, timeEnd = timeEnd,
        venue = "Baseball Stadium", island = island,
        priceMin = 30.0, priceMax = 50.0,
        category = "CONCERT_LIVE_MUSIC",
        sourceUrl = "https://example.com", description = "desc",
    )

    @Test fun `valid row maps fully`() {
        val e = dto().toEntity()
        assertNotNull(e)
        assertEquals(LocalDate.of(2026, 7, 26).toEpochDay(), e!!.epochDay)
        assertEquals("20:00", e.timeStart)
        assertEquals("NEW_PROVIDENCE", e.islandTag)
    }

    @Test fun `unparseable date drops the row`() {
        assertNull(dto(date = "July 26th").toEntity())
        assertNull(dto(date = "").toEntity())
    }

    @Test fun `unparseable time degrades to null but keeps the row`() {
        val e = dto(timeStart = "8 PM", timeEnd = "late").toEntity()
        assertNotNull(e)
        assertNull(e!!.timeStart)
        assertNull(e.timeEnd)
    }

    @Test fun `lowercase island tag still resolves to the enum`() {
        val e = dto(island = "new_providence").toEntity()
        assertEquals("NEW_PROVIDENCE", e!!.islandTag)
        assertEquals(BahamianIsland.NEW_PROVIDENCE,
            BahamianIsland.fromTag(e.islandTag))
    }

    // ── priceLabel formatting ───────────────────────────────────────────────

    private fun event(
        priceMin: Double? = null, priceMax: Double? = null, isFree: Boolean = false,
        countryCode: String = "BS",
    ) = Event(
        id = "x", name = "n", date = LocalDate.of(2026, 7, 26),
        timeStart = LocalTime.of(20, 0), timeEnd = null, venue = "v",
        island = null, lat = null, lng = null,
        priceMin = priceMin, priceMax = priceMax, isFree = isFree, countryCode = countryCode,
        category = EventCategory.GENERAL, sourceUrl = "", description = "",
    )

    @Test fun `free events label as Free`() =
        assertEquals("Free", event(isFree = true).priceLabel)

    @Test fun `whole-dollar prices drop the decimals`() =
        assertEquals("$30", event(priceMin = 30.0).priceLabel)

    @Test fun `price ranges render both ends`() =
        assertEquals("$30 – $50", event(priceMin = 30.0, priceMax = 50.0).priceLabel)

    @Test fun `cents always render dot-decimal`() =
        assertEquals("$27.50", event(priceMin = 27.5).priceLabel)

    @Test fun `no price data means blank label`() =
        assertEquals("", event().priceLabel)

    @Test fun `US prices keep the plain dollar`() =
        assertEquals("$30", event(priceMin = 30.0, countryCode = "US").priceLabel)

    @Test fun `non-dollar markets never show a bare dollar`() {
        for (cc in listOf("GB", "FR", "JM")) {
            val label = event(priceMin = 15.0, priceMax = 20.0, countryCode = cc).priceLabel
            assertFalse("$cc: $label", label.startsWith("$"))
            assertTrue("$cc: $label", label.contains("15") && label.contains("20"))
        }
    }

    @Test fun `unknown country falls back to the dollar`() =
        assertEquals("$", currencySymbolFor("ZZ"))

    // ── time zone carried from the feed ─────────────────────────────────────

    @Test fun `row tz wins over the market tz`() {
        val e = EventDto(id = "a", name = "n", date = "2026-07-26", tz = "Europe/London")
            .toEntity(feedTz = "America/Nassau")
        assertEquals("Europe/London", e!!.tz)
    }

    @Test fun `market tz fills in and junk zones are dropped`() {
        val dto = EventDto(id = "a", name = "n", date = "2026-07-26", tz = "Not/AZone")
        assertEquals("America/Jamaica", dto.toEntity(feedTz = "America/Jamaica")!!.tz)
        assertNull(dto.toEntity()!!.tz)
    }

    // ── category slugs (must mirror the ETL pipeline's taxonomy) ────────────

    @Test fun `pipeline slugs resolve to their categories`() {
        assertEquals(EventCategory.CONFERENCE_EXPO,
            EventCategory.fromSlug("CONFERENCE_EXPO"))
        assertEquals(EventCategory.FAIR_POPUP,
            EventCategory.fromSlug("FAIR_POPUP"))
        assertEquals(EventCategory.FARMERS_CRAFT_MARKET,
            EventCategory.fromSlug("farmers_craft_market"))
    }

    @Test fun `retired slug JUNKANOO_CULTURAL maps to Culture Heritage`() =
        assertEquals(EventCategory.CULTURE_HERITAGE, EventCategory.fromSlug("junkanoo_cultural"))

    @Test fun `unknown slug degrades to UNKNOWN not a crash`() =
        assertEquals(EventCategory.UNKNOWN, EventCategory.fromSlug("HOT_AIR_BALLOON"))
}
