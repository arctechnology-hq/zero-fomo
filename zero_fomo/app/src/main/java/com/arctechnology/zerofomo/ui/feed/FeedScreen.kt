package com.arctechnology.zerofomo.ui.feed

import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.ExpandMore
import androidx.compose.material.icons.filled.Favorite
import androidx.compose.material.icons.filled.FavoriteBorder
import androidx.compose.material.icons.filled.LocationOn
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.filled.MyLocation
import androidx.compose.material.icons.filled.Search
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DateRangePicker
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.InputChip
import androidx.compose.material3.ListItem
import androidx.compose.material3.ListItemDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberDateRangePickerState
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.arctechnology.zerofomo.R
import com.arctechnology.zerofomo.data.location.UserLocation
import com.arctechnology.zerofomo.model.BahamianIsland
import com.arctechnology.zerofomo.model.Country
import com.arctechnology.zerofomo.model.DateRangeFilter
import com.arctechnology.zerofomo.model.Event
import com.arctechnology.zerofomo.model.EventCategory
import com.arctechnology.zerofomo.model.Geo
import com.arctechnology.zerofomo.model.LocationFilter
import com.arctechnology.zerofomo.model.Market
import com.arctechnology.zerofomo.model.MarketSize
import com.arctechnology.zerofomo.model.Place
import com.arctechnology.zerofomo.model.Region
import com.arctechnology.zerofomo.ui.confidence.ConfidencePill
import com.arctechnology.zerofomo.ui.theme.AquaDeep
import com.arctechnology.zerofomo.ui.theme.BrandMark
import com.arctechnology.zerofomo.ui.theme.LocalCountryAccentsOnDark
import com.arctechnology.zerofomo.ui.theme.Sand
import com.arctechnology.zerofomo.ui.theme.accent
import com.arctechnology.zerofomo.ui.theme.emoji
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun FeedScreen(
    onEventClick: (String) -> Unit,
    viewModel: FeedViewModel = hiltViewModel(),
) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val snackbar = remember { SnackbarHostState() }
    var showDatePicker by remember { mutableStateOf(false) }
    var showKeywordSearch by remember { mutableStateOf(false) }
    var showLocationSheet by remember { mutableStateOf(false) }

    val syncErrorText = state.syncError?.let { resolveStatusMessage(it) }
    LaunchedEffect(syncErrorText) {
        syncErrorText?.let {
            snackbar.showSnackbar(it)
            viewModel.dismissError()
        }
    }
    val locationMessageText = state.locationMessage?.let { resolveStatusMessage(it) }
    LaunchedEffect(locationMessageText) {
        locationMessageText?.let {
            snackbar.showSnackbar(it)
            viewModel.dismissLocationMessage()
        }
    }
    LifecycleResumeEffect(Unit) {
        viewModel.refreshIfStale()
        onPauseOrDispose { }
    }

    Scaffold(
        snackbarHost = { SnackbarHost(snackbar) },
        topBar = {
            FeedHeader(
                userLocation = state.userLocation,
                lastSyncEpochMs = state.lastSyncEpochMs,
                onLocationClick = { showLocationSheet = true },
                onSearchClick = { showKeywordSearch = true },
            )
        },
    ) { padding ->
        Column(Modifier.padding(padding)) {
            FilterBar(
                filters = state.filters,
                userLocation = state.userLocation,
                nearbyPlaces = state.nearbyPlaces,
                region = state.region,
                nearRadiusKm = state.nearRadiusKm,
                onDateChipClick = { preset ->
                    if (preset is DateRangeFilter.Custom) showDatePicker = true
                    else viewModel.setDateRange(preset)
                },
                onCustomRangeClick = { showDatePicker = true },
                onIslandSelected = viewModel::setIsland,
                onLocationFilter = viewModel::setLocationFilter,
                onRadiusSelected = viewModel::setNearRadius,
                onRegionScope = viewModel::setRegionScope,
                onCategoryToggle = viewModel::toggleCategory,
                onClearKeyword = { viewModel.setKeyword("") },
            )
            PullToRefreshBox(
                isRefreshing = state.isRefreshing,
                onRefresh = viewModel::refresh,
                modifier = Modifier.fillMaxSize(),
            ) {
                if (state.events.isEmpty() && !state.isRefreshing) {
                    EmptyState(
                        location = state.filters.location,
                        country = state.userLocation?.country,
                        onClearFilters = viewModel::clearFilters,
                        onChangeLocation = { showLocationSheet = true },
                    )
                } else {
                    EventList(
                        events = state.events,
                        origin = state.distanceOrigin,
                        onEventClick = onEventClick,
                        onToggleFavorite = viewModel::toggleFavorite,
                    )
                }
            }
        }
    }

    if (showDatePicker) {
        CustomDateRangeSheet(
            onDismiss = { showDatePicker = false },
            onConfirm = { start, end ->
                viewModel.setDateRange(DateRangeFilter.Custom(start, end))
                showDatePicker = false
            },
        )
    }
    if (showKeywordSearch) {
        KeywordSheet(
            currentKeyword = state.filters.keyword,
            onDismiss = { showKeywordSearch = false },
            onApply = { keyword ->
                viewModel.setKeyword(keyword)
                showKeywordSearch = false
            },
        )
    }
    if (showLocationSheet) {
        LocationSheet(
            userLocation = state.userLocation,
            suggestions = state.placeSuggestions,
            nearbyPlaces = state.nearbyPlaces,
            countries = state.countries,
            markets = state.markets,
            regions = state.regions,
            userRegion = state.region,
            isLocating = state.isLocating,
            onQueryChange = viewModel::queryPlaces,
            onPlaceSelected = { viewModel.selectPlace(it); showLocationSheet = false },
            onCountrySelected = { viewModel.selectCountry(it); showLocationSheet = false },
            onMarketSelected = { viewModel.selectMarket(it); showLocationSheet = false },
            onFreeText = { viewModel.searchLocation(it); showLocationSheet = false },
            onPermissionResult = { granted ->
                viewModel.onLocationPermissionResult(granted)
                if (granted) showLocationSheet = false
            },
            onDismiss = { viewModel.queryPlaces(""); showLocationSheet = false },
        )
    }
}

/** Resolves a ViewModel-issued [StatusMessage] to display text — the only
 *  layer allowed to know English strings live behind resource ids. */
@Composable
private fun resolveStatusMessage(message: StatusMessage): String = when (message) {
    is StatusMessage.Res -> stringResource(message.resId)
    is StatusMessage.ResArg -> stringResource(message.resId, message.arg)
    is StatusMessage.ResArgs -> stringResource(message.resId, *message.args.toTypedArray())
}

/** Branded masthead: the country-tinted mark as the "0" of "0 FOMO", the
 *  location pill, freshness, and keyword search. The gradient runs under the
 *  status bar for a full edge-to-edge header. */
@Composable
private fun FeedHeader(
    userLocation: UserLocation?,
    lastSyncEpochMs: Long,
    onLocationClick: () -> Unit,
    onSearchClick: () -> Unit,
) {
    Box(
        Modifier
            .fillMaxWidth()
            .background(
                Brush.verticalGradient(
                    listOf(AquaDeep, MaterialTheme.colorScheme.primary))),
    ) {
        Column(
            Modifier
                .statusBarsPadding()
                .padding(start = 16.dp, end = 4.dp, top = 6.dp, bottom = 12.dp)
                .fillMaxWidth(),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                // Brand lockup: the cancelled-zero mark IS the "0" of "0 FOMO".
                // The masthead is dark in both themes, so use the dark-ground arms.
                val onDark = LocalCountryAccentsOnDark.current
                BrandMark(Modifier.size(32.dp), armA = onDark.armA, armB = onDark.armB)
                Spacer(Modifier.width(6.dp))
                Text(
                    "FOMO",
                    style = MaterialTheme.typography.headlineSmall,
                    fontWeight = FontWeight.Black,
                    color = Sand,
                )
                Spacer(Modifier.weight(1f))
                IconButton(onClick = onSearchClick) {
                    Icon(Icons.Default.Search, contentDescription = stringResource(R.string.feed_cd_search), tint = Sand)
                }
                val menuContext = LocalContext.current
                var showMenu by remember { mutableStateOf(false) }
                Box {
                    IconButton(onClick = { showMenu = true }) {
                        Icon(Icons.Default.MoreVert, contentDescription = stringResource(R.string.feed_cd_more_options), tint = Sand)
                    }
                    DropdownMenu(expanded = showMenu, onDismissRequest = { showMenu = false }) {
                        DropdownMenuItem(
                            text = { Text(stringResource(R.string.menu_privacy_policy)) },
                            onClick = {
                                showMenu = false
                                try {
                                    menuContext.startActivity(Intent(Intent.ACTION_VIEW,
                                        Uri.parse("https://0fomo.app/privacy.html")))
                                } catch (_: android.content.ActivityNotFoundException) {
                                    Toast.makeText(menuContext, menuContext.getString(R.string.detail_no_app_toast),
                                        Toast.LENGTH_SHORT).show()
                                }
                            },
                        )
                    }
                }
            }
            Spacer(Modifier.height(6.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                LocationPill(userLocation, onClick = onLocationClick)
                Spacer(Modifier.width(10.dp))
                Text(
                    freshnessLabel(lastSyncEpochMs),
                    style = MaterialTheme.typography.labelMedium,
                    color = Sand.copy(alpha = 0.75f),
                    maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}

/** "[flag] Nassau v": the one tap that changes country, city and colours. */
@Composable
private fun LocationPill(userLocation: UserLocation?, onClick: () -> Unit) {
    Surface(
        onClick = onClick,
        shape = RoundedCornerShape(50),
        color = Sand.copy(alpha = 0.14f),
        contentColor = Sand,
    ) {
        Row(
            Modifier.padding(start = 10.dp, end = 6.dp, top = 5.dp, bottom = 5.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(userLocation?.country?.flagEmoji ?: "", fontSize = 15.sp)
            Spacer(Modifier.width(6.dp))
            Text(
                userLocation?.label ?: stringResource(R.string.feed_choose_a_place),
                style = MaterialTheme.typography.titleSmall,
                maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
            Icon(Icons.Default.ExpandMore, contentDescription = stringResource(R.string.feed_cd_change_location),
                modifier = Modifier.size(18.dp))
        }
    }
}

/** Re-evaluates each minute so "Updated 2 min ago" doesn't freeze while the
 *  screen stays open. */
@Composable
private fun freshnessLabel(lastSyncEpochMs: Long): String {
    var now by remember { mutableStateOf(System.currentTimeMillis()) }
    LaunchedEffect(lastSyncEpochMs) {
        while (true) {
            now = System.currentTimeMillis()
            kotlinx.coroutines.delay(60_000)
        }
    }
    if (lastSyncEpochMs == 0L) return stringResource(R.string.feed_not_synced_yet)
    val mins = (now - lastSyncEpochMs) / 60_000
    return when {
        mins < 1 -> stringResource(R.string.feed_updated_just_now)
        mins < 60 -> pluralStringResource(R.plurals.time_freshness_minutes, mins.toInt(), mins.toInt())
        mins < 60 * 24 -> pluralStringResource(
            R.plurals.time_freshness_hours, (mins / 60).toInt(), (mins / 60).toInt())
        else -> pluralStringResource(
            R.plurals.time_freshness_days, (mins / (60 * 24)).toInt(), (mins / (60 * 24)).toInt())
    }
}

@Composable
private fun FilterBar(
    filters: FilterState,
    userLocation: UserLocation?,
    nearbyPlaces: List<Place>,
    region: Region?,
    nearRadiusKm: Double,
    onDateChipClick: (DateRangeFilter) -> Unit,
    onCustomRangeClick: () -> Unit,
    onIslandSelected: (BahamianIsland?) -> Unit,
    onLocationFilter: (LocationFilter) -> Unit,
    onRadiusSelected: (Double) -> Unit,
    onRegionScope: () -> Unit,
    onCategoryToggle: (EventCategory) -> Unit,
    onClearKeyword: () -> Unit,
) {
    Column {
        LazyRow(
            contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            items(DateRangeFilter.presets) { preset ->
                FilterChip(
                    selected = filters.dateRange::class == preset::class,
                    onClick = { onDateChipClick(preset) },
                    // presets are always the static, non-Custom entries, so labelRes
                    // is never null here — the elvis is a defensive fallback only.
                    label = { Text(preset.labelRes?.let { stringResource(it) } ?: preset.label) },
                )
            }
            item {
                FilterChip(
                    selected = filters.dateRange is DateRangeFilter.Custom,
                    onClick = onCustomRangeClick,
                    label = {
                        Text((filters.dateRange as? DateRangeFilter.Custom)?.label
                            ?: stringResource(R.string.feed_date_custom))
                    },
                )
            }
        }
        val country = userLocation?.country
        if (country == null || country.code == "BS") {
            // Launch market keeps its island vocabulary.
            LazyRow(
                contentPadding = PaddingValues(horizontal = 12.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                item {
                    FilterChip(
                        selected = filters.location is LocationFilter.Everywhere,
                        onClick = { onIslandSelected(null) },
                        label = { Text(stringResource(R.string.feed_all_islands)) },
                    )
                }
                items(BahamianIsland.entries.toList()) { island ->
                    FilterChip(
                        selected = (filters.location as? LocationFilter.IslandTag)
                            ?.island == island,
                        onClick = { onIslandSelected(island) },
                        label = { Text(island.displayName) },
                    )
                }
                region?.let { r ->
                    item { RegionChip(r, filters.location, onRegionScope) }
                }
            }
        } else {
            LazyRow(
                contentPadding = PaddingValues(horizontal = 12.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                userLocation.place?.let { p ->
                    item {
                        // "Near <city> · 25 km": selecting it scopes the circle; a
                        // second tap opens the radius menu (G5 — a metro wants
                        // 10 km, an island wants the whole thing).
                        val current = filters.location as? LocationFilter.Near
                        val selected = current?.label == p.name
                        var showRadius by remember { mutableStateOf(false) }
                        Box {
                            FilterChip(
                                selected = selected,
                                onClick = {
                                    if (selected) showRadius = true
                                    else onLocationFilter(LocationFilter.Near(p.lat, p.lng, nearRadiusKm, p.name))
                                },
                                label = {
                                    Text(
                                        if (selected) stringResource(R.string.feed_near_place_radius, p.name,
                                            (current?.radiusKm ?: nearRadiusKm).toInt())
                                        else stringResource(R.string.feed_near_place, p.name))
                                },
                                trailingIcon = if (selected) ({
                                    Icon(Icons.Default.ExpandMore, contentDescription = stringResource(R.string.feed_radius_title),
                                        modifier = Modifier.size(16.dp))
                                }) else null,
                            )
                            DropdownMenu(expanded = showRadius, onDismissRequest = { showRadius = false }) {
                                FeedViewModel.RADIUS_OPTIONS_KM.forEach { km ->
                                    DropdownMenuItem(
                                        text = { Text(stringResource(R.string.feed_within_km, km.toInt())) },
                                        onClick = { showRadius = false; onRadiusSelected(km) },
                                        trailingIcon = if (current?.radiusKm == km) ({
                                            Icon(Icons.Default.LocationOn, contentDescription = stringResource(R.string.feed_cd_selected),
                                                modifier = Modifier.size(16.dp))
                                        }) else null,
                                    )
                                }
                            }
                        }
                    }
                }
                item {
                    FilterChip(
                        selected = filters.location is LocationFilter.CountryTag,
                        onClick = { onLocationFilter(LocationFilter.CountryTag(country.code, country.name)) },
                        label = { Text(stringResource(R.string.feed_all_country_name, country.name)) },
                    )
                }
                region?.let { r ->
                    item { RegionChip(r, filters.location, onRegionScope) }
                }
                items(nearbyPlaces.filter { it.name != userLocation.place?.name }) { place ->
                    FilterChip(
                        selected = (filters.location as? LocationFilter.Near)?.label == place.name,
                        onClick = {
                            onLocationFilter(LocationFilter.Near(place.lat, place.lng, nearRadiusKm, place.name))
                        },
                        label = { Text(place.name) },
                    )
                }
                item {
                    FilterChip(
                        selected = filters.location is LocationFilter.Everywhere,
                        onClick = { onLocationFilter(LocationFilter.Everywhere) },
                        label = { Text(stringResource(R.string.location_everywhere)) },
                    )
                }
            }
        }
        LazyRow(
            contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            items(EventCategory.entries.filter { it != EventCategory.UNKNOWN }) { cat ->
                val selected = cat in filters.categories
                FilterChip(
                    selected = selected,
                    onClick = { onCategoryToggle(cat) },
                    label = { Text(stringResource(cat.labelRes)) },
                    leadingIcon = { Text(cat.emoji, fontSize = 14.sp) },
                    colors = FilterChipDefaults.filterChipColors(
                        selectedContainerColor = cat.accent.copy(alpha = 0.18f),
                        selectedLabelColor = cat.accent,
                    ),
                )
            }
        }
        if (filters.keyword.isNotBlank()) {
            Row(Modifier.padding(horizontal = 12.dp, vertical = 2.dp)) {
                InputChip(
                    selected = true,
                    onClick = onClearKeyword,
                    label = { Text(stringResource(R.string.feed_keyword_chip, filters.keyword)) },
                    trailingIcon = {
                        Icon(Icons.Default.Close, contentDescription = stringResource(R.string.feed_cd_clear_search),
                            modifier = Modifier.size(16.dp))
                    },
                )
            }
        }
    }
}

/** "Caribbean" / "Pacific Islands": every country in the user's region. */
@Composable
private fun RegionChip(region: Region, location: LocationFilter, onRegionScope: () -> Unit) {
    FilterChip(
        selected = (location as? LocationFilter.RegionTag)?.regionId == region.id,
        onClick = onRegionScope,
        label = { Text(region.name) },
        leadingIcon = { Text("🌐", fontSize = 14.sp) },
    )
}

@Composable
private fun EventList(
    events: List<Event>,
    origin: Pair<Double, Double>?,
    onEventClick: (String) -> Unit,
    onToggleFavorite: (Event) -> Unit,
) {
    val grouped = remember(events) { events.groupBy { it.date } }
    val today = remember(events) { LocalDate.now() }
    LazyColumn(
        contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        grouped.forEach { (date, dayEvents) ->
            item(key = "header-$date") {
                DayHeader(date, today, dayEvents.size)
            }
            items(dayEvents, key = { it.id }) { event ->
                val distance = origin?.let { (olat, olng) ->
                    val lat = event.lat
                    val lng = event.lng
                    if (lat != null && lng != null)
                        Geo.distanceLabel(Geo.distanceKm(olat, olng, lat, lng))
                    else null
                }
                EventCard(event, onClick = { onEventClick(event.id) },
                    onToggleFavorite = { onToggleFavorite(event) },
                    distanceLabel = distance)
            }
        }
    }
}

@Composable
private fun DayHeader(date: LocalDate, today: LocalDate, count: Int) {
    val fmt = remember { DateTimeFormatter.ofPattern("EEEE, MMMM d") }
    val label = when (date) {
        today -> stringResource(R.string.feed_today)
        today.plusDays(1) -> stringResource(R.string.feed_tomorrow)
        else -> date.format(fmt)
    }
    Row(
        Modifier.padding(top = 10.dp, bottom = 2.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            label,
            style = MaterialTheme.typography.titleSmall,
            color = MaterialTheme.colorScheme.primary,
        )
        Spacer(Modifier.width(8.dp))
        Box(
            Modifier
                .weight(1f)
                .height(1.dp)
                .background(MaterialTheme.colorScheme.outlineVariant))
        Spacer(Modifier.width(8.dp))
        Text(
            pluralStringResource(R.plurals.feed_event_count, count, count),
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.outline,
        )
    }
}

@Composable
fun EventCard(
    event: Event,
    onClick: () -> Unit,
    onToggleFavorite: () -> Unit,
    distanceLabel: String? = null,   // "~3.2 km" from the feed's origin; null = not shown
) {
    Card(
        onClick = onClick,
        colors = CardDefaults.cardColors(
            containerColor = MaterialTheme.colorScheme.surface),
        elevation = CardDefaults.cardElevation(defaultElevation = 1.dp),
    ) {
        Row(Modifier.padding(12.dp), verticalAlignment = Alignment.CenterVertically) {
            Box(
                Modifier
                    .size(46.dp)
                    .background(event.category.accent.copy(alpha = 0.16f), CircleShape),
                contentAlignment = Alignment.Center,
            ) {
                Text(event.category.emoji, fontSize = 21.sp)
            }
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(event.name,
                    style = MaterialTheme.typography.titleMedium,
                    maxLines = 2, overflow = TextOverflow.Ellipsis)
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Default.LocationOn, contentDescription = null,
                        modifier = Modifier.size(14.dp),
                        tint = MaterialTheme.colorScheme.outline)
                    Text(
                        event.venue.ifBlank { event.island?.displayName ?: stringResource(R.string.feed_tba) },
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.outline,
                        maxLines = 1, overflow = TextOverflow.Ellipsis,
                    )
                }
                Spacer(Modifier.height(5.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    event.timeStart?.let {
                        InfoPill(
                            it.format(DateTimeFormatter.ofPattern("h:mm a")),
                            container = MaterialTheme.colorScheme.surfaceVariant,
                            content = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    if (event.priceLabel.isNotBlank()) {
                        val free = event.priceLabel == "Free"
                        InfoPill(
                            event.priceLabel,
                            container = if (free)
                                MaterialTheme.colorScheme.tertiaryContainer
                            else MaterialTheme.colorScheme.secondaryContainer,
                            content = if (free)
                                MaterialTheme.colorScheme.onTertiaryContainer
                            else MaterialTheme.colorScheme.onSecondaryContainer,
                        )
                    }
                    distanceLabel?.let {
                        InfoPill(
                            it,
                            container = MaterialTheme.colorScheme.surfaceVariant,
                            content = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    event.confidence?.let { ConfidencePill(it) }
                }
            }
            IconButton(onClick = onToggleFavorite) {
                Icon(
                    if (event.isSaved) Icons.Default.Favorite
                    else Icons.Default.FavoriteBorder,
                    contentDescription = if (event.isSaved) stringResource(R.string.feed_cd_unsave)
                    else stringResource(R.string.feed_cd_save),
                    tint = if (event.isSaved) MaterialTheme.colorScheme.tertiary
                    else MaterialTheme.colorScheme.outline,
                )
            }
        }
    }
}

@Composable
private fun InfoPill(text: String, container: Color, content: Color) {
    Surface(color = container, contentColor = content,
        shape = RoundedCornerShape(50)) {
        Text(text,
            Modifier.padding(horizontal = 9.dp, vertical = 3.dp),
            style = MaterialTheme.typography.labelMedium)
    }
}

@Composable
private fun EmptyState(
    location: LocationFilter,
    country: Country?,
    onClearFilters: () -> Unit,
    onChangeLocation: () -> Unit,
) {
    val launchMarket = country == null || country.code == "BS"
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        Column(
            Modifier.padding(horizontal = 32.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Text(if (launchMarket) "🏝️" else "🧭", style = MaterialTheme.typography.displayMedium)
            Text(
                if (launchMarket) stringResource(R.string.feed_empty_no_events_market)
                else stringResource(R.string.feed_empty_no_events_location, location.label),
                style = MaterialTheme.typography.titleMedium,
            )
            Text(
                if (launchMarket) stringResource(R.string.feed_empty_hint_market)
                else stringResource(R.string.feed_empty_hint_location),
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.outline,
            )
            Spacer(Modifier.height(8.dp))
            Row {
                TextButton(onClick = onClearFilters) { Text(stringResource(R.string.feed_clear_filters)) }
                TextButton(onClick = onChangeLocation) { Text(stringResource(R.string.feed_change_location)) }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun CustomDateRangeSheet(
    onDismiss: () -> Unit,
    onConfirm: (LocalDate, LocalDate) -> Unit,
) {
    val pickerState = rememberDateRangePickerState()
    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(Modifier.padding(bottom = 24.dp)) {
            DateRangePicker(state = pickerState, modifier = Modifier.weight(1f, false))
            Row(
                Modifier.fillMaxWidth().padding(horizontal = 16.dp),
                horizontalArrangement = Arrangement.End,
            ) {
                TextButton(onClick = onDismiss) { Text(stringResource(R.string.feed_cancel)) }
                TextButton(
                    onClick = {
                        val start = pickerState.selectedStartDateMillis
                        val end = pickerState.selectedEndDateMillis
                        if (start != null && end != null) {
                            onConfirm(toLocalDate(start), toLocalDate(end))
                        }
                    },
                ) { Text(stringResource(R.string.feed_apply)) }
            }
        }
    }
}

private fun toLocalDate(utcMillis: Long): LocalDate =
    Instant.ofEpochMilli(utcMillis).atZone(ZoneOffset.UTC).toLocalDate()

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun KeywordSheet(
    currentKeyword: String,
    onDismiss: () -> Unit,
    onApply: (keyword: String) -> Unit,
) {
    var keyword by remember { mutableStateOf(currentKeyword) }
    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(stringResource(R.string.feed_keyword_title), style = MaterialTheme.typography.titleMedium)
            OutlinedTextField(
                value = keyword,
                onValueChange = { keyword = it },
                modifier = Modifier.fillMaxWidth(),
                placeholder = { Text(stringResource(R.string.feed_keyword_placeholder)) },
                singleLine = true,
            )
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                TextButton(onClick = onDismiss) { Text(stringResource(R.string.feed_cancel)) }
                TextButton(onClick = { onApply(keyword) }) { Text(stringResource(R.string.feed_apply)) }
            }
        }
    }
}

/**
 * Where are you? Three ways in, in order of effort: one tap on the phone's
 * approximate location, a city search against the offline gazetteer, or a
 * country from the list. The header colours follow the answer.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun LocationSheet(
    userLocation: UserLocation?,
    suggestions: List<Place>,
    nearbyPlaces: List<Place>,
    countries: List<Country>,
    markets: List<Market>,
    regions: List<Region>,
    userRegion: Region?,
    isLocating: Boolean,
    onQueryChange: (String) -> Unit,
    onPlaceSelected: (Place) -> Unit,
    onCountrySelected: (Country) -> Unit,
    onMarketSelected: (Market) -> Unit,
    onFreeText: (String) -> Unit,
    onPermissionResult: (Boolean) -> Unit,
    onDismiss: () -> Unit,
) {
    val context = LocalContext.current
    var query by remember { mutableStateOf("") }
    var showAllCountries by remember { mutableStateOf(false) }
    val permission = android.Manifest.permission.ACCESS_COARSE_LOCATION
    val launcher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(), onPermissionResult)
    val countryByCode = remember(countries) { countries.associateBy { it.code } }
    // Home first, then every country with a live market, then the first-wave
    // rollout list — so a 3-event island is one tap away, not 250 rows down.
    val featured = remember(countries, userLocation, markets) {
        (listOfNotNull(userLocation?.country?.code) +
            markets.filter { it.available }.sortedByDescending { it.eventCount }.map { it.country } +
            FEATURED_COUNTRIES)
            .distinct().mapNotNull { countryByCode[it] }
    }
    // Market browser (G5): regions that have markets, the user's region open.
    val marketsByRegion = remember(markets) { markets.groupBy { it.region } }
    val browsableRegions = remember(regions, marketsByRegion) {
        regions.filter { marketsByRegion[it.id]?.isNotEmpty() == true }
    }
    var openRegion by remember(userRegion, browsableRegions) {
        mutableStateOf(userRegion?.takeIf { it in browsableRegions } ?: browsableRegions.firstOrNull())
    }
    // Market names also answer the search box ("montserrat", "st george's").
    val marketHits = remember(query, markets) {
        if (query.isBlank()) emptyList()
        else markets.filter { it.name.contains(query.trim(), ignoreCase = true) }.take(6)
    }

    ModalBottomSheet(onDismissRequest = onDismiss) {
        LazyColumn(
            Modifier.heightIn(max = 620.dp),
            contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 28.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            item {
                Text(stringResource(R.string.feed_location_title), style = MaterialTheme.typography.titleLarge)
            }
            item {
                FilledTonalButton(
                    onClick = {
                        val granted = ContextCompat.checkSelfPermission(context, permission) ==
                            PackageManager.PERMISSION_GRANTED
                        if (granted) onPermissionResult(true) else launcher.launch(permission)
                    },
                    enabled = !isLocating,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    if (isLocating) {
                        CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                    } else {
                        Icon(Icons.Default.MyLocation, contentDescription = null,
                            modifier = Modifier.size(18.dp))
                    }
                    Spacer(Modifier.width(8.dp))
                    Text(if (isLocating) stringResource(R.string.feed_locating)
                    else stringResource(R.string.feed_use_my_location))
                }
            }
            item {
                OutlinedTextField(
                    value = query,
                    onValueChange = { query = it; onQueryChange(it) },
                    modifier = Modifier.fillMaxWidth(),
                    placeholder = { Text(stringResource(R.string.feed_location_search_placeholder)) },
                    leadingIcon = { Icon(Icons.Default.Search, contentDescription = null) },
                    trailingIcon = {
                        if (query.isNotEmpty()) IconButton(onClick = { query = ""; onQueryChange("") }) {
                            Icon(Icons.Default.Close, contentDescription = stringResource(R.string.feed_cd_clear))
                        }
                    },
                    singleLine = true,
                )
            }
            if (query.isNotBlank()) {
                items(marketHits, key = { "market-${it.id}" }) { market ->
                    MarketRow(market, countryByCode[market.country], selected = false,
                        onClick = { onMarketSelected(market) })
                }
                items(suggestions, key = { "${it.countryCode}-${it.name}-${it.lat}" }) { place ->
                    val c = countryByCode[place.countryCode]
                    ListItem(
                        headlineContent = { Text(place.name) },
                        supportingContent = { Text(c?.name ?: place.countryCode) },
                        leadingContent = { Text(c?.flagEmoji ?: "", fontSize = 20.sp) },
                        colors = ListItemDefaults.colors(containerColor = Color.Transparent),
                        modifier = Modifier.clickable { onPlaceSelected(place) },
                    )
                }
                if (suggestions.isEmpty() && marketHits.isEmpty()) {
                    item {
                        TextButton(onClick = { onFreeText(query) }) {
                            Text(stringResource(R.string.feed_search_online, query))
                        }
                    }
                }
            } else {
                if (browsableRegions.isNotEmpty()) {
                    item {
                        Text(stringResource(R.string.feed_browse_markets), style = MaterialTheme.typography.labelMedium,
                            color = MaterialTheme.colorScheme.outline)
                    }
                    item {
                        LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            items(browsableRegions, key = { "region-${it.id}" }) { r ->
                                FilterChip(
                                    selected = openRegion?.id == r.id,
                                    onClick = { openRegion = r },
                                    label = { Text(r.name) },
                                )
                            }
                        }
                    }
                    val shown = openRegion?.let { marketsByRegion[it.id] }.orEmpty()
                        .sortedWith(compareByDescending<Market> { it.available && it.size != MarketSize.EMPTY }
                            .thenBy { it.name })
                    items(shown, key = { "market-${it.id}" }) { market ->
                        MarketRow(
                            market, countryByCode[market.country],
                            selected = userLocation?.place?.name == market.cityName &&
                                userLocation.country.code == market.country,
                            onClick = { onMarketSelected(market) },
                        )
                    }
                    item { HorizontalDivider() }
                }
                if (nearbyPlaces.isNotEmpty() && userLocation != null) {
                    item {
                        Text(stringResource(R.string.feed_popular_in, userLocation.country.name),
                            style = MaterialTheme.typography.labelMedium,
                            color = MaterialTheme.colorScheme.outline)
                    }
                    item {
                        LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            items(nearbyPlaces) { place ->
                                FilterChip(
                                    selected = userLocation.place?.name == place.name,
                                    onClick = { onPlaceSelected(place) },
                                    label = { Text(place.name) },
                                )
                            }
                        }
                    }
                }
                item { HorizontalDivider() }
                item {
                    Text(stringResource(R.string.feed_country_section_label), style = MaterialTheme.typography.labelMedium,
                        color = MaterialTheme.colorScheme.outline)
                }
                val list = if (showAllCountries) countries else featured
                items(list, key = { it.code }) { country ->
                    ListItem(
                        headlineContent = { Text(country.name) },
                        leadingContent = { Text(country.flagEmoji, fontSize = 20.sp) },
                        trailingContent = {
                            if (userLocation?.country?.code == country.code)
                                Icon(Icons.Default.LocationOn, contentDescription = stringResource(R.string.feed_cd_selected),
                                    tint = MaterialTheme.colorScheme.primary)
                        },
                        colors = ListItemDefaults.colors(containerColor = Color.Transparent),
                        modifier = Modifier.clickable { onCountrySelected(country) },
                    )
                }
                if (!showAllCountries) {
                    item {
                        TextButton(onClick = { showAllCountries = true }) {
                            Text(stringResource(R.string.feed_all_countries_count, countries.size))
                        }
                    }
                }
            }
        }
    }
}

/** One market in the browser: flag, name, and how much it has listed —
 *  "Coming soon" for a market whose feed has nothing yet, so a small island
 *  is visible (and tappable) before its sources fill in. */
@Composable
private fun MarketRow(market: Market, country: Country?, selected: Boolean, onClick: () -> Unit) {
    val live = market.available && market.size != MarketSize.EMPTY
    ListItem(
        headlineContent = { Text(market.name) },
        supportingContent = {
            Text(if (live) pluralStringResource(R.plurals.feed_event_count, market.eventCount, market.eventCount)
            else stringResource(R.string.feed_coming_soon))
        },
        leadingContent = { Text(country?.flagEmoji ?: "", fontSize = 20.sp) },
        trailingContent = {
            if (selected) Icon(Icons.Default.LocationOn, contentDescription = stringResource(R.string.feed_cd_selected),
                tint = MaterialTheme.colorScheme.primary)
        },
        colors = ListItemDefaults.colors(containerColor = Color.Transparent),
        modifier = Modifier.clickable(onClick = onClick),
    )
}

/** Launch market plus the first-wave rollout (docs/ROADMAP.md Phase 4). */
private val FEATURED_COUNTRIES = listOf(
    "BS", "JM", "TT", "BB", "KY", "US", "CA", "GB", "DO", "PR", "BM", "TC")
