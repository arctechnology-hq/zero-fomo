package com.arctechnology.zerofomo.data

import com.arctechnology.zerofomo.data.db.EventDao
import com.arctechnology.zerofomo.data.db.EventEntity
import com.arctechnology.zerofomo.data.db.FavoriteEntity
import com.arctechnology.zerofomo.data.db.toDomain
import com.arctechnology.zerofomo.data.location.UserLocationStore
import com.arctechnology.zerofomo.data.network.EventsApi
import com.arctechnology.zerofomo.data.network.MarketDto
import com.arctechnology.zerofomo.data.network.toEntity
import com.arctechnology.zerofomo.data.network.toModel
import com.arctechnology.zerofomo.model.Market
import com.arctechnology.zerofomo.model.MarketSelector
import java.time.LocalDate
import com.arctechnology.zerofomo.model.BahamianIsland
import com.arctechnology.zerofomo.model.BoundingBox
import com.arctechnology.zerofomo.model.DateRangeFilter
import com.arctechnology.zerofomo.model.Event
import com.arctechnology.zerofomo.model.LocationFilter
import android.content.SharedPreferences
import androidx.core.content.edit
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.Json
import javax.inject.Inject
import javax.inject.Singleton

/**
 * Offline-first orchestration. Room is the single source of truth: the UI
 * only ever observes the database, and network syncs write into it.
 */
@Singleton
class EventRepository @Inject constructor(
    private val dao: EventDao,
    private val api: EventsApi,
    private val prefs: SharedPreferences,
    private val locationStore: UserLocationStore,
) {
    private val _lastSyncEpochMs =
        MutableStateFlow(prefs.getLong(KEY_LAST_SYNC, 0L))

    /** Epoch millis of the last successful feed sync; 0 = never. Surfaced
     *  in the UI so feed freshness is honest, not implied. */
    val lastSyncEpochMs: StateFlow<Long> = _lastSyncEpochMs.asStateFlow()

    private val _purgedSavedNames = MutableStateFlow(
        prefs.getString(KEY_PURGED_SAVED, "")!!
            .split(PURGE_SEP).filter { it.isNotBlank() })

    /** Names of saved events that left the feed and were purged — sticky
     *  across restarts until the user dismisses the Saved-tab notice. */
    val purgedSavedNames: StateFlow<List<String>> = _purgedSavedNames.asStateFlow()

    private val refreshLock = Mutex()

    private val manifestJson = Json { ignoreUnknownKeys = true; coerceInputValues = true }

    private val _markets = MutableStateFlow(restoreMarkets())

    /** The market manifest as last fetched (restored from prefs offline), so
     *  the location sheet can browse markets and the view model can size its
     *  default scope without a network round trip (G5). */
    val markets: StateFlow<List<Market>> = _markets.asStateFlow()

    fun dismissPurgedNotice() {
        prefs.edit { remove(KEY_PURGED_SAVED) }
        _purgedSavedNames.value = emptyList()
    }

    fun observeEvents(location: LocationFilter, dateRange: DateRangeFilter): Flow<List<Event>> {
        val range = dateRange.resolve()
        val from = range.start.toEpochDay()
        val to = range.endInclusive.toEpochDay()

        val entities = when (location) {
            is LocationFilter.IslandTag ->
                dao.byIslands(listOf(location.island.name), from, to)

            is LocationFilter.Bounds -> byBox(location.box, from, to)
            is LocationFilter.Near -> byBox(location.box, from, to)
            is LocationFilter.CountryTag -> dao.byCountry(location.countryCode, from, to)
            is LocationFilter.RegionTag ->
                if (location.countryCodes.isEmpty()) dao.allBetween(from, to)
                else dao.byCountries(location.countryCodes, from, to)
            LocationFilter.Everywhere -> dao.allBetween(from, to)
        }

        return combine(entities, dao.favoriteIds()) { list, favIds ->
            val favs = favIds.toSet()
            list.map { it.toDomain(isSaved = it.id in favs) }
        }
    }

    /** Bahamas rows are island-tagged and rarely carry coordinates, so a box
     *  that touches an island also matches that island's tag (the island
     *  stands in for the missing lat/lng). Rows with coordinates inside the
     *  box always match too, so a Florida or Turks & Caicos circle that grazes
     *  an island keeps its own events. */
    private fun byBox(box: BoundingBox, from: Long, to: Long): Flow<List<EventEntity>> {
        val islands = BahamianIsland.entries
            .filter { it.bounds.intersects(box) }
            .map { it.name }
        return if (islands.isNotEmpty())
            dao.byIslandsOrBounds(islands, box.minLat, box.maxLat, box.minLng, box.maxLng, from, to)
        else dao.byBounds(box.minLat, box.maxLat, box.minLng, box.maxLng, from, to)
    }

    fun observeEvent(id: String): Flow<Event?> =
        combine(dao.byId(id), dao.favoriteIds()) { entity, favIds ->
            entity?.toDomain(isSaved = entity.id in favIds.toSet())
        }

    fun observeFavorites(): Flow<List<Event>> =
        dao.favorites().map { list -> list.map { it.toDomain(isSaved = true) } }

    suspend fun toggleFavorite(event: Event) {
        if (event.isSaved) dao.removeFavorite(event.id)
        else dao.addFavorite(FavoriteEntity(event.id))
    }

    /** Market ids synced by the last successful refresh (for change detection). */
    private val syncedMarketList: List<String>
        get() = prefs.getString(KEY_SYNCED_MARKETS, "")!!.split(',').filter { it.isNotBlank() }

    private val syncedMarkets: Set<String> get() = syncedMarketList.toSet()

    /** The nearest market the last sync covered (selection order is nearest
     *  first); null before the first sync. Tags "Share to 0 FOMO" posts. */
    fun primarySyncedMarket(): String? = syncedMarketList.firstOrNull()

    // ── Manifest ────────────────────────────────────────────────────────────

    /** Fetch the manifest; on any failure keep (and return) the cached copy. */
    suspend fun loadMarkets(): List<Market> {
        try {
            val dtos = api.fetchMarkets().markets
            if (dtos.isNotEmpty()) {
                prefs.edit {
                    putString(KEY_MANIFEST, manifestJson.encodeToString(ListSerializer(MarketDto.serializer()), dtos))
                }
                _markets.value = dtos.map { it.toModel() }
            }
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (_: Exception) {
            // offline: the cached manifest stands
        }
        return _markets.value
    }

    private fun restoreMarkets(): List<Market> = try {
        prefs.getString(KEY_MANIFEST, null)
            ?.let { manifestJson.decodeFromString(ListSerializer(MarketDto.serializer()), it) }
            ?.map { it.toModel() } ?: emptyList()
    } catch (_: Exception) {
        emptyList()
    }

    /** The market whose reach covers a point (nearest first), from the cached
     *  manifest; null when the user is outside every curated market. */
    fun nearestMarket(lat: Double, lng: Double): Market? =
        _markets.value.filter { it.available }
            .minByOrNull { it.distanceKm(lat, lng) }
            ?.takeIf { it.distanceKm(lat, lng) <= it.radiusKm + MarketSelector.REACH_KM }

    /**
     * Pull the feeds for the markets nearest the user and replace those
     * markets' rows. One market that fails is skipped and the rest still
     * land; only when every market fails does this throw, and callers decide
     * whether that is a toast or a silent retry. Falls back to the legacy
     * single feed when the manifest is unreachable, so an old host layout
     * still works. Serialised: the UI and the sync worker never sync at once.
     */
    suspend fun refresh() = refreshLock.withLock { refreshLocked() }

    private suspend fun refreshLocked() {
        val manifest = loadMarkets()
        if (manifest.isEmpty()) { refreshLegacy(); return }

        // Await the stored location: in a fresh (worker) process it is still
        // loading, and a null place would select only the launch market.
        val place = locationStore.restored().place
        val selected = MarketSelector.select(manifest, place?.lat, place?.lng)
        if (selected.isEmpty()) { refreshLegacy(); return }

        val savedBefore = dao.favorites().first()
        val synced = ArrayList<String>()
        var firstFailure: Exception? = null
        val allNewIds = HashSet<String>()
        for (market in selected) {
            // A market listed in the manifest whose feed is missing or failing
            // (new auto market, publish lag, 5xx) must not sink the others.
            val feed = try {
                api.fetchMarketFeed(market.id)
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                if (firstFailure == null) firstFailure = e
                continue
            }
            val entities = feed.events.mapNotNull {
                it.toEntity(feedMarket = feed.market ?: market.id,
                    feedCountry = feed.country ?: market.country,
                    feedTz = market.tz)
            }
            // An empty feed for a curated market is a real state (no events
            // listed yet), so it still replaces stale rows.
            dao.replaceMarket(market.id, entities)
            entities.mapTo(allNewIds) { it.id }
            synced += market.id
        }
        if (synced.isEmpty()) throw firstFailure ?: IllegalStateException("no market synced")
        dao.deletePastOutsideMarkets(selected.map { it.id }, LocalDate.now().toEpochDay())
        if (dao.purgeOrphanFavorites() > 0) {
            recordPurgedSaved(savedBefore.filter { it.id !in allNewIds }.map { it.name })
        }
        // Only what landed counts as synced, so a failed market is retried on
        // the next location change instead of being recorded as fresh.
        markSynced(synced)
    }

    /** True when the user's location now maps to a different market set than
     *  the last sync covered; the view model then triggers a refresh. */
    suspend fun needsResyncFor(lat: Double?, lng: Double?): Boolean {
        val manifest = loadMarkets()
        if (manifest.isEmpty()) return false
        val wanted = MarketSelector.select(manifest, lat, lng).map { it.id }.toSet()
        return wanted.isNotEmpty() && wanted != syncedMarkets
    }

    private suspend fun refreshLegacy() {
        val feed = api.fetchFeed()
        val entities = feed.events.mapNotNull { it.toEntity(feed.market, feed.country) }
        if (entities.isNotEmpty()) {
            // Names must be captured while the old event rows still exist —
            // after the replace, an orphaned favorite is just an id.
            val savedBefore = dao.favorites().first()
            dao.replaceFeed(entities)
            if (dao.purgeOrphanFavorites() > 0) {
                val newIds = entities.mapTo(HashSet()) { it.id }
                recordPurgedSaved(savedBefore.filter { it.id !in newIds }
                    .map { it.name })
            }
            markSynced(listOf(Market.LAUNCH_ID))
        }
    }

    private fun markSynced(markets: List<String>) {
        val now = System.currentTimeMillis()
        prefs.edit {
            putLong(KEY_LAST_SYNC, now)
            putString(KEY_SYNCED_MARKETS, markets.joinToString(","))
        }
        _lastSyncEpochMs.value = now
    }

    private fun recordPurgedSaved(names: List<String>) {
        if (names.isEmpty()) return
        val merged = (_purgedSavedNames.value + names).distinct().takeLast(10)
        prefs.edit { putString(KEY_PURGED_SAVED, merged.joinToString(PURGE_SEP)) }
        _purgedSavedNames.value = merged
    }

    private companion object {
        const val KEY_LAST_SYNC = "last_sync_epoch_ms"
        const val KEY_SYNCED_MARKETS = "synced_markets"
        const val KEY_PURGED_SAVED = "purged_saved_names"
        const val KEY_MANIFEST = "markets_manifest_json"
        const val PURGE_SEP = "\u0001"   // never appears in an event name
    }
}
