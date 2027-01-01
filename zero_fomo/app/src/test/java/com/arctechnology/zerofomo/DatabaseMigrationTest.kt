package com.arctechnology.zerofomo

import android.app.Application
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import com.arctechnology.zerofomo.data.db.ZeroFomoDatabase
import com.arctechnology.zerofomo.data.db.toDomain
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/**
 * Upgrades keep user data: a database written by an older build (favorites,
 * a queued "Share to 0 FOMO" post) must survive opening with the current
 * schema. Room validates the migrated schema against the entities on open,
 * so a migration whose SQL drifts from the entities fails here, not on a
 * user's phone. The old schemas below are what Room generated for v1 and v3
 * (schemas were not exported before v4).
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], application = Application::class)
class DatabaseMigrationTest {

    private val context: Context get() = ApplicationProvider.getApplicationContext()
    private val name = "migration-test.db"
    private var room: ZeroFomoDatabase? = null

    @Before fun clean() { context.deleteDatabase(name) }

    @After fun close() {
        room?.close()
        context.deleteDatabase(name)
    }

    private fun writeOld(version: Int, sql: List<String>) {
        val file = context.getDatabasePath(name).apply { parentFile?.mkdirs() }
        SQLiteDatabase.openOrCreateDatabase(file, null).use { db ->
            sql.forEach(db::execSQL)
            db.version = version
        }
    }

    private fun openCurrent(): ZeroFomoDatabase =
        Room.databaseBuilder(context, ZeroFomoDatabase::class.java, name)
            .addMigrations(*ZeroFomoDatabase.MIGRATIONS)
            .allowMainThreadQueries()
            .build()
            .also { room = it }

    private val v1Events = listOf(
        "CREATE TABLE IF NOT EXISTS `events` (`id` TEXT NOT NULL, `name` TEXT NOT NULL, " +
            "`dateIso` TEXT NOT NULL, `epochDay` INTEGER NOT NULL, `timeStart` TEXT, `timeEnd` TEXT, " +
            "`venue` TEXT NOT NULL, `islandTag` TEXT, `lat` REAL, `lng` REAL, `priceMin` REAL, " +
            "`priceMax` REAL, `isFree` INTEGER NOT NULL, `category` TEXT NOT NULL, " +
            "`sourceUrl` TEXT NOT NULL, `description` TEXT NOT NULL, PRIMARY KEY(`id`))",
        "CREATE INDEX IF NOT EXISTS `index_events_epochDay` ON `events` (`epochDay`)",
        "CREATE INDEX IF NOT EXISTS `index_events_islandTag` ON `events` (`islandTag`)",
        "CREATE INDEX IF NOT EXISTS `index_events_category` ON `events` (`category`)",
        "CREATE TABLE IF NOT EXISTS `favorites` (`eventId` TEXT NOT NULL, " +
            "`savedAtEpochMs` INTEGER NOT NULL, PRIMARY KEY(`eventId`))",
    )

    private val day = 20_800L

    @Test fun `v1 database keeps its favorites through every migration`() {
        writeOld(1, v1Events + listOf(
            "INSERT INTO events VALUES ('e1','Junkanoo','2026-12-26',$day,'02:00',NULL," +
                "'Bay Street','NEW_PROVIDENCE',NULL,NULL,NULL,NULL,1,'FESTIVAL','https://x','d')",
            "INSERT INTO favorites VALUES ('e1', 1)",
        ))
        val db = openCurrent()
        val saved = runBlocking { db.eventDao().favoritesOnDay(day) }
        assertEquals(listOf("e1"), saved.map { it.id })
        assertEquals("BS", saved.single().countryCode)
        assertNull(saved.single().tz)
    }

    @Test fun `v3 database keeps favorites and queued shares`() {
        writeOld(3, listOf(
            v1Events[0].replace(", PRIMARY KEY(`id`))",
                ", `countryCode` TEXT NOT NULL, `market` TEXT, PRIMARY KEY(`id`))"),
        ) + v1Events.drop(1) + listOf(
            "CREATE INDEX IF NOT EXISTS `index_events_countryCode` ON `events` (`countryCode`)",
            "CREATE TABLE IF NOT EXISTS `submissions` (`id` TEXT NOT NULL, `market` TEXT NOT NULL, " +
                "`kind` TEXT NOT NULL, `text` TEXT NOT NULL, `url` TEXT NOT NULL, `imagePath` TEXT, " +
                "`sourceHint` TEXT NOT NULL, `createdAtEpochMs` INTEGER NOT NULL, " +
                "`status` TEXT NOT NULL, `attempts` INTEGER NOT NULL, `remoteId` TEXT, " +
                "`error` TEXT, PRIMARY KEY(`id`))",
            "INSERT INTO events VALUES ('e2','Fish Fry','2026-12-26',$day,NULL,NULL," +
                "'Arawak Cay',NULL,25.07,-77.36,10.0,NULL,0,'FOOD_DRINK','','','BS','bs-nassau')",
            "INSERT INTO favorites VALUES ('e2', 1)",
            "INSERT INTO submissions VALUES ('s1','bs-nassau','text','party fri','',NULL," +
                "'WhatsApp',1,'QUEUED',0,NULL,NULL)",
        ))
        val db = openCurrent()
        val saved = runBlocking { db.eventDao().favoritesOnDay(day) }
        assertEquals(listOf("e2"), saved.map { it.id })
        assertEquals("bs-nassau", saved.single().market)
        val queued = runBlocking { db.submissionDao().byId("s1") }
        assertNotNull(queued)
        assertEquals("QUEUED", queued!!.status)
    }

    @Test fun `v4 database gains the organiser and confidence columns, empty`() {
        writeOld(4, listOf(
            v1Events[0].replace(", PRIMARY KEY(`id`))",
                ", `countryCode` TEXT NOT NULL, `market` TEXT, `tz` TEXT, PRIMARY KEY(`id`))"),
        ) + v1Events.drop(1) + listOf(
            "CREATE INDEX IF NOT EXISTS `index_events_countryCode` ON `events` (`countryCode`)",
            "CREATE TABLE IF NOT EXISTS `submissions` (`id` TEXT NOT NULL, `market` TEXT NOT NULL, " +
                "`kind` TEXT NOT NULL, `text` TEXT NOT NULL, `url` TEXT NOT NULL, `imagePath` TEXT, " +
                "`sourceHint` TEXT NOT NULL, `createdAtEpochMs` INTEGER NOT NULL, " +
                "`status` TEXT NOT NULL, `attempts` INTEGER NOT NULL, `remoteId` TEXT, " +
                "`error` TEXT, PRIMARY KEY(`id`))",
            "INSERT INTO events VALUES ('e3','Regatta','2026-12-26',$day,NULL,NULL," +
                "'Montagu Beach',NULL,NULL,NULL,NULL,NULL,0,'REGATTA_MARITIME','','','BS','bs-nassau'," +
                "'America/Nassau')",
            "INSERT INTO favorites VALUES ('e3', 1)",
        ))
        val db = openCurrent()
        val saved = runBlocking { db.eventDao().favoritesOnDay(day) }.single()
        assertEquals("e3", saved.id)
        assertEquals("America/Nassau", saved.tz)
        assertNull(saved.organiser)
        assertNull(saved.confidenceLevel)
        assertNull(saved.toDomain().confidence)
    }
}
