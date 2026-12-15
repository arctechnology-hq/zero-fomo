package com.arctechnology.zerofomo.model

import androidx.annotation.StringRes
import com.arctechnology.zerofomo.R

/** How much public information stands behind a listing (feed schema v3,
 *  docs/EVENT_CONFIDENCE.md). It describes the listing, never the organiser,
 *  and it is not a claim that anybody checked the event. */
enum class ConfidenceLevel(val key: String, @StringRes val labelRes: Int, val bars: Int) {
    HIGH("high", R.string.confidence_high, 3),
    MEDIUM("medium", R.string.confidence_medium, 2),
    LOW("low", R.string.confidence_low, 1);

    companion object {
        fun fromKey(key: String?): ConfidenceLevel? =
            entries.firstOrNull { it.key.equals(key?.trim(), ignoreCase = true) }
    }
}

/** Which rule set scored the event. UNKNOWN = no price information: scored
 *  on the paid rules, and treated as paid wherever money might change hands. */
enum class PriceTrack(val key: String) {
    PAID("paid"), FREE("free"), UNKNOWN("unknown");

    companion object {
        fun fromKey(key: String?): PriceTrack =
            entries.firstOrNull { it.key.equals(key?.trim(), ignoreCase = true) } ?: UNKNOWN
    }
}

/** One reason behind a level. [supports] = it counts for the listing;
 *  otherwise it is a gap or a caution. Codes mirror confidence.py; a code
 *  this build does not know is dropped, never shown raw. */
enum class ConfidenceReason(val code: String, @StringRes val textRes: Int, val supports: Boolean) {
    SRC_CURATED("src_curated", R.string.confidence_reason_src_curated, true),
    SRC_OFFICIAL("src_official", R.string.confidence_reason_src_official, true),
    SRC_VENUE("src_venue", R.string.confidence_reason_src_venue, true),
    SRC_MAJOR_TICKETING("src_major_ticketing", R.string.confidence_reason_src_major_ticketing, true),
    SRC_TICKETING("src_ticketing", R.string.confidence_reason_src_ticketing, true),
    SRC_ORGANISER_SITE("src_organiser_site", R.string.confidence_reason_src_organiser_site, true),
    SRC_LISTING_SITE("src_listing_site", R.string.confidence_reason_src_listing_site, true),
    SRC_COMMUNITY("src_community", R.string.confidence_reason_src_community, true),
    MULTI_SOURCE("multi_source", R.string.confidence_reason_multi_source, true),
    VENUE_NAMED("venue_named", R.string.confidence_reason_venue_named, true),
    VENUE_KNOWN("venue_known", R.string.confidence_reason_venue_known, true),
    ORGANISER_KNOWN("organiser_known", R.string.confidence_reason_organiser_known, true),
    ORGANISER_NAMED("organiser_named", R.string.confidence_reason_organiser_named, true),
    ANNUAL_KNOWN("annual_known", R.string.confidence_reason_annual_known, true),
    TRACK_RECORD("track_record", R.string.confidence_reason_track_record, true),
    ANNUAL_CLAIMED("annual_claimed", R.string.confidence_reason_annual_claimed, true),
    TICKET_PLATFORM("ticket_platform", R.string.confidence_reason_ticket_platform, true),
    DETAILS_COMPLETE("details_complete", R.string.confidence_reason_details_complete, true),
    VENUE_UNDISCLOSED("venue_undisclosed", R.string.confidence_reason_venue_undisclosed, false),
    VENUE_MISSING("venue_missing", R.string.confidence_reason_venue_missing, false),
    ORGANISER_UNKNOWN("organiser_unknown", R.string.confidence_reason_organiser_unknown, false),
    PAY_DIRECT("pay_direct", R.string.confidence_reason_pay_direct, false),
    FIRST_EDITION("first_edition", R.string.confidence_reason_first_edition, false),
    PRICE_UNKNOWN("price_unknown", R.string.confidence_reason_price_unknown, false);

    companion object {
        fun fromCode(code: String): ConfidenceReason? =
            entries.firstOrNull { it.code == code.trim().lowercase() }
    }
}

data class Confidence(
    val level: ConfidenceLevel,
    val track: PriceTrack,
    val reasons: List<ConfidenceReason>,
) {
    /** Low confidence on a listing known to cost money: the detail page
     *  shows a caution above the ticket link. Not for free events, and not
     *  where the feed has no sign that money is involved. */
    val warnBeforePaying: Boolean
        get() = level == ConfidenceLevel.LOW && track == PriceTrack.PAID

    companion object {
        /** From the stored columns; null when the feed carried no level (an
         *  older feed, or a value this build does not know). */
        fun of(level: String?, track: String?, reasons: String?): Confidence? {
            val lv = ConfidenceLevel.fromKey(level) ?: return null
            return Confidence(
                level = lv,
                track = PriceTrack.fromKey(track),
                reasons = reasons.orEmpty().split(',')
                    .mapNotNull { ConfidenceReason.fromCode(it) }.distinct(),
            )
        }
    }
}
