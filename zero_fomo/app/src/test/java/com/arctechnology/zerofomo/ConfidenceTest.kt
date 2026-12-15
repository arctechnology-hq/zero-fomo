package com.arctechnology.zerofomo

import com.arctechnology.zerofomo.data.db.toDomain
import com.arctechnology.zerofomo.data.network.ConfidenceDto
import com.arctechnology.zerofomo.data.network.EventDto
import com.arctechnology.zerofomo.data.network.EventsFeedDto
import com.arctechnology.zerofomo.data.network.toEntity
import com.arctechnology.zerofomo.model.Confidence
import com.arctechnology.zerofomo.model.ConfidenceLevel
import com.arctechnology.zerofomo.model.ConfidenceReason
import com.arctechnology.zerofomo.model.PriceTrack
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Feed schema v3: the confidence block survives feed -> Room -> domain, and
 *  nothing an older or a newer feed sends can break a sync. */
class ConfidenceTest {

    private val json = Json { ignoreUnknownKeys = true; coerceInputValues = true }

    private fun dto(confidence: ConfidenceDto?, organiser: String? = null) = EventDto(
        id = "abc123", name = "Rum Fete", date = "2027-01-09",
        organiser = organiser, confidence = confidence,
    )

    @Test fun `a v3 feed row maps to a level, a track and its reasons`() {
        val feed = json.decodeFromString<EventsFeedDto>(
            """{"schema_version":3,"events":[{"id":"e1","name":"Fun Run","date":"2027-02-01",
               "organiser":"Rotary Clubs of The Bahamas",
               "confidence":{"track":"paid","level":"high",
                 "reasons":["src_organiser_site","organiser_known","venue_named"]}}]}""")
        val event = feed.events.single().toEntity()!!.toDomain()
        assertEquals("Rotary Clubs of The Bahamas", event.organiser)
        val c = event.confidence!!
        assertEquals(ConfidenceLevel.HIGH, c.level)
        assertEquals(PriceTrack.PAID, c.track)
        assertEquals(
            listOf(ConfidenceReason.SRC_ORGANISER_SITE, ConfidenceReason.ORGANISER_KNOWN,
                ConfidenceReason.VENUE_NAMED),
            c.reasons)
        assertFalse(c.warnBeforePaying)
    }

    @Test fun `an older feed without the block has no confidence`() {
        val feed = json.decodeFromString<EventsFeedDto>(
            """{"schema_version":2,"events":[{"id":"e1","name":"Fun Run","date":"2027-02-01"}]}""")
        val event = feed.events.single().toEntity()!!.toDomain()
        assertNull(event.confidence)
        assertEquals("", event.organiser)
    }

    @Test fun `a null block and a level this build does not know both mean no confidence`() {
        val feed = json.decodeFromString<EventsFeedDto>(
            """{"events":[{"id":"e1","name":"A","date":"2027-02-01","confidence":null},
               {"id":"e2","name":"B","date":"2027-02-01",
                "confidence":{"track":"paid","level":"platinum","reasons":["x"]}}]}""")
        val entities = feed.events.map { it.toEntity()!! }
        assertTrue(entities.all { it.confidenceLevel == null && it.confidenceTrack == null })
        assertTrue(entities.all { it.toDomain().confidence == null })
    }

    @Test fun `unknown reason codes are kept in storage and dropped from display`() {
        val entity = dto(ConfidenceDto("free", "medium",
            listOf("src_community", "brand_new_code", "Venue_Named ", "bad code!", ""))).toEntity()!!
        assertEquals("src_community,brand_new_code,venue_named", entity.confidenceReasons)
        assertEquals(
            listOf(ConfidenceReason.SRC_COMMUNITY, ConfidenceReason.VENUE_NAMED),
            entity.toDomain().confidence!!.reasons)
    }

    @Test fun `low confidence warns before paying unless the event is free`() {
        fun c(track: String, level: String) = Confidence.of(level, track, "")!!
        assertTrue(c("paid", "low").warnBeforePaying)
        assertTrue(c("unknown", "low").warnBeforePaying)
        assertFalse(c("free", "low").warnBeforePaying)
        assertFalse(c("paid", "medium").warnBeforePaying)
        // A track this build does not know is treated as possibly paid
        assertEquals(PriceTrack.UNKNOWN, c("barter", "low").track)
    }

    @Test fun `levels carry one to three bars and every reason code is unique`() {
        assertEquals(listOf(3, 2, 1), ConfidenceLevel.entries.map { it.bars })
        val codes = ConfidenceReason.entries.map { it.code }
        assertEquals(codes.size, codes.toSet().size)
        assertNotNull(ConfidenceReason.fromCode("PAY_DIRECT"))
    }

    @Test fun `the organiser is trimmed, capped and blank becomes absent`() {
        assertNull(dto(null, organiser = "   ").toEntity()!!.organiser)
        assertEquals(120, dto(null, organiser = "x".repeat(300)).toEntity()!!.organiser!!.length)
    }
}
