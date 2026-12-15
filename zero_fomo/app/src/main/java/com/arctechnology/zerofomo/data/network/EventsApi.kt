package com.arctechnology.zerofomo.data.network

import com.arctechnology.zerofomo.data.db.EventEntity
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import com.arctechnology.zerofomo.model.ConfidenceLevel
import com.arctechnology.zerofomo.model.Market
import com.arctechnology.zerofomo.model.PriceTrack
import com.arctechnology.zerofomo.model.MarketSize
import com.arctechnology.zerofomo.model.Region
import retrofit2.http.GET
import retrofit2.http.Path
import java.time.LocalDate
import java.time.LocalTime
import java.time.format.DateTimeParseException

/** The static feeds published by the scrape-and-publish workflow: a market
 *  manifest, one feed per market, and the legacy root feed (= bs-nassau). */
interface EventsApi {
    @GET("events.json")
    suspend fun fetchFeed(): EventsFeedDto

    @GET("feeds/markets.json")
    suspend fun fetchMarkets(): MarketsManifestDto

    @GET("feeds/{market}/events.json")
    suspend fun fetchMarketFeed(@Path("market") marketId: String): EventsFeedDto
}

@Serializable
data class MarketsManifestDto(
    @SerialName("schema_version") val schemaVersion: Int = 1,
    @SerialName("generated_at") val generatedAt: String = "",
    val regions: List<RegionDto> = emptyList(),          // schema v2
    val markets: List<MarketDto> = emptyList(),
)

@Serializable
data class RegionDto(val id: String, val name: String = "", val order: Int = 0)

@Serializable
data class MarketDto(
    val id: String,
    val name: String = "",
    val country: String = "",
    val tz: String = "",
    val lat: Double = 0.0,
    val lng: Double = 0.0,
    @SerialName("radius_km") val radiusKm: Double = 50.0,
    val available: Boolean = true,
    val events: Int = 0,
    // schema v2 (G5): region id, size tier, source count, auto-created flag
    val region: String = "",
    val size: String = "",
    val sources: Int = 0,
    val auto: Boolean = false,
)

fun MarketDto.toModel() = Market(
    id, name, country.uppercase(), tz, lat, lng, radiusKm, available, events,
    region = region,
    size = MarketSize.fromKey(size) ?: MarketSize.fromCount(events),
)

fun RegionDto.toModel() = Region(id, name.ifBlank { id }, order)

@Serializable
data class EventsFeedDto(
    @SerialName("schema_version") val schemaVersion: Int = 1,
    @SerialName("generated_at") val generatedAt: String = "",
    val market: String? = null,                          // schema v2, feed-level
    val country: String? = null,
    val events: List<EventDto> = emptyList(),
)

@Serializable
data class EventDto(
    val id: String,
    val name: String,
    val date: String,                                    // ISO yyyy-MM-dd
    @SerialName("time_start") val timeStart: String? = null,   // "HH:mm"
    @SerialName("time_end") val timeEnd: String? = null,
    val venue: String = "",
    val island: String? = null,                          // BahamianIsland.name
    val lat: Double? = null,
    val lng: Double? = null,
    @SerialName("price_min") val priceMin: Double? = null,
    @SerialName("price_max") val priceMax: Double? = null,
    @SerialName("is_free") val isFree: Boolean = false,
    val category: String = "GENERAL",
    @SerialName("source_url") val sourceUrl: String = "",
    val description: String = "",
    // schema_version 2 (optional; v1 feeds default to the launch market)
    val country: String? = null,                         // ISO 3166-1 alpha-2
    val market: String? = null,                          // e.g. "bs-nassau"
    val tz: String? = null,                              // IANA zone
    // schema_version 3 (optional): docs/EVENT_CONFIDENCE.md
    val organiser: String? = null,
    val confidence: ConfidenceDto? = null,
)

@Serializable
data class ConfidenceDto(
    val track: String? = null,                           // paid | free | unknown
    val level: String? = null,                           // high | medium | low
    val reasons: List<String> = emptyList(),             // reason codes
)

/** Defensive mapping: a single malformed feed row must never poison a sync,
 *  so unparseable dates/times degrade instead of throwing. [feedMarket] and
 *  [feedCountry] are the feed-level defaults for rows that omit them. */
fun EventDto.toEntity(
    feedMarket: String? = null,
    feedCountry: String? = null,
    feedTz: String? = null,
): EventEntity? {
    val localDate = try {
        LocalDate.parse(date)
    } catch (_: DateTimeParseException) {
        return null   // no date, no listing — the feed's Needs Review lane owns it
    }
    fun safeTime(t: String?): String? = try {
        t?.let { LocalTime.parse(it) }?.toString()
    } catch (_: DateTimeParseException) {
        null
    }
    return EventEntity(
        id = id,
        name = name,
        dateIso = localDate.toString(),
        epochDay = localDate.toEpochDay(),
        timeStart = safeTime(timeStart),
        timeEnd = safeTime(timeEnd),
        venue = venue,
        islandTag = island?.uppercase(),
        lat = lat,
        lng = lng,
        priceMin = priceMin,
        priceMax = priceMax,
        isFree = isFree,
        category = category,
        sourceUrl = sourceUrl,
        description = description,
        countryCode = (country ?: feedCountry)?.trim()?.takeIf { it.length == 2 }?.uppercase() ?: "BS",
        market = (market ?: feedMarket)?.trim()?.ifBlank { null } ?: Market.LAUNCH_ID,
        tz = listOf(tz, feedTz).firstNotNullOfOrNull { z ->
            z?.trim()?.takeIf { it.isNotEmpty() && runCatching { java.time.ZoneId.of(it) }.isSuccess }
        },
        organiser = organiser?.trim()?.take(120)?.ifBlank { null },
        // Stored only when the level is one this build knows; reason codes
        // are kept as sent, so a newer build can show ones this one cannot.
        confidenceLevel = ConfidenceLevel.fromKey(confidence?.level)?.key,
        confidenceTrack = confidence?.takeIf { ConfidenceLevel.fromKey(it.level) != null }
            ?.let { PriceTrack.fromKey(it.track).key },
        confidenceReasons = confidence?.takeIf { ConfidenceLevel.fromKey(it.level) != null }
            ?.reasons?.map { it.trim().lowercase() }
            ?.filter { code -> code.isNotEmpty() && code.all { it.isLetterOrDigit() || it == '_' } }
            ?.take(16)?.joinToString(","),
    )
}
